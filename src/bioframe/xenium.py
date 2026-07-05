"""10x Xenium local bundle import helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class XeniumConversionResult:
    xenium_dir: Path
    output_h5ad: Path
    matrix_path: Path
    cells_path: Path
    n_obs: int
    n_vars: int
    spatial_key: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "xenium_dir": str(self.xenium_dir),
            "output_h5ad": str(self.output_h5ad),
            "matrix_path": str(self.matrix_path),
            "cells_path": str(self.cells_path),
            "n_obs": self.n_obs,
            "n_vars": self.n_vars,
            "spatial_key": self.spatial_key,
        }


def xenium_to_h5ad(
    xenium_dir: Path,
    output_h5ad: Path,
    *,
    matrix_path: Path | None = None,
    cells_path: Path | None = None,
    dataset_id: str | None = None,
    compression: str | None = "gzip",
) -> XeniumConversionResult:
    """Convert a local 10x Xenium output directory into an h5ad file.

    The importer intentionally targets the common 10x local-output contract:
    a Cell Ranger-style ``cell_feature_matrix.h5`` plus ``cells.parquet`` or
    ``cells.csv.gz``. It keeps all cell metadata columns and maps centroid
    coordinates into ``obsm["spatial"]`` when available.
    """

    try:
        import anndata as ad
        import h5py
        import numpy as np
        import pandas as pd
        from scipy import sparse
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional Xenium import dependency: {exc.name}") from exc

    xenium_dir = Path(xenium_dir)
    if not xenium_dir.exists():
        raise FileNotFoundError(f"Xenium directory does not exist: {xenium_dir}")

    matrix_path = Path(matrix_path) if matrix_path is not None else _find_xenium_matrix(xenium_dir)
    cells_path = Path(cells_path) if cells_path is not None else _find_xenium_cells_table(xenium_dir)

    matrix, var, barcodes = _read_10x_feature_matrix_h5(matrix_path, h5py=h5py, sparse=sparse, np=np, pd=pd)
    cells = _read_cells_table(cells_path, pd=pd)
    obs = _align_cells_to_barcodes(cells, barcodes)
    spatial_key = _attach_spatial(obs, np=np)

    adata = ad.AnnData(X=matrix, obs=obs, var=var)
    if spatial_key is not None:
        adata.obsm["spatial"] = obs[[spatial_key, _paired_spatial_key(spatial_key)]].to_numpy(dtype="float64")
        adata.obs = adata.obs.drop(columns=[spatial_key, _paired_spatial_key(spatial_key)])
    adata.uns["bioframe_xenium_import"] = {
        "dataset_id": dataset_id or xenium_dir.name,
        "source_format": "10x_xenium_output_bundle",
        "matrix_path": str(matrix_path),
        "cells_path": str(cells_path),
    }

    output_h5ad.parent.mkdir(parents=True, exist_ok=True)
    adata.write_h5ad(output_h5ad, compression=compression)
    return XeniumConversionResult(
        xenium_dir=xenium_dir,
        output_h5ad=Path(output_h5ad),
        matrix_path=matrix_path,
        cells_path=cells_path,
        n_obs=int(adata.n_obs),
        n_vars=int(adata.n_vars),
        spatial_key="spatial" if spatial_key is not None else None,
    )


def _find_xenium_matrix(root: Path) -> Path:
    candidates = (
        root / "cell_feature_matrix.h5",
        root / "outs" / "cell_feature_matrix.h5",
        root / "filtered_feature_bc_matrix.h5",
        root / "outs" / "filtered_feature_bc_matrix.h5",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    matches = sorted(root.rglob("cell_feature_matrix.h5"))
    if matches:
        return matches[0]
    raise FileNotFoundError(f"could not find cell_feature_matrix.h5 under {root}")


def _find_xenium_cells_table(root: Path) -> Path:
    candidates = (
        root / "cells.parquet",
        root / "outs" / "cells.parquet",
        root / "cells.csv.gz",
        root / "outs" / "cells.csv.gz",
        root / "cells.csv",
        root / "outs" / "cells.csv",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    for pattern in ("cells.parquet", "cells.csv.gz", "cells.csv"):
        matches = sorted(root.rglob(pattern))
        if matches:
            return matches[0]
    raise FileNotFoundError(f"could not find cells.parquet/csv under {root}")


def _read_10x_feature_matrix_h5(path: Path, *, h5py: Any, sparse: Any, np: Any, pd: Any) -> tuple[Any, Any, list[str]]:
    with h5py.File(path, "r") as handle:
        group = handle["matrix"]
        data = group["data"][:]
        indices = group["indices"][:]
        indptr = group["indptr"][:]
        shape = tuple(int(value) for value in group["shape"][:])
        barcodes = [_decode(value) for value in group["barcodes"][:]]
        features = group["features"]
        feature_ids = [_decode(value) for value in features["id"][:]]
        feature_names = [_decode(value) for value in features["name"][:]]
        feature_types = [_decode(value) for value in features["feature_type"][:]] if "feature_type" in features else []
        genomes = [_decode(value) for value in features["genome"][:]] if "genome" in features else []

    matrix = sparse.csc_matrix((data, indices, indptr), shape=shape).T.tocsr()
    var = pd.DataFrame(index=pd.Index(feature_names))
    var["feature_id"] = feature_ids
    if feature_types:
        var["feature_type"] = feature_types
    if genomes:
        var["genome"] = genomes
    var.index = _deduplicate_index(var.index, pd=pd)
    var.index.name = None
    if len(barcodes) != matrix.shape[0]:
        raise ValueError(
            f"barcode count {len(barcodes)} does not match matrix rows {matrix.shape[0]} after transpose"
        )
    return matrix.astype(np.float32, copy=False), var, barcodes


def _read_cells_table(path: Path, *, pd: Any) -> Any:
    suffixes = "".join(path.suffixes)
    if suffixes.endswith(".parquet"):
        return pd.read_parquet(path)
    if suffixes.endswith(".csv.gz") or suffixes.endswith(".csv"):
        return pd.read_csv(path)
    raise ValueError(f"unsupported cells table format: {path}")


def _align_cells_to_barcodes(cells: Any, barcodes: list[str]) -> Any:
    id_column = _first_present(cells.columns, ("cell_id", "barcode", "cell", "id"))
    if id_column is None:
        raise ValueError("Xenium cells table must contain a cell_id/barcode/cell/id column")
    indexed = cells.copy()
    indexed[id_column] = indexed[id_column].astype(str)
    indexed = indexed.drop_duplicates(subset=[id_column], keep="first").set_index(id_column, drop=True)
    missing = [barcode for barcode in barcodes[:1000] if barcode not in indexed.index]
    if missing:
        raise ValueError(f"cells table is missing matrix barcodes; first missing id: {missing[0]}")
    obs = indexed.reindex(barcodes)
    obs.index.name = None
    return obs


def _attach_spatial(obs: Any, *, np: Any) -> str | None:
    pairs = (
        ("x_centroid", "y_centroid"),
        ("x_centroid_um", "y_centroid_um"),
        ("x", "y"),
        ("x_location", "y_location"),
    )
    for x_key, y_key in pairs:
        if x_key in obs.columns and y_key in obs.columns:
            obs[x_key] = obs[x_key].astype(np.float64)
            obs[y_key] = obs[y_key].astype(np.float64)
            return x_key
    return None


def _paired_spatial_key(x_key: str) -> str:
    return {
        "x_centroid": "y_centroid",
        "x_centroid_um": "y_centroid_um",
        "x": "y",
        "x_location": "y_location",
    }[x_key]


def _first_present(columns: Any, candidates: tuple[str, ...]) -> str | None:
    available = {str(column) for column in columns}
    for candidate in candidates:
        if candidate in available:
            return candidate
    return None


def _deduplicate_index(index: Any, *, pd: Any) -> Any:
    counts: dict[str, int] = {}
    values = []
    for raw_value in index.astype(str):
        count = counts.get(raw_value, 0)
        counts[raw_value] = count + 1
        values.append(raw_value if count == 0 else f"{raw_value}-{count}")
    return pd.Index(values, name=index.name)


def _decode(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)
