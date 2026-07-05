"""Lifecycle operations for BioFrame physical profiles."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bioframe.manifest import validate_manifest
from bioframe.materialize import _safe_name, _write_hierarchical_metadata, _write_indexed_frame, _write_point_lookup_sqlite
from bioframe.matrix_store import (
    read_csr_zarr_matrix,
    read_matrix_zarr_attrs,
    write_csc_zarr,
    write_csc_zarr_from_csr_zarr,
    write_h5ad_csr_zarr,
)
from bioframe.training_shards import write_rna_training_shards


ANALYSIS_DERIVED_LAYOUT_IDS = {
    "obs_point_lookup_sqlite",
    "metadata_hierarchy_parquet",
    "X_csc_zarr",
}
MAX_IN_MEMORY_CSC_DERIVATION_NNZ = 100_000_000


@dataclass(frozen=True)
class LifecycleResult:
    manifest_path: Path
    action: str
    profile: str | None
    changed_layouts: tuple[str, ...]
    removed_refs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_path": str(self.manifest_path),
            "action": self.action,
            "profile": self.profile,
            "changed_layouts": list(self.changed_layouts),
            "removed_refs": list(self.removed_refs),
        }


def optimize_profile(
    manifest_path: Path,
    *,
    profile: str,
    row_group_size: int = 50_000,
    metadata_index: str = "point",
    shard_size: int = 8192,
    length_binning: bool = True,
    n_length_bins: int = 8,
    preload_nnz_limit: int = 100_000_000,
    metadata_columns: tuple[str, ...] = (),
    split_columns: tuple[str, ...] = (),
    val_fraction: float = 0.0,
    test_fraction: float = 0.0,
    split_seed: int = 1,
) -> LifecycleResult:
    """Materialize optional derived layouts for a BioFrame dataset."""

    manifest = _read_manifest(manifest_path)
    root = manifest_path.parent
    before = _layout_ids(manifest)

    if profile == "analysis":
        manifest = _derive_analysis_profile(
            manifest,
            root=root,
            row_group_size=row_group_size,
            metadata_index=metadata_index,
        )
        _mark_profile_available(manifest, "analysis")
        _write_manifest(manifest_path, manifest)
    elif profile == "training":
        output_dir = root / "training_shards"
        result = write_rna_training_shards(
            manifest,
            analysis_root=root,
            output_dir=output_dir,
            shard_size=shard_size,
            length_binning=length_binning,
            n_length_bins=n_length_bins,
            preload_nnz_limit=preload_nnz_limit,
            metadata_columns=metadata_columns,
            split_columns=split_columns,
            val_fraction=val_fraction,
            test_fraction=test_fraction,
            split_seed=split_seed,
        )
        manifest = _upsert_layout(
            manifest,
            {
                "layout_id": "training_shards_rna_sparse_tokens",
                "layout_type": "training_shards",
                "logical_inputs": ["rna", "obs"],
                "storage_refs": [str(result.manifest_path.relative_to(root))],
                "profile": "training",
                "derived": True,
                "training_format": "rna_sparse_tokens_v1",
                "valid_for_workloads": ["training_shard_read", "storage_amplification"],
            },
        )
        _mark_profile_available(manifest, "training")
        _write_manifest(manifest_path, manifest)
    else:
        raise ValueError(f"unknown optimization profile: {profile}")

    after = _layout_ids(_read_manifest(manifest_path))
    return LifecycleResult(
        manifest_path=manifest_path,
        action="optimize",
        profile=profile,
        changed_layouts=tuple(sorted(after - before)),
    )


def _derive_analysis_profile(
    manifest: dict[str, Any],
    *,
    root: Path,
    row_group_size: int,
    metadata_index: str,
) -> dict[str, Any]:
    """Build analysis accelerators from the existing lossless BioFrame core."""

    try:
        import pandas as pd
        import numpy as np
        from scipy import sparse
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional analysis optimization dependency: {exc.name}") from exc

    tables_dir = root / "tables"
    matrices_dir = root / "matrices"
    tables_dir.mkdir(exist_ok=True)
    matrices_dir.mkdir(exist_ok=True)

    layouts = {str(layout["layout_id"]): layout for layout in manifest.get("physical_layouts", [])}
    obs_layout = layouts.get("obs_wide_parquet")
    x_layout = layouts.get("X_csr_zarr")
    if obs_layout is None:
        raise ValueError("analysis optimization requires obs_wide_parquet")
    if x_layout is None:
        raise ValueError("analysis optimization requires X_csr_zarr")

    obs = _read_obs_frame(root / str(obs_layout["storage_refs"][0]), pd=pd)
    obs_lookup_path = tables_dir / "obs_point_lookup.sqlite"
    _write_point_lookup_sqlite(obs, obs_lookup_path, index_name="obs_id", mode=metadata_index)

    donors_path = tables_dir / "donors.parquet"
    samples_path = tables_dir / "samples.parquet"
    batches_path = tables_dir / "batches.parquet"
    relationships_path = tables_dir / "metadata_relationships.parquet"
    hierarchy_paths = _write_hierarchical_metadata(
        obs,
        donors_path=donors_path,
        samples_path=samples_path,
        batches_path=batches_path,
        relationships_path=relationships_path,
        row_group_size=row_group_size,
    )
    _materialize_streaming_raw_if_available(
        manifest,
        root=root,
        tables_dir=tables_dir,
        matrices_dir=matrices_dir,
        row_group_size=row_group_size,
    )

    x_csr_path = root / str(x_layout["storage_refs"][0])
    x_csc_path = matrices_dir / "X.csc.zarr"
    x_attrs = read_matrix_zarr_attrs(x_csr_path)
    existing_x_csc = layouts.get("X_csc_zarr")
    x_csc_exists = existing_x_csc is not None and _layout_storage_exists(root, existing_x_csc)
    stream_x_csc = int(x_attrs.get("nnz", 0)) > MAX_IN_MEMORY_CSC_DERIVATION_NNZ
    if not x_csc_exists:
        if stream_x_csc:
            write_csc_zarr_from_csr_zarr(
                x_csr_path,
                x_csc_path,
                temp_dir=root / "tmp" / "csc_X",
            )
        else:
            write_csc_zarr(read_csr_zarr_matrix(x_csr_path), x_csc_path, sparse=sparse, np=np)

    manifest = _upsert_layout(
        manifest,
        {
            "layout_id": "obs_point_lookup_sqlite",
            "layout_type": "metadata_point_index",
            "logical_inputs": ["obs"],
            "storage_refs": [str(obs_lookup_path.relative_to(root))],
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
    )
    manifest = _upsert_layout(
        manifest,
        {
            "layout_id": "metadata_hierarchy_parquet",
            "layout_type": "hierarchical_metadata",
            "logical_inputs": ["obs"],
            "storage_refs": [str(path.relative_to(root)) for path in hierarchy_paths],
            "entity_levels": ["donor", "sample", "batch", "cell"],
            "relationship_table": str(relationships_path.relative_to(root)),
            "profile": "analysis",
            "derived": True,
            "valid_for_workloads": ["metadata_filter", "storage_amplification"],
        },
    )
    manifest = _upsert_layout(
        manifest,
        {
            "layout_id": "X_csc_zarr",
            "layout_type": "analysis_matrix",
            "logical_inputs": ["rna"],
            "storage_refs": [str(x_csc_path.relative_to(root))],
            "matrix_format": "csc_zarr_v2",
            "immutable": True,
            "layout_version": "1",
            "chunk_policy": read_matrix_zarr_attrs(x_csc_path).get("chunk_policy"),
            "profile": "analysis",
            "derived": True,
            "derivation_engine": "streaming_csr_to_csc_v1" if stream_x_csc else "scipy_in_memory",
            "valid_for_workloads": ["matrix_feature_slice", "storage_amplification"],
        },
    )
    _remove_lossless_limitation(manifest, "CSC feature-major companion layout is deferred to a separate optimization step")

    for layer_name, layer_layout in _csr_layer_layouts(manifest).items():
        if layer_name != "counts":
            continue
        layer_csr_path = root / str(layer_layout["storage_refs"][0])
        layer_attrs = read_matrix_zarr_attrs(layer_csr_path)
        layer_key = _safe_name(layer_name)
        layer_csc_path = matrices_dir / f"layer_{layer_key}.csc.zarr"
        existing_layer_csc = layouts.get(f"layer_{layer_key}_csc_zarr")
        if existing_layer_csc is not None and _layout_storage_exists(root, existing_layer_csc):
            continue
        stream_layer_csc = int(layer_attrs.get("nnz", 0)) > MAX_IN_MEMORY_CSC_DERIVATION_NNZ
        if stream_layer_csc:
            write_csc_zarr_from_csr_zarr(
                layer_csr_path,
                layer_csc_path,
                temp_dir=root / "tmp" / f"csc_layer_{layer_key}",
            )
        else:
            write_csc_zarr(read_csr_zarr_matrix(layer_csr_path), layer_csc_path, sparse=sparse, np=np)
        manifest = _upsert_layout(
            manifest,
            {
                "layout_id": f"layer_{layer_key}_csc_zarr",
                "layout_type": "analysis_matrix",
                "logical_inputs": ["rna"],
                "storage_refs": [str(layer_csc_path.relative_to(root))],
                "matrix_format": "csc_zarr_v2",
                "immutable": True,
                "layout_version": "1",
                "chunk_policy": read_matrix_zarr_attrs(layer_csc_path).get("chunk_policy"),
                "profile": "analysis",
                "derived": True,
                "derivation_engine": "streaming_csr_to_csc_v1" if stream_layer_csc else "scipy_in_memory",
                "valid_for_workloads": ["matrix_feature_slice", "storage_amplification"],
            },
        )

    for entity_type, id_column, path in (
        ("donor", "donor_id", donors_path),
        ("sample", "sample_id", samples_path),
        ("batch", "batch_id", batches_path),
    ):
        if path.exists():
            _upsert_entity_catalog(
                manifest,
                {
                    "entity_type": entity_type,
                    "id_column": id_column,
                    "storage_ref": str(path.relative_to(root)),
                },
            )

    manifest["metadata_model"] = {
        "canonical": "hierarchical_metadata",
        "analysis_view": "obs_wide_parquet",
        "levels": ["donor", "sample", "batch", "cell"],
        "relationship_layout": "metadata_hierarchy_parquet",
    }
    return manifest


def evict_layouts(
    manifest_path: Path,
    *,
    profile: str | None = None,
    layout_ids: tuple[str, ...] = (),
) -> LifecycleResult:
    """Remove derived physical layouts while preserving lossless core data."""

    manifest = _read_manifest(manifest_path)
    if not profile and not layout_ids:
        raise ValueError("evict requires either profile or layout_ids")

    targets = set(layout_ids)
    if profile == "analysis":
        targets.update(ANALYSIS_DERIVED_LAYOUT_IDS)
        targets.update(
            str(layout["layout_id"])
            for layout in manifest.get("physical_layouts", [])
            if str(layout.get("layout_id", "")).endswith("_csc_zarr")
        )
    elif profile == "training":
        targets.update(
            str(layout["layout_id"])
            for layout in manifest.get("physical_layouts", [])
            if layout.get("profile") == "training" or layout.get("layout_type") == "training_shards"
        )
    elif profile is not None:
        raise ValueError(f"unknown evict profile: {profile}")

    removed_refs: list[str] = []
    removal_refs: list[str] = []
    kept_layouts: list[dict[str, Any]] = []
    removed_layouts: list[str] = []
    for layout in manifest.get("physical_layouts", []):
        layout_id = str(layout.get("layout_id"))
        if layout_id not in targets:
            kept_layouts.append(layout)
            continue
        is_profile_derived = profile == "analysis" and layout_id.endswith("_csc_zarr")
        if not layout.get("derived", False) and not is_profile_derived and profile is not None:
            kept_layouts.append(layout)
            continue
        removed_layouts.append(layout_id)
        for ref in layout.get("storage_refs", []):
            removed_refs.append(str(ref))
            removal_refs.append(_eviction_ref(layout, str(ref)))

    root = manifest_path.parent
    for ref in sorted(set(removal_refs)):
        _remove_ref(root / ref)

    manifest["physical_layouts"] = kept_layouts
    if profile:
        lifecycle = manifest.setdefault("lifecycle", {})
        available = [item for item in lifecycle.get("available_profiles", []) if item != profile]
        if "minimal" not in available:
            available.insert(0, "minimal")
        lifecycle["available_profiles"] = available
        lifecycle["active_profile"] = "minimal" if profile == "analysis" else lifecycle.get("active_profile", "minimal")
    if profile == "analysis":
        manifest["metadata_model"] = {
            **manifest.get("metadata_model", {}),
            "canonical": "wide_metadata",
            "levels": ["cell"],
            "relationship_layout": None,
        }

    _write_manifest(manifest_path, manifest)
    return LifecycleResult(
        manifest_path=manifest_path,
        action="evict",
        profile=profile,
        changed_layouts=tuple(sorted(removed_layouts)),
        removed_refs=tuple(sorted(set(removed_refs))),
    )


def _read_manifest(path: Path) -> dict[str, Any]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    validate_manifest(manifest)
    return manifest


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    validate_manifest(manifest)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")


def _layout_ids(manifest: dict[str, Any]) -> set[str]:
    return {str(layout["layout_id"]) for layout in manifest.get("physical_layouts", [])}


def _layout_storage_exists(root: Path, layout: dict[str, Any]) -> bool:
    refs = layout.get("storage_refs", [])
    return bool(refs) and all((root / str(ref)).exists() for ref in refs)


def _eviction_ref(layout: dict[str, Any], ref: str) -> str:
    if layout.get("layout_type") == "training_shards":
        path = Path(ref)
        if path.name == "manifest.json" and path.parent != Path("."):
            return str(path.parent)
    return ref


def _upsert_layout(manifest: dict[str, Any], new_layout: dict[str, Any]) -> dict[str, Any]:
    layout_id = str(new_layout["layout_id"])
    manifest["physical_layouts"] = [
        layout for layout in manifest.get("physical_layouts", []) if layout.get("layout_id") != layout_id
    ]
    manifest["physical_layouts"].append(new_layout)
    return manifest


def _defer_layout(
    manifest: dict[str, Any],
    *,
    layout_id: str,
    reason: str,
    nnz: int,
    limit: int,
) -> None:
    deferred = [
        item for item in manifest.get("deferred_layouts", []) if item.get("layout_id") != layout_id
    ]
    deferred.append(
        {
            "layout_id": layout_id,
            "reason": reason,
            "nnz": int(nnz),
            "limit": int(limit),
            "required_planner": "streaming_or_external_memory_csc_builder",
        }
    )
    manifest["deferred_layouts"] = deferred


def _materialize_streaming_raw_if_available(
    manifest: dict[str, Any],
    *,
    root: Path,
    tables_dir: Path,
    matrices_dir: Path,
    row_group_size: int,
) -> None:
    if not manifest.get("lifecycle", {}).get("streaming_large_h5ad"):
        return
    raw_artifact = next(
        (
            artifact
            for artifact in manifest.get("analysis_artifacts", [])
            if artifact.get("artifact_type") == "raw_matrix_view"
        ),
        None,
    )
    if raw_artifact is not None:
        _upsert_raw_layout_from_artifact(manifest, raw_artifact, root=root)
        _remove_lossless_limitation(
            manifest,
            "streaming h5ad export for large X/raw payloads is not implemented yet",
        )
        return
    source_path = _source_h5ad_path(manifest, root=root)
    if not _h5ad_sparse_group_exists(source_path, "raw/X"):
        return
    try:
        import anndata as ad
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional raw streaming dependency: {exc.name}") from exc

    raw_x_path = matrices_dir / "raw_X.csr.zarr"
    raw_var_path = tables_dir / "raw_var.parquet"
    raw_var_categories_path = tables_dir / "raw_var_categories.json"
    backed = ad.read_h5ad(source_path, backed="r")
    if backed.raw is None:
        return
    write_h5ad_csr_zarr(source_path, raw_x_path, matrix_key="raw/X")
    _write_indexed_frame(
        backed.raw.var,
        raw_var_path,
        index_name="var_id",
        categories_path=raw_var_categories_path,
        row_group_size=row_group_size,
    )
    raw_artifact = {
            "artifact_id": "raw",
            "artifact_type": "raw_matrix_view",
            "source_path": "raw",
            "matrix_storage_ref": str(raw_x_path.relative_to(root)),
            "var_storage_ref": str(raw_var_path.relative_to(root)),
            "var_categories_storage_ref": str(raw_var_categories_path.relative_to(root)),
            "format": "raw_csr_zarr_v2",
            "n_obs": int(backed.raw.n_obs),
            "n_vars": int(backed.raw.n_vars),
            "provenance": {
                "operation": "materialize_raw_view_streaming",
            },
        }
    _upsert_artifact(manifest, raw_artifact)
    _upsert_raw_layout_from_artifact(manifest, raw_artifact, root=root)
    _remove_lossless_limitation(
        manifest,
        "raw/layers/graph payloads are not materialized by the streaming large-h5ad path yet",
    )
    _remove_lossless_limitation(
        manifest,
        "streaming h5ad export for large X/raw payloads is not implemented yet",
    )


def _upsert_raw_layout_from_artifact(manifest: dict[str, Any], artifact: dict[str, Any], *, root: Path) -> None:
    matrix_ref = artifact.get("matrix_storage_ref")
    var_ref = artifact.get("var_storage_ref")
    categories_ref = artifact.get("var_categories_storage_ref")
    if not matrix_ref or not var_ref or not categories_ref:
        return
    raw_x_path = root / str(matrix_ref)
    chunk_policy = None
    if raw_x_path.exists():
        chunk_policy = read_matrix_zarr_attrs(raw_x_path).get("chunk_policy")
    _upsert_layout(
        manifest,
        {
            "layout_id": "raw_X_csr_zarr",
            "layout_type": "raw_matrix",
            "logical_inputs": ["raw/rna"],
            "storage_refs": [str(matrix_ref), str(var_ref), str(categories_ref)],
            "matrix_format": "csr_zarr_v2",
            "immutable": True,
            "layout_version": "1",
            "chunk_policy": chunk_policy,
            "profile": "minimal",
            "valid_for_workloads": [
                "import_roundtrip",
                "matrix_cell_slice",
                "storage_amplification",
            ],
        },
    )


def _h5ad_sparse_group_exists(path: Path, key: str) -> bool:
    try:
        import h5py
    except ModuleNotFoundError:
        return False
    try:
        with h5py.File(path, "r") as handle:
            if key not in handle:
                return False
            group = handle[key]
            return hasattr(group, "keys") and {"data", "indices", "indptr"}.issubset(group.keys())
    except OSError:
        return False


def _upsert_artifact(manifest: dict[str, Any], new_artifact: dict[str, Any]) -> None:
    artifact_id = str(new_artifact["artifact_id"])
    artifacts = [
        artifact
        for artifact in manifest.get("analysis_artifacts", [])
        if str(artifact.get("artifact_id")) != artifact_id
    ]
    artifacts.append(new_artifact)
    manifest["analysis_artifacts"] = artifacts


def _remove_lossless_limitation(manifest: dict[str, Any], text: str) -> None:
    lifecycle = manifest.setdefault("lifecycle", {})
    limitations = lifecycle.get("lossless_limitations")
    if not isinstance(limitations, list):
        return
    lifecycle["lossless_limitations"] = [item for item in limitations if item != text]


def _add_lossless_limitation(manifest: dict[str, Any], text: str) -> None:
    lifecycle = manifest.setdefault("lifecycle", {})
    limitations = list(lifecycle.get("lossless_limitations", []))
    if text not in limitations:
        limitations.append(text)
    lifecycle["lossless_limitations"] = limitations


def _read_obs_frame(path: Path, *, pd: Any) -> Any:
    frame = pd.read_parquet(path)
    if "obs_id" not in frame.columns:
        raise ValueError(f"{path} missing required obs_id column")
    frame = frame.set_index("obs_id")
    frame.index.name = None
    return frame


def _csr_layer_layouts(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    by_layout_id = {str(layout["layout_id"]): layout for layout in manifest.get("physical_layouts", [])}
    layers: dict[str, dict[str, Any]] = {}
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


def _upsert_entity_catalog(manifest: dict[str, Any], new_catalog: dict[str, Any]) -> None:
    entity_type = str(new_catalog["entity_type"])
    catalogs = [
        catalog
        for catalog in manifest.get("entity_catalogs", [])
        if str(catalog.get("entity_type")) != entity_type
    ]
    catalogs.append(new_catalog)
    manifest["entity_catalogs"] = catalogs


def _mark_profile_available(manifest: dict[str, Any], profile: str) -> None:
    lifecycle = manifest.setdefault("lifecycle", {})
    available = list(lifecycle.get("available_profiles", []))
    if "minimal" not in available:
        available.insert(0, "minimal")
    if profile not in available:
        available.append(profile)
    lifecycle["available_profiles"] = available
    lifecycle["active_profile"] = profile
    lifecycle.setdefault("lossless_export", True)
    lifecycle["cache_policy"] = "derived_layouts_may_be_evicted"


def _source_h5ad_path(manifest: dict[str, Any], *, root: Path) -> Path:
    for operation in manifest.get("provenance", []):
        if operation.get("source_format") != "h5ad":
            continue
        source_ref = operation.get("source_ref")
        if source_ref is None:
            continue
        path = Path(str(source_ref))
        if path.is_absolute() and path.exists():
            return path
        for candidate in (root / path, root.parent / path):
            if candidate.exists():
                return candidate
    raise ValueError("analysis optimize requires the original h5ad source to be available")


def _remove_ref(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()
