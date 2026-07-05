#!/usr/bin/env python
"""Build a BioFrame Atlas Foundry evaluation report from release evidence."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--run-root", type=Path)
    parser.add_argument("--public-registry-dir", type=Path)
    parser.add_argument("--archives-dir", type=Path)
    parser.add_argument("--repeat-release-dir", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    report = build_eval_report(
        args.release_dir,
        run_root=args.run_root,
        public_registry_dir=args.public_registry_dir,
        archives_dir=args.archives_dir,
        repeat_release_dir=args.repeat_release_dir,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)


def build_eval_report(
    release_dir: Path,
    *,
    run_root: Path | None = None,
    public_registry_dir: Path | None = None,
    archives_dir: Path | None = None,
    repeat_release_dir: Path | None = None,
) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    run_root = (run_root or _infer_run_root(release_dir)).resolve()
    release_version = _release_version(release_dir)
    public_registry_dir = (public_registry_dir or run_root / "public_registry").resolve()
    archives_dir = (archives_dir or run_root / "archives").resolve()

    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    samples = _read_jsonl(release_dir / "samples.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    redistribution = _read_jsonl(release_dir / "redistribution_evidence.jsonl")
    release_summary = _read_json(release_dir / "release_summary.json")
    materialization_plan = _read_json(release_dir / "materialization_plan.json")
    source_coverage = _read_json(release_dir / "public_collection_source_coverage.json")
    scale_summary = _read_json(release_dir / "public_collection_scale_summary.json")
    review_packet = _read_json(release_dir / "publication_review_packet.json")
    checklist = _read_json(release_dir / "publication_acceptance_checklist.json")
    scope = _read_json(release_dir / "public_collection_scope_verification.json")
    data_body = _read_json(release_dir / "public_collection_data_body_manifest.json")
    bundle_verification = _read_json(release_dir / "bundle_verification.json")
    release_delta = _read_json(public_registry_dir / f"{release_version}.release_delta.json")
    registry_verification = _read_json(public_registry_dir / "public_collection_public_registry_verification.json")
    completion = _read_json(run_root / "public_handoff" / f"{release_version}.release_completion.json")
    archive_verification = _read_json(archives_dir / f"{release_version}.publication_archive_verification.json")
    public_archive_verification = _read_json(archives_dir / f"{release_version}.public_archive_verification.json")
    deposition_metadata = _read_json(archives_dir / f"{release_version}.deposition_metadata.json")

    errors = _missing_required_errors(release_dir, datasets=datasets, assets=assets, redistribution=redistribution)
    warnings = _status_warnings(
        source_coverage=source_coverage,
        scope=scope,
        data_body=data_body,
        bundle_verification=bundle_verification,
        archive_verification=archive_verification,
        public_archive_verification=public_archive_verification,
        registry_verification=registry_verification,
        completion=completion,
    )
    metrics = _metrics(
        datasets=datasets,
        samples=samples,
        assets=assets,
        redistribution=redistribution,
        materialization_plan=materialization_plan,
        source_coverage=source_coverage,
        data_body=data_body,
        release_delta=release_delta,
        review_packet=review_packet,
        checklist=checklist,
        scope=scope,
    )
    repeat = _repeat_consistency(release_dir, repeat_release_dir)
    ablations = _ablations(datasets=datasets, assets=assets, redistribution=redistribution)
    case_studies = _case_studies(
        datasets=datasets,
        assets=assets,
        redistribution=redistribution,
        data_body=data_body,
        archive_verification=archive_verification,
        deposition_metadata=deposition_metadata,
    )
    status = "ok" if not errors else "incomplete"
    return {
        "schema_version": "bioframe.atlas_foundry_eval.v1",
        "project_name": "BioFrame Atlas Foundry",
        "eval_name": "BAF-Eval-1",
        "status": status,
        "created_at": _utc_now(),
        "release_version": release_version,
        "release_dir": str(release_dir),
        "run_root": str(run_root),
        "bounded_scope": {
            "intent": "bounded offline evaluation over the current seed public collection evidence",
            "target_sources": ["CELLxGENE", "GEO", "Zenodo", "HTAN offline exports"],
            "observed_source_coverage": source_coverage.get("summary", {}),
            "live_network_used": False,
        },
        "metrics": metrics | {"repeat_run_consistency": repeat},
        "ablations": ablations,
        "case_studies": case_studies,
        "artifact_evidence": _artifact_evidence(
            release_dir=release_dir,
            run_root=run_root,
            public_registry_dir=public_registry_dir,
            archives_dir=archives_dir,
            release_version=release_version,
            source_coverage=source_coverage,
            scale_summary=scale_summary,
            review_packet=review_packet,
            archive_verification=archive_verification,
            public_archive_verification=public_archive_verification,
            registry_verification=registry_verification,
            completion=completion,
            deposition_metadata=deposition_metadata,
        ),
        "warnings": warnings,
        "errors": errors,
    }


def render_markdown(report: dict[str, Any]) -> str:
    metrics = report.get("metrics", {})
    checksum = metrics.get("checksum_coverage", {})
    source = metrics.get("source_coverage", {})
    manual = metrics.get("manual_review_burden", {})
    lines = [
        f"# BioFrame Atlas Foundry BAF-Eval-1 {report.get('release_version')}",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Release: `{report.get('release_dir')}`",
        f"- Live network used: `{report.get('bounded_scope', {}).get('live_network_used')}`",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Candidates | {metrics.get('candidate_count', 0)} |",
        f"| License-gate passed | {metrics.get('license_gate_passed_count', 0)} |",
        f"| License-gate failed | {metrics.get('license_gate_failed_count', 0)} |",
        f"| Materialized datasets | {metrics.get('materialized_count', 0)} |",
        f"| Recipe-only datasets | {metrics.get('recipe_only_count', 0)} |",
        f"| Blocked candidates | {metrics.get('blocked_count', 0)} |",
        f"| Sources covered | {source.get('source_count', 0)} |",
        f"| Asset checksum coverage | {checksum.get('asset_checksum_ratio')} |",
        f"| Payload checksum coverage | {checksum.get('payload_checksum_ratio')} |",
        f"| Required manual items | {manual.get('required_manual_item_count', 0)} |",
        "",
        "## Ablations",
        "",
        "| Ablation | Status | Quantified effect |",
        "| --- | --- | --- |",
    ]
    for key, item in (report.get("ablations") or {}).items():
        lines.append(f"| `{key}` | `{item.get('status')}` | {item.get('quantified_effect')} |")
    lines.extend(["", "## Case Studies", ""])
    for key, item in (report.get("case_studies") or {}).items():
        if not item:
            continue
        lines.extend(
            [
                f"### {key.replace('_', ' ').title()}",
                "",
                f"- Dataset: `{item.get('dataset_id')}`",
                f"- Domain: `{item.get('omics_domain')}`",
                f"- Policy: `{item.get('release_policy')}`",
                f"- License: `{item.get('license')}`",
                f"- Source: `{item.get('source_url') or item.get('source_landing_page')}`",
                f"- Deposition artifact: `{item.get('deposition_artifact')}`",
                "",
            ]
        )
    lines.extend(["## Artifact Evidence", "", "| Artifact | Status | Path |", "| --- | --- | --- |"])
    for key, item in (report.get("artifact_evidence") or {}).items():
        lines.append(f"| `{key}` | `{item.get('status')}` | `{item.get('path')}` |")
    if report.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in report["warnings"])
    if report.get("errors"):
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- {item}" for item in report["errors"])
    lines.append("")
    return "\n".join(lines)


def _metrics(
    *,
    datasets: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    redistribution: list[dict[str, Any]],
    materialization_plan: dict[str, Any],
    source_coverage: dict[str, Any],
    data_body: dict[str, Any],
    release_delta: dict[str, Any],
    review_packet: dict[str, Any],
    checklist: dict[str, Any],
    scope: dict[str, Any],
) -> dict[str, Any]:
    plan_summary = _dict(materialization_plan.get("summary"))
    candidate_count = _int(plan_summary.get("candidate_count")) or len(datasets)
    license_pass = sum(1 for item in redistribution if item.get("redistributable") is True and item.get("has_license_evidence") is True)
    materialized = sum(1 for item in datasets if item.get("release_policy") == "materialize")
    recipe_only = sum(1 for item in datasets if item.get("release_policy") == "recipe_only")
    blocked = _int(plan_summary.get("blocked_count"))
    source_summary = _dict(source_coverage.get("summary"))
    release_delta_summary = _dict(release_delta.get("summary"))
    return {
        "candidate_count": candidate_count,
        "dataset_count": len(datasets),
        "sample_count": len(samples),
        "asset_count": len(assets),
        "license_gate_passed_count": license_pass,
        "license_gate_failed_count": max(candidate_count - license_pass, 0),
        "materialized_count": materialized,
        "recipe_only_count": recipe_only,
        "blocked_count": blocked,
        "source_coverage": {
            "source_count": _int(source_summary.get("source_count")),
            "single_cell_sources": _int(source_summary.get("single_cell_sources")),
            "spatial_sources": _int(source_summary.get("spatial_sources")),
            "materialized_sources": _int(source_summary.get("materialized_sources")),
            "recipe_only_sources": _int(source_summary.get("recipe_only_sources")),
            "warning_count": _int(source_coverage.get("warning_count")),
        },
        "checksum_coverage": _checksum_coverage(assets, data_body),
        "release_delta": release_delta_summary,
        "manual_review_burden": _manual_review_burden(review_packet, checklist, scope),
    }


def _checksum_coverage(assets: list[dict[str, Any]], data_body: dict[str, Any]) -> dict[str, Any]:
    asset_total = len(assets)
    asset_with_checksum = sum(1 for asset in assets if asset.get("checksum") or asset.get("source_sha256"))
    data_body_summary = _dict(data_body.get("summary"))
    payload_total = _int(data_body_summary.get("payload_file_count"))
    payload_with_checksum = _int(data_body_summary.get("payload_sha256_count"))
    entry_total, entry_with_checksum = _payload_counts_from_entries(data_body)
    if payload_total == 0:
        payload_total = entry_total
    if payload_with_checksum == 0:
        payload_with_checksum = entry_with_checksum
    return {
        "asset_total": asset_total,
        "asset_with_checksum": asset_with_checksum,
        "asset_checksum_ratio": _ratio(asset_with_checksum, asset_total),
        "payload_file_count": payload_total,
        "payload_with_sha256_count": payload_with_checksum,
        "payload_checksum_ratio": _ratio(payload_with_checksum, payload_total),
    }


def _manual_review_burden(
    review_packet: dict[str, Any],
    checklist: dict[str, Any],
    scope: dict[str, Any],
) -> dict[str, Any]:
    manual_items = checklist.get("manual_items", [])
    if not isinstance(manual_items, list):
        manual_items = []
    required = [item for item in manual_items if isinstance(item, dict) and _manual_item_status(item) == "required"]
    later = [item for item in manual_items if isinstance(item, dict) and _manual_item_status(item) == "required_later"]
    scope_warnings = scope.get("warnings", [])
    if not isinstance(scope_warnings, list):
        scope_warnings = []
    return {
        "review_packet_status": review_packet.get("status"),
        "required_manual_item_count": len(required),
        "required_later_manual_item_count": len(later),
        "required_manual_items": [_manual_item_name(item) for item in required],
        "required_later_manual_items": [_manual_item_name(item) for item in later],
        "scope_warning_count": len(scope_warnings),
    }


def _repeat_consistency(release_dir: Path, repeat_release_dir: Path | None) -> dict[str, Any]:
    current = _release_fingerprint(release_dir)
    if repeat_release_dir is None:
        return {
            "status": "not_evaluated",
            "reason": "repeat_release_dir not provided",
            "current_fingerprint": current,
        }
    repeat_release_dir = repeat_release_dir.resolve()
    repeat = _release_fingerprint(repeat_release_dir)
    return {
        "status": "consistent" if current == repeat else "different",
        "current_fingerprint": current,
        "repeat_fingerprint": repeat,
    }


def _ablations(
    *,
    datasets: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    redistribution: list[dict[str, Any]],
) -> dict[str, Any]:
    dataset_ids = {str(item.get("dataset_id") or "") for item in datasets}
    sample_ids = {str(item.get("sample_id") or "") for item in assets if item.get("sample_id")}
    asset_ids = {str(item.get("asset_id") or "") for item in assets}
    license_prevented = sum(
        1 for item in redistribution if item.get("redistributable") is not True or item.get("has_license_evidence") is not True
    )
    recipe_only_count = sum(1 for item in datasets if item.get("release_policy") == "recipe_only")
    return {
        "no_layered_registry": {
            "status": "would_fail_audit",
            "quantified_effect": (
                f"would collapse {len(dataset_ids)} dataset, {len(sample_ids)} sample, "
                f"and {len(asset_ids)} asset identifiers into a flat list"
            ),
            "failure_mode": "loss of collection/dataset/sample/asset boundaries weakens provenance and deduplication review",
        },
        "no_license_gate": {
            "status": "observed_blocking_needed" if license_prevented else "no_observed_violation_in_seed",
            "quantified_effect": f"{license_prevented} candidate records would lack redistributable license evidence",
            "failure_mode": "non-redistributable or unevidenced data could enter a public materialized release",
        },
        "no_recipe_only_policy": {
            "status": "coverage_loss" if recipe_only_count else "no_effect_in_seed",
            "quantified_effect": f"{recipe_only_count} recipe-only datasets would be dropped instead of retained as auditable references",
            "failure_mode": "sources that are useful but not safely redistributable would disappear from the collection",
        },
    }


def _case_studies(
    *,
    datasets: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    redistribution: list[dict[str, Any]],
    data_body: dict[str, Any],
    archive_verification: dict[str, Any],
    deposition_metadata: dict[str, Any],
) -> dict[str, Any]:
    by_dataset: dict[str, list[dict[str, Any]]] = {}
    for asset in assets:
        by_dataset.setdefault(str(asset.get("dataset_id") or ""), []).append(asset)
    evidence_by_id = {str(item.get("dataset_id") or ""): item for item in redistribution if item.get("dataset_id")}
    data_body_by_id = _data_body_by_dataset(data_body)
    spatial = _select_dataset(datasets, domain="spatial_omics")
    single = _select_dataset(datasets, domain="single_cell_omics")
    return {
        "spatial_release": _case_study(
            spatial,
            by_dataset=by_dataset,
            evidence_by_id=evidence_by_id,
            data_body_by_id=data_body_by_id,
            archive_verification=archive_verification,
            deposition_metadata=deposition_metadata,
        ),
        "single_cell_release": _case_study(
            single,
            by_dataset=by_dataset,
            evidence_by_id=evidence_by_id,
            data_body_by_id=data_body_by_id,
            archive_verification=archive_verification,
            deposition_metadata=deposition_metadata,
        ),
    }


def _case_study(
    dataset: dict[str, Any] | None,
    *,
    by_dataset: dict[str, list[dict[str, Any]]],
    evidence_by_id: dict[str, dict[str, Any]],
    data_body_by_id: dict[str, dict[str, Any]],
    archive_verification: dict[str, Any],
    deposition_metadata: dict[str, Any],
) -> dict[str, Any]:
    if dataset is None:
        return {}
    dataset_id = str(dataset.get("dataset_id") or "")
    assets = by_dataset.get(dataset_id, [])
    evidence = evidence_by_id.get(dataset_id, {})
    data_body = data_body_by_id.get(dataset_id, {})
    return {
        "dataset_id": dataset_id,
        "title": dataset.get("title"),
        "omics_domain": dataset.get("omics_domain"),
        "release_policy": dataset.get("release_policy"),
        "license": dataset.get("license"),
        "source_url": dataset.get("source_url"),
        "source_landing_page": dataset.get("source_landing_page"),
        "source_checksum": dataset.get("source_sha256") or evidence.get("source_checksum"),
        "asset_ids": [asset.get("asset_id") for asset in assets],
        "release_manifest": dataset.get("release_manifest"),
        "redistribution_status": evidence.get("redistribution_status"),
        "payload_file_count": data_body.get("payload_file_count"),
        "payload_sha256_count": data_body.get("payload_sha256_count"),
        "archive_status": archive_verification.get("status"),
        "deposition_artifact": deposition_metadata.get("metadata_file")
        or deposition_metadata.get("record_url")
        or deposition_metadata.get("archive_manifest"),
    }


def _artifact_evidence(
    *,
    release_dir: Path,
    run_root: Path,
    public_registry_dir: Path,
    archives_dir: Path,
    release_version: str,
    source_coverage: dict[str, Any],
    scale_summary: dict[str, Any],
    review_packet: dict[str, Any],
    archive_verification: dict[str, Any],
    public_archive_verification: dict[str, Any],
    registry_verification: dict[str, Any],
    completion: dict[str, Any],
    deposition_metadata: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    return {
        "release_dir": _artifact("present", release_dir),
        "source_coverage": _artifact(source_coverage.get("status"), release_dir / "public_collection_source_coverage.json"),
        "scale_summary": _artifact(scale_summary.get("status"), release_dir / "public_collection_scale_summary.json"),
        "review_packet": _artifact(review_packet.get("status"), release_dir / "publication_review_packet.json"),
        "release_delta": _artifact("present", public_registry_dir / f"{release_version}.release_delta.json"),
        "registry_verification": _artifact(registry_verification.get("status"), public_registry_dir / "public_collection_public_registry_verification.json"),
        "archive_verification": _artifact(archive_verification.get("status"), archives_dir / f"{release_version}.publication_archive_verification.json"),
        "public_archive_verification": _artifact(public_archive_verification.get("status"), archives_dir / f"{release_version}.public_archive_verification.json"),
        "deposition_metadata": _artifact(deposition_metadata.get("status") or "present", archives_dir / f"{release_version}.deposition_metadata.json"),
        "release_completion": _artifact(completion.get("status"), run_root / "public_handoff" / f"{release_version}.release_completion.json"),
    }


def _artifact(status: Any, path: Path) -> dict[str, Any]:
    return {"status": status or ("present" if path.exists() else "missing"), "path": str(path), "exists": path.exists()}


def _status_warnings(**items: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    for name, item in items.items():
        if not item:
            warnings.append(f"{name}=missing")
            continue
        status = item.get("status")
        if status and status not in {"ok", "ready_for_publication", "ready_for_curator_review", "small_seed"}:
            warnings.append(f"{name}_status={status}")
        if _int(item.get("warning_count")):
            warnings.append(f"{name}_warning_count={item.get('warning_count')}")
    return warnings


def _missing_required_errors(
    release_dir: Path,
    *,
    datasets: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    redistribution: list[dict[str, Any]],
) -> list[str]:
    errors: list[str] = []
    for filename in ("datasets.jsonl", "assets.jsonl", "redistribution_evidence.jsonl"):
        if not (release_dir / filename).exists():
            errors.append(f"missing {filename}")
    if not datasets:
        errors.append("no datasets in release")
    if datasets and not assets:
        errors.append("no assets in release")
    if datasets and not redistribution:
        errors.append("no redistribution evidence in release")
    return errors


def _select_dataset(datasets: list[dict[str, Any]], *, domain: str) -> dict[str, Any] | None:
    matches = [item for item in datasets if item.get("omics_domain") == domain]
    materialized = [item for item in matches if item.get("release_policy") == "materialize"]
    return (materialized or matches or [None])[0]


def _release_fingerprint(release_dir: Path) -> dict[str, Any]:
    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    redistribution = _read_jsonl(release_dir / "redistribution_evidence.jsonl")
    return {
        "dataset_ids": sorted(str(item.get("dataset_id") or "") for item in datasets),
        "asset_ids": sorted(str(item.get("asset_id") or "") for item in assets),
        "redistribution_dataset_ids": sorted(str(item.get("dataset_id") or "") for item in redistribution),
        "materialized_count": sum(1 for item in datasets if item.get("release_policy") == "materialize"),
        "recipe_only_count": sum(1 for item in datasets if item.get("release_policy") == "recipe_only"),
    }


def _data_body_by_dataset(data_body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    entries = data_body.get("data_body") or data_body.get("datasets") or []
    if isinstance(entries, list):
        for item in entries:
            if isinstance(item, dict) and item.get("dataset_id"):
                result[str(item["dataset_id"])] = item
    return result


def _payload_counts_from_entries(data_body: dict[str, Any]) -> tuple[int, int]:
    total = 0
    with_sha = 0
    for item in _data_body_by_dataset(data_body).values():
        files = item.get("payload_files")
        if isinstance(files, list):
            total += len(files)
            with_sha += sum(1 for file_item in files if isinstance(file_item, dict) and file_item.get("sha256"))
        else:
            total += _int(item.get("payload_file_count"))
            with_sha += _int(item.get("payload_sha256_count"))
    return total, with_sha


def _manual_item_status(item: dict[str, Any]) -> str:
    return str(item.get("timing") or item.get("status") or "")


def _manual_item_name(item: dict[str, Any]) -> str:
    return str(item.get("id") or item.get("name") or "")


def _infer_run_root(release_dir: Path) -> Path:
    parents = list(release_dir.resolve().parents)
    if len(parents) >= 3 and parents[0].name == "releases" and parents[1].name == "datasetops":
        return parents[2]
    if "datasetops" in [parent.name for parent in parents]:
        for parent in parents:
            if parent.name == "datasetops":
                return parent.parent
    return release_dir.parent


def _release_version(release_dir: Path) -> str:
    release_summary = _read_json(release_dir / "release_summary.json")
    return str(release_summary.get("collection_version") or release_summary.get("version") or release_dir.name)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 6) if whole else None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
