#!/usr/bin/env python
"""Render a monthly public collection config from a versioned source strategy."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strategy", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--materialize-top-n", type=int, required=True)
    parser.add_argument("--max-download-bytes", type=int, required=True)
    parser.add_argument("--cellxgene-limit-collections", type=int, required=True)
    parser.add_argument("--cellxgene-limit-datasets", type=int, required=True)
    args = parser.parse_args()

    strategy = json.loads(args.strategy.read_text(encoding="utf-8"))
    config = render_config(
        strategy,
        root=args.root,
        month=args.month,
        version=args.version,
        work_dir=args.work_dir,
        materialize_top_n=args.materialize_top_n,
        max_download_bytes=args.max_download_bytes,
        cellxgene_limit_collections=args.cellxgene_limit_collections,
        cellxgene_limit_datasets=args.cellxgene_limit_datasets,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    strategy_snapshot = args.work_dir / "source_strategy.json"
    strategy_snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.strategy, strategy_snapshot)
    print(json.dumps({"config": str(args.output), "source_strategy": str(strategy_snapshot)}, sort_keys=True))


def render_config(
    strategy: dict[str, Any],
    *,
    root: str,
    month: str,
    version: str,
    work_dir: Path,
    materialize_top_n: int,
    max_download_bytes: int,
    cellxgene_limit_collections: int,
    cellxgene_limit_datasets: int,
) -> dict[str, Any]:
    validate_strategy(strategy)
    license_policy = strategy.get("license_policy", {})
    triage = strategy.get("triage", {})
    release = strategy.get("release", {})
    cellxgene = strategy.get("cellxgene_discover", {})
    geo = strategy.get("geo_series", {})
    geo_search = _object_list(strategy.get("geo_search", []), name="geo_search")
    htan = _object_list(strategy.get("htan_offline", []), name="htan_offline")
    max_recommended_bytes = min(
        int(triage.get("max_recommended_bytes") or 1_000_000_000),
        int(max_download_bytes),
    )

    return {
        "root": root,
        "month": month,
        "version": version,
        "work_dir": str(work_dir),
        "cellxgene_discover": {
            "enabled": bool(cellxgene.get("enabled", True)),
            "manifest_output": str(work_dir / "cellxgene_discover.tsv"),
            "watcher_output_dir": str(work_dir / "cellxgene"),
            "limit_collections": cellxgene_limit_collections,
            "limit_datasets": cellxgene_limit_datasets,
            "license": cellxgene.get("license", "unknown"),
            "redistributable": bool(cellxgene.get("redistributable", False)),
        },
        "geo_series": {
            "enabled": bool(geo.get("enabled", True)),
            "accession": list(geo.get("accession", [])),
            "manifest_output": str(work_dir / "geo_series.tsv"),
            "watcher_output_dir": str(work_dir / "geo"),
        },
        "geo_search": [
            {
                "enabled": bool(job.get("enabled", True)),
                "query": job["query"],
                "limit": int(job.get("limit") or 25),
                "search_manifest_output": str(work_dir / f"geo_search_{_safe_id(job.get('id') or index)}.tsv"),
                "manifest_output": str(work_dir / f"geo_search_{_safe_id(job.get('id') or index)}_series.tsv"),
                "watcher_output_dir": str(work_dir / f"geo_search_{_safe_id(job.get('id') or index)}"),
            }
            for index, job in enumerate(geo_search, start=1)
        ],
        "htan_offline": [
            {
                "enabled": bool(job.get("enabled", True)),
                "biospecimens": job.get("biospecimens"),
                "portal_bundle": job.get("portal_bundle"),
                "component_index": job.get("component_index"),
                "file_manifest": list(job.get("file_manifest") or []),
                "metadata_dir": list(job.get("metadata_dir") or []),
                "atlas_id": job.get("atlas_id"),
                "atlas_name": job.get("atlas_name"),
                "watcher_output_dir": str(work_dir / f"htan_{_safe_id(job.get('id') or index)}"),
            }
            for index, job in enumerate(htan, start=1)
        ],
        "zenodo_search": [
            {
                "enabled": bool(job.get("enabled", True)),
                "query": job["query"],
                "manifest_output": str(work_dir / f"zenodo_search_{_safe_id(job.get('id') or index)}.tsv"),
                "size": int(job.get("size") or 10),
                "sort": job.get("sort", "bestmatch"),
                "include_file_pattern": list(job.get("include_file_pattern") or [r"\.h5ad$"]),
                "max_asset_bytes": int(job.get("max_asset_bytes") or 1_000_000_000),
                "require_redistributable": bool(
                    job.get(
                        "require_redistributable",
                        license_policy.get("require_redistributable_for_materialization", True),
                    )
                ),
                "require_complete_asset_metadata": bool(
                    job.get(
                        "require_complete_asset_metadata",
                        license_policy.get("require_complete_asset_metadata", True),
                    )
                ),
            }
            for index, job in enumerate(strategy.get("zenodo_search", []), start=1)
        ],
        "triage": {
            "enabled": True,
            "report": str(work_dir / "curated_asset_triage.json"),
            "apply_policy": True,
            "policy_output": str(work_dir / "curated_assets.policy.tsv"),
            "max_recommended_bytes": max_recommended_bytes,
            "materialize_top_n": materialize_top_n,
            "materialize_tier": list(triage.get("materialize_tier") or ["high"]),
            "top_n": int(triage.get("top_n") or 100),
        },
        "release": {
            "min_materialized": int(release.get("min_materialized") or 1),
            "min_spatial_materialized": int(release.get("min_spatial_materialized") or 0),
            "min_single_cell_records": int(release.get("min_single_cell_records") or 1),
            "min_spatial_records": int(release.get("min_spatial_records") or 1),
            "require_recipe": bool(release.get("require_recipe", True)),
            "max_download_bytes": max_download_bytes,
            "allow_review_reason": list(license_policy.get("allow_review_reason") or ["unknown_license"]),
            "reviewer": release.get("reviewer", "public-collection-monthly"),
            "notes": release.get("notes", "Production-style public collection monthly run."),
        },
    }


def validate_strategy(strategy: dict[str, Any]) -> None:
    errors: list[str] = []
    if strategy.get("schema_version") != "bioframe.public_collection_source_strategy.v1":
        errors.append("schema_version must be bioframe.public_collection_source_strategy.v1")
    source_policy = strategy.get("source_policy")
    if not isinstance(source_policy, dict):
        errors.append("source_policy must be an object")
    else:
        include_domains = source_policy.get("include_domains")
        if not isinstance(include_domains, list) or not include_domains:
            errors.append("source_policy.include_domains must be a non-empty list")
        for required in ("single_cell_omics", "spatial_omics"):
            if isinstance(include_domains, list) and required not in include_domains:
                errors.append(f"source_policy.include_domains must include {required}")
    license_policy = strategy.get("license_policy")
    if not isinstance(license_policy, dict):
        errors.append("license_policy must be an object")
    else:
        if license_policy.get("require_redistributable_for_materialization") is not True:
            errors.append("license_policy.require_redistributable_for_materialization must be true")
        if license_policy.get("require_complete_asset_metadata") is not True:
            errors.append("license_policy.require_complete_asset_metadata must be true")
    geo = strategy.get("geo_series")
    if not isinstance(geo, dict):
        errors.append("geo_series must be an object")
    elif geo.get("enabled", True):
        accessions = geo.get("accession")
        if not isinstance(accessions, list) or not accessions or not all(str(item).strip() for item in accessions):
            errors.append("geo_series.accession must be a non-empty list when enabled")
    try:
        geo_search_jobs = _object_list(strategy.get("geo_search", []), name="geo_search")
    except ValueError as exc:
        errors.append(str(exc))
        geo_search_jobs = []
    seen_geo_ids: set[str] = set()
    for index, job in enumerate(geo_search_jobs, start=1):
        if not job.get("enabled", True):
            continue
        job_id = _safe_id(job.get("id") or index)
        if job_id in seen_geo_ids:
            errors.append(f"geo_search[{index}] has duplicate id: {job_id}")
        seen_geo_ids.add(job_id)
        if not str(job.get("query") or "").strip():
            errors.append(f"geo_search[{index}].query must be non-empty")
        if int(job.get("limit") or 0) <= 0:
            errors.append(f"geo_search[{index}].limit must be positive")
    try:
        htan_jobs = _object_list(strategy.get("htan_offline", []), name="htan_offline")
    except ValueError as exc:
        errors.append(str(exc))
        htan_jobs = []
    for index, job in enumerate(htan_jobs, start=1):
        if not job.get("enabled", True):
            continue
        if not any(job.get(key) for key in ("biospecimens", "portal_bundle", "component_index", "file_manifest", "metadata_dir")):
            errors.append(
                f"htan_offline[{index}] must provide biospecimens, portal_bundle, component_index, file_manifest, or metadata_dir"
            )
    jobs = strategy.get("zenodo_search")
    if not isinstance(jobs, list) or not jobs:
        errors.append("zenodo_search must be a non-empty list")
    else:
        seen_ids: set[str] = set()
        for index, job in enumerate(jobs, start=1):
            if not isinstance(job, dict):
                errors.append(f"zenodo_search[{index}] must be an object")
                continue
            job_id = _safe_id(job.get("id") or index)
            if job_id in seen_ids:
                errors.append(f"zenodo_search[{index}] has duplicate id: {job_id}")
            seen_ids.add(job_id)
            if not str(job.get("query") or "").strip():
                errors.append(f"zenodo_search[{index}].query must be non-empty")
            if int(job.get("size") or 0) <= 0:
                errors.append(f"zenodo_search[{index}].size must be positive")
    release = strategy.get("release")
    if not isinstance(release, dict):
        errors.append("release must be an object")
    else:
        if release.get("require_recipe") is not True:
            errors.append("release.require_recipe must be true")
        if int(release.get("min_single_cell_records") or 0) < 1:
            errors.append("release.min_single_cell_records must be at least 1")
        if int(release.get("min_spatial_records") or 0) < 1:
            errors.append("release.min_spatial_records must be at least 1")
    if errors:
        raise ValueError("invalid public collection source strategy: " + "; ".join(errors))


def _safe_id(value: object) -> str:
    text = str(value).strip().lower()
    safe = "".join(char if char.isalnum() else "_" for char in text).strip("_")
    return safe or "job"


def _object_list(value: object, *, name: str) -> list[dict[str, Any]]:
    if value in (None, ""):
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        objects: list[dict[str, Any]] = []
        for index, item in enumerate(value, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"{name}[{index}] must be an object")
            objects.append(item)
        return objects
    raise ValueError(f"{name} must be an object or list of objects")


if __name__ == "__main__":
    main()
