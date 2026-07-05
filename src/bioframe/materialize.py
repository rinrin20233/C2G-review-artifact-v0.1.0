"""Physical materialization utilities."""

from __future__ import annotations

import json
import pickle
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bioframe.h5ad import inspect_h5ad
from bioframe.interop import manifest_from_interop_plan
from bioframe.manifest import validate_manifest
from bioframe.matrix_store import read_matrix_zarr_attrs, write_csc_zarr, write_csr_zarr, write_h5ad_csr_zarr
from bioframe.roundtrip import check_interop_plan


@dataclass(frozen=True)
class MaterializationResult:
    output_dir: Path
    manifest_path: Path
    artifact_paths: tuple[Path, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_dir": str(self.output_dir),
            "manifest_path": str(self.manifest_path),
            "artifact_paths": [str(path) for path in self.artifact_paths],
        }


def materialize_h5ad_analysis(
    source_path: Path,
    output_dir: Path,
    *,
    dataset_id: str | None = None,
    dataset_version: str = "0.0.1",
    created_at: str = "2026-06-16T00:00:00Z",
    row_group_size: int = 50_000,
    profile: str = "analysis",
    metadata_index: str = "point",
) -> MaterializationResult:
    """Create a BioFrame h5ad-compatible layout.

    The ``minimal`` profile writes only the lossless h5ad-compatible core plus
    typed artifacts needed for round-trip export. The ``analysis`` profile adds
    derived query accelerators such as CSC matrices, hierarchy tables, and
    SQLite point lookup indexes.
    """

    if profile not in {"minimal", "analysis"}:
        raise ValueError(f"unknown materialization profile: {profile}")
    if metadata_index not in {"point", "online"}:
        raise ValueError(f"unknown metadata index mode: {metadata_index}")
    include_analysis_caches = profile == "analysis"
    stream_large_x = _should_stream_h5ad_x(source_path)

    try:
        import anndata as ad
        import numpy as np
        from scipy import sparse
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional materialization dependency: {exc.name}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    tables_dir = output_dir / "tables"
    matrices_dir = output_dir / "matrices"
    artifacts_dir = output_dir / "artifacts"
    tables_dir.mkdir(exist_ok=True)
    matrices_dir.mkdir(exist_ok=True)
    artifacts_dir.mkdir(exist_ok=True)

    plan = inspect_h5ad(source_path, dataset_id=dataset_id)
    gate = check_interop_plan(plan)
    if not gate.ok:
        raise ValueError(f"interop plan failed round-trip gate: {gate.failures}")

    effective_dataset_id = dataset_id or source_path.stem
    manifest = manifest_from_interop_plan(
        plan,
        dataset_id=effective_dataset_id,
        dataset_version=dataset_version,
        created_at=created_at,
    )

    adata = ad.read_h5ad(source_path, backed="r") if stream_large_x else ad.read_h5ad(source_path)
    obs_path = tables_dir / "obs_wide.parquet"
    var_path = tables_dir / "var_wide.parquet"
    donors_path = tables_dir / "donors.parquet"
    samples_path = tables_dir / "samples.parquet"
    batches_path = tables_dir / "batches.parquet"
    relationships_path = tables_dir / "metadata_relationships.parquet"
    obs_lookup_path = tables_dir / "obs_point_lookup.sqlite"
    obs_categories_path = tables_dir / "obs_categories.json"
    var_categories_path = tables_dir / "var_categories.json"
    obs_categories = _write_indexed_frame(
        adata.obs,
        obs_path,
        index_name="obs_id",
        categories_path=obs_categories_path,
        row_group_size=row_group_size,
    )
    var_categories = _write_indexed_frame(
        adata.var,
        var_path,
        index_name="var_id",
        categories_path=var_categories_path,
        row_group_size=row_group_size,
    )
    hierarchy_paths: list[Path] = []
    if include_analysis_caches:
        _write_point_lookup_sqlite(adata.obs, obs_lookup_path, index_name="obs_id", mode=metadata_index)
        hierarchy_paths = _write_hierarchical_metadata(
            adata.obs,
            donors_path=donors_path,
            samples_path=samples_path,
            batches_path=batches_path,
            relationships_path=relationships_path,
            row_group_size=row_group_size,
        )

    x_path = matrices_dir / "X.csr.zarr"
    x_csc_path = matrices_dir / "X.csc.zarr"
    if stream_large_x:
        write_h5ad_csr_zarr(source_path, x_path)
    else:
        _write_matrix(adata.X, x_path, sparse=sparse, np=np, orientation="csr")
    materialize_csc = include_analysis_caches and not stream_large_x
    if materialize_csc:
        _write_matrix(adata.X, x_csc_path, sparse=sparse, np=np, orientation="csc")

    artifact_paths = [
        obs_path,
        var_path,
        obs_categories_path,
        var_categories_path,
        x_path,
    ]
    if include_analysis_caches:
        artifact_paths.append(obs_lookup_path)
        if materialize_csc:
            artifact_paths.append(x_csc_path)
        artifact_paths.extend(hierarchy_paths)
    analysis_layouts: list[dict[str, Any]] = [
        {
            "layout_id": "obs_wide_parquet",
            "layout_type": "analysis_table",
            "logical_inputs": ["obs"],
            "storage_refs": [
                str(obs_path.relative_to(output_dir)),
                str(obs_categories_path.relative_to(output_dir)),
            ],
            "index": {
                "primary_key": "obs_id",
                "sort_order": "obs_id",
                "vertical_partitioning": "wide_table_plus_category_sidecar",
            },
            "valid_for_workloads": ["metadata_filter", "storage_amplification"],
        },
        {
            "layout_id": "var_wide_parquet",
            "layout_type": "analysis_table",
            "logical_inputs": ["var"],
            "storage_refs": [
                str(var_path.relative_to(output_dir)),
                str(var_categories_path.relative_to(output_dir)),
            ],
            "index": {
                "primary_key": "var_id",
                "sort_order": "var_id",
                "vertical_partitioning": "wide_table_plus_category_sidecar",
            },
            "valid_for_workloads": ["metadata_filter", "storage_amplification"],
        },
        {
            "layout_id": "X_csr_zarr",
            "layout_type": "analysis_matrix",
            "logical_inputs": ["rna"],
            "storage_refs": [str(x_path.relative_to(output_dir))],
            "matrix_format": "csr_zarr_v2",
            "immutable": True,
            "layout_version": "1",
            "chunk_policy": read_matrix_zarr_attrs(x_path).get("chunk_policy"),
            "valid_for_workloads": [
                "matrix_cell_slice",
                "matrix_feature_slice",
                "storage_amplification",
            ],
        },
    ]
    if include_analysis_caches:
        analysis_layouts[0]["profile"] = "minimal"
        derived_layouts = [
                {
                    "layout_id": "obs_point_lookup_sqlite",
                    "layout_type": "metadata_point_index",
                    "logical_inputs": ["obs"],
                    "storage_refs": [str(obs_lookup_path.relative_to(output_dir))],
                    "index": {
                        "primary_key": "obs_id",
                        "engine": "sqlite_btree",
                        "mode": metadata_index,
                        "secondary_indexes": metadata_index == "online",
                        "value_counts": metadata_index == "online",
                    },
                    "profile": "analysis",
                    "derived": True,
                    "valid_for_workloads": ["metadata_filter", "storage_amplification"],
                },
                {
                    "layout_id": "metadata_hierarchy_parquet",
                    "layout_type": "hierarchical_metadata",
                    "logical_inputs": ["obs"],
                    "storage_refs": [str(path.relative_to(output_dir)) for path in hierarchy_paths],
                    "entity_levels": ["donor", "sample", "batch", "cell"],
                    "relationship_table": str(relationships_path.relative_to(output_dir)),
                    "profile": "analysis",
                    "derived": True,
                    "valid_for_workloads": ["metadata_filter", "storage_amplification"],
                },
            ]
        if materialize_csc:
            derived_layouts.append(
                {
                    "layout_id": "X_csc_zarr",
                    "layout_type": "analysis_matrix",
                    "logical_inputs": ["rna"],
                    "storage_refs": [str(x_csc_path.relative_to(output_dir))],
                    "matrix_format": "csc_zarr_v2",
                    "immutable": True,
                    "layout_version": "1",
                    "chunk_policy": read_matrix_zarr_attrs(x_csc_path).get("chunk_policy"),
                    "profile": "analysis",
                    "derived": True,
                    "valid_for_workloads": [
                        "matrix_feature_slice",
                        "storage_amplification",
                    ],
                },
            )
        analysis_layouts.extend(derived_layouts)

    for layer_name, layer_value in adata.layers.items():
        layer_key = _safe_name(str(layer_name))
        layer_path = matrices_dir / f"layer_{layer_key}.csr.zarr"
        _write_matrix(layer_value, layer_path, sparse=sparse, np=np, orientation="csr")
        artifact_paths.append(layer_path)
        analysis_layouts.append(
            {
                "layout_id": f"layer_{_safe_name(str(layer_name))}_csr_zarr",
                "layout_type": "analysis_matrix",
                "logical_inputs": ["rna"],
                "storage_refs": [str(layer_path.relative_to(output_dir))],
                "matrix_format": "csr_zarr_v2",
                "immutable": True,
                "layout_version": "1",
                "chunk_policy": read_matrix_zarr_attrs(layer_path).get("chunk_policy"),
                "valid_for_workloads": [
                    "matrix_cell_slice",
                    "matrix_feature_slice",
                    "storage_amplification",
                ],
            }
        )
        if include_analysis_caches and str(layer_name) == "counts":
            layer_csc_path = matrices_dir / f"layer_{layer_key}.csc.zarr"
            _write_matrix(layer_value, layer_csc_path, sparse=sparse, np=np, orientation="csc")
            artifact_paths.append(layer_csc_path)
            analysis_layouts.append(
                {
                    "layout_id": f"layer_{layer_key}_csc_zarr",
                    "layout_type": "analysis_matrix",
                    "logical_inputs": ["rna"],
                    "storage_refs": [str(layer_csc_path.relative_to(output_dir))],
                    "matrix_format": "csc_zarr_v2",
                    "immutable": True,
                    "layout_version": "1",
                    "chunk_policy": read_matrix_zarr_attrs(layer_csc_path).get("chunk_policy"),
                    "profile": "analysis",
                    "derived": True,
                    "valid_for_workloads": [
                        "matrix_feature_slice",
                        "storage_amplification",
                    ],
                }
            )

    analysis_artifacts: list[dict[str, Any]] = []
    embeddings_dir = artifacts_dir / "embeddings"
    embeddings_dir.mkdir(exist_ok=True)
    for key, value in adata.obsm.items():
        array = np.asarray(value)
        if array.ndim != 2:
            continue
        artifact_id = f"embedding/{_safe_name(str(key))}"
        embedding_path = embeddings_dir / f"{_safe_name(str(key))}.npy"
        np.save(embedding_path, array)
        artifact_paths.append(embedding_path)
        analysis_artifacts.append(
            {
                "artifact_id": artifact_id,
                "artifact_type": "embedding",
                "source_path": f"obsm/{key}",
                "storage_ref": str(embedding_path.relative_to(output_dir)),
                "n_obs": int(array.shape[0]),
                "n_components": int(array.shape[1]),
                "dtype": str(array.dtype),
                "axis": "cell",
                "provenance": {
                    "operation": "materialize_obsm_embedding",
                    "source_key": str(key),
                },
            }
        )
        if str(key) == "spatial" and array.shape[1] >= 2:
            analysis_artifacts.append(
                {
                    "artifact_id": "spatial/points",
                    "artifact_type": "spatial_points",
                    "source_path": "obsm/spatial",
                    "storage_ref": str(embedding_path.relative_to(output_dir)),
                    "n_obs": int(array.shape[0]),
                    "n_dimensions": int(array.shape[1]),
                    "dtype": str(array.dtype),
                    "axis": "cell",
                    "coordinate_system": "source_obsm_spatial",
                    "provenance": {
                        "operation": "materialize_spatial_points",
                        "source_key": str(key),
                    },
                }
            )
    feature_embeddings_dir = artifacts_dir / "feature_embeddings"
    feature_embeddings_dir.mkdir(exist_ok=True)
    for key, value in adata.varm.items():
        array = np.asarray(value)
        if array.ndim != 2:
            continue
        embedding_path = feature_embeddings_dir / f"{_safe_name(str(key))}.npy"
        np.save(embedding_path, array)
        artifact_paths.append(embedding_path)
        analysis_artifacts.append(
            {
                "artifact_id": f"feature_embedding/{_safe_name(str(key))}",
                "artifact_type": "feature_embedding",
                "source_path": f"varm/{key}",
                "storage_ref": str(embedding_path.relative_to(output_dir)),
                "n_vars": int(array.shape[0]),
                "n_components": int(array.shape[1]),
                "dtype": str(array.dtype),
                "axis": "feature",
                "provenance": {
                    "operation": "materialize_varm_embedding",
                    "source_key": str(key),
                },
            }
        )
    graphs_dir = artifacts_dir / "graphs"
    graphs_dir.mkdir(exist_ok=True)
    for key, value in adata.obsp.items():
        graph_path = graphs_dir / f"{_safe_name(str(key))}.csr.zarr"
        _write_matrix(value, graph_path, sparse=sparse, np=np, orientation="csr")
        artifact_paths.append(graph_path)
        graph_attrs = read_matrix_zarr_attrs(graph_path)
        analysis_artifacts.append(
            {
                "artifact_id": f"graph/{_safe_name(str(key))}",
                "artifact_type": "graph",
                "source_path": f"obsp/{key}",
                "storage_ref": str(graph_path.relative_to(output_dir)),
                "format": "csr_zarr_v2",
                "axis": "cell",
                "shape": list(graph_attrs.get("shape", [])),
                "nnz": int(graph_attrs.get("nnz", 0)),
                "directed": True,
                "weighted": True,
                "provenance": {
                    "operation": "materialize_obsp_graph",
                    "source_key": str(key),
                },
            }
        )
    feature_graphs_dir = artifacts_dir / "feature_graphs"
    feature_graphs_dir.mkdir(exist_ok=True)
    for key, value in adata.varp.items():
        graph_path = feature_graphs_dir / f"{_safe_name(str(key))}.csr.zarr"
        _write_matrix(value, graph_path, sparse=sparse, np=np, orientation="csr")
        artifact_paths.append(graph_path)
        graph_attrs = read_matrix_zarr_attrs(graph_path)
        analysis_artifacts.append(
            {
                "artifact_id": f"feature_graph/{_safe_name(str(key))}",
                "artifact_type": "feature_graph",
                "source_path": f"varp/{key}",
                "storage_ref": str(graph_path.relative_to(output_dir)),
                "format": "csr_zarr_v2",
                "axis": "feature",
                "shape": list(graph_attrs.get("shape", [])),
                "nnz": int(graph_attrs.get("nnz", 0)),
                "directed": True,
                "weighted": True,
                "provenance": {
                    "operation": "materialize_varp_graph",
                    "source_key": str(key),
                },
            }
        )
    for column, contract in obs_categories.items():
        if not _is_clustering_column(column):
            continue
        analysis_artifacts.append(
            {
                "artifact_id": f"clustering/{_safe_name(str(column))}",
                "artifact_type": "clustering",
                "source_path": f"obs/{column}",
                "storage_ref": str(obs_path.relative_to(output_dir)),
                "column": str(column),
                "axis": "cell",
                "n_obs": int(adata.n_obs),
                "categories": list(contract.get("categories", [])),
                "ordered": bool(contract.get("ordered", False)),
                "method": _infer_clustering_method(str(column)),
                "provenance": {
                    "operation": "materialize_obs_clustering",
                    "source_column": str(column),
                    "input_graph": None,
                    "input_embedding": None,
                },
            }
        )
    markers_dir = artifacts_dir / "markers"
    markers_dir.mkdir(exist_ok=True)
    marker_artifacts = _write_marker_tables(
        adata.uns,
        markers_dir=markers_dir,
        output_dir=output_dir,
        artifact_paths=artifact_paths,
    )
    analysis_artifacts.extend(marker_artifacts)
    uns_dir = artifacts_dir / "uns"
    uns_dir.mkdir(exist_ok=True)
    for key, value in adata.uns.items():
        uns_path = uns_dir / f"{_safe_name(str(key))}.pkl"
        with uns_path.open("wb") as handle:
            pickle.dump(value, handle, protocol=pickle.HIGHEST_PROTOCOL)
        artifact_paths.append(uns_path)
        analysis_artifacts.append(
            {
                "artifact_id": f"uns/{_safe_name(str(key))}",
                "artifact_type": "uns_payload",
                "source_path": f"uns/{key}",
                "storage_ref": str(uns_path.relative_to(output_dir)),
                "format": "pickle_v1",
                "provenance": {
                    "operation": "archive_uns_payload",
                    "source_key": str(key),
                },
            }
        )
    if adata.raw is not None:
        raw_x_path = matrices_dir / "raw_X.csr.zarr"
        raw_var_path = tables_dir / "raw_var.parquet"
        raw_var_categories_path = tables_dir / "raw_var_categories.json"
        if stream_large_x:
            write_h5ad_csr_zarr(source_path, raw_x_path, matrix_key="raw/X")
        else:
            _write_matrix(adata.raw.X, raw_x_path, sparse=sparse, np=np, orientation="csr")
        _write_indexed_frame(
            adata.raw.var,
            raw_var_path,
            index_name="var_id",
            categories_path=raw_var_categories_path,
            row_group_size=row_group_size,
        )
        artifact_paths.extend([raw_x_path, raw_var_path, raw_var_categories_path])
        analysis_layouts.append(
            {
                "layout_id": "raw_X_csr_zarr",
                "layout_type": "raw_matrix",
                "logical_inputs": ["raw/rna"],
                "storage_refs": [
                    str(raw_x_path.relative_to(output_dir)),
                    str(raw_var_path.relative_to(output_dir)),
                    str(raw_var_categories_path.relative_to(output_dir)),
                ],
                "matrix_format": "csr_zarr_v2",
                "immutable": True,
                "layout_version": "1",
                "chunk_policy": read_matrix_zarr_attrs(raw_x_path).get("chunk_policy"),
                "profile": "minimal",
                "valid_for_workloads": [
                    "import_roundtrip",
                    "matrix_cell_slice",
                    "storage_amplification",
                ],
            }
        )
        analysis_artifacts.append(
            {
                "artifact_id": "raw",
                "artifact_type": "raw_matrix_view",
                "source_path": "raw",
                "matrix_storage_ref": str(raw_x_path.relative_to(output_dir)),
                "var_storage_ref": str(raw_var_path.relative_to(output_dir)),
                "var_categories_storage_ref": str(raw_var_categories_path.relative_to(output_dir)),
                "format": "raw_csr_zarr_v2",
                "n_obs": int(adata.raw.n_obs),
                "n_vars": int(adata.raw.n_vars),
                "provenance": {
                    "operation": "materialize_raw_view",
                },
            }
        )

    manifest["category_dictionaries"] = {
        "obs": {
            "source_path": "obs",
            "storage_ref": str(obs_categories_path.relative_to(output_dir)),
            "columns": obs_categories,
        },
        "var": {
            "source_path": "var",
            "storage_ref": str(var_categories_path.relative_to(output_dir)),
            "columns": var_categories,
        },
    }
    manifest["source_maps"].extend(
        _category_source_maps("obs", obs_categories) + _category_source_maps("var", var_categories)
    )
    manifest["entity_catalogs"] = [
        {
            "entity_type": "cell",
            "id_column": "obs_id",
            "storage_ref": str(obs_path.relative_to(output_dir)),
        },
        {
            "entity_type": "feature",
            "id_column": "var_id",
            "storage_ref": str(var_path.relative_to(output_dir)),
        },
    ]
    for entity_type, id_column, path in (
        ("donor", "donor_id", donors_path),
        ("sample", "sample_id", samples_path),
        ("batch", "batch_id", batches_path),
    ):
        if path.exists():
            manifest["entity_catalogs"].append(
                {
                    "entity_type": entity_type,
                    "id_column": id_column,
                    "storage_ref": str(path.relative_to(output_dir)),
                }
            )
    manifest["metadata_model"] = {
        "canonical": "hierarchical_metadata" if include_analysis_caches else "wide_metadata",
        "analysis_view": "obs_wide_parquet",
        "levels": ["donor", "sample", "batch", "cell"] if include_analysis_caches else ["cell"],
        "relationship_layout": "metadata_hierarchy_parquet" if include_analysis_caches else None,
    }
    manifest["lifecycle"] = {
        "active_profile": profile,
        "available_profiles": [profile],
        "lossless_export": True,
        "cache_policy": "derived_layouts_may_be_evicted",
    }
    if stream_large_x:
        manifest["lifecycle"]["streaming_large_h5ad"] = True
        manifest["lifecycle"]["lossless_limitations"] = []
    manifest["analysis_artifacts"] = analysis_artifacts
    manifest["logical_schema"]["entities"] = []
    manifest["physical_layouts"].extend(analysis_layouts)
    validate_manifest(manifest)

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    artifact_paths.append(manifest_path)

    return MaterializationResult(
        output_dir=output_dir,
        manifest_path=manifest_path,
        artifact_paths=tuple(artifact_paths),
    )


