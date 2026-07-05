#!/usr/bin/env python
"""Write a curator-facing review packet for a public collection build."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_root", type=Path, help="Outer run root used by run_public_collection_monthly.sh")
    parser.add_argument("--month", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()

    packet = build_review_packet(args.run_root, month=args.month, version=args.version)
    release_dir = args.run_root / "datasetops" / "releases" / args.version
    release_dir.mkdir(parents=True, exist_ok=True)
    json_path = release_dir / "publication_review_packet.json"
    md_path = release_dir / "publication_review_packet.md"
    json_path.write_text(json.dumps(packet, indent=2, sort_keys=True), encoding="utf-8")
    md_path.write_text(render_markdown(packet), encoding="utf-8")
    print(json.dumps({"status": packet["status"], "json": str(json_path), "markdown": str(md_path)}, sort_keys=True))


def build_review_packet(run_root: Path, *, month: str, version: str) -> dict[str, Any]:
    datasetops = run_root / "datasetops"
    release_dir = datasetops / "releases" / version
    monthly_summary_path = datasetops / "logs" / month / "monthly_run_summary.json"
    release_summary_path = release_dir / "release_summary.json"
    audit_path = release_dir / "audit_report.json"
    bundle_verification_path = release_dir / "bundle_verification.json"
    materialization_plan_path = release_dir / "materialization_plan.json"
    source_coverage_path = release_dir / "public_collection_source_coverage.json"
    scope_verification_path = release_dir / "public_collection_scope_verification.json"
    data_body_manifest_path = release_dir / "public_collection_data_body_manifest.json"
    scale_summary_path = release_dir / "public_collection_scale_summary.json"
    source_strategy_path = run_root / "run" / "source_strategy.json"

    monthly_summary = _read_json_if_exists(monthly_summary_path)
    release_summary = _read_json_if_exists(release_summary_path)
    audit = _read_json_if_exists(audit_path)
    bundle_verification = _read_json_if_exists(bundle_verification_path)
    materialization_plan = _read_json_if_exists(materialization_plan_path)
    source_coverage = _read_json_if_exists(source_coverage_path)
    scope_verification = _read_json_if_exists(scope_verification_path)
    data_body_manifest = _read_json_if_exists(data_body_manifest_path)
    scale_summary = _read_json_if_exists(scale_summary_path)
    source_strategy = _read_json_if_exists(source_strategy_path)

    artifacts = [
        _artifact("source_strategy", source_strategy_path),
        _artifact("monthly_run_summary", monthly_summary_path),
        _artifact("monthly_release_run", datasetops / "logs" / month / "monthly_release_run.json"),
        _artifact("collection", release_dir / "collection.json"),
        _artifact("audit_report", audit_path),
        _artifact("release_summary", release_summary_path),
        _artifact("materialization_plan_json", materialization_plan_path),
        _artifact("materialization_plan_md", release_dir / "materialization_plan.md"),
        _artifact("source_coverage", source_coverage_path),
        _artifact("source_coverage_md", release_dir / "public_collection_source_coverage.md"),
        _artifact("scope_verification", scope_verification_path),
        _artifact("scope_verification_md", release_dir / "public_collection_scope_verification.md"),
        _artifact("data_body_manifest", data_body_manifest_path),
        _artifact("data_body_manifest_md", release_dir / "public_collection_data_body_manifest.md"),
        _artifact("scale_summary", scale_summary_path),
        _artifact("scale_summary_md", release_dir / "public_collection_scale_summary.md"),
        _artifact("reproducibility_recipe_json", release_dir / "reproducibility_recipe.json"),
        _artifact("reproducibility_recipe_md", release_dir / "reproducibility_recipe.md"),
        _artifact("collections_tsv", release_dir / "collections.tsv"),
        _artifact("collections_jsonl", release_dir / "collections.jsonl"),
        _artifact("datasets_tsv", release_dir / "datasets.tsv"),
        _artifact("datasets_jsonl", release_dir / "datasets.jsonl"),
        _artifact("samples_tsv", release_dir / "samples.tsv"),
        _artifact("samples_jsonl", release_dir / "samples.jsonl"),
        _artifact("assets_tsv", release_dir / "assets.tsv"),
        _artifact("assets_jsonl", release_dir / "assets.jsonl"),
        _artifact("data_access_manifest_tsv", release_dir / "data_access_manifest.tsv"),
        _artifact("data_access_manifest_jsonl", release_dir / "data_access_manifest.jsonl"),
        _artifact("redistribution_evidence_tsv", release_dir / "redistribution_evidence.tsv"),
        _artifact("redistribution_evidence_jsonl", release_dir / "redistribution_evidence.jsonl"),
        _artifact("bundle_manifest", release_dir / "bundle_manifest.json"),
        _artifact("bundle_verification", bundle_verification_path),
        _artifact("checksums", release_dir / "checksums.json"),
        _artifact("citation", release_dir / "CITATION.cff"),
        _artifact("readme", release_dir / "README.md"),
    ]

    counts = release_summary.get("counts", {}) if isinstance(release_summary, dict) else {}
    audit_summary = audit.get("summary", {}) if isinstance(audit.get("summary"), dict) else {}
    audit_requirements = audit.get("requirements", {}) if isinstance(audit.get("requirements"), dict) else {}
    gates = {
        "monthly_run_released": monthly_summary.get("status") == "released",
        "audit_ok": audit.get("status") == "ok",
        "bundle_verification_ok": bundle_verification.get("status") == "ok",
        "materialization_plan_present": bool(materialization_plan.get("summary")),
        "source_coverage_present": not source_coverage or source_coverage.get("status") == "ok",
        "data_body_manifest_ok": not data_body_manifest or data_body_manifest.get("status") == "ok",
        "scale_summary_present": bool(scale_summary) and scale_summary.get("status") in {"ok", "small_seed"},
        "has_materialized_data": int(counts.get("materialized") or 0) >= 1,
        "has_recipe_records": int(counts.get("recipe_only") or 0) >= 1,
        "single_cell_coverage": int(audit_summary.get("single_cell_record_count") or 0)
        >= int(audit_requirements.get("min_single_cell_records") or 0),
        "spatial_coverage": int(audit_summary.get("spatial_record_count") or 0)
        >= int(audit_requirements.get("min_spatial_records") or 0),
        "scope_verification_ok": not scope_verification or scope_verification.get("status") == "ok",
        "all_required_artifacts_exist": all(
            item["exists"]
            or item["name"].startswith(("source_coverage", "scope_verification", "data_body_manifest", "scale_summary"))
            for item in artifacts
        ),
    }
    status = "ready_for_curator_review" if all(gates.values()) else "not_ready"
    return {
        "schema_version": "bioframe.public_collection_review_packet.v1",
        "created_at": _utc_now(),
        "status": status,
        "month": month,
        "version": version,
        "run_root": str(run_root),
        "release_dir": str(release_dir),
        "gates": gates,
        "release_counts": counts,
        "source_strategy": {
            "schema_version": source_strategy.get("schema_version"),
            "name": source_strategy.get("name"),
            "source_policy": source_strategy.get("source_policy", {}),
            "license_policy": source_strategy.get("license_policy", {}),
        },
        "source_summary": monthly_summary.get("sources", {}),
        "materialization_plan": {
            "summary": materialization_plan.get("summary", {}),
            "path": str(materialization_plan_path),
        },
        "source_coverage": {
            "status": source_coverage.get("status"),
            "summary": source_coverage.get("summary", {}),
            "discovery_summary": source_coverage.get("discovery_summary", {}),
            "path": str(source_coverage_path),
        },
        "discovery_summary": source_coverage.get("discovery_summary", {}),
        "selected_assets": materialization_plan.get("planned_materializations")
        or monthly_summary.get("triage_policy", {}).get("selected_assets", []),
        "audit_summary": audit_summary,
        "audit_requirements": audit_requirements,
        "scope_verification": {
            "status": scope_verification.get("status"),
            "counts": scope_verification.get("counts", {}),
            "requirements": scope_verification.get("requirements", {}),
            "path": str(scope_verification_path),
        },
        "data_body_manifest": {
            "status": data_body_manifest.get("status"),
            "summary": data_body_manifest.get("summary", {}),
            "requirements": data_body_manifest.get("requirements", {}),
            "path": str(data_body_manifest_path),
        },
        "scale_summary": {
            "status": scale_summary.get("status"),
            "scale_class": scale_summary.get("scale_class"),
            "counts": scale_summary.get("counts", {}),
            "ratios": scale_summary.get("ratios", {}),
            "path": str(scale_summary_path),
        },
        "bundle_summary": bundle_verification.get("summary", {}),
        "artifacts": artifacts,
        "curator_actions": _curator_actions(status),
    }


def render_markdown(packet: dict[str, Any]) -> str:
    lines = [
        f"# Public Collection Review Packet {packet['version']}",
        "",
        f"- Status: `{packet['status']}`",
        f"- Month: `{packet['month']}`",
        f"- Release directory: `{packet['release_dir']}`",
        "",
        "## Gates",
        "",
    ]
    for key, value in packet["gates"].items():
        lines.append(f"- `{key}`: `{value}`")
    lines.extend(["", "## Counts", ""])
    for key, value in sorted(packet.get("release_counts", {}).items()):
        lines.append(f"- `{key}`: `{value}`")
    requirements = packet.get("audit_requirements", {})
    if isinstance(requirements, dict) and requirements:
        lines.extend(["", "## Audit Requirements", ""])
        for key, value in sorted(requirements.items()):
            lines.append(f"- `{key}`: `{value}`")
    audit_summary = packet.get("audit_summary", {})
    if isinstance(audit_summary, dict) and audit_summary:
        lines.extend(["", "## Audit Summary", ""])
        for key in (
            "dataset_count",
            "materialized_count",
            "recipe_only_count",
            "single_cell_record_count",
            "spatial_record_count",
            "spatial_materialized_count",
            "error_count",
            "warning_count",
        ):
            if key in audit_summary:
                lines.append(f"- `{key}`: `{audit_summary[key]}`")
    strategy = packet.get("source_strategy", {})
    if isinstance(strategy, dict) and strategy:
        lines.extend(["", "## Source Strategy", ""])
        lines.append(f"- Name: `{strategy.get('name') or 'unknown'}`")
        lines.append(f"- Schema: `{strategy.get('schema_version') or 'unknown'}`")
    discovery = packet.get("discovery_summary", {})
    if isinstance(discovery, dict) and discovery:
        lines.extend(["", "## Discovery Diagnostics", ""])
        for family, summary in sorted(discovery.items()):
            if not isinstance(summary, dict):
                continue
            lines.append(f"- `{family}` candidate files: `{summary.get('candidate_file_count', 0)}`")
            lines.append(f"- `{family}` skipped files: `{summary.get('skipped_file_count', 0)}`")
            skipped = summary.get("skipped_by_reason", {})
            if isinstance(skipped, dict) and skipped:
                reasons = ", ".join(f"{key}={value}" for key, value in sorted(skipped.items()))
                lines.append(f"- `{family}` skip reasons: `{reasons}`")
    lines.extend(["", "## Selected Materialized Assets", ""])
    selected_assets = packet.get("selected_assets") or []
    if selected_assets:
        for item in selected_assets:
            lines.append(
                f"- `{item.get('dataset_id')}` / `{item.get('asset_id')}` "
                f"({item.get('bytes')} bytes, {item.get('tier')})"
            )
    else:
        lines.append("None.")
    plan = packet.get("materialization_plan", {})
    if isinstance(plan, dict) and plan.get("summary"):
        lines.extend(["", "## Materialization Plan", ""])
        lines.append(f"- Path: `{plan.get('path')}`")
        for key, value in sorted(plan.get("summary", {}).items()):
            lines.append(f"- `{key}`: `{value}`")
    data_body = packet.get("data_body_manifest", {})
    if isinstance(data_body, dict) and data_body.get("summary"):
        lines.extend(["", "## Data Body Manifest", ""])
        lines.append(f"- Status: `{data_body.get('status')}`")
        lines.append(f"- Path: `{data_body.get('path')}`")
        for key, value in sorted(data_body.get("summary", {}).items()):
            if not isinstance(value, dict):
                lines.append(f"- `{key}`: `{value}`")
    scale = packet.get("scale_summary", {})
    if isinstance(scale, dict) and scale.get("status"):
        lines.extend(["", "## Scale Summary", ""])
        lines.append(f"- Status: `{scale.get('status')}`")
        lines.append(f"- Scale class: `{scale.get('scale_class')}`")
        lines.append(f"- Path: `{scale.get('path')}`")
        counts = scale.get("counts", {}) if isinstance(scale.get("counts"), dict) else {}
        for key in ("datasets", "samples", "assets", "materialized", "recipe_only"):
            if key in counts:
                lines.append(f"- `{key}`: `{counts.get(key)}`")
    lines.extend(["", "## Artifacts", ""])
    for item in packet.get("artifacts", []):
        lines.append(f"- `{item['name']}`: `{item['path']}` (`exists={item['exists']}`)")
    lines.extend(["", "## Curator Actions", ""])
    for action in packet.get("curator_actions", []):
        lines.append(f"- {action}")
    lines.append("")
    return "\n".join(lines)


def _artifact(name: str, path: Path) -> dict[str, Any]:
    return {
        "name": name,
        "path": str(path),
        "exists": path.exists(),
        "bytes": path.stat().st_size if path.exists() and path.is_file() else None,
    }


def _read_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _curator_actions(status: str) -> list[str]:
    if status != "ready_for_curator_review":
        return [
            "Inspect failed gates and rerun the monthly build after fixing source, license, or bundle issues.",
            "Do not mirror or announce this release until audit and bundle verification are ok.",
        ]
    return [
        "Review redistribution_evidence.tsv for every materialized dataset.",
        "Review data_access_manifest.tsv to confirm materialized and recipe-only access paths are correct.",
        "Review public_collection_data_body_manifest.json to confirm redistributed data body files and checksums.",
        "Spot-check selected materialized h5ad source pages and license evidence.",
        "Run scripts/approve_public_collection_release.py after curator approval.",
        "Mirror the release directory to the chosen archive only after curator approval.",
    ]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
