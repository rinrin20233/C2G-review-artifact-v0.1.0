"""User-facing Dataset API for BioFrame analysis layouts."""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from bioframe.export_h5ad import export_h5ad_analysis
from bioframe.manifest import validate_manifest
from bioframe.matrix_store import read_csr_zarr_cell_slice, read_csr_zarr_matrix, read_matrix_zarr_attrs, write_csr_zarr
from bioframe.training_shards import audit_training_shards, benchmark_training_shards, write_rna_training_shards


def open_dataset(path: str | Path) -> "Dataset":
    """Open a BioFrame dataset directory or manifest path."""

    input_path = Path(path)
    manifest_path = input_path if input_path.name == "manifest.json" else input_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    validate_manifest(manifest)
    return Dataset(root=manifest_path.parent, manifest=manifest)


@dataclass(frozen=True)
class CellSelection:
    ids: tuple[str, ...]
    positions: tuple[int, ...]

    def __len__(self) -> int:
        return len(self.ids)


@dataclass(frozen=True)
class FeatureSelection:
    ids: tuple[str, ...]
    positions: tuple[int, ...]

    def __len__(self) -> int:
        return len(self.ids)


class Dataset:
    """Opened BioFrame analysis dataset.

    This is the small SDK surface that online services and notebooks should use
    instead of poking at Parquet/Zarr paths directly.
    """

    def __init__(self, *, root: Path, manifest: dict[str, Any]) -> None:
        self.root = root
        self.manifest = manifest
        self.dataset_id = str(manifest["dataset_id"])
        self.X = MatrixAccessor(self, "X")
        self.layers = LayerAccessor(self)
        self.pp = PreprocessAccessor(self)
        self.tl = ToolsAccessor(self)
        self.embeddings = EmbeddingAccessor(self)
        self.feature_embeddings = FeatureEmbeddingAccessor(self)
        self.clusterings = ClusteringAccessor(self)
        self.markers = MarkerAccessor(self)
        self.results = AnalysisResultAccessor(self)
        self.graphs = GraphAccessor(self)
        self.feature_graphs = FeatureGraphAccessor(self)
        self.spatial = SpatialAccessor(self)
        self.training = TrainingAccessor(self)
        self._obs_cache: Any | None = None
        self._var_cache: Any | None = None
        self._obs_filter_index_path: Path | None | bool = False

    @property
    def shape(self) -> tuple[int, int]:
        return (len(self.obs()), len(self.var()))

    def obs(self, columns: list[str] | None = None) -> Any:
        frame = self._obs()
        if columns is None:
            return frame.copy()
        return frame[list(columns)].copy()

    def var(self, columns: list[str] | None = None) -> Any:
        frame = self._var()
        if columns is None:
            return frame.copy()
        return frame[list(columns)].copy()

    def query_cells(self, *, limit: int | None = None, **filters: Any) -> CellSelection:
        """Return cells matching equality or IN filters.

        Examples:
            ds.query_cells(cell_type="T cell")
            ds.query_cells(cell_type=["T cell", "B cell"], donor_id="D001")
        """

        indexed = self._query_cells_indexed(filters, limit=limit)
        if indexed is not None:
            return indexed

        obs = self._obs()
        mask = None
        for column, expected in filters.items():
            if column not in obs.columns:
                raise KeyError(f"obs column not found: {column}")
            values = obs[column]
            if _is_sequence_filter(expected):
                current = values.isin(list(expected))
            else:
                current = values == expected
            mask = current if mask is None else (mask & current)
        selected = obs if mask is None else obs[mask]
        if limit is not None and limit > 0:
            selected = selected.iloc[: int(limit)]
        return CellSelection(
            ids=tuple(str(value) for value in selected.index),
            positions=tuple(int(value) for value in selected["__bioframe_order"]),
        )

    def count_cells(self, **filters: Any) -> int:
        indexed = self._count_cells_indexed(filters)
        if indexed is not None:
            return indexed
        return len(self.query_cells(**filters))

    def _query_cells_indexed(self, filters: dict[str, Any], *, limit: int | None = None) -> CellSelection | None:
        index_path = self._obs_filter_index()
        if index_path is None:
            return None
        where, params = _sql_filter_clause(filters)
        if where is None:
            return None
        query = f'SELECT "obs_id", "__bioframe_order" FROM obs WHERE {where} ORDER BY "obs_id"'
        if limit is not None and limit > 0:
            query += " LIMIT ?"
            params.append(str(int(limit)))
        try:
            connection = sqlite3.connect(index_path)
            try:
                rows = connection.execute(query, params).fetchall()
            finally:
                connection.close()
        except sqlite3.Error:
            return None
        ids: list[str] = []
        positions: list[int] = []
        for row in rows:
            try:
                position = int(row[1])
            except (TypeError, ValueError):
                if str(row[0]) == "obs_id" and str(row[1]) == "__bioframe_order":
                    continue
                return None
            ids.append(str(row[0]))
            positions.append(position)
        return CellSelection(ids=tuple(ids), positions=tuple(positions))

    def _count_cells_indexed(self, filters: dict[str, Any]) -> int | None:
        index_path = self._obs_filter_index()
        if index_path is None:
            return None
        counted = _count_cells_from_value_counts(index_path, filters)
        if counted is not None:
            return counted
        where, params = _sql_filter_clause(filters)
        if where is None:
            return None
        try:
            connection = sqlite3.connect(index_path)
            try:
                row = connection.execute(f"SELECT COUNT(*) FROM obs WHERE {where}", params).fetchone()
            finally:
                connection.close()
        except sqlite3.Error:
            return None
        return int(row[0])

    def _obs_filter_index(self) -> Path | None:
        if self._obs_filter_index_path is not False:
            return self._obs_filter_index_path
        try:
            ref = _required_storage_ref(self.manifest, "obs_point_lookup_sqlite")
        except KeyError:
            self._obs_filter_index_path = None
            return None
        path = self.root / ref
        self._obs_filter_index_path = path if path.exists() else None
        return self._obs_filter_index_path

    def _obs_rows(self, cells: CellSelection) -> Any:
        indexed = self._obs_rows_indexed(cells.ids)
        if indexed is not None:
            return indexed
        return self._obs().loc[list(cells.ids)]

    def _obs_rows_indexed(self, ids: tuple[str, ...]) -> Any | None:
        index_path = self._obs_filter_index()
        if index_path is None:
            return None
        if not ids:
            return self._obs().iloc[0:0]
        try:
            import pandas as pd
        except ModuleNotFoundError:
            return None
        placeholders = ", ".join("?" for _ in ids)
        try:
            connection = sqlite3.connect(index_path)
            try:
                frame = pd.read_sql_query(
                    f'SELECT * FROM obs WHERE "obs_id" IN ({placeholders})',
                    connection,
                    params=list(ids),
                )
            finally:
                connection.close()
        except sqlite3.Error:
            return None
        if "obs_id" not in frame.columns:
            return None
        if "__bioframe_order" in frame.columns:
            frame["__bioframe_order"] = frame["__bioframe_order"].astype(int)
        frame = frame.set_index("obs_id")
        frame.index.name = None
        frame = frame.reindex(list(ids))
        return _apply_category_contract(
            frame,
            pd=pd,
            category_contract=self.manifest.get("category_dictionaries", {})
            .get("obs", {})
            .get("columns", {}),
        )

    def select_features(self, ids: Iterable[str]) -> FeatureSelection:
        var = self._var()
        positions: list[int] = []
        selected_ids: list[str] = []
        for feature_id in ids:
            if feature_id not in var.index:
                raise KeyError(f"feature id not found: {feature_id}")
            selected_ids.append(str(feature_id))
            positions.append(int(var.loc[feature_id, "__bioframe_order"]))
        return FeatureSelection(ids=tuple(selected_ids), positions=tuple(positions))

    def to_anndata(
        self,
        *,
        cells: CellSelection | Iterable[str] | None = None,
        features: FeatureSelection | Iterable[str] | None = None,
    ) -> Any:
        try:
            import anndata as ad
        except ModuleNotFoundError as exc:
            raise RuntimeError(f"missing optional anndata dependency: {exc.name}") from exc

        cell_selection = self._coerce_cells(cells)
        feature_selection = self._coerce_features(features)
        matrix = self.X.select(cells=cell_selection, features=feature_selection)
        obs = self._obs_rows(cell_selection).drop(columns=["__bioframe_order"])
        var = self._var().loc[list(feature_selection.ids)].drop(columns=["__bioframe_order"])
        adata = ad.AnnData(X=matrix, obs=obs.copy(), var=var.copy())
        for key in self.embeddings.keys():
            adata.obsm[key] = self.embeddings.read(key, cells=cell_selection)
        return adata

    def export_h5ad(self, output_path: str | Path) -> Any:
        return export_h5ad_analysis(self.manifest, root=self.root, output_path=Path(output_path))

    def _save_manifest(self) -> None:
        validate_manifest(self.manifest)
        (self.root / "manifest.json").write_text(
            json.dumps(self.manifest, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def _obs(self) -> Any:
        if self._obs_cache is None:
            self._obs_cache = _read_frame(
                self.root / _required_storage_ref(self.manifest, "obs_wide_parquet"),
                id_column="obs_id",
                category_contract=self.manifest.get("category_dictionaries", {})
                .get("obs", {})
                .get("columns", {}),
            )
        return self._obs_cache

    def _var(self) -> Any:
        if self._var_cache is None:
            self._var_cache = _read_frame(
                self.root / _required_storage_ref(self.manifest, "var_wide_parquet"),
                id_column="var_id",
                category_contract=self.manifest.get("category_dictionaries", {})
                .get("var", {})
                .get("columns", {}),
            )
        return self._var_cache

    def _coerce_cells(self, cells: CellSelection | Iterable[str] | None) -> CellSelection:
        if isinstance(cells, CellSelection):
            return cells
        obs = self._obs()
        if cells is None:
            ordered = obs.sort_values("__bioframe_order", kind="mergesort")
            return CellSelection(
                ids=tuple(str(value) for value in ordered.index),
                positions=tuple(int(value) for value in ordered["__bioframe_order"]),
            )
        ids = tuple(str(value) for value in cells)
        missing = [cell_id for cell_id in ids if cell_id not in obs.index]
        if missing:
            raise KeyError(f"cell ids not found: {missing[:5]}")
        return CellSelection(
            ids=ids,
            positions=tuple(int(obs.loc[cell_id, "__bioframe_order"]) for cell_id in ids),
        )

    def _coerce_features(self, features: FeatureSelection | Iterable[str] | None) -> FeatureSelection:
        var = self._var()
        if features is None:
            ordered = var.sort_values("__bioframe_order", kind="mergesort")
            return FeatureSelection(
                ids=tuple(str(value) for value in ordered.index),
                positions=tuple(int(value) for value in ordered["__bioframe_order"]),
            )
        if isinstance(features, FeatureSelection):
            return features
        return self.select_features(features)


class MatrixAccessor:
    def __init__(self, dataset: Dataset, matrix_name: str) -> None:
        self.dataset = dataset
        self.matrix_name = matrix_name

    def select(
        self,
        *,
        cells: CellSelection | Iterable[str] | None = None,
        features: FeatureSelection | Iterable[str] | None = None,
    ) -> Any:
        cell_selection = self.dataset._coerce_cells(cells)
        feature_selection = self.dataset._coerce_features(features)
        matrix_path = self.dataset.root / _required_storage_ref(
            self.dataset.manifest,
            f"{self.matrix_name}_csr_zarr",
        )
        matrix = _read_row_positions(matrix_path, cell_selection.positions)
        return matrix[:, list(feature_selection.positions)]


class LayerAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        keys: list[str] = []
        for layout in self.dataset.manifest.get("physical_layouts", []):
            layout_id = str(layout.get("layout_id", ""))
            if layout_id.startswith("layer_") and layout_id.endswith("_csr_zarr"):
                keys.append(layout_id[len("layer_") : -len("_csr_zarr")])
        return tuple(sorted(keys))

    def __getitem__(self, key: str) -> MatrixAccessor:
        layout_id = f"layer_{_safe_name(key)}_csr_zarr"
        _required_storage_ref(self.dataset.manifest, layout_id)
        return MatrixAccessor(self.dataset, f"layer_{_safe_name(key)}")


class PreprocessAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def qc_metrics(
        self,
        *,
        input_layer: str | None = None,
        mito_prefix: str = "MT-",
        output_key: str = "qc_metrics",
    ) -> dict[str, Any]:
        """Compute basic cell and feature QC metrics and persist them."""

        import json
        import numpy as np

        matrix = _read_named_matrix(self.dataset, input_layer or "X").tocsr()
        obs = self.dataset._obs().copy()
        var = self.dataset._var().copy()
        feature_ids = np.asarray([str(value) for value in var.sort_values("__bioframe_order", kind="mergesort").index])
        cell_counts = np.asarray(matrix.sum(axis=1)).ravel()
        cell_genes = np.diff(matrix.indptr)
        feature_counts = np.asarray(matrix.sum(axis=0)).ravel()
        feature_cells = np.asarray((matrix > 0).sum(axis=0)).ravel()
        mito_mask = np.char.upper(feature_ids.astype(str)).astype(str)
        mito_mask = np.asarray([value.startswith(str(mito_prefix).upper()) for value in mito_mask], dtype=bool)
        if mito_mask.any():
            mito_counts = np.asarray(matrix[:, mito_mask].sum(axis=1)).ravel()
            pct_mito = np.divide(mito_counts, cell_counts, out=np.zeros_like(cell_counts, dtype=np.float64), where=cell_counts != 0) * 100.0
        else:
            mito_counts = np.zeros(matrix.shape[0], dtype=np.float64)
            pct_mito = np.zeros(matrix.shape[0], dtype=np.float64)

        ordered_obs = obs.sort_values("__bioframe_order", kind="mergesort")
        ordered_obs["total_counts"] = cell_counts
        ordered_obs["n_genes_by_counts"] = cell_genes
        ordered_obs["mito_counts"] = mito_counts
        ordered_obs["pct_counts_mito"] = pct_mito
        obs = ordered_obs.sort_index()
        _write_obs_frame(self.dataset, obs)

        ordered_var = var.sort_values("__bioframe_order", kind="mergesort")
        ordered_var["total_counts"] = feature_counts
        ordered_var["n_cells_by_counts"] = feature_cells
        ordered_var["pct_dropout_by_counts"] = 100.0 * (1.0 - feature_cells / max(1, matrix.shape[0]))
        var = ordered_var.sort_index()
        _write_var_frame(self.dataset, var)

        summary = {
            "n_obs": int(matrix.shape[0]),
            "n_vars": int(matrix.shape[1]),
            "total_counts_sum": float(cell_counts.sum()),
            "median_total_counts": float(np.median(cell_counts)) if cell_counts.size else 0.0,
            "median_n_genes_by_counts": float(np.median(cell_genes)) if cell_genes.size else 0.0,
            "mito_prefix": str(mito_prefix),
            "n_mito_features": int(mito_mask.sum()),
        }
        path = _write_json_artifact(self.dataset, output_key, summary, subdir="qc")
        artifact = {
            "artifact_id": f"qc/{_safe_name(output_key)}",
            "artifact_type": "qc_metrics",
            "source_path": f"qc/{output_key}",
            "storage_ref": str(path.relative_to(self.dataset.root)),
            "format": "json_v1",
            "result_registry": "bioframe.analysis.qc",
            "provenance": {
                "operation": "qc_metrics",
                "input_layer": input_layer or "X",
                "mito_prefix": str(mito_prefix),
            },
            "summary": summary,
        }
        _upsert_artifact(self.dataset.manifest, artifact)
        self.dataset._save_manifest()
        return dict(artifact)

    def normalize_total(
        self,
        *,
        target_sum: float = 10_000.0,
        input_layer: str | None = None,
        output_layer: str = "normalized",
    ) -> dict[str, Any]:
        import numpy as np
        from scipy import sparse

        matrix = _read_named_matrix(self.dataset, input_layer or "X")
        matrix = matrix.tocsr(copy=True)
        row_sums = np.asarray(matrix.sum(axis=1)).ravel()
        scale = np.divide(
            float(target_sum),
            row_sums,
            out=np.zeros_like(row_sums, dtype=np.float64),
            where=row_sums != 0,
        )
        normalized = sparse.diags(scale).dot(matrix).tocsr()
        return _write_derived_layer(
            self.dataset,
            output_layer,
            normalized,
            operation="normalize_total",
            parameters={"target_sum": float(target_sum), "input_layer": input_layer or "X"},
        )

    def log1p(
        self,
        *,
        input_layer: str = "normalized",
        output_layer: str = "log1p",
    ) -> dict[str, Any]:
        import numpy as np

        matrix = _read_named_matrix(self.dataset, input_layer).tocsr(copy=True)
        matrix.data = np.log1p(matrix.data)
        return _write_derived_layer(
            self.dataset,
            output_layer,
            matrix,
            operation="log1p",
            parameters={"input_layer": input_layer},
        )

    def highly_variable_genes(
        self,
        *,
        input_layer: str = "log1p",
        n_top_genes: int = 2000,
        min_mean: float | None = None,
        max_mean: float | None = None,
        key: str = "highly_variable",
    ) -> dict[str, Any]:
        """Select highly variable genes using a simple dispersion ranking."""

        import numpy as np

        matrix = _read_named_matrix(self.dataset, input_layer).tocsr()
        means = np.asarray(matrix.mean(axis=0)).ravel()
        squared = matrix.copy()
        squared.data = squared.data * squared.data
        second_moment = np.asarray(squared.mean(axis=0)).ravel()
        variances = np.maximum(second_moment - means * means, 0.0)
        dispersions = np.divide(variances, means, out=np.zeros_like(variances, dtype=np.float64), where=means > 0)
        eligible = np.ones(matrix.shape[1], dtype=bool)
        if min_mean is not None:
            eligible &= means >= float(min_mean)
        if max_mean is not None:
            eligible &= means <= float(max_mean)
        order = np.argsort(-np.where(eligible, dispersions, -np.inf))
        n = max(0, min(int(n_top_genes), int(eligible.sum())))
        selected_positions = set(int(value) for value in order[:n])
        flags = np.asarray([index in selected_positions for index in range(matrix.shape[1])], dtype=bool)

        var = self.dataset._var().copy()
        ordered_var = var.sort_values("__bioframe_order", kind="mergesort")
        ordered_var[str(key)] = flags
        ordered_var[f"{key}_means"] = means
        ordered_var[f"{key}_variances"] = variances
        ordered_var[f"{key}_dispersions"] = dispersions
        _write_var_frame(self.dataset, ordered_var.sort_index())
        artifact = {
            "artifact_id": f"feature_selection/{_safe_name(key)}",
            "artifact_type": "feature_selection",
            "source_path": f"var/{key}",
            "storage_ref": _required_storage_ref(self.dataset.manifest, "var_wide_parquet"),
            "selection_column": str(key),
            "n_selected": int(flags.sum()),
            "n_vars": int(matrix.shape[1]),
            "result_registry": "bioframe.analysis.feature_selection",
            "provenance": {
                "operation": "highly_variable_genes",
                "input_layer": input_layer,
                "n_top_genes": int(n_top_genes),
                "min_mean": min_mean,
                "max_mean": max_mean,
            },
        }
        _upsert_artifact(self.dataset.manifest, artifact)
        self.dataset._save_manifest()
        return dict(artifact)


class ToolsAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def pca(
        self,
        *,
        input_layer: str = "log1p",
        n_components: int = 50,
        key: str = "X_pca_bioframe",
    ) -> dict[str, Any]:
        import numpy as np

        matrix = _read_named_matrix(self.dataset, input_layer)
        dense = matrix.toarray().astype(np.float64, copy=False)
        dense = dense - dense.mean(axis=0, keepdims=True)
        max_components = max(1, min(int(n_components), dense.shape[0], dense.shape[1]))
        u, singular_values, _ = np.linalg.svd(dense, full_matrices=False)
        coords = (u[:, :max_components] * singular_values[:max_components]).astype(np.float32)

        embeddings_dir = self.dataset.root / "artifacts" / "embeddings"
        embeddings_dir.mkdir(parents=True, exist_ok=True)
        safe_key = _safe_name(key)
        path = embeddings_dir / f"{safe_key}.npy"
        np.save(path, coords)
        artifact = {
            "artifact_id": f"embedding/{safe_key}",
            "artifact_type": "embedding",
            "source_path": f"obsm/{key}",
            "storage_ref": str(path.relative_to(self.dataset.root)),
            "n_obs": int(coords.shape[0]),
            "n_components": int(coords.shape[1]),
            "dtype": str(coords.dtype),
            "axis": "cell",
            "result_registry": "bioframe.analysis.embeddings",
            "provenance": {
                "operation": "pca",
                "input_layer": input_layer,
                "n_components": int(n_components),
            },
        }
        _upsert_artifact(self.dataset.manifest, artifact)
        self.dataset._save_manifest()
        return dict(artifact)

    def neighbors(
        self,
        *,
        embedding_key: str = "X_pca_bioframe",
        n_neighbors: int = 15,
        key: str = "bioframe_neighbors",
    ) -> dict[str, Any]:
        import numpy as np
        from scipy import sparse

        coords = self.dataset.embeddings.read(embedding_key).astype(np.float64, copy=False)
        n_obs = int(coords.shape[0])
        k = max(1, min(int(n_neighbors), max(1, n_obs - 1)))
        distances = _pairwise_squared_distances(coords)
        np.fill_diagonal(distances, np.inf)
        neighbor_idx = np.argpartition(distances, kth=k - 1, axis=1)[:, :k]

        rows: list[int] = []
        cols: list[int] = []
        values: list[float] = []
        for row in range(n_obs):
            ordered = sorted(
                (int(col), float(distances[row, col])) for col in neighbor_idx[row]
            )
            for col, distance in ordered:
                rows.append(row)
                cols.append(col)
                values.append(float(1.0 / (1.0 + distance)))
        graph = sparse.csr_matrix((values, (rows, cols)), shape=(n_obs, n_obs))
        graph = graph.maximum(graph.T).tocsr()
        return _write_graph_artifact(
            self.dataset,
            key,
            graph,
            source_path=f"obsp/{key}",
            operation="neighbors",
            parameters={"embedding_key": embedding_key, "n_neighbors": int(n_neighbors)},
        )

    def cluster(
        self,
        *,
        embedding_key: str = "X_pca_bioframe",
        n_clusters: int = 8,
        method: str = "kmeans",
        resolution: float = 1.0,
        graph_key: str | None = None,
        key: str = "bioframe_clusters",
        random_state: int = 0,
    ) -> dict[str, Any]:
        import pandas as pd

        coords = self.dataset.embeddings.read(embedding_key)
        method_name = str(method).lower()
        labels, actual_method = _cluster_labels(
            self.dataset,
            coords,
            method=method_name,
            n_clusters=max(1, int(n_clusters)),
            resolution=float(resolution),
            graph_key=graph_key,
            seed=int(random_state),
        )
        column = str(key)
        obs = self.dataset._obs().copy()
        categories = [str(index) for index in range(max(labels) + 1)] if labels else []
        obs[column] = pd.Categorical([str(label) for label in labels], categories=categories)
        _write_obs_frame(self.dataset, obs)
        artifact = {
            "artifact_id": f"clustering/{_safe_name(key)}",
            "artifact_type": "clustering",
            "source_path": f"obs/{column}",
            "storage_ref": _required_storage_ref(self.dataset.manifest, "obs_wide_parquet"),
            "column": column,
            "axis": "cell",
            "n_obs": int(len(obs)),
            "categories": categories,
            "ordered": False,
            "method": actual_method,
            "result_registry": "bioframe.analysis.clusterings",
            "provenance": {
                "operation": "cluster",
                "embedding_key": embedding_key,
                "graph_key": graph_key,
                "method": method_name,
                "actual_method": actual_method,
                "n_clusters": int(n_clusters),
                "resolution": float(resolution),
                "random_state": int(random_state),
            },
        }
        _upsert_artifact(self.dataset.manifest, artifact)
        _upsert_obs_category_contract(self.dataset, column, categories, ordered=False)
        self.dataset._save_manifest()
        return dict(artifact)

    def leiden(
        self,
        *,
        embedding_key: str = "X_pca_bioframe",
        graph_key: str | None = "bioframe_neighbors",
        resolution: float = 1.0,
        key: str = "leiden",
        random_state: int = 0,
        fallback_n_clusters: int = 8,
    ) -> dict[str, Any]:
        return self.cluster(
            embedding_key=embedding_key,
            graph_key=graph_key,
            method="leiden",
            resolution=resolution,
            key=key,
            random_state=random_state,
            n_clusters=fallback_n_clusters,
        )

    def louvain(
        self,
        *,
        embedding_key: str = "X_pca_bioframe",
        graph_key: str | None = "bioframe_neighbors",
        resolution: float = 1.0,
        key: str = "louvain",
        random_state: int = 0,
        fallback_n_clusters: int = 8,
    ) -> dict[str, Any]:
        return self.cluster(
            embedding_key=embedding_key,
            graph_key=graph_key,
            method="louvain",
            resolution=resolution,
            key=key,
            random_state=random_state,
            n_clusters=fallback_n_clusters,
        )

    def umap(
        self,
        *,
        embedding_key: str = "X_pca_bioframe",
        n_components: int = 2,
        n_neighbors: int = 15,
        min_dist: float = 0.5,
        key: str = "X_umap_bioframe",
        random_state: int = 0,
    ) -> dict[str, Any]:
        import numpy as np

        coords = self.dataset.embeddings.read(embedding_key).astype(np.float64, copy=False)
        method = "umap_learn"
        try:
            import umap  # type: ignore

            reducer = umap.UMAP(
                n_components=int(n_components),
                n_neighbors=int(n_neighbors),
                min_dist=float(min_dist),
                random_state=int(random_state),
            )
            embedding = reducer.fit_transform(coords).astype(np.float32)
        except Exception:
            method = "pca_projection_fallback"
            centered = coords - coords.mean(axis=0, keepdims=True)
            if centered.shape[1] < int(n_components):
                padding = np.zeros((centered.shape[0], int(n_components) - centered.shape[1]), dtype=np.float64)
                embedding = np.hstack([centered, padding]).astype(np.float32)
            else:
                embedding = centered[:, : int(n_components)].astype(np.float32)

        artifact = _write_embedding_artifact(
            self.dataset,
            key,
            embedding,
            operation="umap",
            parameters={
                "embedding_key": embedding_key,
                "n_components": int(n_components),
                "n_neighbors": int(n_neighbors),
                "min_dist": float(min_dist),
                "random_state": int(random_state),
                "actual_method": method,
            },
        )
        return artifact

    def rank_genes_groups(
        self,
        *,
        groupby: str,
        input_layer: str = "log1p",
        key: str = "bioframe_rank_genes_groups",
        top_n: int = 100,
    ) -> dict[str, Any]:
        import numpy as np
        import pandas as pd

        obs = self.dataset._obs()
        if groupby not in obs.columns:
            raise KeyError(f"obs column not found: {groupby}")
        matrix = _read_named_matrix(self.dataset, input_layer).toarray()
        var = self.dataset._var().sort_values("__bioframe_order", kind="mergesort")
        feature_ids = [str(value) for value in var.index]
        labels = obs.sort_values("__bioframe_order", kind="mergesort")[groupby].astype(str).to_numpy()
        groups = sorted(set(labels))
        records: list[dict[str, Any]] = []
        epsilon = 1e-9
        for group in groups:
            in_mask = labels == group
            out_mask = ~in_mask
            if not in_mask.any() or not out_mask.any():
                continue
            mean_in = matrix[in_mask].mean(axis=0)
            mean_out = matrix[out_mask].mean(axis=0)
            scores = mean_in - mean_out
            logfoldchanges = np.log2((mean_in + epsilon) / (mean_out + epsilon))
            order = np.argsort(-scores)[: int(top_n)]
            for rank, feature_index in enumerate(order):
                records.append(
                    {
                        "group": str(group),
                        "rank": int(rank),
                        "feature_id": feature_ids[int(feature_index)],
                        "scores": float(scores[int(feature_index)]),
                        "logfoldchanges": float(logfoldchanges[int(feature_index)]),
                        "mean_in": float(mean_in[int(feature_index)]),
                        "mean_out": float(mean_out[int(feature_index)]),
                    }
                )

        markers_dir = self.dataset.root / "artifacts" / "markers"
        markers_dir.mkdir(parents=True, exist_ok=True)
        safe_key = _safe_name(key)
        path = markers_dir / f"{safe_key}.parquet"
        table = pd.DataFrame(records)
        table.to_parquet(path, index=False)
        artifact = {
            "artifact_id": f"markers/{safe_key}",
            "artifact_type": "marker_table",
            "source_path": f"markers/{key}",
            "storage_ref": str(path.relative_to(self.dataset.root)),
            "format": "long_marker_table_v1",
            "group_column": "group",
            "rank_column": "rank",
            "feature_column": "feature_id",
            "n_rows": int(len(table)),
            "groups": groups,
            "metrics": ["scores", "logfoldchanges", "mean_in", "mean_out"],
            "result_registry": "bioframe.analysis.markers",
            "provenance": {
                "operation": "rank_genes_groups",
                "groupby": groupby,
                "input_layer": input_layer,
                "top_n": int(top_n),
            },
        }
        _upsert_artifact(self.dataset.manifest, artifact)
        self.dataset._save_manifest()
        return dict(artifact)

    def marker(self, **kwargs: Any) -> dict[str, Any]:
        """Alias for rank_genes_groups."""

        return self.rank_genes_groups(**kwargs)

    def annotate_cells(
        self,
        marker_sets: dict[str, Iterable[str]],
        *,
        input_layer: str = "log1p",
        key: str = "cell_type_annotation",
        min_score_margin: float = 0.0,
    ) -> dict[str, Any]:
        """Annotate cells by highest average marker-set score."""

        import numpy as np
        import pandas as pd

        matrix = _read_named_matrix(self.dataset, input_layer).tocsr()
        var = self.dataset._var().sort_values("__bioframe_order", kind="mergesort")
        feature_positions = {str(feature_id): int(row["__bioframe_order"]) for feature_id, row in var.iterrows()}
        labels = [str(label) for label in marker_sets]
        scores = np.zeros((matrix.shape[0], len(labels)), dtype=np.float64)
        used_markers: dict[str, list[str]] = {}
        for label_index, label in enumerate(labels):
            positions = [feature_positions[str(marker)] for marker in marker_sets[label] if str(marker) in feature_positions]
            used_markers[label] = [str(marker) for marker in marker_sets[label] if str(marker) in feature_positions]
            if positions:
                scores[:, label_index] = np.asarray(matrix[:, positions].mean(axis=1)).ravel()
        best = np.argmax(scores, axis=1) if labels else np.zeros(matrix.shape[0], dtype=np.int64)
        sorted_scores = np.sort(scores, axis=1) if labels else np.zeros((matrix.shape[0], 1), dtype=np.float64)
        margins = sorted_scores[:, -1] - (sorted_scores[:, -2] if sorted_scores.shape[1] > 1 else 0.0)
        assigned = [labels[int(index)] if labels and margins[row] >= float(min_score_margin) else "unknown" for row, index in enumerate(best)]
        categories = sorted(set(assigned), key=lambda value: (value == "unknown", value))

        obs = self.dataset._obs().copy().sort_values("__bioframe_order", kind="mergesort")
        obs[str(key)] = pd.Categorical(assigned, categories=categories)
        obs[f"{key}_score"] = scores[np.arange(scores.shape[0]), best] if labels else 0.0
        obs[f"{key}_margin"] = margins
        _write_obs_frame(self.dataset, obs.sort_index())
        _upsert_obs_category_contract(self.dataset, str(key), categories, ordered=False)
        artifact = {
            "artifact_id": f"annotation/{_safe_name(key)}",
            "artifact_type": "cell_annotation",
            "source_path": f"obs/{key}",
            "storage_ref": _required_storage_ref(self.dataset.manifest, "obs_wide_parquet"),
            "column": str(key),
            "categories": categories,
            "used_markers": used_markers,
            "result_registry": "bioframe.analysis.annotation",
            "provenance": {
                "operation": "annotate_cells",
                "input_layer": input_layer,
                "min_score_margin": float(min_score_margin),
            },
        }
        _upsert_artifact(self.dataset.manifest, artifact)
        self.dataset._save_manifest()
        return dict(artifact)

    def pathway_enrichment(
        self,
        pathways: dict[str, Iterable[str]],
        *,
        groupby: str,
        input_layer: str = "log1p",
        key: str = "pathway_enrichment",
    ) -> dict[str, Any]:
        """Compute simple pathway activity scores by group."""

        import numpy as np
        import pandas as pd

        obs = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        if groupby not in obs.columns:
            raise KeyError(f"obs column not found: {groupby}")
        matrix = _read_named_matrix(self.dataset, input_layer).tocsr()
        var = self.dataset._var().sort_values("__bioframe_order", kind="mergesort")
        feature_positions = {str(feature_id): int(row["__bioframe_order"]) for feature_id, row in var.iterrows()}
        labels = obs[groupby].astype(str).to_numpy()
        records: list[dict[str, Any]] = []
        for pathway, genes in pathways.items():
            positions = [feature_positions[str(gene)] for gene in genes if str(gene) in feature_positions]
            if positions:
                cell_scores = np.asarray(matrix[:, positions].mean(axis=1)).ravel()
            else:
                cell_scores = np.zeros(matrix.shape[0], dtype=np.float64)
            for group in sorted(set(labels)):
                mask = labels == group
                records.append(
                    {
                        "pathway": str(pathway),
                        "group": str(group),
                        "score_mean": float(cell_scores[mask].mean()) if mask.any() else 0.0,
                        "score_median": float(np.median(cell_scores[mask])) if mask.any() else 0.0,
                        "n_cells": int(mask.sum()),
                        "n_genes_used": int(len(positions)),
                    }
                )
        return _write_analysis_table_artifact(
            self.dataset,
            key,
            records,
            subdir="pathways",
            artifact_type="pathway_enrichment",
            registry="bioframe.analysis.pathways",
            provenance={"operation": "pathway_enrichment", "groupby": groupby, "input_layer": input_layer},
        )

    def cell_communication(
        self,
        ligand_receptor_pairs: Iterable[tuple[str, str] | dict[str, str]],
        *,
        groupby: str,
        input_layer: str = "log1p",
        key: str = "cell_communication",
    ) -> dict[str, Any]:
        """Score ligand-receptor communication between annotated groups."""

        import numpy as np

        obs = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        if groupby not in obs.columns:
            raise KeyError(f"obs column not found: {groupby}")
        matrix = _read_named_matrix(self.dataset, input_layer).tocsr()
        var = self.dataset._var().sort_values("__bioframe_order", kind="mergesort")
        feature_positions = {str(feature_id): int(row["__bioframe_order"]) for feature_id, row in var.iterrows()}
        labels = obs[groupby].astype(str).to_numpy()
        groups = sorted(set(labels))
        group_means: dict[str, Any] = {}
        for group in groups:
            mask = labels == group
            group_means[group] = np.asarray(matrix[mask].mean(axis=0)).ravel() if mask.any() else np.zeros(matrix.shape[1])
        pairs = [_coerce_ligand_receptor_pair(pair) for pair in ligand_receptor_pairs]
        records: list[dict[str, Any]] = []
        for ligand, receptor in pairs:
            ligand_pos = feature_positions.get(ligand)
            receptor_pos = feature_positions.get(receptor)
            for source in groups:
                ligand_mean = float(group_means[source][ligand_pos]) if ligand_pos is not None else 0.0
                for target in groups:
                    receptor_mean = float(group_means[target][receptor_pos]) if receptor_pos is not None else 0.0
                    records.append(
                        {
                            "source_group": source,
                            "target_group": target,
                            "ligand": ligand,
                            "receptor": receptor,
                            "ligand_mean": ligand_mean,
                            "receptor_mean": receptor_mean,
                            "interaction_score": ligand_mean * receptor_mean,
                            "ligand_found": ligand_pos is not None,
                            "receptor_found": receptor_pos is not None,
                        }
                    )
        return _write_analysis_table_artifact(
            self.dataset,
            key,
            records,
            subdir="communication",
            artifact_type="cell_communication",
            registry="bioframe.analysis.communication",
            provenance={"operation": "cell_communication", "groupby": groupby, "input_layer": input_layer},
        )

    def spatial_niche(
        self,
        *,
        cell_type_column: str,
        radius: float | None = None,
        k: int | None = 15,
        n_niches: int = 6,
        key: str = "spatial_niche",
        random_state: int = 0,
    ) -> dict[str, Any]:
        """Cluster cells by local spatial neighborhood composition."""

        import numpy as np
        import pandas as pd

        if (radius is None) == (k is None):
            raise ValueError("provide exactly one of radius or k")
        obs = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        if cell_type_column not in obs.columns:
            raise KeyError(f"obs column not found: {cell_type_column}")
        cell_types = [str(value) for value in obs[cell_type_column].astype(str)]
        categories = sorted(set(cell_types))
        category_index = {category: index for index, category in enumerate(categories)}
        source_ids = [str(value) for value in obs.index]
        composition = np.zeros((len(source_ids), len(categories)), dtype=np.float32)
        for row_index, source_id in enumerate(source_ids):
            neighbors = self.dataset.spatial.neighborhood(source_id, k=k, radius=radius, include_self=False)
            if neighbors.empty:
                continue
            for neighbor_id in neighbors["cell_id"].astype(str):
                if neighbor_id in obs.index:
                    composition[row_index, category_index[str(obs.loc[neighbor_id, cell_type_column])]] += 1.0
            total = float(composition[row_index].sum())
            if total > 0:
                composition[row_index] /= total
        labels = _kmeans_labels(composition, n_clusters=max(1, int(n_niches)), seed=int(random_state))
        niche_categories = [str(index) for index in range(max(labels) + 1)] if labels else []
        updated = obs.copy()
        updated[str(key)] = pd.Categorical([str(label) for label in labels], categories=niche_categories)
        _write_obs_frame(self.dataset, updated.sort_index())
        _upsert_obs_category_contract(self.dataset, str(key), niche_categories, ordered=False)

        comp_records = []
        for row_index, cell_id in enumerate(source_ids):
            row = {"cell_id": cell_id, "niche": str(labels[row_index]) if labels else "0"}
            row.update({f"fraction_{category}": float(composition[row_index, category_index[category]]) for category in categories})
            comp_records.append(row)
        table_artifact = _write_analysis_table_artifact(
            self.dataset,
            f"{key}_composition",
            comp_records,
            subdir="spatial_niche",
            artifact_type="spatial_niche_composition",
            registry="bioframe.analysis.spatial_niche",
            provenance={
                "operation": "spatial_niche_composition",
                "cell_type_column": cell_type_column,
                "radius": radius,
                "k": k,
            },
        )
        artifact = {
            "artifact_id": f"spatial_niche/{_safe_name(key)}",
            "artifact_type": "spatial_niche",
            "source_path": f"obs/{key}",
            "storage_ref": _required_storage_ref(self.dataset.manifest, "obs_wide_parquet"),
            "composition_artifact_id": table_artifact["artifact_id"],
            "column": str(key),
            "categories": niche_categories,
            "result_registry": "bioframe.analysis.spatial_niche",
            "provenance": {
                "operation": "spatial_niche",
                "cell_type_column": cell_type_column,
                "radius": radius,
                "k": k,
                "n_niches": int(n_niches),
                "random_state": int(random_state),
            },
        }
        _upsert_artifact(self.dataset.manifest, artifact)
        self.dataset._save_manifest()
        return dict(artifact)


class EmbeddingAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._artifacts()))

    def __getitem__(self, key: str) -> Any:
        return self.read(key)

    def read(
        self,
        key: str,
        *,
        cells: CellSelection | Iterable[str] | None = None,
    ) -> Any:
        import numpy as np

        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"embedding not found: {key}")
        array = np.load(self.dataset.root / artifacts[key]["storage_ref"], mmap_mode="r")
        if cells is None:
            return np.asarray(array)
        cell_selection = self.dataset._coerce_cells(cells)
        return np.asarray(array[list(cell_selection.positions)])

    def metadata(self, key: str) -> dict[str, Any]:
        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"embedding not found: {key}")
        return dict(artifacts[key])

    def _artifacts(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "embedding":
                continue
            source_path = str(artifact.get("source_path", ""))
            key = source_path.split("/", 1)[1] if source_path.startswith("obsm/") else str(artifact["artifact_id"])
            result[key] = artifact
        return result


class FeatureEmbeddingAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._artifacts()))

    def __getitem__(self, key: str) -> Any:
        return self.read(key)

    def read(
        self,
        key: str,
        *,
        features: FeatureSelection | Iterable[str] | None = None,
    ) -> Any:
        import numpy as np

        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"feature embedding not found: {key}")
        array = np.load(self.dataset.root / artifacts[key]["storage_ref"], mmap_mode="r")
        if features is None:
            return np.asarray(array)
        feature_selection = self.dataset._coerce_features(features)
        return np.asarray(array[list(feature_selection.positions)])

    def metadata(self, key: str) -> dict[str, Any]:
        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"feature embedding not found: {key}")
        return dict(artifacts[key])

    def _artifacts(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "feature_embedding":
                continue
            source_path = str(artifact.get("source_path", ""))
            key = source_path.split("/", 1)[1] if source_path.startswith("varm/") else str(artifact["artifact_id"])
            result[key] = artifact
        return result


class ClusteringAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._artifacts()))

    def __getitem__(self, key: str) -> Any:
        return self.read(key)

    def read(
        self,
        key: str,
        *,
        cells: CellSelection | Iterable[str] | None = None,
    ) -> Any:
        artifact = self.metadata(key)
        labels = self.dataset._obs()[artifact["column"]]
        if cells is None:
            return labels.copy()
        cell_selection = self.dataset._coerce_cells(cells)
        return labels.loc[list(cell_selection.ids)].copy()

    def cells(self, key: str, label: str) -> CellSelection:
        artifact = self.metadata(key)
        return self.dataset.query_cells(**{artifact["column"]: label})

    def summary(self, key: str) -> Any:
        labels = self.read(key)
        return labels.value_counts(dropna=False).rename_axis("label").reset_index(name="n_cells")

    def compare(self, left: str, right: str) -> Any:
        import pandas as pd

        left_labels = self.read(left)
        right_labels = self.read(right)
        return pd.crosstab(left_labels, right_labels, rownames=[left], colnames=[right])

    def metadata(self, key: str) -> dict[str, Any]:
        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"clustering not found: {key}")
        return dict(artifacts[key])

    def _artifacts(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "clustering":
                continue
            column = str(artifact.get("column") or artifact.get("artifact_id"))
            result[column] = artifact
        return result


class MarkerAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._artifacts()))

    def __getitem__(self, key: str) -> Any:
        return self.read(key)

    def read(
        self,
        key: str,
        *,
        group: str | None = None,
        top_n: int | None = None,
    ) -> Any:
        import pandas as pd

        artifact = self.metadata(key)
        table = pd.read_parquet(self.dataset.root / artifact["storage_ref"])
        if group is not None:
            table = table[table[str(artifact["group_column"])] == str(group)]
        table = table.sort_values(
            [str(artifact["group_column"]), str(artifact["rank_column"])],
            kind="mergesort",
        )
        if top_n is not None:
            table = table.groupby(str(artifact["group_column"]), observed=True).head(int(top_n))
        return table.reset_index(drop=True)

    def top(self, key: str, *, group: str, n: int = 10) -> Any:
        return self.read(key, group=group, top_n=n)

    def metadata(self, key: str) -> dict[str, Any]:
        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"marker table not found: {key}")
        return dict(artifacts[key])

    def _artifacts(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "marker_table":
                continue
            source_path = str(artifact.get("source_path", ""))
            if source_path.startswith("uns/"):
                key = source_path.split("/", 1)[1]
            elif source_path.startswith("markers/"):
                key = source_path.split("/", 1)[1]
            else:
                artifact_id = str(artifact["artifact_id"])
                key = artifact_id.split("/", 1)[1] if artifact_id.startswith("markers/") else artifact_id
            result[key] = artifact
        return result


class AnalysisResultAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                str(artifact.get("artifact_id"))
                for artifact in self.dataset.manifest.get("analysis_artifacts", [])
                if artifact.get("artifact_id") is not None
            )
        )

    def __getitem__(self, key: str) -> Any:
        return self.read(key)

    def metadata(self, key: str) -> dict[str, Any]:
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if _artifact_matches_key(artifact, key):
                return dict(artifact)
        raise KeyError(f"analysis result not found: {key}")

    def read(self, key: str) -> Any:
        artifact = self.metadata(key)
        storage_ref = artifact.get("storage_ref")
        if storage_ref is None:
            return artifact
        path = self.dataset.root / str(storage_ref)
        suffixes = "".join(path.suffixes).lower()
        if suffixes.endswith(".parquet"):
            import pandas as pd

            return pd.read_parquet(path)
        if suffixes.endswith(".csv") or suffixes.endswith(".csv.gz"):
            import pandas as pd

            return pd.read_csv(path)
        if suffixes.endswith(".json"):
            return json.loads(path.read_text(encoding="utf-8"))
        if suffixes.endswith(".npy"):
            import numpy as np

            return np.load(path)
        raise ValueError(f"unsupported analysis result format: {path}")


class GraphAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._artifacts()))

    def __getitem__(self, key: str) -> Any:
        return self.read(key)

    def read(self, key: str) -> Any:
        artifact = self.metadata(key)
        return _read_csr_full(self.dataset.root / artifact["storage_ref"])

    def neighbors(self, key: str, cell_id: str, *, top_n: int | None = None) -> Any:
        import pandas as pd

        obs = self.dataset._obs()
        if cell_id not in obs.index:
            raise KeyError(f"cell id not found: {cell_id}")
        position = int(obs.loc[cell_id, "__bioframe_order"])
        artifact = self.metadata(key)
        row = read_csr_zarr_cell_slice(
            self.dataset.root / artifact["storage_ref"],
            position,
            position + 1,
        ).getrow(0)
        ordered = sorted(
            zip(row.indices.tolist(), row.data.tolist()),
            key=lambda item: item[1],
            reverse=True,
        )
        if top_n is not None:
            ordered = ordered[: int(top_n)]
        ordered_obs = obs.sort_values("__bioframe_order", kind="mergesort")
        ids = [str(ordered_obs.index[index]) for index, _ in ordered]
        weights = [float(weight) for _, weight in ordered]
        return pd.DataFrame({"cell_id": ids, "weight": weights})

    def metadata(self, key: str) -> dict[str, Any]:
        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"graph not found: {key}")
        return dict(artifacts[key])

    def _artifacts(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "graph":
                continue
            source_path = str(artifact.get("source_path", ""))
            key = source_path.split("/", 1)[1] if source_path.startswith("obsp/") else str(artifact["artifact_id"])
            result[key] = artifact
        return result


class FeatureGraphAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._artifacts()))

    def __getitem__(self, key: str) -> Any:
        return self.read(key)

    def read(self, key: str) -> Any:
        artifact = self.metadata(key)
        return _read_csr_full(self.dataset.root / artifact["storage_ref"])

    def neighbors(self, key: str, feature_id: str, *, top_n: int | None = None) -> Any:
        import pandas as pd

        var = self.dataset._var()
        if feature_id not in var.index:
            raise KeyError(f"feature id not found: {feature_id}")
        position = int(var.loc[feature_id, "__bioframe_order"])
        artifact = self.metadata(key)
        row = read_csr_zarr_cell_slice(
            self.dataset.root / artifact["storage_ref"],
            position,
            position + 1,
        ).getrow(0)
        ordered = sorted(
            zip(row.indices.tolist(), row.data.tolist()),
            key=lambda item: item[1],
            reverse=True,
        )
        if top_n is not None:
            ordered = ordered[: int(top_n)]
        ordered_var = var.sort_values("__bioframe_order", kind="mergesort")
        ids = [str(ordered_var.index[index]) for index, _ in ordered]
        weights = [float(weight) for _, weight in ordered]
        return pd.DataFrame({"feature_id": ids, "weight": weights})

    def metadata(self, key: str) -> dict[str, Any]:
        artifacts = self._artifacts()
        if key not in artifacts:
            raise KeyError(f"feature graph not found: {key}")
        return dict(artifacts[key])

    def _artifacts(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "feature_graph":
                continue
            source_path = str(artifact.get("source_path", ""))
            key = source_path.split("/", 1)[1] if source_path.startswith("varp/") else str(artifact["artifact_id"])
            result[key] = artifact
        return result


class SpatialAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def has_spatial(self) -> bool:
        return self._artifact() is not None

    def has_index(self, key: str = "spatial_grid") -> bool:
        return self._index_artifact(key) is not None

    def build_index(
        self,
        *,
        cell_size: float | None = None,
        key: str = "spatial_grid",
    ) -> dict[str, Any]:
        import numpy as np
        import pandas as pd

        artifact = self._require_artifact()
        coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
        xy = np.asarray(coords[:, :2], dtype=np.float64)
        if xy.shape[0] == 0:
            raise ValueError("cannot build a spatial index for an empty coordinate table")
        x_min = float(xy[:, 0].min())
        y_min = float(xy[:, 1].min())
        x_max = float(xy[:, 0].max())
        y_max = float(xy[:, 1].max())
        effective_cell_size = float(cell_size) if cell_size is not None else _default_spatial_cell_size(xy)
        if effective_cell_size <= 0:
            raise ValueError("cell_size must be positive")
        x_bin = np.floor((xy[:, 0] - x_min) / effective_cell_size).astype(np.int64)
        y_bin = np.floor((xy[:, 1] - y_min) / effective_cell_size).astype(np.int64)
        ordered = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        table = pd.DataFrame(
            {
                "x_bin": x_bin,
                "y_bin": y_bin,
                "position": np.arange(xy.shape[0], dtype=np.int64),
                "cell_id": [str(value) for value in ordered.index],
                "x": xy[:, 0],
                "y": xy[:, 1],
            }
        ).sort_values(["x_bin", "y_bin", "position"], kind="mergesort")
        index_dir = self.dataset.root / "artifacts" / "spatial_index"
        index_dir.mkdir(parents=True, exist_ok=True)
        safe_key = _safe_name(key)
        sqlite_path = index_dir / f"{safe_key}.sqlite"
        format_name = "spatial_rtree_sqlite_v1"
        storage_ref = str(sqlite_path.relative_to(self.dataset.root))
        fallback_reason = None
        try:
            _write_spatial_rtree_sqlite(sqlite_path, table)
        except Exception as exc:
            path = index_dir / f"{safe_key}.parquet"
            table.to_parquet(path, index=False)
            format_name = "uniform_grid_parquet_v1"
            storage_ref = str(path.relative_to(self.dataset.root))
            fallback_reason = f"{type(exc).__name__}: {exc}"
        index_artifact = {
            "artifact_id": f"spatial_index/{safe_key}",
            "artifact_type": "spatial_index",
            "source_path": artifact.get("source_path", "obsm/spatial"),
            "storage_ref": storage_ref,
            "format": format_name,
            "axis": "cell",
            "coordinate_system": artifact.get("coordinate_system"),
            "cell_size": effective_cell_size,
            "bounds": {
                "x_min": x_min,
                "x_max": x_max,
                "y_min": y_min,
                "y_max": y_max,
            },
            "n_cells": int(xy.shape[0]),
            "n_bins": int(table[["x_bin", "y_bin"]].drop_duplicates().shape[0]),
            "result_registry": "bioframe.spatial.indexes",
            "provenance": {
                "operation": "build_spatial_grid_index",
                "source_artifact_id": artifact.get("artifact_id"),
            },
        }
        if fallback_reason is not None:
            index_artifact["fallback_reason"] = fallback_reason
        _upsert_artifact(self.dataset.manifest, index_artifact)
        self.dataset._save_manifest()
        return dict(index_artifact)

    def coordinates(self, *, cells: CellSelection | Iterable[str] | None = None) -> Any:
        import pandas as pd

        artifact = self._require_artifact()
        coords = self.dataset.embeddings.read("spatial", cells=cells)
        cell_selection = self.dataset._coerce_cells(cells)
        columns = ["x", "y"] + [f"dim_{index}" for index in range(2, coords.shape[1])]
        frame = pd.DataFrame(coords, columns=columns[: coords.shape[1]])
        frame.insert(0, "cell_id", list(cell_selection.ids))
        frame.attrs["coordinate_system"] = artifact.get("coordinate_system")
        return frame

    def window(self, x_min: float, y_min: float, x_max: float, y_max: float) -> CellSelection:
        artifact = self._require_artifact()
        import numpy as np

        index = self._index_artifact()
        if index is not None:
            candidates = self._indexed_window_candidates(
                float(x_min),
                float(y_min),
                float(x_max),
                float(y_max),
                index,
            )
            ordered_positions = candidates["position"].astype(int).to_numpy()
            if len(ordered_positions) == 0:
                return CellSelection(ids=(), positions=())
            mask = (
                (candidates["x"] >= float(x_min))
                & (candidates["x"] <= float(x_max))
                & (candidates["y"] >= float(y_min))
                & (candidates["y"] <= float(y_max))
            )
            filtered = candidates[mask].sort_values("position", kind="mergesort")
            return CellSelection(
                ids=tuple(str(value) for value in filtered["cell_id"]),
                positions=tuple(int(value) for value in filtered["position"]),
            )

        coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
        mask = (
            (coords[:, 0] >= float(x_min))
            & (coords[:, 0] <= float(x_max))
            & (coords[:, 1] >= float(y_min))
            & (coords[:, 1] <= float(y_max))
        )
        ordered = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        positions = np.nonzero(mask)[0]
        return CellSelection(
            ids=tuple(str(value) for value in ordered.index[positions]),
            positions=tuple(int(value) for value in positions),
        )

    def query_radius(
        self,
        cell_id: str,
        *,
        radius: float,
        include_self: bool = False,
    ) -> Any:
        import numpy as np
        import pandas as pd

        artifact = self._require_artifact()
        position = self._cell_position(cell_id)
        coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
        center = np.asarray(coords[position, :2], dtype=np.float64)
        indexed_candidates = self._radius_candidate_table(center[0], center[1], float(radius))
        if indexed_candidates is not None:
            candidate_positions = indexed_candidates["position"].astype(np.int64).to_numpy()
            candidate_x = indexed_candidates["x"].astype(float).to_numpy()
            candidate_y = indexed_candidates["y"].astype(float).to_numpy()
            candidate_cell_ids = indexed_candidates["cell_id"].astype(str).to_numpy()
            candidate_distances = np.sqrt((candidate_x - center[0]) ** 2 + (candidate_y - center[1]) ** 2)
            mask = candidate_distances <= float(radius)
            if not include_self:
                mask = mask & (candidate_positions != position)
            order_index = np.argsort(candidate_distances[mask])
            selected_ids = candidate_cell_ids[mask][order_index]
            selected_distances = candidate_distances[mask][order_index]
            selected_x = candidate_x[mask][order_index]
            selected_y = candidate_y[mask][order_index]
            return pd.DataFrame(
                {
                    "cell_id": [str(value) for value in selected_ids],
                    "distance": [float(value) for value in selected_distances],
                    "x": [float(value) for value in selected_x],
                    "y": [float(value) for value in selected_y],
                }
            )

        xy = np.asarray(coords[:, :2], dtype=np.float64)
        if self._radius_should_scan_vectorized():
            candidate_positions = np.arange(xy.shape[0], dtype=np.int64)
        else:
            candidate_positions = self._radius_candidate_positions(center[0], center[1], float(radius))
        candidate_xy = xy[candidate_positions]
        candidate_distances = np.sqrt(np.sum((candidate_xy - center) ** 2, axis=1))
        mask = candidate_distances <= float(radius)
        if not include_self:
            mask = mask & (candidate_positions != position)
        selected_positions = candidate_positions[mask]
        selected_distances = candidate_distances[mask]
        order_index = np.argsort(selected_distances)
        order = selected_positions[order_index]
        ordered_distances = selected_distances[order_index]
        obs = self.dataset._obs()
        ordered_obs = obs.sort_values("__bioframe_order", kind="mergesort")
        return pd.DataFrame(
            {
                "cell_id": [str(ordered_obs.index[index]) for index in order],
                "distance": [float(value) for value in ordered_distances],
                "x": [float(xy[index, 0]) for index in order],
                "y": [float(xy[index, 1]) for index in order],
            }
        )

    def neighborhood(
        self,
        cell_ids: str | Iterable[str],
        *,
        k: int | None = None,
        radius: float | None = None,
        include_self: bool = False,
        metadata_columns: Iterable[str] | None = None,
    ) -> Any:
        """Return spatial neighbors for one or more source cells."""

        import numpy as np
        import pandas as pd

        if (k is None) == (radius is None):
            raise ValueError("exactly one of k or radius must be provided")
        source_ids = [str(cell_ids)] if isinstance(cell_ids, str) else [str(value) for value in cell_ids]
        if not source_ids:
            return pd.DataFrame(columns=["source_cell_id", "cell_id", "distance", "x", "y"])
        artifact = self._require_artifact()
        coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
        xy = np.asarray(coords[:, :2], dtype=np.float64)
        ordered_obs = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        metadata = self._neighbor_metadata_frame(metadata_columns)
        rows: list[dict[str, Any]] = []
        for source_id in source_ids:
            source_position = self._cell_position(source_id)
            center = xy[source_position]
            if radius is None:
                candidate_positions = np.arange(xy.shape[0], dtype=np.int64)
            elif self._radius_should_scan_vectorized():
                candidate_positions = np.arange(xy.shape[0], dtype=np.int64)
            else:
                candidate_positions = self._radius_candidate_positions(center[0], center[1], float(radius))
            candidate_xy = xy[candidate_positions]
            distances = np.sqrt(np.sum((candidate_xy - center) ** 2, axis=1))
            mask = np.ones(candidate_positions.shape[0], dtype=bool)
            if radius is not None:
                mask = mask & (distances <= float(radius))
            if not include_self:
                mask = mask & (candidate_positions != source_position)
            selected_positions = candidate_positions[mask]
            selected_distances = distances[mask]
            order = np.argsort(selected_distances)
            if k is not None:
                order = order[: int(k)]
            for position, distance in zip(selected_positions[order], selected_distances[order]):
                cell_id = str(ordered_obs.index[int(position)])
                row = {
                    "source_cell_id": source_id,
                    "cell_id": cell_id,
                    "position": int(position),
                    "distance": float(distance),
                    "x": float(xy[int(position), 0]),
                    "y": float(xy[int(position), 1]),
                }
                if metadata is not None and cell_id in metadata.index:
                    row.update({str(column): metadata.loc[cell_id, column] for column in metadata.columns})
                rows.append(row)
        return pd.DataFrame(rows)

    def polygon(
        self,
        vertices: Iterable[Iterable[float]],
        *,
        include_boundary: bool = True,
    ) -> CellSelection:
        """Select cells whose spatial centroid is inside a polygon."""

        import numpy as np

        points = _coerce_polygon_vertices(vertices)
        artifact = self._require_artifact()
        coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
        xy = np.asarray(coords[:, :2], dtype=np.float64)
        x_min = float(points[:, 0].min())
        x_max = float(points[:, 0].max())
        y_min = float(points[:, 1].min())
        y_max = float(points[:, 1].max())
        if self.has_index():
            candidate_positions = np.asarray(self.window(x_min, y_min, x_max, y_max).positions, dtype=np.int64)
        else:
            candidate_positions = np.arange(xy.shape[0], dtype=np.int64)
        inside_positions = [
            int(position)
            for position in candidate_positions
            if _point_in_polygon(float(xy[position, 0]), float(xy[position, 1]), points, include_boundary=include_boundary)
        ]
        ordered_obs = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        return CellSelection(
            ids=tuple(str(ordered_obs.index[position]) for position in inside_positions),
            positions=tuple(inside_positions),
        )

    def image_patch(
        self,
        *,
        cell_id: str | None = None,
        cells: CellSelection | Iterable[str] | None = None,
        window: tuple[float, float, float, float] | None = None,
        polygon: Iterable[Iterable[float]] | None = None,
        padding: float = 0.0,
        media_key: str | None = None,
    ) -> dict[str, Any]:
        """Return image/media refs and bounds for a cell, window, or region."""

        import numpy as np

        if sum(value is not None for value in (cell_id, cells, window, polygon)) != 1:
            raise ValueError("provide exactly one of cell_id, cells, window, or polygon")
        if cell_id is not None:
            selection = CellSelection(ids=(str(cell_id),), positions=(self._cell_position(str(cell_id)),))
            coords = self.coordinates(cells=selection)
            x_min = x_max = float(coords.iloc[0]["x"])
            y_min = y_max = float(coords.iloc[0]["y"])
        elif cells is not None:
            selection = self.dataset._coerce_cells(cells)
            coords = self.coordinates(cells=selection)
            x_min = float(coords["x"].min())
            x_max = float(coords["x"].max())
            y_min = float(coords["y"].min())
            y_max = float(coords["y"].max())
        elif window is not None:
            x_min, y_min, x_max, y_max = (float(value) for value in window)
            selection = self.window(x_min, y_min, x_max, y_max)
        else:
            selection = self.polygon(polygon or ())
            coords = self.coordinates(cells=selection)
            if coords.empty:
                points = _coerce_polygon_vertices(polygon or ())
                x_min = float(np.min(points[:, 0]))
                x_max = float(np.max(points[:, 0]))
                y_min = float(np.min(points[:, 1]))
                y_max = float(np.max(points[:, 1]))
            else:
                x_min = float(coords["x"].min())
                x_max = float(coords["x"].max())
                y_min = float(coords["y"].min())
                y_max = float(coords["y"].max())
        pad = float(padding)
        bounds = {
            "x_min": float(x_min - pad),
            "y_min": float(y_min - pad),
            "x_max": float(x_max + pad),
            "y_max": float(y_max + pad),
        }
        return {
            "bounds": bounds,
            "cell_ids": list(selection.ids),
            "positions": list(selection.positions),
            "coordinate_system": self._require_artifact().get("coordinate_system"),
            "media": self._media_refs(media_key=media_key, bounds=bounds),
        }

    def objects(
        self,
        x_min: float,
        y_min: float,
        x_max: float,
        y_max: float,
        *,
        key: str | None = None,
        object_type: str | None = None,
        allow_empty: bool = True,
    ) -> Any:
        """Return transcript/spot/object-level records inside a spatial window."""

        import pandas as pd

        artifacts = self._object_artifacts(key=key, object_type=object_type)
        if not artifacts:
            if allow_empty:
                return pd.DataFrame()
            requested = key or object_type or "spatial object"
            raise KeyError(f"{requested} artifact not found")
        frames = []
        for artifact in artifacts:
            index = self._object_index_artifact(artifact)
            if index is not None:
                if _should_query_spatial_object_with_duckdb(
                    artifact,
                    index,
                    x_min=float(x_min),
                    y_min=float(y_min),
                    x_max=float(x_max),
                    y_max=float(y_max),
                ):
                    filtered = _query_spatial_object_parquet_duckdb(
                        self.dataset.root / artifact["storage_ref"],
                        float(x_min),
                        float(y_min),
                        float(x_max),
                        float(y_max),
                        payload_columns=tuple(str(column) for column in index.get("payload_columns", [])),
                    )
                    filtered.attrs["bioframe_query_engine"] = "duckdb_parquet_scan"
                else:
                    filtered = _query_spatial_object_rtree_sqlite(
                        self.dataset.root / index["storage_ref"],
                        float(x_min),
                        float(y_min),
                        float(x_max),
                        float(y_max),
                    )
                    filtered.attrs["bioframe_query_engine"] = "sqlite_rtree"
                filtered.insert(0, "artifact_id", str(artifact.get("artifact_id")))
                frames.append(filtered)
                continue
            frame = _read_spatial_object_table(self.dataset.root / artifact["storage_ref"])
            x_column, y_column = _spatial_xy_columns(frame)
            filtered = frame[
                (frame[x_column] >= float(x_min))
                & (frame[x_column] <= float(x_max))
                & (frame[y_column] >= float(y_min))
                & (frame[y_column] <= float(y_max))
            ].copy()
            filtered.insert(0, "artifact_id", str(artifact.get("artifact_id")))
            frames.append(filtered)
        if not frames:
            return pd.DataFrame()
        return pd.concat(frames, ignore_index=True)

    def window_objects(self, x_min: float, y_min: float, x_max: float, y_max: float, **kwargs: Any) -> Any:
        return self.objects(x_min, y_min, x_max, y_max, **kwargs)

    def transcripts(self, x_min: float, y_min: float, x_max: float, y_max: float, **kwargs: Any) -> Any:
        return self.objects(x_min, y_min, x_max, y_max, object_type="transcript", **kwargs)

    def build_object_index(
        self,
        *,
        key: str | None = None,
        object_type: str | None = None,
        payload_columns: Iterable[str] | None = None,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """Build SQLite R-tree indexes for transcript/spot/object tables."""

        artifacts = self._object_artifacts(key=key, object_type=object_type)
        if not artifacts:
            requested = key or object_type or "spatial object"
            raise KeyError(f"{requested} artifact not found")
        results = []
        for artifact in artifacts:
            existing = self._object_index_artifact(artifact)
            if existing is not None and not force and (self.dataset.root / existing["storage_ref"]).exists():
                results.append(dict(existing))
                continue
            source_path = self.dataset.root / artifact["storage_ref"]
            safe_key = _safe_name(str(artifact.get("artifact_id", "objects")))
            index_dir = self.dataset.root / "artifacts" / "spatial_object_index"
            index_dir.mkdir(parents=True, exist_ok=True)
            sqlite_path = index_dir / f"{safe_key}.sqlite"
            result = _write_spatial_object_rtree_sqlite(
                source_path,
                sqlite_path,
                payload_columns=payload_columns,
            )
            index_artifact = {
                "artifact_id": f"spatial_object_index/{safe_key}",
                "artifact_type": "spatial_object_index",
                "source_artifact_id": artifact.get("artifact_id"),
                "source_path": artifact.get("source_path"),
                "storage_ref": str(sqlite_path.relative_to(self.dataset.root)),
                "format": "spatial_object_rtree_sqlite_v1",
                "coordinate_system": artifact.get("coordinate_system"),
                "n_records": int(result["n_records"]),
                "payload_columns": list(result["payload_columns"]),
                "bounds": result["bounds"],
                "result_registry": "bioframe.spatial.object_indexes",
                "provenance": {
                    "operation": "build_spatial_object_rtree_index",
                    "source_artifact_id": artifact.get("artifact_id"),
                },
            }
            _upsert_artifact(self.dataset.manifest, index_artifact)
            results.append(dict(index_artifact))
        self.dataset._save_manifest()
        return results

    def _cell_position(self, cell_id: str) -> int:
        indexed = self.dataset._query_cells_indexed({"obs_id": cell_id}, limit=1)
        if indexed is not None and len(indexed.positions) == 1:
            return int(indexed.positions[0])
        obs = self.dataset._obs()
        if cell_id not in obs.index:
            raise KeyError(f"cell id not found: {cell_id}")
        return int(obs.loc[cell_id, "__bioframe_order"])

    def neighbors(
        self,
        *,
        radius: float,
        key: str = "spatial_neighbors",
        include_self: bool = False,
    ) -> dict[str, Any]:
        import numpy as np
        from scipy import sparse

        artifact = self._require_artifact()
        coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
        xy = np.asarray(coords[:, :2], dtype=np.float64)
        distances = _pairwise_squared_distances(xy)
        radius_squared = float(radius) * float(radius)
        rows, cols = np.nonzero(distances <= radius_squared)
        values: list[float] = []
        kept_rows: list[int] = []
        kept_cols: list[int] = []
        for row, col in zip(rows.tolist(), cols.tolist()):
            if row == col and not include_self:
                continue
            distance = float(np.sqrt(distances[row, col]))
            kept_rows.append(int(row))
            kept_cols.append(int(col))
            values.append(float(1.0 / (1.0 + distance)))
        graph = sparse.csr_matrix((values, (kept_rows, kept_cols)), shape=(xy.shape[0], xy.shape[0]))
        result = _write_graph_artifact(
            self.dataset,
            key,
            graph,
            source_path=f"obsp/{key}",
            operation="spatial_neighbors",
            parameters={
                "radius": float(radius),
                "include_self": bool(include_self),
                "coordinate_system": artifact.get("coordinate_system"),
            },
            registry="bioframe.spatial.graphs",
        )
        return result

    def aggregate_by_window(
        self,
        *,
        x_bins: int,
        y_bins: int,
        obs_column: str | None = None,
    ) -> Any:
        import numpy as np
        import pandas as pd

        artifact = self._require_artifact()
        coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
        xy = np.asarray(coords[:, :2], dtype=np.float64)
        x_edges = np.linspace(float(xy[:, 0].min()), float(xy[:, 0].max()), int(x_bins) + 1)
        y_edges = np.linspace(float(xy[:, 1].min()), float(xy[:, 1].max()), int(y_bins) + 1)
        x_bin = np.clip(np.digitize(xy[:, 0], x_edges, right=False) - 1, 0, int(x_bins) - 1)
        y_bin = np.clip(np.digitize(xy[:, 1], y_edges, right=False) - 1, 0, int(y_bins) - 1)
        frame = pd.DataFrame({"x_bin": x_bin, "y_bin": y_bin})
        if obs_column is not None:
            obs = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
            if obs_column not in obs.columns:
                raise KeyError(f"obs column not found: {obs_column}")
            frame[str(obs_column)] = obs[str(obs_column)].astype(str).to_numpy()
            result = (
                frame.groupby(["x_bin", "y_bin", str(obs_column)], observed=True)
                .size()
                .rename("n_cells")
                .reset_index()
            )
        else:
            result = frame.groupby(["x_bin", "y_bin"], observed=True).size().rename("n_cells").reset_index()
        result.attrs["x_edges"] = x_edges.tolist()
        result.attrs["y_edges"] = y_edges.tolist()
        result.attrs["coordinate_system"] = artifact.get("coordinate_system")
        return result

    def metadata(self) -> dict[str, Any]:
        return dict(self._require_artifact())

    def index_metadata(self, key: str = "spatial_grid") -> dict[str, Any]:
        artifact = self._index_artifact(key)
        if artifact is None:
            raise KeyError(f"spatial index artifact not found: {key}")
        return dict(artifact)

    def _require_artifact(self) -> dict[str, Any]:
        artifact = self._artifact()
        if artifact is None:
            raise KeyError("spatial points artifact not found")
        return artifact

    def _artifact(self) -> dict[str, Any] | None:
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") == "spatial_points":
                return artifact
        return None

    def _index_artifact(self, key: str = "spatial_grid") -> dict[str, Any] | None:
        target_id = f"spatial_index/{_safe_name(key)}"
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "spatial_index":
                continue
            if artifact.get("artifact_id") == target_id:
                return artifact
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") == "spatial_index":
                return artifact
        return None

    def _indexed_window_candidates(
        self,
        x_min: float,
        y_min: float,
        x_max: float,
        y_max: float,
        index: dict[str, Any],
    ) -> Any:
        import math
        import pandas as pd

        bounds = index.get("bounds", {})
        cell_size = float(index["cell_size"])
        origin_x = float(bounds["x_min"])
        origin_y = float(bounds["y_min"])
        x_bin_min = math.floor((x_min - origin_x) / cell_size)
        x_bin_max = math.floor((x_max - origin_x) / cell_size)
        y_bin_min = math.floor((y_min - origin_y) / cell_size)
        y_bin_max = math.floor((y_max - origin_y) / cell_size)
        index_path = self.dataset.root / index["storage_ref"]
        if index.get("format") == "spatial_rtree_sqlite_v1":
            direct = _query_spatial_rtree_sqlite_xy(
                index_path,
                x_min=x_min,
                y_min=y_min,
                x_max=x_max,
                y_max=y_max,
            )
            if direct is not None:
                return direct
            return _query_spatial_rtree_sqlite(
                index_path,
                x_bin_min=x_bin_min,
                x_bin_max=x_bin_max,
                y_bin_min=y_bin_min,
                y_bin_max=y_bin_max,
            )
        table = pd.read_parquet(index_path)
        return table[
            (table["x_bin"] >= x_bin_min)
            & (table["x_bin"] <= x_bin_max)
            & (table["y_bin"] >= y_bin_min)
            & (table["y_bin"] <= y_bin_max)
        ]

    def _radius_candidate_positions(self, x: float, y: float, radius: float) -> Any:
        import numpy as np

        index = self._index_artifact()
        if index is None:
            artifact = self._require_artifact()
            coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
            return np.arange(coords.shape[0], dtype=np.int64)
        if _prefer_vectorized_radius_scan(index):
            artifact = self._require_artifact()
            coords = np.load(self.dataset.root / artifact["storage_ref"], mmap_mode="r")
            return np.arange(coords.shape[0], dtype=np.int64)
        candidates = self._indexed_window_candidates(
            float(x) - float(radius),
            float(y) - float(radius),
            float(x) + float(radius),
            float(y) + float(radius),
            index,
        )
        return candidates["position"].astype(np.int64).to_numpy()

    def _radius_candidate_table(self, x: float, y: float, radius: float) -> Any | None:
        index = self._index_artifact()
        if index is None:
            return None
        if _prefer_vectorized_radius_scan(index):
            return None
        return self._indexed_window_candidates(
            float(x) - float(radius),
            float(y) - float(radius),
            float(x) + float(radius),
            float(y) + float(radius),
            index,
        )

    def _neighbor_metadata_frame(self, metadata_columns: Iterable[str] | None) -> Any | None:
        if metadata_columns is None:
            return None
        columns = [str(column) for column in metadata_columns]
        if not columns:
            return None
        obs = self.dataset._obs().sort_values("__bioframe_order", kind="mergesort")
        missing = [column for column in columns if column not in obs.columns]
        if missing:
            raise KeyError(f"obs column not found: {missing[0]}")
        return obs[columns]

    def _radius_should_scan_vectorized(self) -> bool:
        index = self._index_artifact()
        return index is None or _prefer_vectorized_radius_scan(index)

    def _media_refs(self, *, media_key: str | None, bounds: dict[str, float]) -> list[dict[str, Any]]:
        refs: list[dict[str, Any]] = []
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if not _is_media_artifact(artifact):
                continue
            if media_key is not None and not _artifact_matches_key(artifact, media_key):
                continue
            ref = {
                "artifact_id": artifact.get("artifact_id"),
                "artifact_type": artifact.get("artifact_type"),
                "storage_ref": artifact.get("storage_ref"),
                "source_path": artifact.get("source_path"),
                "media_type": artifact.get("media_type") or artifact.get("image_type"),
                "coordinate_system": artifact.get("coordinate_system"),
                "bounds": bounds,
            }
            for optional_key in ("transform", "scale", "width", "height", "channels"):
                if optional_key in artifact:
                    ref[optional_key] = artifact[optional_key]
            refs.append(ref)
        return refs

    def _object_artifacts(self, *, key: str | None, object_type: str | None) -> list[dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if not _is_spatial_object_artifact(artifact):
                continue
            if key is not None and not _artifact_matches_key(artifact, key):
                continue
            if object_type is not None:
                needle = str(object_type).lower()
                values = {
                    str(artifact.get("object_type", "")).lower(),
                    str(artifact.get("record_type", "")).lower(),
                    str(artifact.get("artifact_id", "")).lower(),
                    str(artifact.get("source_path", "")).lower(),
                }
                if not any(needle in value for value in values):
                    continue
            artifacts.append(artifact)
        return artifacts

    def _object_index_artifact(self, object_artifact: dict[str, Any]) -> dict[str, Any] | None:
        source_id = object_artifact.get("artifact_id")
        for artifact in self.dataset.manifest.get("analysis_artifacts", []):
            if artifact.get("artifact_type") != "spatial_object_index":
                continue
            if artifact.get("source_artifact_id") == source_id:
                return artifact
        return None


class TrainingAccessor:
    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset

    def write_shards(
        self,
        *,
        output_dir: str | Path | None = None,
        shard_size: int = 8192,
        length_binning: bool = True,
        n_length_bins: int = 8,
        preload_nnz_limit: int = 100_000_000,
        metadata_columns: Iterable[str] = (),
        split_columns: Iterable[str] = (),
        val_fraction: float = 0.0,
        test_fraction: float = 0.0,
        split_seed: int = 1,
    ) -> Any:
        target = Path(output_dir) if output_dir is not None else self.dataset.root / "training_shards"
        result = write_rna_training_shards(
            self.dataset.manifest,
            analysis_root=self.dataset.root,
            output_dir=target,
            shard_size=shard_size,
            length_binning=length_binning,
            n_length_bins=n_length_bins,
            preload_nnz_limit=preload_nnz_limit,
            metadata_columns=tuple(str(column) for column in metadata_columns),
            split_columns=tuple(str(column) for column in split_columns),
            val_fraction=val_fraction,
            test_fraction=test_fraction,
            split_seed=split_seed,
        )
        _upsert_layout(
            self.dataset.manifest,
            {
                "layout_id": "training_shards_rna_sparse_tokens",
                "layout_type": "training_shards",
                "logical_inputs": ["rna", "obs"],
                "storage_refs": [str(result.manifest_path.relative_to(self.dataset.root))],
                "profile": "training",
                "derived": True,
                "training_format": "rna_sparse_tokens_v1",
                "valid_for_workloads": ["training_shard_read", "storage_amplification"],
            },
        )
        lifecycle = self.dataset.manifest.setdefault("lifecycle", {})
        available = list(lifecycle.get("available_profiles", []))
        if "minimal" not in available:
            available.insert(0, "minimal")
        if "training" not in available:
            available.append("training")
        lifecycle["available_profiles"] = available
        lifecycle["active_profile"] = "training"
        self.dataset._save_manifest()
        return result

    def manifest_path(self) -> Path:
        for layout in self.dataset.manifest.get("physical_layouts", []):
            if layout.get("layout_id") == "training_shards_rna_sparse_tokens":
                refs = layout.get("storage_refs", [])
                if refs:
                    return self.dataset.root / str(refs[0])
        default = self.dataset.root / "training_shards" / "manifest.json"
        if default.exists():
            return default
        raise KeyError("training shards not found; call ds.training.write_shards() first")

    def audit(self) -> dict[str, Any]:
        return audit_training_shards(self.manifest_path())

    def benchmark(
        self,
        *,
        num_workers: int = 4,
        batches_per_worker: int = 200,
        batch_size: int = 64,
        shuffle_window_shards: int = 4,
        sampling_mode: str = "span",
        local_window_size: int | None = None,
        seed: int = 1,
        target_samples_per_second: float = 50_000.0,
        baseline_samples_per_second: float | None = None,
    ) -> dict[str, Any]:
        return benchmark_training_shards(
            self.manifest_path(),
            num_workers=num_workers,
            batches_per_worker=batches_per_worker,
            batch_size=batch_size,
            shuffle_window_shards=shuffle_window_shards,
            sampling_mode=sampling_mode,
            local_window_size=local_window_size,
            seed=seed,
            target_samples_per_second=target_samples_per_second,
            baseline_samples_per_second=baseline_samples_per_second,
        )

    def iter_batches(
        self,
        *,
        batch_size: int = 64,
        shuffle: bool = True,
        seed: int = 1,
        max_batches: int | None = None,
        format: str = "ragged",
        pad_value: float = 0.0,
    ) -> Iterable[dict[str, Any]]:
        import random

        if format not in {"ragged", "padded", "torch"}:
            raise ValueError(f"unknown training batch format: {format}")

        manifest_path = self.manifest_path()
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        root = manifest_path.parent
        n_features = int(manifest.get("n_features", 0))
        shards = list(manifest.get("shards", []))
        rng = random.Random(seed)
        if shuffle:
            rng.shuffle(shards)
        emitted = 0
        for shard in shards:
            for batch in _iter_training_shard_batches(
                root,
                shard,
                batch_size=batch_size,
                shuffle=shuffle,
                rng=rng,
            ):
                yield self.collate_batch(
                    batch,
                    format=format,
                    n_features=n_features,
                    pad_value=pad_value,
                )
                emitted += 1
                if max_batches is not None and emitted >= int(max_batches):
                    return

    def collate_batch(
        self,
        batch: dict[str, Any],
        *,
        format: str = "ragged",
        n_features: int | None = None,
        pad_value: float = 0.0,
    ) -> dict[str, Any]:
        if format == "ragged":
            return batch
        if format == "padded":
            return _collate_training_batch_padded(batch, n_features=n_features, pad_value=pad_value)
        if format == "torch":
            return _collate_training_batch_torch(batch, n_features=n_features, pad_value=pad_value)
        raise ValueError(f"unknown training batch format: {format}")

    def torch_dataset(
        self,
        *,
        batch_size: int = 64,
        shuffle: bool = True,
        seed: int = 1,
        format: str = "torch",
        pad_value: float = 0.0,
        max_batches: int | None = None,
    ) -> Any:
        try:
            import torch
        except ModuleNotFoundError as exc:
            raise RuntimeError("torch_dataset requires optional dependency: torch") from exc

        accessor = self

        class BioFrameTorchDataset(torch.utils.data.IterableDataset):
            def __iter__(self) -> Any:
                worker_info = torch.utils.data.get_worker_info()
                worker_seed = seed if worker_info is None else seed + int(worker_info.id)
                worker_max_batches = max_batches
                return iter(
                    accessor.iter_batches(
                        batch_size=batch_size,
                        shuffle=shuffle,
                        seed=worker_seed,
                        max_batches=worker_max_batches,
                        format=format,
                        pad_value=pad_value,
                    )
                )

        return BioFrameTorchDataset()

    def torch_dataloader(
        self,
        *,
        batch_size: int = 64,
        shuffle: bool = True,
        seed: int = 1,
        format: str = "torch",
        pad_value: float = 0.0,
        max_batches: int | None = None,
        num_workers: int = 0,
        pin_memory: bool = False,
    ) -> Any:
        try:
            import torch
        except ModuleNotFoundError as exc:
            raise RuntimeError("torch_dataloader requires optional dependency: torch") from exc

        dataset = self.torch_dataset(
            batch_size=batch_size,
            shuffle=shuffle,
            seed=seed,
            format=format,
            pad_value=pad_value,
            max_batches=max_batches,
        )
        return torch.utils.data.DataLoader(
            dataset,
            batch_size=None,
            num_workers=int(num_workers),
            pin_memory=bool(pin_memory),
        )


def _read_frame(path: Path, *, id_column: str, category_contract: dict[str, Any]) -> Any:
    import pandas as pd

    frame = pd.read_parquet(path)
    if "__bioframe_order" not in frame.columns:
        frame.insert(1, "__bioframe_order", range(len(frame)))
    frame = _apply_category_contract(frame, pd=pd, category_contract=category_contract)
    frame = frame.set_index(id_column)
    frame.index.name = None
    return frame


def _apply_category_contract(frame: Any, *, pd: Any, category_contract: dict[str, Any]) -> Any:
    for column, contract in category_contract.items():
        if column not in frame.columns:
            continue
        dtype = pd.CategoricalDtype(
            categories=list(contract.get("categories", [])),
            ordered=bool(contract.get("ordered", False)),
        )
        frame[column] = frame[column].astype(dtype)
    return frame


def _read_row_positions(
    matrix_path: Path,
    positions: tuple[int, ...],
    *,
    max_ranges_before_span_read: int = 16,
    max_row_span_amplification: float = 32.0,
) -> Any:
    from scipy import sparse

    if not positions:
        import zarr

        group = zarr.open_group(str(matrix_path), mode="r")
        shape = tuple(int(value) for value in group.attrs["shape"])
        return sparse.csr_matrix((0, shape[1]))

    sorted_positions = sorted((position, index) for index, position in enumerate(positions))
    ranges = _contiguous_ranges(sorted_positions)
    span_start = sorted_positions[0][0]
    span_stop = sorted_positions[-1][0] + 1
    span_rows = span_stop - span_start
    span_amplification = span_rows / max(1, len(positions))
    if (
        len(ranges) > max_ranges_before_span_read
        and span_amplification <= max_row_span_amplification
    ):
        block = read_csr_zarr_cell_slice(matrix_path, span_start, span_stop)
        local_rows = [position - span_start for position, _ in sorted_positions]
        sorted_matrix = block[local_rows, :]
        row_order = [original_index for _, original_index in sorted_positions]
        if row_order == list(range(len(row_order))):
            return sorted_matrix
        inverse = sorted(range(len(row_order)), key=lambda idx: row_order[idx])
        return sorted_matrix[inverse, :]

    chunks: list[Any] = []
    row_order: list[int] = []
    for start, stop, original_indices in ranges:
        block = read_csr_zarr_cell_slice(matrix_path, start, stop)
        for original_index, row_position in original_indices:
            chunks.append(block[row_position - start])
            row_order.append(original_index)
    if not chunks:
        raise ValueError("no matrix rows selected")
    matrix = sparse.vstack(chunks, format="csr")
    if row_order != list(range(len(row_order))):
        inverse = sorted(range(len(row_order)), key=lambda idx: row_order[idx])
        matrix = matrix[inverse, :]
    return matrix


def _read_csr_full(matrix_path: Path) -> Any:
    return read_csr_zarr_matrix(matrix_path)


def _read_named_matrix(dataset: Dataset, name: str) -> Any:
    layout_id = "X_csr_zarr" if name == "X" else f"layer_{_safe_name(name)}_csr_zarr"
    return read_csr_zarr_matrix(dataset.root / _required_storage_ref(dataset.manifest, layout_id))


def _write_derived_layer(
    dataset: Dataset,
    layer_name: str,
    matrix: Any,
    *,
    operation: str,
    parameters: dict[str, Any],
) -> dict[str, Any]:
    import numpy as np
    from scipy import sparse

    matrices_dir = dataset.root / "matrices"
    matrices_dir.mkdir(parents=True, exist_ok=True)
    safe_layer = _safe_name(layer_name)
    path = matrices_dir / f"layer_{safe_layer}.csr.zarr"
    write_csr_zarr(matrix, path, sparse=sparse, np=np)
    attrs = read_matrix_zarr_attrs(path)
    layout = {
        "layout_id": f"layer_{safe_layer}_csr_zarr",
        "layout_type": "analysis_matrix",
        "logical_inputs": ["rna"],
        "storage_refs": [str(path.relative_to(dataset.root))],
        "matrix_format": "csr_zarr_v2",
        "immutable": True,
        "layout_version": "1",
        "chunk_policy": attrs.get("chunk_policy"),
        "profile": "analysis",
        "derived": True,
        "result_registry": "bioframe.analysis.layers",
        "valid_for_workloads": [
            "matrix_cell_slice",
            "matrix_feature_slice",
            "storage_amplification",
        ],
        "provenance": {
            "operation": operation,
            "parameters": parameters,
        },
    }
    _upsert_layout(dataset.manifest, layout)
    dataset._save_manifest()
    return dict(layout)


def _upsert_layout(manifest: dict[str, Any], new_layout: dict[str, Any]) -> None:
    layout_id = str(new_layout["layout_id"])
    manifest["physical_layouts"] = [
        layout for layout in manifest.get("physical_layouts", []) if layout.get("layout_id") != layout_id
    ]
    manifest["physical_layouts"].append(new_layout)


def _upsert_artifact(manifest: dict[str, Any], new_artifact: dict[str, Any]) -> None:
    artifact_id = str(new_artifact["artifact_id"])
    manifest["analysis_artifacts"] = [
        artifact
        for artifact in manifest.get("analysis_artifacts", [])
        if artifact.get("artifact_id") != artifact_id
    ]
    manifest["analysis_artifacts"].append(new_artifact)


def _write_spatial_rtree_sqlite(path: Path, table: Any) -> None:
    import sqlite3

    if path.exists():
        path.unlink()
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA journal_mode=OFF")
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute(
            "CREATE TABLE cells ("
            "position INTEGER PRIMARY KEY, "
            "cell_id TEXT NOT NULL, "
            "x REAL NOT NULL, "
            "y REAL NOT NULL, "
            "x_bin INTEGER NOT NULL, "
            "y_bin INTEGER NOT NULL)"
        )
        connection.execute("CREATE VIRTUAL TABLE cells_rtree USING rtree(position, x_min, x_max, y_min, y_max)")
        connection.execute("CREATE VIRTUAL TABLE cells_xy_rtree USING rtree(position, x_min, x_max, y_min, y_max)")
        records = [
            (
                int(row.position),
                str(row.cell_id),
                float(row.x),
                float(row.y),
                int(row.x_bin),
                int(row.y_bin),
            )
            for row in table.itertuples(index=False)
        ]
        connection.executemany(
            "INSERT INTO cells(position, cell_id, x, y, x_bin, y_bin) VALUES (?, ?, ?, ?, ?, ?)",
            records,
        )
        connection.executemany(
            "INSERT INTO cells_rtree(position, x_min, x_max, y_min, y_max) VALUES (?, ?, ?, ?, ?)",
            [(position, x_bin, x_bin, y_bin, y_bin) for position, _, _, _, x_bin, y_bin in records],
        )
        connection.executemany(
            "INSERT INTO cells_xy_rtree(position, x_min, x_max, y_min, y_max) VALUES (?, ?, ?, ?, ?)",
            [(position, x, x, y, y) for position, _, x, y, _, _ in records],
        )
        connection.execute("CREATE INDEX idx_cells_bins ON cells(x_bin, y_bin)")
        connection.commit()
    finally:
        connection.close()


def _query_spatial_rtree_sqlite(
    path: Path,
    *,
    x_bin_min: int,
    x_bin_max: int,
    y_bin_min: int,
    y_bin_max: int,
) -> Any:
    import pandas as pd
    import sqlite3

    connection = sqlite3.connect(path)
    try:
        return pd.read_sql_query(
            """
            SELECT c.x_bin, c.y_bin, c.position, c.cell_id, c.x, c.y
            FROM cells_rtree r
            JOIN cells c ON c.position = r.position
            WHERE r.x_min <= ?
              AND r.x_max >= ?
              AND r.y_min <= ?
              AND r.y_max >= ?
            ORDER BY c.position
            """,
            connection,
            params=(float(x_bin_max), float(x_bin_min), float(y_bin_max), float(y_bin_min)),
        )
    finally:
        connection.close()


def _query_spatial_rtree_sqlite_xy(
    path: Path,
    *,
    x_min: float,
    y_min: float,
    x_max: float,
    y_max: float,
) -> Any | None:
    import pandas as pd
    import sqlite3

    connection = sqlite3.connect(path)
    try:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cells_xy_rtree'"
        ).fetchone()
        if exists is None:
            return None
        return pd.read_sql_query(
            """
            SELECT c.x_bin, c.y_bin, c.position, c.cell_id, c.x, c.y
            FROM cells_xy_rtree r
            JOIN cells c ON c.position = r.position
            WHERE r.x_min <= ?
              AND r.x_max >= ?
              AND r.y_min <= ?
              AND r.y_max >= ?
            ORDER BY c.position
            """,
            connection,
            params=(float(x_max), float(x_min), float(y_max), float(y_min)),
        )
    finally:
        connection.close()


def _write_spatial_object_rtree_sqlite(
    source_path: Path,
    sqlite_path: Path,
    *,
    payload_columns: Iterable[str] | None = None,
) -> dict[str, Any]:
    import sqlite3

    source_columns = _spatial_object_table_columns(source_path)
    x_column, y_column = _spatial_xy_column_names(source_columns)
    requested_payload = list(payload_columns) if payload_columns is not None else [
        "transcript_id",
        "cell_id",
        "feature_name",
        "gene",
        "qv",
        "is_gene",
    ]
    payload = [column for column in requested_payload if column in source_columns and column not in {x_column, y_column}]
    columns = [x_column, y_column, *payload]
    if sqlite_path.exists():
        sqlite_path.unlink()
    connection = sqlite3.connect(sqlite_path)
    n_records = 0
    x_min = x_max = y_min = y_max = None
    try:
        connection.execute("PRAGMA journal_mode=OFF")
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA temp_store=MEMORY")
        column_defs = ", ".join(f'"{column}" TEXT' for column in payload)
        payload_sql = f", {column_defs}" if column_defs else ""
        connection.execute(f"CREATE TABLE objects (row_id INTEGER PRIMARY KEY, x REAL NOT NULL, y REAL NOT NULL{payload_sql})")
        connection.execute("CREATE VIRTUAL TABLE objects_rtree USING rtree(row_id, x_min, x_max, y_min, y_max)")
        insert_columns = ["row_id", "x", "y", *payload]
        placeholders = ", ".join("?" for _ in insert_columns)
        quoted_columns = ", ".join(f'"{column}"' for column in insert_columns)

        row_offset = 0
        for frame in _iter_spatial_object_table_batches(source_path, columns=columns):
            rows = []
            rtree_rows = []
            x_values = frame[x_column].astype(float).to_numpy()
            y_values = frame[y_column].astype(float).to_numpy()
            if len(frame):
                batch_x_min = float(x_values.min())
                batch_x_max = float(x_values.max())
                batch_y_min = float(y_values.min())
                batch_y_max = float(y_values.max())
                x_min = batch_x_min if x_min is None else min(float(x_min), batch_x_min)
                x_max = batch_x_max if x_max is None else max(float(x_max), batch_x_max)
                y_min = batch_y_min if y_min is None else min(float(y_min), batch_y_min)
                y_max = batch_y_max if y_max is None else max(float(y_max), batch_y_max)
            payload_values = {column: frame[column].tolist() for column in payload}
            for local_index, (x, y) in enumerate(zip(x_values, y_values)):
                row_id = row_offset + local_index
                rows.append(
                    (
                        row_id,
                        float(x),
                        float(y),
                        *[_sqlite_text_value(payload_values[column][local_index]) for column in payload],
                    )
                )
                rtree_rows.append((row_id, float(x), float(x), float(y), float(y)))
            connection.executemany(f"INSERT INTO objects({quoted_columns}) VALUES ({placeholders})", rows)
            connection.executemany(
                "INSERT INTO objects_rtree(row_id, x_min, x_max, y_min, y_max) VALUES (?, ?, ?, ?, ?)",
                rtree_rows,
            )
            row_offset += len(frame)
            n_records += len(frame)
        connection.execute("CREATE INDEX idx_objects_xy ON objects(x, y)")
        connection.commit()
    finally:
        connection.close()
    return {
        "n_records": int(n_records),
        "payload_columns": payload,
        "bounds": {
            "x_min": x_min,
            "x_max": x_max,
            "y_min": y_min,
            "y_max": y_max,
        },
    }


def _query_spatial_object_rtree_sqlite(path: Path, x_min: float, y_min: float, x_max: float, y_max: float) -> Any:
    import pandas as pd
    import sqlite3

    connection = sqlite3.connect(path)
    try:
        return pd.read_sql_query(
            """
            SELECT o.*
            FROM objects_rtree r
            JOIN objects o ON o.row_id = r.row_id
            WHERE r.x_min <= ?
              AND r.x_max >= ?
              AND r.y_min <= ?
              AND r.y_max >= ?
            ORDER BY o.row_id
            """,
            connection,
            params=(float(x_max), float(x_min), float(y_max), float(y_min)),
        )
    finally:
        connection.close()


def _prefer_vectorized_radius_scan(index: dict[str, Any], *, max_cells: int = 1_000_000) -> bool:
    n_cells = index.get("n_cells")
    if n_cells is None:
        return False
    return int(n_cells) <= int(max_cells)


def _iter_training_shard_batches(
    root: Path,
    shard: dict[str, Any],
    *,
    batch_size: int,
    shuffle: bool,
    rng: Any,
) -> Iterable[dict[str, Any]]:
    import numpy as np

    shard_dir = root / str(shard["path"])
    offsets = np.memmap(shard_dir / shard.get("files", {}).get("offsets", "offsets.i64"), dtype=np.int64, mode="r")
    gene_ids = np.memmap(shard_dir / shard.get("files", {}).get("gene_ids", "gene_ids.i32"), dtype=np.int32, mode="r")
    values = np.memmap(shard_dir / shard.get("files", {}).get("values", "values.f32"), dtype=np.float32, mode="r")
    sample_indices_path = shard_dir / shard.get("files", {}).get("sample_indices", "sample_indices.i64")
    sample_indices = np.memmap(sample_indices_path, dtype=np.int64, mode="r") if sample_indices_path.exists() else None
    metadata = None
    metadata_file = shard.get("files", {}).get("sample_metadata")
    if metadata_file:
        import pandas as pd

        metadata = pd.read_parquet(shard_dir / str(metadata_file))

    n_samples = int(shard.get("n_samples", max(0, len(offsets) - 1)))
    order = list(range(n_samples))
    if shuffle:
        rng.shuffle(order)

    for start in range(0, n_samples, int(batch_size)):
        local_ids = order[start : start + int(batch_size)]
        local_ids.sort(key=lambda index: int(offsets[index]))
        batch_offsets = [0]
        gene_chunks: list[Any] = []
        value_chunks: list[Any] = []
        for local_id in local_ids:
            data_start = int(offsets[local_id])
            data_stop = int(offsets[local_id + 1])
            gene_chunks.append(np.asarray(gene_ids[data_start:data_stop], dtype=np.int32))
            value_chunks.append(np.asarray(values[data_start:data_stop], dtype=np.float32))
            batch_offsets.append(batch_offsets[-1] + data_stop - data_start)
        batch: dict[str, Any] = {
            "offsets": np.asarray(batch_offsets, dtype=np.int64),
            "gene_ids": np.concatenate(gene_chunks) if gene_chunks else np.asarray([], dtype=np.int32),
            "values": np.concatenate(value_chunks) if value_chunks else np.asarray([], dtype=np.float32),
            "local_indices": np.asarray(local_ids, dtype=np.int64),
            "sample_indices": (
                np.asarray(sample_indices[local_ids], dtype=np.int64)
                if sample_indices is not None
                else np.asarray(local_ids, dtype=np.int64)
            ),
            "shard_id": int(shard.get("shard_id", -1)),
        }
        if metadata is not None:
            batch["metadata"] = metadata.iloc[local_ids].reset_index(drop=True)
        yield batch


def _collate_training_batch_padded(
    batch: dict[str, Any],
    *,
    n_features: int | None,
    pad_value: float,
) -> dict[str, Any]:
    import numpy as np

    offsets = np.asarray(batch["offsets"], dtype=np.int64)
    gene_ids = np.asarray(batch["gene_ids"], dtype=np.int64)
    values = np.asarray(batch["values"], dtype=np.float32)
    n_samples = max(0, len(offsets) - 1)
    max_tokens = max((int(offsets[index + 1] - offsets[index]) for index in range(n_samples)), default=0)
    padded_gene_ids = np.full((n_samples, max_tokens), -1, dtype=np.int64)
    padded_values = np.full((n_samples, max_tokens), float(pad_value), dtype=np.float32)
    attention_mask = np.zeros((n_samples, max_tokens), dtype=bool)
    dense = None
    if n_features is not None and int(n_features) > 0:
        dense = np.zeros((n_samples, int(n_features)), dtype=np.float32)
    for row in range(n_samples):
        start = int(offsets[row])
        stop = int(offsets[row + 1])
        length = stop - start
        if length <= 0:
            continue
        padded_gene_ids[row, :length] = gene_ids[start:stop]
        padded_values[row, :length] = values[start:stop]
        attention_mask[row, :length] = True
        if dense is not None:
            dense[row, gene_ids[start:stop]] = values[start:stop]
    result = dict(batch)
    result.update(
        {
            "padded_gene_ids": padded_gene_ids,
            "padded_values": padded_values,
            "attention_mask": attention_mask,
            "dense": dense,
        }
    )
    return result


def _collate_training_batch_torch(
    batch: dict[str, Any],
    *,
    n_features: int | None,
    pad_value: float,
) -> dict[str, Any]:
    try:
        import torch
    except ModuleNotFoundError as exc:
        raise RuntimeError("torch batch format requires optional dependency: torch") from exc

    padded = _collate_training_batch_padded(batch, n_features=n_features, pad_value=pad_value)
    result: dict[str, Any] = {}
    for key, value in padded.items():
        if key == "metadata":
            result[key] = value
            continue
        if value is None:
            result[key] = None
            continue
        if key in {"values", "padded_values", "dense"}:
            result[key] = torch.as_tensor(value, dtype=torch.float32)
        elif key == "attention_mask":
            result[key] = torch.as_tensor(value, dtype=torch.bool)
        elif key in {"offsets", "gene_ids", "sample_indices", "local_indices", "padded_gene_ids"}:
            result[key] = torch.as_tensor(value, dtype=torch.long)
        else:
            result[key] = value
    return result


def _write_graph_artifact(
    dataset: Dataset,
    key: str,
    graph: Any,
    *,
    source_path: str,
    operation: str,
    parameters: dict[str, Any],
    registry: str = "bioframe.analysis.graphs",
) -> dict[str, Any]:
    import numpy as np
    from scipy import sparse

    graphs_dir = dataset.root / "artifacts" / "graphs"
    graphs_dir.mkdir(parents=True, exist_ok=True)
    safe_key = _safe_name(key)
    path = graphs_dir / f"{safe_key}.csr.zarr"
    write_csr_zarr(graph, path, sparse=sparse, np=np)
    attrs = read_matrix_zarr_attrs(path)
    artifact = {
        "artifact_id": f"graph/{safe_key}",
        "artifact_type": "graph",
        "source_path": source_path,
        "storage_ref": str(path.relative_to(dataset.root)),
        "format": "csr_zarr_v2",
        "axis": "cell",
        "shape": list(attrs.get("shape", [])),
        "nnz": int(attrs.get("nnz", 0)),
        "directed": False,
        "weighted": True,
        "result_registry": registry,
        "provenance": {
            "operation": operation,
            **parameters,
        },
    }
    _upsert_artifact(dataset.manifest, artifact)
    dataset._save_manifest()
    return dict(artifact)


def _write_obs_frame(dataset: Dataset, obs: Any) -> None:
    path = dataset.root / _required_storage_ref(dataset.manifest, "obs_wide_parquet")
    frame = obs.copy()
    frame.insert(0, "obs_id", frame.index.astype(str))
    frame = frame.sort_values("obs_id", kind="mergesort").reset_index(drop=True)
    frame.to_parquet(path, index=False)
    dataset._obs_cache = _read_frame(
        path,
        id_column="obs_id",
        category_contract=dataset.manifest.get("category_dictionaries", {})
        .get("obs", {})
        .get("columns", {}),
    )


def _write_var_frame(dataset: Dataset, var: Any) -> None:
    path = dataset.root / _required_storage_ref(dataset.manifest, "var_wide_parquet")
    frame = var.copy()
    frame.insert(0, "var_id", frame.index.astype(str))
    frame = frame.sort_values("var_id", kind="mergesort").reset_index(drop=True)
    frame.to_parquet(path, index=False)
    dataset._var_cache = _read_frame(
        path,
        id_column="var_id",
        category_contract=dataset.manifest.get("category_dictionaries", {})
        .get("var", {})
        .get("columns", {}),
    )


def _upsert_obs_category_contract(
    dataset: Dataset,
    column: str,
    categories: list[str],
    *,
    ordered: bool,
) -> None:
    manifest = dataset.manifest
    obs_contract = manifest.setdefault("category_dictionaries", {}).setdefault("obs", {})
    columns = obs_contract.setdefault("columns", {})
    columns[str(column)] = {
        "ordered": bool(ordered),
        "categories": [str(value) for value in categories],
        "codes_dtype": "int64",
        "unobserved_categories_preserved": True,
    }
    storage_ref = obs_contract.get("storage_ref")
    if storage_ref:
        categories_path = dataset.root / str(storage_ref)
        categories_path.write_text(json.dumps(columns, indent=2, sort_keys=True), encoding="utf-8")


def _write_embedding_artifact(
    dataset: Dataset,
    key: str,
    values: Any,
    *,
    operation: str,
    parameters: dict[str, Any],
) -> dict[str, Any]:
    import numpy as np

    embeddings_dir = dataset.root / "artifacts" / "embeddings"
    embeddings_dir.mkdir(parents=True, exist_ok=True)
    safe_key = _safe_name(key)
    path = embeddings_dir / f"{safe_key}.npy"
    array = np.asarray(values, dtype=np.float32)
    np.save(path, array)
    artifact = {
        "artifact_id": f"embedding/{safe_key}",
        "artifact_type": "embedding",
        "source_path": f"obsm/{key}",
        "storage_ref": str(path.relative_to(dataset.root)),
        "n_obs": int(array.shape[0]),
        "n_components": int(array.shape[1]) if array.ndim > 1 else 1,
        "dtype": str(array.dtype),
        "axis": "cell",
        "result_registry": "bioframe.analysis.embeddings",
        "provenance": {
            "operation": operation,
            **parameters,
        },
    }
    _upsert_artifact(dataset.manifest, artifact)
    dataset._save_manifest()
    return dict(artifact)


def _write_json_artifact(dataset: Dataset, key: str, payload: dict[str, Any], *, subdir: str) -> Path:
    directory = dataset.root / "artifacts" / subdir
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{_safe_name(key)}.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _write_analysis_table_artifact(
    dataset: Dataset,
    key: str,
    records: list[dict[str, Any]],
    *,
    subdir: str,
    artifact_type: str,
    registry: str,
    provenance: dict[str, Any],
) -> dict[str, Any]:
    import pandas as pd

    directory = dataset.root / "artifacts" / subdir
    directory.mkdir(parents=True, exist_ok=True)
    safe_key = _safe_name(key)
    path = directory / f"{safe_key}.parquet"
    table = pd.DataFrame(records)
    table.to_parquet(path, index=False)
    artifact = {
        "artifact_id": f"{subdir}/{safe_key}",
        "artifact_type": artifact_type,
        "source_path": f"{subdir}/{key}",
        "storage_ref": str(path.relative_to(dataset.root)),
        "format": "parquet_table_v1",
        "n_rows": int(len(table)),
        "columns": [str(column) for column in table.columns],
        "result_registry": registry,
        "provenance": provenance,
    }
    _upsert_artifact(dataset.manifest, artifact)
    dataset._save_manifest()
    return dict(artifact)


def _cluster_labels(
    dataset: Dataset,
    coords: Any,
    *,
    method: str,
    n_clusters: int,
    resolution: float,
    graph_key: str | None,
    seed: int,
) -> tuple[list[int], str]:
    if method == "kmeans":
        return _kmeans_labels(coords, n_clusters=n_clusters, seed=seed), "kmeans"
    if method in {"leiden", "louvain"}:
        graph = None
        if graph_key:
            try:
                graph = dataset.graphs.read(graph_key)
            except KeyError:
                graph = None
        labels = _graph_community_labels(graph, method=method, resolution=resolution, seed=seed)
        if labels is not None:
            return labels, method
        return _kmeans_labels(coords, n_clusters=n_clusters, seed=seed), f"{method}_fallback_kmeans"
    raise ValueError(f"unsupported clustering method: {method}")


def _graph_community_labels(graph: Any, *, method: str, resolution: float, seed: int) -> list[int] | None:
    if graph is None:
        return None
    try:
        import igraph as ig  # type: ignore
    except ModuleNotFoundError:
        return None
    try:
        coo = graph.tocoo()
        edges = [(int(row), int(col)) for row, col in zip(coo.row, coo.col) if int(row) < int(col)]
        g = ig.Graph(n=int(graph.shape[0]), edges=edges, directed=False)
        if method == "leiden":
            try:
                import leidenalg  # type: ignore

                partition = leidenalg.find_partition(
                    g,
                    leidenalg.RBConfigurationVertexPartition,
                    resolution_parameter=float(resolution),
                    seed=int(seed),
                )
                return [int(value) for value in partition.membership]
            except ModuleNotFoundError:
                return None
        if method == "louvain":
            clusters = g.community_multilevel()
            return [int(value) for value in clusters.membership]
    except Exception:
        return None
    return None


def _coerce_ligand_receptor_pair(pair: tuple[str, str] | dict[str, str]) -> tuple[str, str]:
    if isinstance(pair, dict):
        ligand = pair.get("ligand") or pair.get("source") or pair.get("gene_a")
        receptor = pair.get("receptor") or pair.get("target") or pair.get("gene_b")
        if ligand is None or receptor is None:
            raise ValueError(f"ligand-receptor pair missing ligand/receptor: {pair}")
        return str(ligand), str(receptor)
    ligand, receptor = pair
    return str(ligand), str(receptor)


def _pairwise_squared_distances(values: Any) -> Any:
    import numpy as np

    array = np.asarray(values, dtype=np.float64)
    norms = np.sum(array * array, axis=1, keepdims=True)
    distances = norms + norms.T - 2.0 * array.dot(array.T)
    return np.maximum(distances, 0.0)


def _default_spatial_cell_size(xy: Any) -> float:
    import numpy as np

    coords = np.asarray(xy, dtype=np.float64)
    if coords.shape[0] <= 1:
        return 1.0
    spans = np.ptp(coords, axis=0)
    area = max(float(spans[0] * spans[1]), 1.0)
    target_bins = max(1.0, float(coords.shape[0]) ** 0.5)
    return max((area / target_bins) ** 0.5, 1e-9)


def _kmeans_labels(values: Any, *, n_clusters: int, seed: int, max_iter: int = 50) -> list[int]:
    import numpy as np

    array = np.asarray(values, dtype=np.float64)
    n_obs = int(array.shape[0])
    if n_obs == 0:
        return []
    k = max(1, min(int(n_clusters), n_obs))
    rng = np.random.default_rng(seed)
    initial = rng.choice(n_obs, size=k, replace=False)
    centers = array[initial].copy()
    labels = np.zeros(n_obs, dtype=np.int64)
    for _ in range(max_iter):
        distances = _pairwise_squared_distances_to_centers(array, centers)
        new_labels = np.argmin(distances, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for cluster_id in range(k):
            mask = labels == cluster_id
            if mask.any():
                centers[cluster_id] = array[mask].mean(axis=0)
    return [int(value) for value in labels]


def _pairwise_squared_distances_to_centers(values: Any, centers: Any) -> Any:
    import numpy as np

    array = np.asarray(values, dtype=np.float64)
    center_array = np.asarray(centers, dtype=np.float64)
    value_norms = np.sum(array * array, axis=1, keepdims=True)
    center_norms = np.sum(center_array * center_array, axis=1, keepdims=True).T
    distances = value_norms + center_norms - 2.0 * array.dot(center_array.T)
    return np.maximum(distances, 0.0)


def _coerce_polygon_vertices(vertices: Iterable[Iterable[float]]) -> Any:
    import numpy as np

    array = np.asarray([[float(value) for value in point] for point in vertices], dtype=np.float64)
    if array.ndim != 2 or array.shape[0] < 3 or array.shape[1] < 2:
        raise ValueError("polygon must contain at least three 2D vertices")
    return array[:, :2]


def _point_in_polygon(x: float, y: float, vertices: Any, *, include_boundary: bool) -> bool:
    inside = False
    n_vertices = int(vertices.shape[0])
    j = n_vertices - 1
    for i in range(n_vertices):
        xi = float(vertices[i, 0])
        yi = float(vertices[i, 1])
        xj = float(vertices[j, 0])
        yj = float(vertices[j, 1])
        if include_boundary and _point_on_segment(x, y, xi, yi, xj, yj):
            return True
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) if yj != yi else 1e-300) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _point_on_segment(x: float, y: float, x1: float, y1: float, x2: float, y2: float) -> bool:
    eps = 1e-9
    cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
    if abs(cross) > eps:
        return False
    return min(x1, x2) - eps <= x <= max(x1, x2) + eps and min(y1, y2) - eps <= y <= max(y1, y2) + eps


def _is_media_artifact(artifact: dict[str, Any]) -> bool:
    artifact_type = str(artifact.get("artifact_type", "")).lower()
    registry = str(artifact.get("result_registry", "")).lower()
    source_path = str(artifact.get("source_path", "")).lower()
    return (
        artifact_type in {"media", "image", "spatial_media", "spatial_image", "image_media"}
        or "image" in artifact_type
        or "media" in artifact_type
        or registry.startswith("bioframe.spatial.media")
        or source_path.startswith(("images/", "labels/"))
    )


def _is_spatial_object_artifact(artifact: dict[str, Any]) -> bool:
    artifact_type = str(artifact.get("artifact_type", "")).lower()
    if artifact_type == "spatial_object_index":
        return False
    registry = str(artifact.get("result_registry", "")).lower()
    source_path = str(artifact.get("source_path", "")).lower()
    return (
        artifact_type in {"spatial_objects", "spatial_object_table", "transcripts", "spots", "points", "object_table"}
        or registry.startswith("bioframe.spatial.objects")
        or source_path.startswith(("points/", "transcripts/", "spots/", "objects/"))
    )


def _artifact_matches_key(artifact: dict[str, Any], key: str) -> bool:
    expected = str(key)
    values = (
        artifact.get("artifact_id"),
        artifact.get("source_path"),
        artifact.get("key"),
        artifact.get("name"),
    )
    return any(str(value) == expected or str(value).endswith(f"/{expected}") for value in values if value is not None)


def _read_spatial_object_table(path: Path, *, columns: list[str] | None = None) -> Any:
    import pandas as pd

    suffixes = "".join(path.suffixes).lower()
    if suffixes.endswith(".parquet"):
        return pd.read_parquet(path, columns=columns)
    if suffixes.endswith(".csv") or suffixes.endswith(".csv.gz"):
        return pd.read_csv(path, usecols=columns)
    if suffixes.endswith(".json") or suffixes.endswith(".jsonl"):
        frame = pd.read_json(path, lines=suffixes.endswith(".jsonl"))
        return frame if columns is None else frame[columns]
    raise ValueError(f"unsupported spatial object table format: {path}")


def _iter_spatial_object_table_batches(path: Path, *, columns: list[str], batch_size: int = 250_000) -> Iterable[Any]:
    suffixes = "".join(path.suffixes).lower()
    if suffixes.endswith(".parquet"):
        import pyarrow.parquet as pq

        parquet_file = pq.ParquetFile(path)
        for batch in parquet_file.iter_batches(batch_size=batch_size, columns=columns):
            yield batch.to_pandas()
        return
    yield _read_spatial_object_table(path, columns=columns)


def _should_query_spatial_object_with_duckdb(
    artifact: dict[str, Any],
    index: dict[str, Any],
    *,
    x_min: float,
    y_min: float,
    x_max: float,
    y_max: float,
) -> bool:
    storage_ref = str(artifact.get("storage_ref", ""))
    if not storage_ref.lower().endswith(".parquet"):
        return False
    if not _duckdb_available():
        return False
    expected_hits = _estimate_spatial_object_hits(index, x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)
    threshold = int(os.environ.get("BIOFRAME_OBJECT_QUERY_DUCKDB_MIN_HITS", "200000"))
    return expected_hits >= threshold


def _duckdb_available() -> bool:
    try:
        import duckdb  # noqa: F401
    except ModuleNotFoundError:
        return False
    return True


def _estimate_spatial_object_hits(
    index: dict[str, Any],
    *,
    x_min: float,
    y_min: float,
    x_max: float,
    y_max: float,
) -> float:
    bounds = index.get("bounds") or {}
    try:
        global_x_min = float(bounds["x_min"])
        global_x_max = float(bounds["x_max"])
        global_y_min = float(bounds["y_min"])
        global_y_max = float(bounds["y_max"])
        n_records = float(index.get("n_records") or 0)
    except (KeyError, TypeError, ValueError):
        return 0.0
    global_area = max(1e-12, (global_x_max - global_x_min) * (global_y_max - global_y_min))
    overlap_x = max(0.0, min(float(x_max), global_x_max) - max(float(x_min), global_x_min))
    overlap_y = max(0.0, min(float(y_max), global_y_max) - max(float(y_min), global_y_min))
    return n_records * (overlap_x * overlap_y / global_area)


def _query_spatial_object_parquet_duckdb(
    path: Path,
    x_min: float,
    y_min: float,
    x_max: float,
    y_max: float,
    *,
    payload_columns: tuple[str, ...] = (),
) -> Any:
    import duckdb

    columns = _spatial_object_table_columns(path)
    x_column, y_column = _spatial_xy_column_names(columns)
    selected = [x_column, y_column]
    for column in payload_columns:
        if column in columns and column not in selected:
            selected.append(column)
    if len(selected) == 2:
        for column in ("transcript_id", "cell_id", "feature_name", "gene", "gene_name"):
            if column in columns and column not in selected:
                selected.append(column)
    quoted = ", ".join(f'"{column.replace(chr(34), chr(34) + chr(34))}"' for column in selected)
    escaped_path = str(path).replace("'", "''")
    query = f"""
        SELECT {quoted}
        FROM read_parquet('{escaped_path}')
        WHERE "{x_column.replace(chr(34), chr(34) + chr(34))}" >= ?
          AND "{x_column.replace(chr(34), chr(34) + chr(34))}" <= ?
          AND "{y_column.replace(chr(34), chr(34) + chr(34))}" >= ?
          AND "{y_column.replace(chr(34), chr(34) + chr(34))}" <= ?
    """
    connection = duckdb.connect(database=":memory:")
    try:
        return connection.execute(query, [x_min, x_max, y_min, y_max]).fetchdf()
    finally:
        connection.close()


def _spatial_object_table_columns(path: Path) -> list[str]:
    suffixes = "".join(path.suffixes).lower()
    if suffixes.endswith(".parquet"):
        import pyarrow.parquet as pq

        return [str(name) for name in pq.ParquetFile(path).schema_arrow.names]
    frame = _read_spatial_object_table(path)
    return [str(column) for column in frame.columns]


def _spatial_xy_columns(frame: Any) -> tuple[str, str]:
    return _spatial_xy_column_names([str(column) for column in frame.columns])


def _spatial_xy_column_names(columns: Iterable[str]) -> tuple[str, str]:
    pairs = (
        ("x", "y"),
        ("x_location", "y_location"),
        ("x_centroid", "y_centroid"),
        ("x_centroid_um", "y_centroid_um"),
        ("global_x", "global_y"),
    )
    columns = {str(column) for column in columns}
    for x_column, y_column in pairs:
        if x_column in columns and y_column in columns:
            return x_column, y_column
    raise KeyError("spatial object table must contain x/y coordinate columns")


def _sqlite_text_value(value: Any) -> str | None:
    try:
        import pandas as pd

        if pd.isna(value):
            return None
    except Exception:
        pass
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _safe_name(value: str) -> str:
    return "".join(char if char.isalnum() or char in ("-", "_") else "_" for char in value)


def _contiguous_ranges(sorted_positions: list[tuple[int, int]]) -> list[tuple[int, int, list[tuple[int, int]]]]:
    ranges: list[tuple[int, int, list[tuple[int, int]]]] = []
    start = sorted_positions[0][0]
    stop = start + 1
    items = [(sorted_positions[0][1], sorted_positions[0][0])]
    for position, original_index in sorted_positions[1:]:
        if position == stop:
            stop += 1
            items.append((original_index, position))
            continue
        ranges.append((start, stop, items))
        start = position
        stop = position + 1
        items = [(original_index, position)]
    ranges.append((start, stop, items))
    return ranges


def _required_storage_ref(manifest: dict[str, Any], layout_id: str) -> str:
    for layout in manifest.get("physical_layouts", []):
        if layout.get("layout_id") == layout_id:
            refs = layout.get("storage_refs", [])
            if not refs:
                raise ValueError(f"layout {layout_id!r} has no storage_refs")
            return str(refs[0])
    raise ValueError(f"missing required layout {layout_id!r}")


def _is_sequence_filter(value: Any) -> bool:
    return isinstance(value, (list, tuple, set, frozenset))


def _safe_sql_identifier(value: str) -> bool:
    return bool(value) and '"' not in value and "\x00" not in value


def _sql_filter_clause(filters: dict[str, Any]) -> tuple[str | None, list[str]]:
    clauses = []
    params: list[str] = []
    for column, expected in filters.items():
        if not _safe_sql_identifier(str(column)):
            return None, []
        if _is_sequence_filter(expected):
            values = [str(value) for value in expected]
            if not values:
                return "0 = 1", []
            placeholders = ", ".join("?" for _ in values)
            clauses.append(f'"{column}" IN ({placeholders})')
            params.extend(values)
        else:
            clauses.append(f'"{column}" = ?')
            params.append(str(expected))
    return (" AND ".join(clauses) if clauses else "1 = 1"), params


def _count_cells_from_value_counts(index_path: Path, filters: dict[str, Any]) -> int | None:
    if len(filters) != 1:
        return None
    column, expected = next(iter(filters.items()))
    if not _safe_sql_identifier(str(column)):
        return None
    values = [str(value) for value in expected] if _is_sequence_filter(expected) else [str(expected)]
    if not values:
        return 0
    placeholders = ", ".join("?" for _ in values)
    try:
        connection = sqlite3.connect(index_path)
        try:
            row = connection.execute(
                f"""
                SELECT SUM(n)
                FROM obs_value_counts
                WHERE column_name = ?
                  AND value IN ({placeholders})
                """,
                [str(column), *values],
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    return int(row[0] or 0)
