#!/usr/bin/env python
"""Verify scope and composition requirements for a BioFrame public collection release."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--min-materialized", type=int, default=1)
    parser.add_argument("--min-single-cell-records", type=int, default=1)
    parser.add_argument("--min-spatial-records", type=int, default=1)
    parser.add_argument("--min-spatial-materialized", type=int, default=0)
    parser.add_argument("--require-recipe-only", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    report = verify_scope(
        args.release_dir,
        min_materialized=args.min_materialized,
        min_single_cell_records=args.min_single_cell_records,
        min_spatial_records=args.min_spatial_records,
        min_spatial_materialized=args.min_spatial_materialized,
        require_recipe_only=args.require_recipe_only,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["status"] == "ok" else 1)


def verify_scope(
    release_dir: Path,
    *,
    min_materialized: int = 1,
    min_single_cell_records: int = 1,
    min_spatial_records: int = 1,
    min_spatial_materialized: int = 0,
    require_recipe_only: bool = True,
) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    data_access = _read_jsonl(release_dir / "data_access_manifest.jsonl")
    redistribution = _read_jsonl(release_dir / "redistribution_evidence.jsonl")
    release_summary = _read_json_if_exists(release_dir / "release_summary.json")
    audit = _read_json_if_exists(release_dir / "audit_report.json")
    materialization_plan = _read_json_if_exists(release_dir / "materialization_plan.json")

    dataset_by_id = {str(item.get("dataset_id") or ""): item for item in datasets if item.get("dataset_id")}
    materialized = [item for item in datasets if item.get("release_policy") == "materialize"]
    recipe_only = [item for item in datasets if item.get("release_policy") == "recipe_only"]
    single_cell = [item for item in datasets if item.get("omics_domain") == "single_cell_omics"]
    spatial = [item for item in datasets if item.get("omics_domain") == "spatial_omics"]
    spatial_materialized = [item for item in spatial if item.get("release_policy") == "materialize"]

    access_by_id = {str(item.get("dataset_id") or ""): item for item in data_access if item.get("dataset_id")}
    redistribution_by_id = {str(item.get("dataset_id") or ""): item for item in redistribution if item.get("dataset_id")}
    errors: list[str] = []
    warnings: list[str] = []

    if len(materialized) < min_materialized:
        errors.append(f"materialized dataset count {len(materialized)} < required {min_materialized}")
    if len(single_cell) < min_single_cell_records:
        errors.append(f"single-cell dataset count {len(single_cell)} < required {min_single_cell_records}")
    if len(spatial) < min_spatial_records:
        errors.append(f"spatial dataset count {len(spatial)} < required {min_spatial_records}")
    if len(spatial_materialized) < min_spatial_materialized:
        errors.append(f"spatial materialized dataset count {len(spatial_materialized)} < required {min_spatial_materialized}")
    if require_recipe_only and not recipe_only:
        errors.append("recipe-only dataset count 0 but recipe-only records are required")

    for dataset in materialized:
        dataset_id = str(dataset.get("dataset_id") or "")
        access = access_by_id.get(dataset_id, {})
        evidence = redistribution_by_id.get(dataset_id, {})
        if access.get("access_mode") != "packaged_canonical":
            errors.append(f"materialized dataset {dataset_id} is not packaged_canonical in data_access_manifest")
        if not access.get("release_manifest") or not access.get("release_canonical_dir"):
            errors.append(f"materialized dataset {dataset_id} missing packaged release access paths")
        if evidence.get("redistribution_status") != "redistributed_in_release":
            errors.append(f"materialized dataset {dataset_id} is not marked redistributed_in_release")
        if not evidence.get("has_license_evidence"):
            errors.append(f"materialized dataset {dataset_id} lacks license evidence")

    for dataset in recipe_only:
        dataset_id = str(dataset.get("dataset_id") or "")
        access = access_by_id.get(dataset_id, {})
        if access.get("access_mode") not in {"external_recipe", None}:
            errors.append(f"recipe-only dataset {dataset_id} has unexpected access_mode {access.get('access_mode')}")
        if not (dataset.get("source_url") or dataset.get("source_download_page") or dataset.get("source_landing_page")):
            warnings.append(f"recipe-only dataset {dataset_id} has no source URL/page in datasets.jsonl")

    asset_dataset_ids = {str(item.get("dataset_id") or "") for item in assets if item.get("dataset_id")}
    missing_assets = sorted(set(dataset_by_id) - asset_dataset_ids)
    for dataset_id in missing_assets:
        warnings.append(f"dataset {dataset_id} has no asset row")

    counts = {
        "datasets": len(datasets),
        "assets": len(assets),
        "materialized": len(materialized),
        "recipe_only": len(recipe_only),
        "single_cell_omics": len(single_cell),
        "spatial_omics": len(spatial),
        "spatial_materialized": len(spatial_materialized),
    }
    gates = {
        "has_materialized_data": len(materialized) >= min_materialized,
        "has_single_cell_scope": len(single_cell) >= min_single_cell_records,
        "has_spatial_scope": len(spatial) >= min_spatial_records,
        "has_required_spatial_materialized": len(spatial_materialized) >= min_spatial_materialized,
        "has_recipe_only_records": (not require_recipe_only) or bool(recipe_only),
        "materialized_access_is_packaged": not any("packaged" in error for error in errors),
        "materialized_redistribution_evidence_ok": not any("redistributed_in_release" in error or "license evidence" in error for error in errors),
    }

    return {
        "schema_version": "bioframe.public_collection_scope_verification.v1",
        "status": "ok" if not errors else "failed",
        "created_at": _utc_now(),
        "release_dir": str(release_dir),
        "requirements": {
            "min_materialized": min_materialized,
            "min_single_cell_records": min_single_cell_records,
            "min_spatial_records": min_spatial_records,
            "min_spatial_materialized": min_spatial_materialized,
            "require_recipe_only": require_recipe_only,
        },
        "counts": counts,
        "gates": gates,
        "domain_summary": _domain_summary(datasets),
        "materialized_datasets": [_dataset_summary(item) for item in materialized],
        "recipe_only_datasets": [_dataset_summary(item) for item in recipe_only],
        "release_summary_counts": release_summary.get("counts", {}),
        "audit_summary": audit.get("summary", {}),
        "materialization_plan_summary": materialization_plan.get("summary", {}),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Public Collection Scope Verification",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Release: `{report.get('release_dir')}`",
        f"- Errors: `{report.get('error_count')}`",
        f"- Warnings: `{report.get('warning_count')}`",
        "",
        "## Counts",
        "",
    ]
    for key, value in sorted(report.get("counts", {}).items()):
        lines.append(f"- `{key}`: `{value}`")
    lines.extend(["", "## Gates", ""])
    for key, value in sorted(report.get("gates", {}).items()):
        lines.append(f"- `{key}`: `{value}`")
    if report.get("errors"):
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- {item}" for item in report["errors"])
    if report.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in report["warnings"])
    lines.append("")
    return "\n".join(lines)


def _domain_summary(datasets: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for dataset in datasets:
        domain = str(dataset.get("omics_domain") or "unknown")
        policy = str(dataset.get("release_policy") or "unknown")
        summary.setdefault(domain, {"datasets": 0, "materialize": 0, "recipe_only": 0})
        summary[domain]["datasets"] += 1
        if policy in {"materialize", "recipe_only"}:
            summary[domain][policy] += 1
    return summary


def _dataset_summary(dataset: dict[str, Any]) -> dict[str, Any]:
    return {
        "dataset_id": dataset.get("dataset_id"),
        "title": dataset.get("title"),
        "omics_domain": dataset.get("omics_domain"),
        "release_policy": dataset.get("release_policy"),
        "license": dataset.get("license"),
        "redistributable": dataset.get("redistributable"),
        "source_format": dataset.get("source_format"),
        "has_spatial_coordinates": dataset.get("has_spatial_coordinates"),
    }


def _read_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
