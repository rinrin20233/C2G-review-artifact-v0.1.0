#!/usr/bin/env python
"""Build source coverage and provenance summary for a public collection release."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--source-strategy", type=Path)
    parser.add_argument("--monthly-summary", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    report = build_source_coverage(
        args.release_dir,
        source_strategy=args.source_strategy,
        monthly_summary=args.monthly_summary,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)


def build_source_coverage(
    release_dir: Path,
    *,
    source_strategy: Path | None = None,
    monthly_summary: Path | None = None,
) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    redistribution = _read_jsonl(release_dir / "redistribution_evidence.jsonl")
    strategy = _read_json_if_exists(source_strategy) if source_strategy else {}
    monthly = _read_json_if_exists(monthly_summary) if monthly_summary else {}

    evidence_by_id = {str(row.get("dataset_id") or ""): row for row in redistribution if row.get("dataset_id")}
    assets_by_dataset: dict[str, list[dict[str, Any]]] = {}
    for asset in assets:
        assets_by_dataset.setdefault(str(asset.get("dataset_id") or ""), []).append(asset)

    sources: dict[str, dict[str, Any]] = {}
    for dataset in datasets:
        dataset_id = str(dataset.get("dataset_id") or "")
        evidence = evidence_by_id.get(dataset_id, {})
        dataset_assets = assets_by_dataset.get(dataset_id, [])
        source_key = _source_key(dataset, evidence, dataset_assets)
        record = sources.setdefault(source_key, _base_source(source_key, dataset, evidence, dataset_assets))
        _add_dataset(record, dataset)
        for asset in dataset_assets:
            _add_asset(record, asset)

    source_records = sorted(sources.values(), key=lambda item: (-int(item["dataset_count"]), str(item["source_key"])))
    strategy_sources = _strategy_sources(strategy)
    missing_configured_sources = [
        item for item in strategy_sources if not any(item["source_family"] == source.get("source_family") for source in source_records)
    ]
    warnings: list[str] = []
    for item in missing_configured_sources:
        warnings.append(f"configured source family has no release records: {item['source_family']}")

    return {
        "schema_version": "bioframe.public_collection_source_coverage.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "release_dir": str(release_dir),
        "summary": {
            "dataset_count": len(datasets),
            "asset_count": len(assets),
            "source_count": len(source_records),
            "materialized_sources": sum(1 for source in source_records if source["materialized_count"] > 0),
            "recipe_only_sources": sum(1 for source in source_records if source["recipe_only_count"] > 0),
            "single_cell_sources": sum(1 for source in source_records if source["single_cell_count"] > 0),
            "spatial_sources": sum(1 for source in source_records if source["spatial_count"] > 0),
        },
        "configured_sources": strategy_sources,
        "monthly_source_summary": monthly.get("sources", {}),
        "discovery_summary": _discovery_summary(monthly.get("sources", {})),
        "sources": source_records,
        "warning_count": len(warnings),
        "warnings": warnings,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Public Collection Source Coverage",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Release: `{report.get('release_dir')}`",
        f"- Sources: `{report.get('summary', {}).get('source_count', 0)}`",
        f"- Datasets: `{report.get('summary', {}).get('dataset_count', 0)}`",
        f"- Assets: `{report.get('summary', {}).get('asset_count', 0)}`",
        "",
        "| Source | Family | Datasets | Assets | Single-cell | Spatial | Materialized | Recipe-only |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for source in report.get("sources", []):
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{source.get('source_key')}`",
                    f"`{source.get('source_family')}`",
                    str(source.get("dataset_count")),
                    str(source.get("asset_count")),
                    str(source.get("single_cell_count")),
                    str(source.get("spatial_count")),
                    str(source.get("materialized_count")),
                    str(source.get("recipe_only_count")),
                ]
            )
            + " |"
        )
    if report.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in report["warnings"])
    discovery = report.get("discovery_summary", {})
    if isinstance(discovery, dict) and discovery:
        lines.extend(["", "## Discovery Diagnostics", ""])
        for family, summary in sorted(discovery.items()):
            lines.append(
                f"- `{family}`: candidate_files=`{summary.get('candidate_file_count', 0)}`, "
                f"skipped_files=`{summary.get('skipped_file_count', 0)}`"
            )
            skipped = summary.get("skipped_by_reason", {})
            if isinstance(skipped, dict) and skipped:
                for reason, count in sorted(skipped.items()):
                    lines.append(f"  - `{reason}`: `{count}`")
    lines.append("")
    return "\n".join(lines)


def _base_source(
    source_key: str,
    dataset: dict[str, Any],
    evidence: dict[str, Any],
    assets: list[dict[str, Any]],
) -> dict[str, Any]:
    source_manifest = _source_manifest(assets)
    return {
        "source_key": source_key,
        "source_family": _source_family(dataset, evidence, assets),
        "source_provider": evidence.get("source_provider") or _hostname(dataset.get("source_landing_page") or dataset.get("source_url")),
        "source_manifest": source_manifest,
        "landing_page": dataset.get("source_landing_page"),
        "dataset_count": 0,
        "asset_count": 0,
        "single_cell_count": 0,
        "spatial_count": 0,
        "materialized_count": 0,
        "recipe_only_count": 0,
        "redistributable_count": 0,
        "datasets": [],
    }


def _add_dataset(record: dict[str, Any], dataset: dict[str, Any]) -> None:
    record["dataset_count"] += 1
    if dataset.get("omics_domain") == "single_cell_omics":
        record["single_cell_count"] += 1
    if dataset.get("omics_domain") == "spatial_omics":
        record["spatial_count"] += 1
    if dataset.get("release_policy") == "materialize":
        record["materialized_count"] += 1
    if dataset.get("release_policy") == "recipe_only":
        record["recipe_only_count"] += 1
    if dataset.get("redistributable") is True:
        record["redistributable_count"] += 1
    record["datasets"].append(
        {
            "dataset_id": dataset.get("dataset_id"),
            "title": dataset.get("title"),
            "omics_domain": dataset.get("omics_domain"),
            "release_policy": dataset.get("release_policy"),
            "source_format": dataset.get("source_format"),
        }
    )


def _add_asset(record: dict[str, Any], asset: dict[str, Any]) -> None:
    record["asset_count"] += 1


def _source_key(dataset: dict[str, Any], evidence: dict[str, Any], assets: list[dict[str, Any]]) -> str:
    manifest = _source_manifest(assets)
    if manifest:
        return f"manifest:{Path(manifest).name}"
    provider = evidence.get("source_provider")
    if provider:
        return f"provider:{_safe_key(provider)}"
    host = _hostname(dataset.get("source_landing_page") or dataset.get("source_url"))
    if host:
        return f"host:{host}"
    return "source:unknown"


def _source_family(dataset: dict[str, Any], evidence: dict[str, Any], assets: list[dict[str, Any]]) -> str:
    manifest = (_source_manifest(assets) or "").lower()
    provider = str(evidence.get("source_provider") or "").lower()
    url = str(dataset.get("source_landing_page") or dataset.get("source_url") or "").lower()
    text = " ".join([manifest, provider, url])
    if "cellxgene" in text:
        return "cellxgene"
    if "geo" in text or "ncbi.nlm.nih.gov" in text:
        return "geo"
    if "htan" in text or "synapse" in text:
        return "htan"
    if "zenodo" in text:
        return "zenodo"
    return provider or _hostname(url) or "unknown"


def _source_manifest(assets: list[dict[str, Any]]) -> str | None:
    for asset in assets:
        notes = str(asset.get("notes") or "")
        marker = "source_manifest="
        if marker in notes:
            value = notes.split(marker, 1)[1].split(";", 1)[0].strip()
            if value:
                return value
    return None


def _strategy_sources(strategy: dict[str, Any]) -> list[dict[str, Any]]:
    if not strategy:
        return []
    sources: list[dict[str, Any]] = []
    if strategy.get("cellxgene_discover", {}).get("enabled", True):
        sources.append({"source_family": "cellxgene", "mode": "recipe_only"})
    if strategy.get("geo_series", {}).get("enabled", True):
        sources.append({"source_family": "geo", "mode": "recipe_only"})
    for job in strategy.get("htan_offline", []) or []:
        if isinstance(job, dict) and job.get("enabled", True):
            sources.append({"source_family": "htan", "mode": "recipe_only"})
    if strategy.get("zenodo_search"):
        sources.append({"source_family": "zenodo", "mode": "materialization_candidate"})
    return sources


def _discovery_summary(monthly_sources: Any) -> dict[str, Any]:
    if not isinstance(monthly_sources, dict):
        return {}
    summary: dict[str, Any] = {}
    zenodo = monthly_sources.get("zenodo_search")
    if isinstance(zenodo, dict):
        skipped = _merge_skipped_reasons(
            job.get("skipped_by_reason", {})
            for job in zenodo.get("jobs", [])
            if isinstance(job, dict)
        )
        summary["zenodo_search"] = {
            "hit_count": _int(zenodo.get("total_hit_count")),
            "candidate_file_count": _int(zenodo.get("total_candidate_file_count")),
            "skipped_file_count": _int(zenodo.get("total_skipped_file_count")),
            "dataset_count": _int(zenodo.get("total_dataset_count")),
            "asset_count": _int(zenodo.get("total_asset_count")),
            "skipped_by_reason": skipped,
        }
    return {key: value for key, value in summary.items() if any(value.get(field) for field in ("hit_count", "candidate_file_count", "skipped_file_count", "dataset_count", "asset_count"))}


def _merge_skipped_reasons(items: Any) -> dict[str, int]:
    merged: dict[str, int] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        for reason, count in item.items():
            merged[str(reason)] = merged.get(str(reason), 0) + _int(count)
    return dict(sorted(merged.items()))


def _hostname(value: Any) -> str | None:
    if not value:
        return None
    parsed = urlparse(str(value))
    return parsed.netloc.lower() or None


def _safe_key(value: Any) -> str:
    return "_".join(str(value).strip().lower().split()) or "unknown"


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _read_json_if_exists(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
