#!/usr/bin/env python
"""Build a bounded monthly BioFrame Atlas Foundry run report."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_root", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--repeat-run-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    report = build_report(args.run_root, version=args.version, repeat_run_root=args.repeat_run_root)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)


def build_report(run_root: Path, *, version: str, repeat_run_root: Path | None = None) -> dict[str, Any]:
    run_root = run_root.resolve()
    release_dir = run_root / "datasetops" / "releases" / version
    monthly = _read_json(run_root / "datasetops" / "logs" / "2026-06" / "monthly_run_summary.json")
    release = _read_json(release_dir / "release_summary.json")
    scale = _read_json(release_dir / "public_collection_scale_summary.json")
    source = _read_json(release_dir / "public_collection_source_coverage.json")
    scope = _read_json(release_dir / "public_collection_scope_verification.json")
    review = _read_json(release_dir / "publication_review_packet.json")
    checklist = _read_json(release_dir / "publication_acceptance_checklist.json")
    readiness = _read_json(release_dir / "publication_readiness.json")
    triage = _read_json(run_root / "run" / "curated_asset_triage.json")
    policy = _read_json(run_root / "run" / "curated_public_assets.policy.tsv.policy.json")
    materialization = _read_json(release_dir / "materialization_plan.json")
    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    samples = _read_jsonl(release_dir / "samples.jsonl")
    redistribution = _read_jsonl(release_dir / "redistribution_evidence.jsonl")
    queue = _read_json(run_root / "datasetops" / "review" / "2026-06" / "queue.json")

    repeat = _repeatability(run_root, repeat_run_root, version=version)
    return {
        "schema_version": "bioframe.atlas_foundry_bounded_monthly_report.v1",
        "project_name": "BioFrame Atlas Foundry",
        "run_root": str(run_root),
        "release_dir": str(release_dir),
        "version": version,
        "created_at": _utc_now(),
        "status": _status(release, scope, review, readiness),
        "source_coverage": {
            "summary": source.get("summary", {}),
            "monthly_sources": monthly.get("sources", {}),
            "discovery_summary": source.get("discovery_summary", {}),
        },
        "triage_funnel": _triage_funnel(
            run_root=run_root,
            monthly=monthly,
            release=release,
            triage=triage,
            materialization=materialization,
            datasets=datasets,
            redistribution=redistribution,
            queue=queue,
            checklist=checklist,
        ),
        "release_counts": release.get("counts", {}),
        "scale_summary": scale.get("counts", {}),
        "repeatability": repeat,
        "baseline_comparison": _baseline_comparison(
            release_dir=release_dir,
            datasets=datasets,
            samples=samples,
            assets=assets,
            redistribution=redistribution,
        ),
        "manual_review": _manual_review(checklist, review, readiness),
        "warnings": _warnings(source, readiness),
        "artifacts": _artifacts(run_root, release_dir, version),
    }


def render_markdown(report: dict[str, Any]) -> str:
    funnel = report.get("triage_funnel", {})
    repeat = report.get("repeatability", {})
    baseline = report.get("baseline_comparison", {})
    lines = [
        f"# BioFrame Atlas Foundry Bounded Monthly Report {report.get('version')}",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Run root: `{report.get('run_root')}`",
        f"- Release dir: `{report.get('release_dir')}`",
        "",
        "## Triage Funnel",
        "",
        "| Stage | Count |",
        "| --- | ---: |",
    ]
    for key in (
        "discovered_source_records",
        "triage_asset_candidates",
        "in_scope_release_datasets",
        "license_passed_release_datasets",
        "recipe_only_datasets",
        "materialized_datasets",
        "blocked_candidates",
        "manual_review_needed",
    ):
        lines.append(f"| `{key}` | {funnel.get(key, 0)} |")
    lines.extend(
        [
            "",
            "## Repeatability",
            "",
            f"- Status: `{repeat.get('status')}`",
            f"- Matching dataset ids: `{repeat.get('dataset_ids_match')}`",
            f"- Matching asset ids: `{repeat.get('asset_ids_match')}`",
            f"- Matching release counts: `{repeat.get('release_counts_match')}`",
            f"- Current fingerprint: `{repeat.get('current_fingerprint')}`",
            f"- Repeat fingerprint: `{repeat.get('repeat_fingerprint')}`",
            "",
            "## Baseline Comparison",
            "",
            "| Dimension | Flat spreadsheet baseline | Layered registry |",
            "| --- | --- | --- |",
        ]
    )
    for key, value in baseline.items():
        if isinstance(value, dict):
            lines.append(f"| `{key}` | {value.get('flat_manifest')} | {value.get('layered_registry')} |")
    lines.extend(["", "## Artifacts", "", "| Artifact | Path |", "| --- | --- |"])
    for key, path in (report.get("artifacts") or {}).items():
        lines.append(f"| `{key}` | `{path}` |")
    if report.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in report["warnings"])
    lines.append("")
    return "\n".join(lines)


def _triage_funnel(
    *,
    run_root: Path,
    monthly: dict[str, Any],
    release: dict[str, Any],
    triage: dict[str, Any],
    materialization: dict[str, Any],
    datasets: list[dict[str, Any]],
    redistribution: list[dict[str, Any]],
    queue: dict[str, Any],
    checklist: dict[str, Any],
) -> dict[str, Any]:
    sources = monthly.get("sources", {}) if isinstance(monthly.get("sources"), dict) else {}
    discovered = _discovered_source_records(sources) + _tsv_data_row_count(run_root / "run" / "curated_public_assets.raw.tsv")
    counts = release.get("counts", {}) if isinstance(release.get("counts"), dict) else {}
    plan_summary = materialization.get("summary", {}) if isinstance(materialization.get("summary"), dict) else {}
    required_manual = [
        item for item in checklist.get("manual_items", []) if isinstance(item, dict) and item.get("status") == "required"
    ]
    review_records = queue.get("records") or queue.get("items") or []
    return {
        "discovered_source_records": discovered,
        "triage_asset_candidates": _int(triage.get("candidate_count")) or _int(plan_summary.get("candidate_count")),
        "in_scope_release_datasets": len(datasets),
        "license_passed_release_datasets": sum(
            1 for item in redistribution if item.get("has_license_evidence") is True
        ),
        "redistributable_release_datasets": _int(counts.get("redistributable")),
        "recipe_only_datasets": sum(1 for item in datasets if item.get("release_policy") == "recipe_only"),
        "materialized_datasets": sum(1 for item in datasets if item.get("release_policy") == "materialize"),
        "blocked_candidates": _int(triage.get("blocked_count")) or _int(plan_summary.get("blocked_count")),
        "manual_review_needed": len(review_records) if isinstance(review_records, list) else _int(queue.get("records")),
        "manual_checklist_required_items": len(required_manual),
    }


def _baseline_comparison(
    *,
    release_dir: Path,
    datasets: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    redistribution: list[dict[str, Any]],
) -> dict[str, Any]:
    flat_rows = _read_tsv(release_dir / "datasets.tsv")
    missing_dataset_fields = _missing_required(flat_rows, ["dataset_id", "title", "omics_domain", "release_policy", "license"])
    sample_ids = {str(item.get("sample_id") or "") for item in samples if item.get("sample_id")}
    asset_sample_missing = sum(1 for item in assets if item.get("sample_id") and str(item.get("sample_id")) not in sample_ids)
    license_blockable = sum(
        1 for item in redistribution if item.get("redistributable") is not True and item.get("release_policy") == "materialize"
    )
    return {
        "error_discovery": {
            "flat_manifest": f"{missing_dataset_fields} missing required dataset cells found by ad hoc flat-table checks",
            "layered_registry": "schema validation, merge review, preflight audit, scope verification, and bundle verification all recorded",
        },
        "missing_fields": {
            "flat_manifest": f"dataset table alone cannot validate {len(samples)} samples and {len(assets)} assets",
            "layered_registry": f"{len(datasets)} datasets, {len(samples)} samples, and {len(assets)} assets checked as separate layers",
        },
        "license_gate": {
            "flat_manifest": "license text can be present without redistribution/materialization policy evidence",
            "layered_registry": f"{license_blockable} materialized datasets bypassed the redistributable license gate",
        },
        "sample_asset_relation": {
            "flat_manifest": "sample-asset relation must be inferred from repeated columns",
            "layered_registry": f"{asset_sample_missing} assets referenced missing sample identifiers",
        },
    }


def _repeatability(run_root: Path, repeat_run_root: Path | None, *, version: str) -> dict[str, Any]:
    current_release = run_root / "datasetops" / "releases" / version
    current = _fingerprint(current_release)
    if repeat_run_root is None:
        return {"status": "not_evaluated", "current_fingerprint": current["fingerprint"]}
    repeat_release = repeat_run_root.resolve() / "datasetops" / "releases" / version
    repeat = _fingerprint(repeat_release)
    return {
        "status": "consistent" if current["stable"] == repeat["stable"] else "different",
        "dataset_ids_match": current["stable"].get("dataset_ids") == repeat["stable"].get("dataset_ids"),
        "asset_ids_match": current["stable"].get("asset_ids") == repeat["stable"].get("asset_ids"),
        "release_counts_match": current["stable"].get("release_counts") == repeat["stable"].get("release_counts"),
        "current_fingerprint": current["fingerprint"],
        "repeat_fingerprint": repeat["fingerprint"],
        "current_stable": current["stable"],
        "repeat_stable": repeat["stable"],
    }


def _fingerprint(release_dir: Path) -> dict[str, Any]:
    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    release = _read_json(release_dir / "release_summary.json")
    stable = {
        "dataset_ids": sorted(str(item.get("dataset_id") or "") for item in datasets),
        "asset_ids": sorted(str(item.get("asset_id") or "") for item in assets),
        "release_counts": release.get("counts", {}),
    }
    payload = json.dumps(stable, sort_keys=True).encode("utf-8")
    return {"stable": stable, "fingerprint": hashlib.sha256(payload).hexdigest()}


def _discovered_source_records(sources: dict[str, Any]) -> int:
    total = 0
    cell = sources.get("cellxgene_discover", {})
    total += _int(cell.get("export", {}).get("dataset_count"))
    geo = sources.get("geo_series", {})
    total += _int(geo.get("export", {}).get("series_count"))
    htan = sources.get("htan_offline", {})
    total += _int(htan.get("total_dataset_count"))
    zenodo = sources.get("zenodo_search", {})
    total += _int(zenodo.get("total_dataset_count"))
    return total


def _manual_review(checklist: dict[str, Any], review: dict[str, Any], readiness: dict[str, Any]) -> dict[str, Any]:
    items = checklist.get("manual_items", []) if isinstance(checklist.get("manual_items"), list) else []
    return {
        "review_packet_status": review.get("status"),
        "acceptance_checklist_status": checklist.get("status"),
        "publication_readiness_status": readiness.get("status"),
        "required_items": [item.get("name") for item in items if isinstance(item, dict) and item.get("status") == "required"],
        "required_later_items": [
            item.get("name") for item in items if isinstance(item, dict) and item.get("status") == "required_later"
        ],
    }


def _status(release: dict[str, Any], scope: dict[str, Any], review: dict[str, Any], readiness: dict[str, Any]) -> str:
    counts = release.get("counts", {}) if isinstance(release.get("counts"), dict) else {}
    has_release = release.get("status") == "released" or _int(counts.get("datasets")) > 0
    if has_release and scope.get("status") == "ok" and review.get("status") == "ready_for_curator_review":
        return readiness.get("status") or "ready_for_review"
    return "incomplete"


def _warnings(source: dict[str, Any], readiness: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    if _int(source.get("warning_count")):
        warnings.append(f"source_coverage_warning_count={source.get('warning_count')}")
    if readiness.get("status") != "ready_for_publication":
        warnings.append(f"publication_readiness_status={readiness.get('status')}")
    return warnings


def _artifacts(run_root: Path, release_dir: Path, version: str) -> dict[str, str]:
    return {
        "config": str(run_root / "config.json"),
        "monthly_run_summary": str(run_root / "datasetops" / "logs" / "2026-06" / "monthly_run_summary.json"),
        "release_summary": str(release_dir / "release_summary.json"),
        "source_coverage": str(release_dir / "public_collection_source_coverage.json"),
        "scale_summary": str(release_dir / "public_collection_scale_summary.json"),
        "review_packet": str(release_dir / "publication_review_packet.json"),
        "acceptance_checklist": str(release_dir / "publication_acceptance_checklist.json"),
        "readiness": str(release_dir / "publication_readiness.json"),
        "release_delta": str(run_root / "public_registry" / f"{version}.release_delta.json"),
        "monthly_handoff": str(run_root / "public_registry" / f"{version}.monthly_handoff.json"),
    }


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _read_tsv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def _tsv_data_row_count(path: Path) -> int:
    return len(_read_tsv(path))


def _missing_required(rows: list[dict[str, str]], fields: list[str]) -> int:
    total = 0
    for row in rows:
        total += sum(1 for field in fields if not row.get(field))
    return total


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