def _write_indexed_frame(
    frame: Any,
    path: Path,
    *,
    index_name: str,
    categories_path: Path,
    row_group_size: int,
) -> dict[str, Any]:
    table = _deduplicate_columns(frame.copy())
    category_contract = _category_contract(table)
    table.insert(0, index_name, table.index.astype(str))
    table.insert(1, "__bioframe_order", range(len(table)))
    table = table.sort_values(index_name, kind="mergesort").reset_index(drop=True)
    table.to_parquet(path, index=False, row_group_size=row_group_size)
    categories_path.write_text(json.dumps(category_contract, indent=2, sort_keys=True), encoding="utf-8")
    return category_contract


def _write_matrix(matrix: Any, path: Path, *, sparse: Any, np: Any, orientation: str) -> None:
    if orientation == "csr":
        write_csr_zarr(matrix, path, sparse=sparse, np=np)
    elif orientation == "csc":
        write_csc_zarr(matrix, path, sparse=sparse, np=np)
    else:
        raise ValueError(f"unknown matrix orientation: {orientation}")


def _should_stream_h5ad_x(source_path: Path, *, nnz_threshold: int = 100_000_000) -> bool:
    try:
        import h5py
    except ModuleNotFoundError:
        return False

    try:
        with h5py.File(source_path, "r") as handle:
            if "X" not in handle:
                return False
            x = handle["X"]
            if not hasattr(x, "keys") or "data" not in x:
                return False
            return int(x["data"].shape[0]) > int(nnz_threshold)
    except OSError:
        return False


