"""Export BioFrame analysis layouts back to h5ad."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import pickle
from typing import Any

from bioframe.matrix_store import read_csr_zarr_matrix


@dataclass(frozen=True)
class H5adExportResult:
    output_path: Path
    n_obs: int
    n_vars: int
    layers: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_path": str(self.output_path),
            "n_obs": self.n_obs,
            "n_vars": self.n_vars,
            "layers": list(self.layers),
        }


def export_h5ad_analysis(
    manifest: dict[str, Any],
    *,
    root: Path,
    output_path: Path,
) -> H5adExportResult:
    """Export the materialized h5ad-compatible analysis view.

    This C2-alpha exporter covers the core h5ad contract currently materialized
    by BioFrame: X, layers, obs, var, and categorical order. Objects that were
    only planned in the source map but not physically materialized are not
    reconstructed here.
    """

    lifecycle = manifest.get("lifecycle", {})
    if lifecycle.get("streaming_large_h5ad"):
        return _export_h5ad_streaming(manifest, root=root, output_path=output_path)
    if lifecycle.get("lossless_export") is False:
        limitations = lifecycle.get("lossless_limitations", [])
        detail = "; ".join(str(item) for item in limitations) if limitations else "no detailed limitation recorded"
        raise ValueError(f"manifest is not marked lossless-exportable: {detail}")

    try:
        import anndata as ad
        import pandas as pd
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional h5ad export dependency: {exc.name}") from exc

    layouts = {layout["layout_id"]: layout for layout in manifest.get("physical_layouts", [])}
    obs = _read_indexed_frame(
        root / _required_storage_ref(layouts, "obs_wide_parquet"),
        id_column="obs_id",
        category_contract=manifest.get("category_dictionaries", {}).get("obs", {}).get("columns", {}),
        pd=pd,
    )
    var = _read_indexed_frame(
        root / _required_storage_ref(layouts, "var_wide_parquet"),
        id_column="var_id",
        category_contract=manifest.get("category_dictionaries", {}).get("var", {}).get("columns", {}),
        pd=pd,
    )
    x = _read_csr_matrix(root / _required_storage_ref(layouts, "X_csr_zarr"))
    adata = ad.AnnData(X=x, obs=obs, var=var)

    exported_layers: list[str] = []
    for layer_name, layout in _layer_layouts(manifest).items():
        adata.layers[layer_name] = _read_csr_matrix(root / layout["storage_refs"][0])
        exported_layers.append(layer_name)

    for key, artifact in _embedding_artifacts(manifest).items():
        adata.obsm[key] = _read_embedding(root / artifact["storage_ref"])

    for key, artifact in _feature_embedding_artifacts(manifest).items():
        adata.varm[key] = _read_embedding(root / artifact["storage_ref"])

    for key, artifact in _graph_artifacts(manifest).items():
        adata.obsp[key] = _read_csr_matrix(root / artifact["storage_ref"])

    for key, artifact in _feature_graph_artifacts(manifest).items():
        adata.varp[key] = _read_csr_matrix(root / artifact["storage_ref"])

    raw_artifact = _raw_artifact(manifest)
    if raw_artifact is not None:
        raw_x = _read_csr_matrix(root / raw_artifact["matrix_storage_ref"])
        raw_var = _read_indexed_frame(
            root / raw_artifact["var_storage_ref"],
            id_column="var_id",
            category_contract=_load_category_contract(root / raw_artifact["var_categories_storage_ref"]),
            pd=pd,
        )
        adata.raw = ad.AnnData(X=raw_x, obs=adata.obs.copy(), var=raw_var)

    for key, artifact in _uns_artifacts(manifest).items():
        with (root / artifact["storage_ref"]).open("rb") as handle:
            adata.uns[key] = pickle.load(handle)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    adata.write_h5ad(output_path)
    return H5adExportResult(
        output_path=output_path,
        n_obs=int(adata.n_obs),
        n_vars=int(adata.n_vars),
        layers=tuple(sorted(exported_layers)),
    )


def _export_h5ad_streaming(
    manifest: dict[str, Any],
    *,
    root: Path,
    output_path: Path,
) -> H5adExportResult:
    """Write a large h5ad without constructing an in-memory AnnData object."""

    try:
        import h5py
        import pandas as pd
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional streaming h5ad export dependency: {exc.name}") from exc

    layouts = {layout["layout_id"]: layout for layout in manifest.get("physical_layouts", [])}
    obs = _read_indexed_frame(
        root / _required_storage_ref(layouts, "obs_wide_parquet"),
        id_column="obs_id",
        category_contract=manifest.get("category_dictionaries", {}).get("obs", {}).get("columns", {}),
        pd=pd,
    )
    var = _read_indexed_frame(
        root / _required_storage_ref(layouts, "var_wide_parquet"),
        id_column="var_id",
        category_contract=manifest.get("category_dictionaries", {}).get("var", {}).get("columns", {}),
        pd=pd,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(output_path, "w") as handle:
        handle.attrs["encoding-type"] = "anndata"
        handle.attrs["encoding-version"] = "0.1.0"
        _write_csr_zarr_to_h5ad_group(root / _required_storage_ref(layouts, "X_csr_zarr"), handle, "X")
        _write_dataframe_group(handle, "obs", obs)
        _write_dataframe_group(handle, "var", var)
        _write_mapping_group(handle, "layers")
        _write_mapping_group(handle, "obsp")
        _write_mapping_group(handle, "varp")
        _write_mapping_group(handle, "obsm")
        for key, artifact in _embedding_artifacts(manifest).items():
            _write_array_dataset(handle["obsm"], key, _read_embedding(root / artifact["storage_ref"]))
        _write_mapping_group(handle, "varm")
        for key, artifact in _feature_embedding_artifacts(manifest).items():
            _write_array_dataset(handle["varm"], key, _read_embedding(root / artifact["storage_ref"]))
        _write_mapping_group(handle, "uns")
        for key, artifact in _uns_artifacts(manifest).items():
            with (root / artifact["storage_ref"]).open("rb") as payload:
                _write_uns_value(handle["uns"], key, pickle.load(payload))
        raw_artifact = _raw_artifact(manifest)
        if raw_artifact is not None:
            raw_group = handle.create_group("raw")
            raw_group.attrs["encoding-type"] = "raw"
            raw_group.attrs["encoding-version"] = "0.1.0"
            _write_csr_zarr_to_h5ad_group(root / raw_artifact["matrix_storage_ref"], raw_group, "X")
            raw_var = _read_indexed_frame(
                root / raw_artifact["var_storage_ref"],
                id_column="var_id",
                category_contract=_load_category_contract(root / raw_artifact["var_categories_storage_ref"]),
                pd=pd,
            )
            _write_dataframe_group(raw_group, "var", raw_var)
            _write_mapping_group(raw_group, "varm")
    return H5adExportResult(
        output_path=output_path,
        n_obs=int(obs.shape[0]),
        n_vars=int(var.shape[0]),
        layers=tuple(sorted(_layer_layouts(manifest))),
    )


def _read_indexed_frame(
    path: Path,
    *,
    id_column: str,
    category_contract: dict[str, Any],
    pd: Any,
) -> Any:
    frame = pd.read_parquet(path)
    if "__bioframe_order" in frame.columns:
        frame = frame.sort_values("__bioframe_order", kind="mergesort")
        frame = frame.drop(columns=["__bioframe_order"])
    if id_column not in frame.columns:
        raise ValueError(f"{path} missing required id column {id_column!r}")
    frame = frame.set_index(id_column)
    frame.index.name = None
    for column, contract in category_contract.items():
        if column not in frame.columns:
            continue
        dtype = pd.CategoricalDtype(
            categories=list(contract.get("categories", [])),
            ordered=bool(contract.get("ordered", False)),
        )
        frame[column] = frame[column].astype(dtype)
    return frame


def _read_csr_matrix(path: Path) -> Any:
    return read_csr_zarr_matrix(path)


def _read_embedding(path: Path) -> Any:
    import numpy as np

    return np.load(path)


def _write_csr_zarr_to_h5ad_group(source_path: Path, parent: Any, key: str, *, chunk_nnz: int = 1_000_000) -> None:
    import numpy as np
    import zarr

    source = zarr.open_group(str(source_path), mode="r")
    target = parent.create_group(key)
    target.attrs["encoding-type"] = "csr_matrix"
    target.attrs["encoding-version"] = "0.1.0"
    target.attrs["shape"] = np.asarray(source.attrs["shape"], dtype=np.int64)
    nnz = int(source.attrs["nnz"])
    for name in ("data", "indices", "indptr"):
        array = source[name]
        chunks = (min(max(1, int(chunk_nnz)), max(1, int(array.shape[0]))),)
        dataset = target.create_dataset(
            name,
            shape=array.shape,
            dtype=array.dtype,
            chunks=chunks,
            compression="gzip",
            compression_opts=4,
            shuffle=True,
        )
        dataset.attrs["encoding-type"] = "array"
        dataset.attrs["encoding-version"] = "0.2.0"
        step = int(chunk_nnz) if name != "indptr" else min(max(1, int(chunk_nnz)), max(1, int(array.shape[0])))
        for start in range(0, int(array.shape[0]), step):
            stop = min(int(array.shape[0]), start + step)
            dataset[start:stop] = array[start:stop]
    if int(target["data"].shape[0]) != nnz:
        raise ValueError(f"exported sparse group {key!r} has inconsistent nnz")


def _write_mapping_group(parent: Any, key: str) -> Any:
    group = parent.create_group(key)
    group.attrs["encoding-type"] = "dict"
    group.attrs["encoding-version"] = "0.1.0"
    return group


def _write_dataframe_group(parent: Any, key: str, frame: Any) -> None:
    import numpy as np
    import pandas as pd

    group = parent.create_group(key)
    group.attrs["encoding-type"] = "dataframe"
    group.attrs["encoding-version"] = "0.2.0"
    group.attrs["_index"] = "_index"
    columns = [str(column) for column in frame.columns]
    group.attrs["column-order"] = np.asarray(columns, dtype=_string_dtype())
    _write_string_array(group, "_index", [str(value) for value in frame.index])
    for column in columns:
        values = frame[column]
        if isinstance(values.dtype, pd.CategoricalDtype) or str(values.dtype).startswith("category"):
            _write_categorical_group(group, column, values)
        elif str(values.dtype) == "object" or str(values.dtype).startswith("string"):
            _write_string_array(group, column, [None if _is_missing(value) else str(value) for value in values])
        else:
            _write_array_dataset(group, column, values.to_numpy())


def _write_categorical_group(parent: Any, key: str, values: Any) -> None:
    group = parent.create_group(key)
    group.attrs["encoding-type"] = "categorical"
    group.attrs["encoding-version"] = "0.2.0"
    group.attrs["ordered"] = bool(values.cat.ordered)
    categories = values.cat.categories
    if str(categories.dtype) == "object" or str(categories.dtype).startswith("string"):
        _write_string_array(group, "categories", [str(value) for value in categories])
    else:
        _write_array_dataset(group, "categories", categories.to_numpy())
    codes = values.cat.codes.to_numpy()
    dataset = group.create_dataset("codes", data=codes, compression="gzip", compression_opts=4, shuffle=True)
    dataset.attrs["encoding-type"] = "array"
    dataset.attrs["encoding-version"] = "0.2.0"


def _write_string_array(parent: Any, key: str, values: Any) -> None:
    dataset = parent.create_dataset(key, data=_string_values(values), dtype=_string_dtype())
    dataset.attrs["encoding-type"] = "string-array"
    dataset.attrs["encoding-version"] = "0.2.0"


def _write_array_dataset(parent: Any, key: str, values: Any) -> None:
    import numpy as np

    array = np.asarray(values)
    if array.dtype.kind in {"U", "S", "O"}:
        _write_string_array(parent, key, [None if _is_missing(value) else str(value) for value in array])
        return
    dataset = parent.create_dataset(key, data=array, compression="gzip", compression_opts=4, shuffle=True)
    dataset.attrs["encoding-type"] = "array"
    dataset.attrs["encoding-version"] = "0.2.0"


def _write_uns_value(parent: Any, key: str, value: Any) -> None:
    import numpy as np

    if isinstance(value, dict):
        group = _write_mapping_group(parent, key)
        for subkey, subvalue in value.items():
            _write_uns_value(group, str(subkey), subvalue)
        return
    if isinstance(value, str):
        dataset = parent.create_dataset(key, data=value, dtype=_string_dtype())
        dataset.attrs["encoding-type"] = "string"
        dataset.attrs["encoding-version"] = "0.2.0"
        return
    if isinstance(value, (bool, int, float, np.bool_, np.integer, np.floating)):
        dataset = parent.create_dataset(key, data=value)
        dataset.attrs["encoding-type"] = "numeric-scalar"
        dataset.attrs["encoding-version"] = "0.2.0"
        return
    _write_array_dataset(parent, key, value)


def _string_dtype() -> Any:
    import h5py

    return h5py.string_dtype(encoding="utf-8")


def _string_values(values: Any) -> list[str]:
    return ["" if value is None else str(value) for value in values]


def _is_missing(value: Any) -> bool:
    return value is None or value != value


def _load_category_contract(path: Path) -> dict[str, Any]:
    import json

    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _required_storage_ref(layouts: dict[str, Any], layout_id: str) -> str:
    layout = layouts.get(layout_id)
    if layout is None:
        raise ValueError(f"missing required layout {layout_id!r}")
    refs = layout.get("storage_refs", [])
    if not refs:
        raise ValueError(f"layout {layout_id!r} has no storage_refs")
    return str(refs[0])


def _layer_layouts(manifest: dict[str, Any]) -> dict[str, Any]:
    by_layout_id = {layout["layout_id"]: layout for layout in manifest.get("physical_layouts", [])}
    layers: dict[str, Any] = {}
    for entry in manifest.get("source_maps", []):
        source_path = str(entry.get("source_path", ""))
        if not source_path.startswith("layers/"):
            continue
        layer_name = source_path.split("/", 1)[1]
        layout_id = f"layer_{_safe_name(layer_name)}_csr_zarr"
        layout = by_layout_id.get(layout_id)
        if layout is not None:
            layers[layer_name] = layout
    return layers


def _embedding_artifacts(manifest: dict[str, Any]) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    for artifact in manifest.get("analysis_artifacts", []):
        if artifact.get("artifact_type") != "embedding":
            continue
        source_path = str(artifact.get("source_path", ""))
        key = source_path.split("/", 1)[1] if source_path.startswith("obsm/") else str(artifact["artifact_id"])
        artifacts[key] = artifact
    return artifacts


def _graph_artifacts(manifest: dict[str, Any]) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    for artifact in manifest.get("analysis_artifacts", []):
        if artifact.get("artifact_type") != "graph":
            continue
        source_path = str(artifact.get("source_path", ""))
        key = source_path.split("/", 1)[1] if source_path.startswith("obsp/") else str(artifact["artifact_id"])
        artifacts[key] = artifact
    return artifacts


def _feature_embedding_artifacts(manifest: dict[str, Any]) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    for artifact in manifest.get("analysis_artifacts", []):
        if artifact.get("artifact_type") != "feature_embedding":
            continue
        source_path = str(artifact.get("source_path", ""))
        key = source_path.split("/", 1)[1] if source_path.startswith("varm/") else str(artifact["artifact_id"])
        artifacts[key] = artifact
    return artifacts


def _feature_graph_artifacts(manifest: dict[str, Any]) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    for artifact in manifest.get("analysis_artifacts", []):
        if artifact.get("artifact_type") != "feature_graph":
            continue
        source_path = str(artifact.get("source_path", ""))
        key = source_path.split("/", 1)[1] if source_path.startswith("varp/") else str(artifact["artifact_id"])
        artifacts[key] = artifact
    return artifacts


def _uns_artifacts(manifest: dict[str, Any]) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    for artifact in manifest.get("analysis_artifacts", []):
        if artifact.get("artifact_type") != "uns_payload":
            continue
        source_path = str(artifact.get("source_path", ""))
        key = source_path.split("/", 1)[1] if source_path.startswith("uns/") else str(artifact["artifact_id"])
        artifacts[key] = artifact
    return artifacts


def _raw_artifact(manifest: dict[str, Any]) -> dict[str, Any] | None:
    for artifact in manifest.get("analysis_artifacts", []):
        if artifact.get("artifact_type") == "raw_matrix_view":
            return artifact
    return None


def _safe_name(value: str) -> str:
    return "".join(char if char.isalnum() or char in ("-", "_") else "_" for char in value)
