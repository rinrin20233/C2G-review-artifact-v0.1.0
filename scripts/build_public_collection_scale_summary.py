#!/usr/bin/env python
"""Build a scale and growth summary for a public collection release."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--source-coverage", type=Path)
    parser.add_argument("--scope-verification", type=Path)
    parser.add_argument("--data-body-manifest", type=Path)
    parser.add_argument("--release-delta", type=Path)
    parser.add_argument("--monthly-handoff", type=Path)
    parser.add_argument("--min-datasets-for-large-scale", type=int, default=1000)
    parser.add_argument("--min-sources-for-large-scale", type=int, default=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    report = build_scale_summary(
        args.release_dir,
        source_coverage=args.source_coverage,
        scope_verification=args.scope_verification,
        data_body_manifest=args.data_body_manifest,
        release_delta=args.release_delta,
        monthly_handoff=args.monthly_handoff,
        min_datasets_for_large_scale=args.min_datasets_for_large_scale,
        min_sources_for_large_scale=args.min_sources_for_large_scale,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)


def build_scale_summary(
    release_dir: Path,
    *,
    source_coverage: Path | None = None,
    scope_verification: Path | None = None,
    data_body_manifest: Path | None = None,
    release_delta: Path | None = None,
    monthly_handoff: Path | None = None,
    min_datasets_for_large_scale: int = 1000,
    min_sources_for_large_scale: int = 3,
) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    release_summary = _read_json_if_exists(release_dir / "release_summary.json")
    materialization_plan = _read_json_if_exists(release_dir / "materialization_plan.json")
    source_coverage_data = _read_json_if_exists(source_coverage or release_dir / "public_collection_source_coverage.json")
    scope_data = _read_json_if_exists(scope_verification or release_dir / "public_collection_scope_verification.json")
    data_body_data = _read_json_if_exists(data_body_manifest or release_dir / "public_collection_data_body_manifest.json")
    release_delta_data = _read_json_if_exists(release_delta)
    handoff_data = _read_json_if_exists(monthly_handoff)

    datasets = _read_jsonl_if_exists(release_dir / "datasets.jsonl")
    samples = _read_jsonl_if_exists(release_dir / "samples.jsonl")
    assets = _read_jsonl_if_exists(release_dir / "assets.jsonl")
    counts = _counts(release_summary, datasets=datasets, samples=samples, assets=assets)
    domain_summary = _domain_summary(datasets)
    policy_summary = _policy_summary(datasets)
    data_body_summary = data_body_data.get("summary", {}) if isinstance(data_body_data.get("summary"), dict) else {}
    source_summary = (
        source_coverage_data.get("summary", {}) if isinstance(source_coverage_data.get("summary"), dict) else {}
    )
    discovery_summary = (
        source_coverage_data.get("discovery_summary", {})
        if isinstance(source_coverage_data.get("discovery_summary"), dict)
        else {}
    )
    scale_class = _scale_class(
        counts,
        source_summary,
        min_datasets_for_large_scale=min_datasets_for_large_scale,
        min_sources_for_large_scale=min_sources_for_large_scale,
    )
    errors = _errors(
        source_coverage=source_coverage_data,
        scope=scope_data,
        data_body=data_body_data,
        handoff=handoff_data,
    )
    status = "failed" if errors else ("ok" if scale_class == "large_scale" else "small_seed")
    return {
        "schema_version": "bioframe.public_collection_scale_summary.v1",
        "status": status,
        "created_at": _utc_now(),
        "release_version": release_summary.get("collection_version") or release_dir.name,
        "release_dir": str(release_dir),
        "scale_class": scale_class,
        "thresholds": {
            "min_datasets_for_large_scale": min_datasets_for_large_scale,
            "min_sources_for_large_scale": min_sources_for_large_scale,
        },
        "counts": counts,
        "domain_summary": domain_summary,
        "release_policy_summary": policy_summary,
        "source_coverage_summary": source_summary,
        "discovery_summary": discovery_summary,
        "data_body_summary": data_body_summary,
        "materialization_plan_summary": materialization_plan.get("summary", {}),
        "release_delta_summary": release_delta_data.get("summary", {}),
        "monthly_handoff_status": handoff_data.get("status"),
        "ratios": _ratios(counts, data_body_summary),
        "errors": errors,
    }


def render_markdown(report: dict[str, Any]) -> str:
    counts = report.get("counts", {})
    ratios = report.get("ratios", {})
    data_body = report.get("data_body_summary", {})
    lines = [
        f"# Public Collection Scale Summary {report.get('release_version')}",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Scale class: `{report.get('scale_class')}`",
        f"- Datasets: `{counts.get('datasets', 0)}`",
        f"- Samples: `{counts.get('samples', 0)}`",
        f"- Assets: `{counts.get('assets', 0)}`",
        f"- Materialized datasets: `{counts.get('materialized', 0)}`",
        f"- Recipe-only datasets: `{counts.get('recipe_only', 0)}`",
        f"- Materialized ratio: `{ratios.get('materialized_dataset_ratio')}`",
        f"- Payload files: `{data_body.get('payload_file_count', 0)}`",
        f"- Payload bytes: `{data_body.get('payload_bytes', 0)}`",
    ]
    discovery = report.get("discovery_summary", {})
    if isinstance(discovery, dict):
        zenodo = discovery.get("zenodo_search", {})
        if isinstance(zenodo, dict) and zenodo:
            lines.append(f"- Zenodo candidate files: `{zenodo.get('candidate_file_count', 0)}`")
            lines.append(f"- Zenodo skipped files: `{zenodo.get('skipped_file_count', 0)}`")
            skipped = zenodo.get("skipped_by_reason", {})
            if isinstance(skipped, dict) and skipped:
                reasons = ", ".join(f"{key}={value}" for key, value in sorted(skipped.items()))
                lines.append(f"- Zenodo skip reasons: `{reasons}`")
    lines.extend(
        [
            "",
            "## Domains",
            "",
            "| Domain | Datasets | Materialized | Recipe-only |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for domain, summary in sorted((report.get("domain_summary") or {}).items()):
        lines.append(
            f"| `{domain}` | {summary.get('datasets', 0)} | {summary.get('materialize', 0)} | {summary.get('recipe_only', 0)} |"
        )
    if report.get("errors"):
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- {item}" for item in report["errors"])
    lines.append("")
    return "\n".join(lines)


def _counts(
    release_summary: dict[str, Any],
    *,
    datasets: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    assets: list[dict[str, Any]],
) -> dict[str, int]:
    counts = release_summary.get("counts", {}) if isinstance(release_summary.get("counts"), dict) else {}
    result = {key: _int(value) for key, value in counts.items()}
    result.setdefault("datasets", len(datasets))
    result.setdefault("samples", len(samples))
    result.setdefault("assets", len(assets))
    result.setdefault("materialized", sum(1 for item in datasets if item.get("release_policy") == "materialize"))
    result.setdefault("recipe_only", sum(1 for item in datasets if item.get("release_policy") == "recipe_only"))
    result.setdefault("single_cell_records", sum(1 for item in datasets if item.get("omics_domain") == "single_cell_omics"))
    result.setdefault("spatial_records", sum(1 for item in datasets if item.get("omics_domain") == "spatial_omics"))
    return result


def _domain_summary(datasets: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for dataset in datasets:
        domain = str(dataset.get("omics_domain") or "unknown")
        policy = str(dataset.get("release_policy") or "unknown")
        record = summary.setdefault(domain, {"datasets": 0, "materialize": 0, "recipe_only": 0, "unknown": 0})
        record["datasets"] += 1
        record[policy] = record.get(policy, 0) + 1
    return summary


def _policy_summary(datasets: list[dict[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for dataset in datasets:
        policy = str(dataset.get("release_policy") or "unknown")
        summary[policy] = summary.get(policy, 0) + 1
    return summary


def _scale_class(
    counts: dict[str, int],
    source_summary: dict[str, Any],
    *,
    min_datasets_for_large_scale: int,
    min_sources_for_large_scale: int,
) -> str:
    if counts.get("datasets", 0) >= min_datasets_for_large_scale and _int(source_summary.get("source_count")) >= min_sources_for_large_scale:
        return "large_scale"
    if counts.get("datasets", 0) >= 100:
        return "medium_scale"
    return "seed_scale"


def _ratios(counts: dict[str, int], data_body_summary: dict[str, Any]) -> dict[str, float | None]:
    dataset_count = counts.get("datasets", 0)
    materialized = counts.get("materialized", 0)
    data_body_count = _int(data_body_summary.get("data_body_dataset_count"))
    return {
        "materialized_dataset_ratio": round(materialized / dataset_count, 6) if dataset_count else None,
        "data_body_dataset_ratio": round(data_body_count / dataset_count, 6) if dataset_count else None,
    }


def _errors(
    *,
    source_coverage: dict[str, Any],
    scope: dict[str, Any],
    data_body: dict[str, Any],
    handoff: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    if source_coverage and source_coverage.get("status") != "ok":
        errors.append(f"source_coverage_status={source_coverage.get('status')}")
    if scope and scope.get("status") != "ok":
        errors.append(f"scope_status={scope.get('status')}")
    if data_body and data_body.get("status") != "ok":
        errors.append(f"data_body_status={data_body.get('status')}")
    if handoff and handoff.get("status") == "not_ready":
        errors.append("monthly_handoff_status=not_ready")
    return errors


def _read_json_if_exists(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _read_jsonl_if_exists(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