def _category_contract(frame: Any) -> dict[str, Any]:
    contract: dict[str, Any] = {}
    for column in frame.columns:
        dtype = frame[column].dtype
        if not str(dtype).startswith("category"):
            continue
        categories = frame[column].cat.categories
        contract[str(column)] = {
            "ordered": bool(frame[column].cat.ordered),
            "categories": [_json_scalar(value) for value in categories],
            "categories_dtype": str(categories.dtype),
            "codes_dtype": str(frame[column].cat.codes.dtype),
            "unobserved_categories_preserved": True,
        }
    return contract


def _json_scalar(value: Any) -> Any:
    try:
        import numpy as np
    except ModuleNotFoundError:
        np = None
    if np is not None and isinstance(value, np.generic):
        return value.item()
    return value


def _write_point_lookup_sqlite(frame: Any, path: Path, *, index_name: str, mode: str = "point") -> None:
    if mode not in {"point", "online"}:
        raise ValueError(f"unknown metadata index mode: {mode}")
    table = _deduplicate_columns(frame.copy())
    table.insert(0, index_name, table.index.astype(str))
    if "__bioframe_order" not in table.columns:
        table.insert(1, "__bioframe_order", range(len(table)))
    value_counts = (
        _low_cardinality_value_counts(table, skip_columns={index_name, "__bioframe_order"})
        if mode == "online"
        else []
    )
    table = table.sort_values(index_name, kind="mergesort").reset_index(drop=True)
    for column in table.columns:
        if str(table[column].dtype).startswith("category"):
            table[column] = table[column].astype(str)
    if path.exists():
        path.unlink()
    columns = [str(column) for column in table.columns]
    column_defs = ", ".join(
        f'"{column}" TEXT PRIMARY KEY' if column == index_name else f'"{column}" TEXT'
        for column in columns
    )
    placeholders = ", ".join("?" for _ in columns)
    quoted_columns = ", ".join(f'"{column}"' for column in columns)
    rows = [
        tuple(None if value != value else str(value) for value in row)
        for row in table.itertuples(index=False, name=None)
    ]
    connection = sqlite3.connect(path)
    try:
        connection.execute(f"CREATE TABLE obs ({column_defs}) WITHOUT ROWID")
        connection.executemany(
            f"INSERT INTO obs ({quoted_columns}) VALUES ({placeholders})",
            rows,
        )
        for index_number, column in enumerate(columns):
            if column == index_name or mode != "online":
                continue
            safe_index_name = "".join(char if char.isalnum() else "_" for char in f"idx_obs_{index_number}_{column}")
            connection.execute(f'CREATE INDEX "{safe_index_name}" ON obs ("{column}")')
        if mode == "online":
            connection.execute(
                "CREATE TABLE obs_value_counts ("
                "column_name TEXT NOT NULL, "
                "value TEXT NOT NULL, "
                "n INTEGER NOT NULL, "
                "PRIMARY KEY(column_name, value)) WITHOUT ROWID"
            )
            connection.executemany(
                "INSERT INTO obs_value_counts(column_name, value, n) VALUES (?, ?, ?)",
                value_counts,
            )
        connection.execute("ANALYZE")
        connection.commit()
    finally:
        connection.close()


