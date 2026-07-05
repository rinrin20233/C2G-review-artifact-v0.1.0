#!/usr/bin/env python3
"""Build BIBM 2026 experiment audit artifacts for BioFrame/C2G.

This script is intentionally lightweight: it inspects source containers and
existing BioFrame artifacts, records required baselines, and emits JSON/Markdown
evidence without launching uncontrolled full-data runs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MODALITIES = {
    "rna": ("cell_feature_matrix", "matrix.h5", "features.tsv", "gene"),
    "protein": ("protein", "antibody", "feature_type"),
    "transcript_molecule_records": ("transcripts.parquet", "transcripts.csv", "molecule"),
    "cell_segmentation": ("cell_boundaries", "cells.parquet", "cell_segmentation"),
    "nucleus_segmentation": ("nucleus_boundaries", "nucleus", "nuclei"),
    "spatial_coordinates": ("cells.parquet", "cell_centroids", "spatial"),
    "morphology_he_image": ("he_image", ".ome.tif", "morphology"),
    "metadata": ("analysis_summary", "metrics_summary", "experiment.xenium"),
}

OBJECTS = {
    "cell": ("cells.parquet", "obs_wide_parquet"),
    "feature_gene_protein_target": ("cell_feature_matrix", "var_wide_parquet", "features"),
    "assay": ("cell_feature_matrix", "assay"),
    "expression_matrix": ("X_csr_zarr", "cell_feature_matrix"),
    "transcript_molecule": ("transcripts.parquet", "spatial_object_table"),
    "cell_boundary": ("cell_boundaries",),
    "nucleus_boundary": ("nucleus_boundaries", "nucleus"),
    "coordinate_system": ("coordinate_system", "spatial_points"),
    "image_media": ("spatial_image", "he_image", ".ome.tif"),
    "sample_donor_batch": ("metadata_hierarchy", "donor", "sample", "batch"),
    "analysis_artifact": ("analysis_artifacts",),
    "training_shard_sample": ("training_shards", "rna_sparse_tokens"),
}

RELATIONSHIPS = {
    "cell_belongs_to_sample_donor": ("metadata_relationship", "metadata_hierarchy"),
    "cell_has_coordinates": ("spatial_points", "obsm/spatial", "cells.parquet"),
    "cell_has_boundary": ("cell_boundaries",),
    "nucleus_belongs_to_cell": ("nucleus_boundaries", "nucleus"),
    "transcript_assigned_to_cell": ("transcripts.parquet", "cell_id"),
    "transcript_located_in_coordinate_system": ("transcripts.parquet", "coordinate_system"),
    "assay_measures_cell_by_feature": ("X_csr_zarr", "cell_feature_matrix"),
    "image_registered_to_coordinate_system": ("spatial_image", "coordinate_system"),
    "cell_selection_maps_to_image_patch": ("image_patch", "spatial_image"),
    "training_sample_derives_from_source": ("training_shards", "source_layout_id"),
}

PROVENANCE_FIELDS = {
    "source_artifact_id": ("source_artifact_id",),
    "source_path": ("source_path",),
    "source_format": ("source_format", "format"),
    "transform_applied": ("operation", "transform", "transform_applied"),
    "loss_policy": ("loss_policy", "lossless", "archive_policy"),
    "coordinate_transform": ("coordinate_system", "transform"),
    "derived_layout_provenance": ("derived", "provenance"),
    "training_lineage": ("training_shards", "source_layout_id", "split_policy"),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xenium-zip", type=Path)
    parser.add_argument("--he-image", type=Path)
    parser.add_argument("--atlas-h5ad", type=Path)
    parser.add_argument("--bioframe-manifest", type=Path)
    parser.add_argument("--e2-json", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path, required=True)
    args = parser.parse_args(argv)

    manifest = _read_json(args.bioframe_manifest) if args.bioframe_manifest else None
    e2 = _read_json(args.e2_json) if args.e2_json else None
    report = build_report(
        xenium_zip=args.xenium_zip,
        he_image=args.he_image,
        atlas_h5ad=args.atlas_h5ad,
        manifest=manifest,
        manifest_path=args.bioframe_manifest,
        e2=e2,
        e2_path=args.e2_json,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_md.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md)}, indent=2))
    return 0


def build_report(
    *,
    xenium_zip: Path | None,
    he_image: Path | None,
    atlas_h5ad: Path | None,
    manifest: dict[str, Any] | None,
    manifest_path: Path | None = None,
    e2: dict[str, Any] | None = None,
    e2_path: Path | None = None,
) -> dict[str, Any]:
    zip_info = inspect_xenium_zip(xenium_zip)
    image_info = inspect_image(he_image)
    h5ad_info = inspect_h5ad_light(atlas_h5ad)
    manifest_info = inspect_manifest(manifest, manifest_path=manifest_path)
    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "paper_positioning": "C2G/BioFrame as a multimodal cell-profiling native format for spatial multi-omics analysis, online access, provenance, and foundation-model training.",
        "inputs": {
            "xenium_zip": _path_status(xenium_zip),
            "he_image": _path_status(he_image),
            "atlas_h5ad": _path_status(atlas_h5ad),
            "bioframe_manifest": _path_status(manifest_path),
            "e2_json": _path_status(e2_path),
        },
        "source_inspection": {
            "xenium_zip": zip_info,
            "he_image": image_info,
            "atlas_h5ad": h5ad_info,
            "bioframe_manifest": manifest_info,
        },
        "experiments": {
            "E1_multimodal_cell_profiling_coverage": build_e1(zip_info, image_info, h5ad_info, manifest_info),
            "E2_spatial_query_capability": build_e2(e2, e2_path),
            "E3_online_access_performance": build_e3(),
            "E4_foundation_model_training_readiness": build_e4(),
        },
    }


def inspect_xenium_zip(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {"status": "missing", "entries": [], "size_bytes": None}
    with zipfile.ZipFile(path) as zf:
        entries = [info.filename for info in zf.infolist()]
        selected = entries[:200]
    joined = "\n".join(entries).lower()
    return {
        "status": "ok",
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "n_entries": len(entries),
        "entries_sample": selected,
        "signals": {name: _contains_any(joined, needles) for name, needles in MODALITIES.items()},
    }


def inspect_image(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {"status": "missing", "size_bytes": None}
    info: dict[str, Any] = {"status": "ok", "path": str(path), "size_bytes": path.stat().st_size}
    try:
        import tifffile

        with tifffile.TiffFile(path) as tif:
            series = tif.series[0]
            info.update({"shape": list(series.shape), "axes": series.axes, "ome_metadata_present": bool(tif.ome_metadata)})
    except Exception as exc:
        info["metadata_status"] = f"not_read:{type(exc).__name__}:{exc}"
    return info


def inspect_h5ad_light(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {"status": "missing", "size_bytes": None}
    info: dict[str, Any] = {"status": "ok", "path": str(path), "size_bytes": path.stat().st_size}
    try:
        import h5py

        with h5py.File(path, "r") as h5:
            info["top_level_keys"] = sorted(h5.keys())
            info["has_obs"] = "obs" in h5
            info["has_var"] = "var" in h5
            info["has_obsm"] = "obsm" in h5
            info["has_uns"] = "uns" in h5
            info["x_encoding"] = h5["X"].attrs.get("encoding-type", "unknown").decode() if isinstance(h5["X"].attrs.get("encoding-type", ""), bytes) else str(h5["X"].attrs.get("encoding-type", "unknown")) if "X" in h5 else None
            if "obs" in h5:
                info["obs_columns_sample"] = sorted(list(h5["obs"].keys()))[:50]
    except Exception as exc:
        info["metadata_status"] = f"not_read:{type(exc).__name__}:{exc}"
    return info


def inspect_manifest(manifest: dict[str, Any] | None, *, manifest_path: Path | None) -> dict[str, Any]:
    if manifest is None:
        return {"status": "missing"}
    text = json.dumps(manifest).lower()
    layouts = manifest.get("physical_layouts", [])
    artifacts = manifest.get("analysis_artifacts", [])
    return {
        "status": "ok",
        "path": str(manifest_path) if manifest_path else None,
        "dataset_id": manifest.get("dataset_id"),
        "n_layouts": len(layouts),
        "n_analysis_artifacts": len(artifacts),
        "layout_ids": [layout.get("layout_id") for layout in layouts],
        "artifact_types": sorted({str(artifact.get("artifact_type")) for artifact in artifacts}),
        "signals": {
            "objects": {name: _contains_any(text, needles) for name, needles in OBJECTS.items()},
            "relationships": {name: _contains_any(text, needles) for name, needles in RELATIONSHIPS.items()},
            "provenance": {name: _contains_any(text, needles) for name, needles in PROVENANCE_FIELDS.items()},
        },
    }


def build_e1(zip_info: dict[str, Any], image_info: dict[str, Any], h5ad_info: dict[str, Any], manifest_info: dict[str, Any]) -> dict[str, Any]:
    modality = {
        name: {
            "C2G_BioFrame": bool(zip_info.get("signals", {}).get(name)) or _manifest_has_signal(manifest_info, name),
            "AnnData_h5ad": name in {"rna", "metadata"} and h5ad_info.get("status") == "ok",
            "SpatialData_Zarr": "not_run_required_baseline",
            "TenX_Xenium_native": bool(zip_info.get("signals", {}).get(name)) or (name == "morphology_he_image" and image_info.get("status") == "ok"),
        }
        for name in MODALITIES
    }
    return {
        "purpose": "Show C2G/BioFrame as a native multimodal cell-profiling format, not an AnnData wrapper.",
        "status": "smoke_audit_complete",
        "modality_coverage": modality,
        "object_coverage": manifest_info.get("signals", {}).get("objects", {}),
        "relationship_coverage": manifest_info.get("signals", {}).get("relationships", {}),
        "provenance_coverage": manifest_info.get("signals", {}).get("provenance", {}),
        "ecosystem_compatibility_subitem": {
            "h5ad_import_export": "covered_by_existing_roundtrip_tests_and_delivery_harness",
            "obs_var_identity": "covered_by_assert_anndata_equal_when_roundtrip_artifacts_are present",
            "raw_X_preservation": "manifest-dependent; verify per full-run roundtrip JSON",
            "obsm_uns_preservation": "manifest-dependent; verify per full-run roundtrip JSON",
        },
    }


def build_e2(e2: dict[str, Any] | None, e2_path: Path | None) -> dict[str, Any]:
    if e2 is None:
        return {
            "purpose": "Cell-centric composable spatial query over cells, transcripts, geometries, matrices, and registered media.",
            "status": "not_run",
            "required_command": "bioframe benchmark-spatial-query <XENIUM_BIOFRAME_DIR> --iterations 20 --warmup 3 --window-size 500 --radius 200 --feature-count 16 --output-json results/e2_spatial_query.json",
        }
    return {
        "purpose": "Cell-centric composable spatial query over cells, transcripts, geometries, matrices, and registered media.",
        "status": "result_available",
        "artifact_path": str(e2_path) if e2_path else None,
        "dataset_id": e2.get("dataset_id"),
        "methods": sorted(e2.get("methods", {}).keys()),
        "baselines": e2.get("baselines", {}),
        "parameters": e2.get("parameters", {}),
        "agreement": e2.get("agreement", {}),
        "interpretation": [
            "DuckDB/Parquet can be faster for large-window transcript/object scans.",
            "C2G/BioFrame should use a cost-based object-query router.",
            "C2G's unique evidence in this harness is composability: spatial-to-matrix and spatial-to-image-patch descriptors.",
            "SpatialData/Zarr remains a required baseline; status is not_run unless a same-data representation is supplied.",
        ],
    }


def build_e3() -> dict[str, Any]:
    return {
        "purpose": "Online access performance for C2G analysis profile.",
        "status": "framework_ready_existing_artifacts_reused_where_available",
        "required_baselines": {
            "C2G_analysis_profile": "implemented: benchmark-artifact / benchmark-e2e / online query harness",
            "AnnData_backed": "implemented in scripts/benchmark_h5ad_backed_vs_bioframe.py and related artifacts",
            "AnnData_in_memory_CSR": "required where memory allows; run as controlled small or sampled benchmark",
            "SpatialData_Zarr": "required for spatial/multimodal object and image-linked paths; not_run until same-data conversion exists",
            "TileDB_SOMA_CELLxGENE_Census": "required atlas-scale storage/query baseline; not directly comparable to local Xenium artifact without SOMA/Census ingestion",
            "Plain_reference_stack": "partially covered by raw_artifact_scan and duckdb_parquet_scan; extend to metadata+Zarr matrix+SQLite/DuckDB",
        },
        "workloads": [
            "open_dataset",
            "metadata_filters",
            "row_slice_256_1024_8192",
            "feature_slice_8_64_512",
            "AnnData_like_view",
            "metadata_to_matrix",
            "spatial_to_matrix",
            "repeated_warm_online_query",
        ],
        "metrics_schema": [
            "open_latency_seconds",
            "p50_p95_p99_latency_seconds",
            "qps",
            "timeout_rate",
            "peak_memory_bytes",
            "storage_amplification",
            "materialization_time_seconds",
            "speedup_vs_each_baseline",
            "cases_where_C2G_loses",
        ],
        "smoke_command": "bioframe benchmark-artifact /private/tmp/bioframe_cellxgene_real_815k.bioframe --source /path/to/source.h5ad --delivery-profile analysis --online-iterations 3 --online-warmup 1 --skip-training-benchmark --output-json results/e3_online_smoke.json",
        "full_run_command": "bioframe benchmark-discovered-h5ad /path/to/local/user/Downloads/cellxgene_d2 /private/tmp/bioframe_parkinson_e3 --filename-contains parkinsons_complete_rna --delivery-profile analysis --online-iterations 20 --online-warmup 3 --output-json results/e3_parkinson_online.json",
    }


def build_e4() -> dict[str, Any]:
    return {
        "purpose": "Auditable, reproducible, high-throughput foundation-model training inputs.",
        "status": "framework_ready_prior_results_need_artifact_paths_unless_existing_json_found",
        "required_baselines": {
            "C2G_training_shards": "implemented: write-training-shards and benchmark-training-shards",
            "backed_h5ad_loader": "required baseline; use existing backed scripts or controlled loader benchmark",
            "plain_token_dump": "required baseline; implement as simple contiguous token file if not present",
            "AnnLoader_or_scDataset_style": "preferred if dependencies are available; otherwise record not_run with reason",
        },
        "workloads": [
            "sparse_token_shard_generation",
            "multi_worker_shard_read",
            "random_cell_sampling",
            "span_local_window_sampling",
            "donor_sample_split_generation",
            "spatial_neighborhood_sampling",
            "multimodal_batch_construction",
        ],
        "metrics_schema": [
            "samples_per_second",
            "batch_latency_p50_p95_seconds",
            "shard_generation_time_seconds",
            "storage_amplification",
            "split_leakage_violations",
            "seed_policy_reproducibility",
            "training_provenance_completeness",
        ],
        "prior_results_to_verify": [
            "CELLxGENE 815k about 103,823 samples/s and split leakage 0: cite only after locating JSON artifact.",
            "Xenium pressure artifact about 140,432 samples/s and split leakage 0: cite only after locating JSON artifact.",
        ],
        "smoke_command": "bioframe write-training-shards <BIOFRAME_MANIFEST> <OUT_DIR> --metadata-columns donor_id,cell_type --split-columns donor_id --val-fraction 0.1 && bioframe benchmark-training-shards <OUT_DIR>/manifest.json --num-workers 4 --batches-per-worker 100 --batch-size 64",
        "full_run_command": "bioframe benchmark-discovered-h5ad /path/to/local/user/Downloads/cellxgene_d2 /private/tmp/bioframe_parkinson_e4 --filename-contains parkinsons_complete_rna --delivery-profile training --split-columns donor_id --val-fraction 0.1 --training-workers 8 --training-batches-per-worker 200 --output-json results/e4_parkinson_training.json",
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# BIBM 2026 BioFrame/C2G Experiment Audit", ""]
    lines.append(report["paper_positioning"])
    lines.append("")
    lines.append("## Inputs")
    for key, value in report["inputs"].items():
        lines.append(f"- `{key}`: {value.get('status')} {value.get('path') or ''}")
    lines.append("")
    for exp_key, exp in report["experiments"].items():
        lines.append(f"## {exp_key}")
        lines.append(f"- Purpose: {exp.get('purpose')}")
        lines.append(f"- Status: `{exp.get('status')}`")
        if "modality_coverage" in exp:
            lines.append("")
            lines.append("| Modality | C2G/BioFrame | AnnData/h5ad | SpatialData/Zarr | 10x Xenium |")
            lines.append("|---|---:|---:|---:|---:|")
            for name, row in exp["modality_coverage"].items():
                lines.append(f"| {name} | {row['C2G_BioFrame']} | {row['AnnData_h5ad']} | {row['SpatialData_Zarr']} | {row['TenX_Xenium_native']} |")
        if "methods" in exp:
            lines.append(f"- Methods: {', '.join(exp['methods'])}")
            lines.append(f"- Result artifact: `{exp.get('artifact_path')}`")
        if "required_baselines" in exp:
            lines.append("")
            lines.append("Required baselines:")
            for name, value in exp["required_baselines"].items():
                lines.append(f"- `{name}`: {value}")
        if "smoke_command" in exp:
            lines.append("")
            lines.append("Smoke command:")
            lines.append("```bash")
            lines.append(exp["smoke_command"])
            lines.append("```")
        if "full_run_command" in exp:
            lines.append("Full-run command:")
            lines.append("```bash")
            lines.append(exp["full_run_command"])
            lines.append("```")
        if "interpretation" in exp:
            lines.append("")
            lines.append("Interpretation:")
            for item in exp["interpretation"]:
                lines.append(f"- {item}")
        lines.append("")
    return "\n".join(lines)


def _contains_any(text: str, needles: tuple[str, ...]) -> bool:
    return any(needle.lower() in text for needle in needles)


def _manifest_has_signal(manifest_info: dict[str, Any], name: str) -> bool:
    text = json.dumps(manifest_info).lower()
    return name.lower() in text


def _path_status(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"status": "not_provided", "path": None}
    return {
        "status": "exists" if path.exists() else "missing",
        "path": str(path),
        "size_bytes": path.stat().st_size if path.exists() and path.is_file() else None,
    }


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    raise SystemExit(main())
