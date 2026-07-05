#!/usr/bin/env python
"""Write a monthly operator handoff for a public collection candidate."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import hashlib


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--month", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    handoff = build_monthly_handoff(args.root, month=args.month, version=args.version)
    output_json = args.output_json or args.root / "public_registry" / f"{args.version}.monthly_handoff.json"
    output_md = args.output_md or output_json.with_suffix(".md")
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(handoff, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    output_md.write_text(render_markdown(handoff), encoding="utf-8")
    print(json.dumps({"status": handoff["status"], "json": str(output_json), "markdown": str(output_md)}, sort_keys=True))


def build_monthly_handoff(root: Path, *, month: str, version: str) -> dict[str, Any]:
    root = root.resolve()
    release_dir = root / "datasetops" / "releases" / version
    log_dir = root / "datasetops" / "logs" / month
    registry_dir = root / "public_registry"

    release_summary = _read_json_if_exists(release_dir / "release_summary.json")
    monthly_run = _read_json_if_exists(log_dir / "monthly_release_run.json")
    monthly_summary = _read_json_if_exists(log_dir / "monthly_run_summary.json")
    review_packet = _read_json_if_exists(release_dir / "publication_review_packet.json")
    acceptance = _read_json_if_exists(release_dir / "publication_acceptance_checklist.json")
    lifecycle = _read_json_if_exists(release_dir / "publication_lifecycle_audit.json")
    readiness = _read_json_if_exists(release_dir / "publication_readiness.json")
    source_coverage = _read_json_if_exists(release_dir / "public_collection_source_coverage.json")
    scope = _read_json_if_exists(release_dir / "public_collection_scope_verification.json")
    data_body = _read_json_if_exists(release_dir / "public_collection_data_body_manifest.json")
    scale_summary = _read_json_if_exists(release_dir / "public_collection_scale_summary.json")
    release_delta = _read_json_if_exists(registry_dir / f"{version}.release_delta.json")
    dashboard = _read_json_if_exists(registry_dir / "public_collection_operations_dashboard.json")
    portal = _read_json_if_exists(registry_dir / "public_collection_portal_manifest.json")
    registry_verification = _read_json_if_exists(registry_dir / "public_collection_public_registry_verification.json")

    artifacts = _artifact_group(
        {
            "release_summary": release_dir / "release_summary.json",
            "monthly_release_run": log_dir / "monthly_release_run.json",
            "monthly_run_summary": log_dir / "monthly_run_summary.json",
            "source_strategy": root / "run" / "source_strategy.json",
            "collections_tsv": release_dir / "collections.tsv",
            "datasets_tsv": release_dir / "datasets.tsv",
            "samples_tsv": release_dir / "samples.tsv",
            "assets_tsv": release_dir / "assets.tsv",
            "data_access_manifest": release_dir / "data_access_manifest.tsv",
            "redistribution_evidence": release_dir / "redistribution_evidence.tsv",
            "reproducibility_recipe": release_dir / "reproducibility_recipe.json",
            "materialization_plan": release_dir / "materialization_plan.json",
            "source_coverage": release_dir / "public_collection_source_coverage.json",
            "scope_verification": release_dir / "public_collection_scope_verification.json",
            "data_body_manifest": release_dir / "public_collection_data_body_manifest.json",
            "scale_summary": release_dir / "public_collection_scale_summary.json",
            "publication_review_packet": release_dir / "publication_review_packet.json",
            "publication_acceptance_checklist": release_dir / "publication_acceptance_checklist.json",
            "publication_lifecycle_audit": release_dir / "publication_lifecycle_audit.json",
            "publication_readiness": release_dir / "publication_readiness.json",
            "release_delta": registry_dir / f"{version}.release_delta.json",
            "operations_dashboard": registry_dir / "public_collection_operations_dashboard.json",
            "portal_manifest": registry_dir / "public_collection_portal_manifest.json",
            "public_registry_verification": registry_dir / "public_collection_public_registry_verification.json",
        }
    )
    missing_artifacts = [name for name, record in artifacts.items() if not record.get("exists")]
    status = _handoff_status(
        review_packet=review_packet,
        acceptance=acceptance,
        lifecycle=lifecycle,
        readiness=readiness,
        scope=scope,
        data_body=data_body,
        registry_verification=registry_verification,
        missing_artifacts=missing_artifacts,
    )
    return {
        "schema_version": "bioframe.public_collection_monthly_handoff.v1",
        "status": status,
        "created_at": _utc_now(),
        "root": str(root),
        "month": month,
        "release_version": version,
        "release_dir": str(release_dir),
        "summary": {
            "monthly_release_status": monthly_run.get("status"),
            "monthly_summary_status": monthly_summary.get("status"),
            "release_status": release_summary.get("status"),
            "review_packet_status": review_packet.get("status"),
            "acceptance_status": acceptance.get("status"),
            "lifecycle_status": lifecycle.get("status"),
            "publication_readiness_status": readiness.get("status"),
            "scope_status": scope.get("status"),
            "data_body_status": data_body.get("status"),
            "public_registry_status": registry_verification.get("status"),
        },
        "release_counts": _release_counts(release_summary, review_packet, data_body),
        "source_coverage_summary": source_coverage.get("summary", {}),
        "data_body_summary": data_body.get("summary", {}),
        "scale_summary": {
            "status": scale_summary.get("status"),
            "scale_class": scale_summary.get("scale_class"),
            "counts": scale_summary.get("counts", {}),
            "ratios": scale_summary.get("ratios", {}),
        },
        "release_delta_summary": release_delta.get("summary", {}),
        "dashboard_status_counts": dashboard.get("status_counts", {}),
        "portal_summary": portal.get("summary", {}),
        "artifacts": artifacts,
        "missing_artifacts": missing_artifacts,
        "next_actions": _next_actions(status, review_packet=review_packet, acceptance=acceptance, readiness=readiness),
    }


def render_markdown(handoff: dict[str, Any]) -> str:
    summary = handoff.get("summary", {})
    counts = handoff.get("release_counts", {})
    data_body = handoff.get("data_body_summary", {})
    scale = handoff.get("scale_summary", {}) if isinstance(handoff.get("scale_summary"), dict) else {}
    lines = [
        f"# Public Collection Monthly Handoff {handoff.get('release_version')}",
        "",
        f"- Status: `{handoff.get('status')}`",
        f"- Month: `{handoff.get('month')}`",
        f"- Release directory: `{handoff.get('release_dir')}`",
        f"- Scale class: `{scale.get('scale_class')}`",
        "",
        "## Gate Summary",
        "",
    ]
    for key in (
        "monthly_release_status",
        "release_status",
        "review_packet_status",
        "acceptance_status",
        "lifecycle_status",
        "publication_readiness_status",
        "scope_status",
        "data_body_status",
        "public_registry_status",
    ):
        lines.append(f"- `{key}`: `{summary.get(key)}`")
    lines.extend(["", "## Counts", ""])
    for key in ("datasets", "materialized", "recipe_only", "single_cell_records", "spatial_records"):
        if key in counts:
            lines.append(f"- `{key}`: `{counts.get(key)}`")
    lines.extend(["", "## Data Body", ""])
    if isinstance(data_body, dict) and data_body:
        for key in ("data_body_dataset_count", "materialized_dataset_count", "payload_file_count", "payload_bytes"):
            if key in data_body:
                lines.append(f"- `{key}`: `{data_body.get(key)}`")
    else:
        lines.append("No data body summary recorded.")
    missing = handoff.get("missing_artifacts") or []
    lines.extend(["", "## Missing Artifacts", ""])
    lines.extend([f"- `{item}`" for item in missing] if missing else ["None."])
    lines.extend(["", "## Next Actions", ""])
    lines.extend(f"- {item}" for item in handoff.get("next_actions", []))
    lines.extend(["", "## Artifacts", ""])
    lines.extend(["| Name | Exists | Bytes | SHA-256 |", "|---|---:|---:|---|"])
    for name, record in sorted((handoff.get("artifacts") or {}).items()):
        lines.append(
            "| "
            + " | ".join(
                [
                    str(name),
                    str(record.get("exists")),
                    str(record.get("bytes") if record.get("bytes") is not None else ""),
                    str(record.get("sha256") or ""),
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def _handoff_status(
    *,
    review_packet: dict[str, Any],
    acceptance: dict[str, Any],
    lifecycle: dict[str, Any],
    readiness: dict[str, Any],
    scope: dict[str, Any],
    data_body: dict[str, Any],
    registry_verification: dict[str, Any],
    missing_artifacts: list[str],
) -> str:
    core_artifacts = {
        "release_summary",
        "monthly_release_run",
        "monthly_run_summary",
        "source_strategy",
        "collections_tsv",
        "datasets_tsv",
        "samples_tsv",
        "assets_tsv",
        "data_access_manifest",
        "redistribution_evidence",
        "reproducibility_recipe",
        "materialization_plan",
        "source_coverage",
        "scope_verification",
        "data_body_manifest",
        "scale_summary",
        "publication_review_packet",
        "publication_acceptance_checklist",
        "publication_lifecycle_audit",
        "publication_readiness",
        "release_delta",
        "operations_dashboard",
        "portal_manifest",
        "public_registry_verification",
    }
    if core_artifacts.intersection(missing_artifacts):
        return "not_ready"
    if registry_verification.get("status") not in {None, "ok"}:
        return "blocked"
    if scope.get("status") not in {None, "ok"}:
        return "blocked"
    if data_body.get("status") not in {None, "ok"}:
        return "blocked"
    if readiness.get("status") == "ready_for_deposition":
        return "ready_for_deposition"
    if lifecycle.get("status") == "approved":
        return "approved_for_publication_prepare"
    if acceptance.get("status") == "ready_for_curator_acceptance" and review_packet.get("status") == "ready_for_curator_review":
        return "ready_for_curator_acceptance"
    if review_packet.get("status") == "ready_for_curator_review":
        return "ready_for_curator_review"
    return "not_ready"


def _next_actions(
    status: str,
    *,
    review_packet: dict[str, Any],
    acceptance: dict[str, Any],
    readiness: dict[str, Any],
) -> list[str]:
    if status == "ready_for_deposition":
        return ["Upload the prepared archive externally, record DOI/URL evidence, then complete publication handoff."]
    if status == "approved_for_publication_prepare":
        return ["Run prepare_public_collection_publication.py to create the external deposition archive and instructions."]
    if status == "ready_for_curator_acceptance":
        return ["Curator should review publication_acceptance_checklist.json and record acceptance/approval if evidence is sufficient."]
    if status == "ready_for_curator_review":
        return ["Curator should inspect publication_review_packet.json and publication_acceptance_checklist.json."]
    if review_packet.get("status") not in {None, "ready_for_curator_review"}:
        return ["Fix review-packet gates before curator acceptance."]
    if acceptance.get("status") not in {None, "ready_for_curator_acceptance"}:
        return ["Fix acceptance-checklist gates before approval."]
    if readiness.get("status") not in {None, "ready_for_review", "ready_for_deposition"}:
        return ["Inspect publication_readiness.json and repair failed publication gates."]
    return ["Inspect missing or failed monthly artifacts before curator review."]


def _release_counts(
    release_summary: dict[str, Any],
    review_packet: dict[str, Any],
    data_body: dict[str, Any],
) -> dict[str, Any]:
    counts = {}
    for source in (
        release_summary.get("summary", {}),
        release_summary.get("counts", {}),
        review_packet.get("release_counts", {}),
        data_body.get("summary", {}).get("release_summary_counts", {}),
    ):
        if isinstance(source, dict):
            counts.update({key: value for key, value in source.items() if value is not None})
    return counts


def _artifact_group(paths: dict[str, Path]) -> dict[str, dict[str, Any]]:
    return {name: _artifact_record(path) for name, path in paths.items()}


def _artifact_record(path: Path) -> dict[str, Any]:
    path = path.resolve()
    if not path.exists():
        return {"path": str(path), "exists": False, "bytes": None, "sha256": None}
    return {"path": str(path), "exists": True, "bytes": path.stat().st_size, "sha256": _sha256_file(path)}


def _read_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