def _deduplicate_columns(frame: Any) -> Any:
    seen: dict[str, int] = {}
    used_normalized: set[str] = set()
    columns: list[str] = []
    for column in frame.columns:
        base = str(column)
        normalized = base.lower()
        count = seen.get(normalized, 0) + 1
        seen[normalized] = count
        if count == 1 and normalized not in used_normalized:
            columns.append(base)
            used_normalized.add(normalized)
            continue
        candidate = f"{base}__{count}"
        while candidate.lower() in used_normalized:
            count += 1
            seen[normalized] = count
            candidate = f"{base}__{count}"
        columns.append(candidate)
        used_normalized.add(candidate.lower())
    frame.columns = columns
    return frame


def _low_cardinality_value_counts(
    table: Any,
    *,
    skip_columns: set[str],
    max_distinct_values: int = 10_000,
) -> list[tuple[str, str, int]]:
    rows: list[tuple[str, str, int]] = []
    for column in table.columns:
        column_name = str(column)
        if column_name in skip_columns:
            continue
        counts = table[column].dropna().astype(str).value_counts(sort=False)
        if len(counts) > max_distinct_values:
            continue
        rows.extend((column_name, str(value), int(count)) for value, count in counts.items())
    return rows


def _write_hierarchical_metadata(
    obs: Any,
    *,
    donors_path: Path,
    samples_path: Path,
    batches_path: Path,
    relationships_path: Path,
    row_group_size: int,
) -> list[Path]:
    import pandas as pd

    table = _deduplicate_columns(obs.copy())
    table.insert(0, "obs_id", table.index.astype(str))
    for column in table.columns:
        if str(table[column].dtype).startswith("category"):
            table[column] = table[column].astype(str)

    written: list[Path] = []
    relationships: list[dict[str, str]] = []
    level_specs = [
        ("donor", "donor_id", donors_path),
        ("sample", "sample_id", samples_path),
        ("batch", "batch", batches_path),
    ]
    for entity_type, source_column, path in level_specs:
        if source_column not in table.columns:
            continue
        id_column = "batch_id" if entity_type == "batch" else source_column
        values = table[[source_column]].dropna().drop_duplicates().copy()
        values[id_column] = values[source_column].astype(str)
        values = values[[id_column]].sort_values(id_column, kind="mergesort").reset_index(drop=True)
        values.to_parquet(path, index=False, row_group_size=row_group_size)
        written.append(path)

        for obs_id, target_id in table[["obs_id", source_column]].dropna().itertuples(index=False):
            relationships.append(
                {
                    "source_entity_id": str(obs_id),
                    "source_entity_type": "cell",
                    "relationship_type": "belongs_to",
                    "target_entity_id": str(target_id),
                    "target_entity_type": entity_type,
                }
            )

    if relationships:
        rel_frame = pd.DataFrame(relationships).sort_values(
            ["source_entity_id", "target_entity_type"],
            kind="mergesort",
        )
        rel_frame.to_parquet(relationships_path, index=False, row_group_size=row_group_size)
        written.append(relationships_path)

    return written


