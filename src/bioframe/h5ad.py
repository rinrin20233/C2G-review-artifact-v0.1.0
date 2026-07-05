"""h5ad interop planning.

The first implementation is intentionally split into two layers:

1. A dependency-free AnnData-like planner used by tests and by future readers.
2. A real h5ad entry point that currently checks for h5py and fails explicitly
   instead of pretending to be lossless.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bioframe.interop import ForeignPayload, InteropPlan, SourceMapEntry


KNOWN_H5AD_PATHS = {
    "X",
    "obs",
    "var",
    "layers",
    "raw",
    "obsm",
    "varm",
    "obsp",
    "varp",
    "uns",
}


@dataclass(frozen=True)
class AnnDataLikeSummary:
    """Small source summary sufficient for a C2 import plan."""

    source_ref: str
    dataset_id: str
    n_obs: int
    n_vars: int
    obs_names: tuple[str, ...]
    var_names: tuple[str, ...]
    present_paths: tuple[str, ...]
    unknown_paths: tuple[str, ...] = field(default_factory=tuple)
    obs_columns: tuple[str, ...] = field(default_factory=tuple)
    var_columns: tuple[str, ...] = field(default_factory=tuple)
    layer_keys: tuple[str, ...] = field(default_factory=tuple)
    obsm_keys: tuple[str, ...] = field(default_factory=tuple)
    varm_keys: tuple[str, ...] = field(default_factory=tuple)
    obsp_keys: tuple[str, ...] = field(default_factory=tuple)
    varp_keys: tuple[str, ...] = field(default_factory=tuple)
    uns_keys: tuple[str, ...] = field(default_factory=tuple)


def plan_h5ad_import(summary: AnnDataLikeSummary) -> InteropPlan:
    """Create a C2 BioFrame import plan from an AnnData-like source summary."""

    entities: list[dict[str, Any]] = [
        {
            "entity_id": obs_name,
            "entity_type": "cell",
            "dataset_id": summary.dataset_id,
            "source_path": "obs",
        }
        for obs_name in summary.obs_names
    ]
    entities.extend(
        {
            "entity_id": var_name,
            "entity_type": "feature",
            "dataset_id": summary.dataset_id,
            "source_path": "var",
        }
        for var_name in summary.var_names
    )

    assays = [
        {
            "assay_id": "rna",
            "assay_type": "rna",
            "platform": "h5ad_import",
            "target_entity_type": "cell",
            "feature_entity_type": "feature",
            "raw_unit": "unknown",
        }
    ]

    physical_layouts = [
        {
            "layout_id": "h5ad_X_archive",
            "layout_type": "foreign_archive",
            "logical_inputs": ["rna"],
            "storage_refs": [f"{summary.source_ref}::/X"],
            "valid_for_workloads": ["import_roundtrip"],
        }
    ]

    source_map = [
        _source_map("obs", "entity_table", "cells", "promote_obs_index_and_columns"),
        _source_map("var", "entity_table", "features", "promote_var_index_and_columns"),
        _source_map("X", "matrix", "rna/X", "promote_primary_matrix"),
    ]

    for layer in summary.layer_keys:
        layer_id = f"rna/layers/{layer}"
        physical_layouts.append(
            {
                "layout_id": f"h5ad_layer_{layer}",
                "layout_type": "foreign_archive",
                "logical_inputs": ["rna"],
                "storage_refs": [f"{summary.source_ref}::/layers/{layer}"],
                "valid_for_workloads": ["import_roundtrip"],
            }
        )
        source_map.append(
            _source_map(f"layers/{layer}", "matrix", layer_id, "promote_matrix_layer")
        )

    for key in summary.obsm_keys:
        object_type = "coordinate_view" if key == "spatial" else "embedding"
        source_map.append(_source_map(f"obsm/{key}", object_type, f"obsm/{key}", "promote_obsm"))

    for key in summary.varm_keys:
        source_map.append(_source_map(f"varm/{key}", "feature_embedding", f"varm/{key}", "promote_varm"))

    for key in summary.obsp_keys:
        source_map.append(_source_map(f"obsp/{key}", "graph", f"obsp/{key}", "promote_graph"))

    for key in summary.varp_keys:
        source_map.append(
            _source_map(f"varp/{key}", "feature_graph", f"varp/{key}", "promote_feature_graph")
        )

    if "raw" in summary.present_paths:
        source_map.append(_source_map("raw", "raw_matrix_view", "raw", "promote_raw_view"))

    for key in summary.uns_keys:
        source_map.append(_source_map(f"uns/{key}", "metadata", f"uns/{key}", "promote_or_preserve_uns"))

    foreign_payloads = [
        ForeignPayload(
            payload_id=f"h5ad_unknown_{index}",
            source_format="h5ad",
            source_path=path,
            storage_ref=f"{summary.source_ref}::/{path}",
            roundtrip_policy="preserve_original_group",
        )
        for index, path in enumerate(summary.unknown_paths)
    ]

    source_map.extend(
        SourceMapEntry(
            source_format="h5ad",
            source_path=payload.source_path,
            bioframe_object_type="foreign_payload",
            bioframe_object_id=payload.payload_id,
            transform_applied="archive_without_semantic_promotion",
            roundtrip_policy="preserve_original_group",
            loss_policy="foreign_payload_preserved",
        )
        for payload in foreign_payloads
    )

    manifest_patch = {
        "logical_schema": {
            "entities": entities,
            "assays": assays,
            "relationships": [],
        },
        "physical_layouts": physical_layouts,
        "foreign_payloads": [payload.to_dict() for payload in foreign_payloads],
    }

    return InteropPlan(
        source_format="h5ad",
        source_ref=summary.source_ref,
        manifest_patch=manifest_patch,
        source_map=tuple(source_map),
        foreign_payloads=tuple(foreign_payloads),
    )


def inspect_h5ad(path: Path, dataset_id: str | None = None) -> InteropPlan:
    """Inspect a real h5ad file and return an import plan.

    This function will use h5py once available. Until then it fails explicitly,
    which is preferable to silently doing a lossy import.
    """

    try:
        import h5py  # type: ignore
    except ModuleNotFoundError:
        return InteropPlan(
            source_format="h5ad",
            source_ref=str(path),
            manifest_patch={},
            blocked_reasons=(
                "h5py is required for real h5ad inspection; install bioframe-lab[interop]",
            ),
        )

    with h5py.File(path, "r") as handle:
        present_paths = tuple(key for key in handle.keys())
        unknown_paths = tuple(sorted(set(present_paths) - KNOWN_H5AD_PATHS))
        obs_names = _read_h5ad_index(handle, "obs")
        var_names = _read_h5ad_index(handle, "var")
        summary = AnnDataLikeSummary(
            source_ref=str(path),
            dataset_id=dataset_id or path.stem,
            n_obs=len(obs_names),
            n_vars=len(var_names),
            obs_names=obs_names,
            var_names=var_names,
            present_paths=present_paths,
            unknown_paths=unknown_paths,
            layer_keys=_group_keys(handle, "layers"),
            obsm_keys=_group_keys(handle, "obsm"),
            varm_keys=_group_keys(handle, "varm"),
            obsp_keys=_group_keys(handle, "obsp"),
            varp_keys=_group_keys(handle, "varp"),
            uns_keys=_group_keys(handle, "uns"),
        )
    return plan_h5ad_import(summary)


def _source_map(
    source_path: str,
    object_type: str,
    object_id: str,
    transform: str,
) -> SourceMapEntry:
    return SourceMapEntry(
        source_format="h5ad",
        source_path=source_path,
        bioframe_object_type=object_type,
        bioframe_object_id=object_id,
        transform_applied=transform,
        roundtrip_policy="reconstruct_or_preserve_original",
        loss_policy="lossless",
    )


def _group_keys(handle: Any, key: str) -> tuple[str, ...]:
    if key not in handle:
        return ()
    return tuple(str(child) for child in handle[key].keys())


def _read_h5ad_index(handle: Any, table_key: str) -> tuple[str, ...]:
    if table_key not in handle:
        return ()

    group = handle[table_key]
    index_key = group.attrs.get("_index", "_index")
    if index_key not in group:
        return ()

    values = group[index_key][()]
    return tuple(_decode_scalar(value) for value in values)


def _decode_scalar(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)