def _category_source_maps(source_table: str, categories: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "source_format": "h5ad",
            "source_path": f"{source_table}/{column}/categories",
            "bioframe_object_type": "category_dictionary",
            "bioframe_object_id": f"{source_table}.{column}.categories",
            "transform_applied": "preserve_category_order_and_codes_dtype",
            "roundtrip_policy": "restore_original_category_order",
            "loss_policy": "lossless",
        }
        for column in categories
    ]


def _safe_name(value: str) -> str:
    return "".join(char if char.isalnum() or char in ("-", "_") else "_" for char in value)


def _is_clustering_column(column: str) -> bool:
    normalized = column.lower()
    return (
        normalized.startswith("leiden")
        or normalized.startswith("louvain")
        or normalized.startswith("cluster")
        or normalized.endswith("_cluster")
        or normalized.endswith("_clusters")
        or "clustering" in normalized
    )


def _infer_clustering_method(column: str) -> str:
    normalized = column.lower()
    if normalized.startswith("leiden") or "leiden" in normalized:
        return "leiden"
    if normalized.startswith("louvain") or "louvain" in normalized:
        return "louvain"
    return "unknown"


def _write_marker_tables(
    uns: Any,
    *,
    markers_dir: Path,
    output_dir: Path,
    artifact_paths: list[Path],
) -> list[dict[str, Any]]:
    if "rank_genes_groups" not in uns:
        return []

    import pandas as pd

    payload = uns["rank_genes_groups"]
    try:
        names = payload["names"]
    except Exception:
        return []

    groups = _rank_groups(names)
    records: list[dict[str, Any]] = []
    metric_keys = [
        "scores",
        "logfoldchanges",
        "pvals",
        "pvals_adj",
    ]
    for group in groups:
        feature_ids = _rank_values_for_group(names, group)
        for rank, feature_id in enumerate(feature_ids):
            record: dict[str, Any] = {
                "group": str(group),
                "rank": int(rank),
                "feature_id": str(feature_id),
            }
            for metric_key in metric_keys:
                if metric_key not in payload:
                    continue
                values = _rank_values_for_group(payload[metric_key], group)
                if rank < len(values):
                    record[metric_key] = _python_scalar(values[rank])
            records.append(record)

    if not records:
        return []

    table = pd.DataFrame(records)
    path = markers_dir / "rank_genes_groups.parquet"
    table.to_parquet(path, index=False)
    artifact_paths.append(path)
    return [
        {
            "artifact_id": "markers/rank_genes_groups",
            "artifact_type": "marker_table",
            "source_path": "uns/rank_genes_groups",
            "storage_ref": str(path.relative_to(output_dir)),
            "format": "long_marker_table_v1",
            "group_column": "group",
            "rank_column": "rank",
            "feature_column": "feature_id",
            "n_rows": int(len(table)),
            "groups": [str(group) for group in groups],
            "metrics": [key for key in metric_keys if key in table.columns],
            "provenance": {
                "operation": "materialize_scanpy_rank_genes_groups",
                "source_key": "rank_genes_groups",
            },
        }
    ]


def _rank_groups(values: Any) -> list[str]:
    dtype_names = getattr(getattr(values, "dtype", None), "names", None)
    if dtype_names:
        return [str(name) for name in dtype_names]
    if hasattr(values, "columns"):
        return [str(column) for column in values.columns]
    return ["group"]


def _rank_values_for_group(values: Any, group: str) -> list[Any]:
    dtype_names = getattr(getattr(values, "dtype", None), "names", None)
    if dtype_names:
        return list(values[group])
    if hasattr(values, "__getitem__") and hasattr(values, "columns") and group in values.columns:
        return list(values[group])
    if hasattr(values, "ndim") and values.ndim == 2:
        return list(values[:, 0])
    return list(values)


def _python_scalar(value: Any) -> Any:
    if hasattr(value, "item"):
        return value.item()
    return value
