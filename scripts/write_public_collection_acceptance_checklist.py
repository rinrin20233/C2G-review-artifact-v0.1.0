#!/usr/bin/env python
"""Write acceptance checklist for a monthly public collection candidate."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--source-strategy", type=Path)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    checklist = build_checklist(args.release_dir, source_strategy=args.source_strategy)
    output_json = args.output_json or args.release_dir / "publication_acceptance_checklist.json"
    output_md = args.output_md or args.release_dir / "publication_acceptance_checklist.md"
    output_json.write_text(json.dumps(checklist, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    output_md.write_text(render_markdown(checklist), encoding="utf-8")
    print(json.dumps({"status": checklist["status"], "json": str(output_json), "markdown": str(output_md)}, sort_keys=True))


def build_checklist(release_dir: Path, *, source_strategy: Path | None = None) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    packet = _read_json_if_exists(release_dir / "publication_review_packet.json")
    audit = _read_json_if_exists(release_dir / "audit_report.json")
    release_summary = _read_json_if_exists(release_dir / "release_summary.json")
    bundle = _read_json_if_exists(release_dir / "bundle_verification.json")
    materialization_plan = _read_json_if_exists(release_dir / "materialization_plan.json")
    scale_summary = _read_json_if_exists(release_dir / "public_collection_scale_summary.json")
    strategy = _read_json_if_exists(source_strategy) if source_strategy else packet.get("source_strategy", {})

    counts = release_summary.get("counts", {}) if isinstance(release_summary.get("counts"), dict) else packet.get("release_counts", {})
    audit_summary = audit.get("summary", {}) if isinstance(audit.get("summary"), dict) else packet.get("audit_summary", {})
    audit_requirements = audit.get("requirements", {}) if isinstance(audit.get("requirements"), dict) else packet.get("audit_requirements", {})
    gates = {
        "review_packet_ready": _gate(packet.get("status") == "ready_for_curator_review", "publication_review_packet.status"),
        "audit_ok": _gate(audit.get("status") == "ok", "audit_report.status"),
        "bundle_verified": _gate(bundle.get("status") == "ok", "bundle_verification.status"),
        "has_materialized_data": _gate(int(counts.get("materialized") or 0) >= 1, "release_summary.counts.materialized"),
        "has_recipe_records": _gate(int(counts.get("recipe_only") or 0) >= 1, "release_summary.counts.recipe_only"),
        "single_cell_coverage": _gate(
            int(audit_summary.get("single_cell_record_count") or 0)
            >= int(audit_requirements.get("min_single_cell_records") or 0),
            "audit_report.summary.single_cell_record_count",
        ),
        "spatial_coverage": _gate(
            int(audit_summary.get("spatial_record_count") or 0)
            >= int(audit_requirements.get("min_spatial_records") or 0),
            "audit_report.summary.spatial_record_count",
        ),
        "materialization_plan_present": _gate(bool(materialization_plan.get("summary")), "materialization_plan.summary"),
        "redistribution_evidence_present": _gate(
            (release_dir / "redistribution_evidence.tsv").exists()
            and (release_dir / "redistribution_evidence.jsonl").exists(),
            "redistribution_evidence files",
        ),
        "data_access_manifest_present": _gate(
            (release_dir / "data_access_manifest.tsv").exists()
            and (release_dir / "data_access_manifest.jsonl").exists(),
            "data_access_manifest files",
        ),
        "data_body_manifest_present": _gate(
            (release_dir / "public_collection_data_body_manifest.json").exists()
            and (release_dir / "public_collection_data_body_manifest.md").exists(),
            "public_collection_data_body_manifest files",
        ),
        "scale_summary_present": _gate(
            (release_dir / "public_collection_scale_summary.json").exists()
            and (release_dir / "public_collection_scale_summary.md").exists()
            and scale_summary.get("status") in {"ok", "small_seed"},
            "public_collection_scale_summary files",
        ),
        "public_artifacts_present": _gate(_required_public_artifacts_exist(release_dir), "required public release artifacts"),
    }
    manual_items = [
        {
            "name": "curator_license_review",
            "status": "required",
            "description": "Curator must review redistribution_evidence.tsv and upstream license/terms pages for every materialized asset.",
        },
        {
            "name": "source_spot_check",
            "status": "required",
            "description": "Curator should spot-check selected source landing pages and download URLs before approving mirroring.",
        },
        {
            "name": "external_publication_approval",
            "status": "required_later",
            "description": "Production upload/publish requires an explicit external archive decision and token outside the monthly builder.",
        },
    ]
    status = "ready_for_curator_acceptance" if all(item["passed"] for item in gates.values()) else "not_ready"
    return {
        "schema_version": "bioframe.public_collection_acceptance_checklist.v1",
        "status": status,
        "created_at": _utc_now(),
        "release_dir": str(release_dir),
        "version": packet.get("version") or release_dir.name,
        "counts": counts,
        "audit_summary": audit_summary,
        "audit_requirements": audit_requirements,
        "source_policy": strategy.get("source_policy", {}) if isinstance(strategy, dict) else {},
        "license_policy": strategy.get("license_policy", {}) if isinstance(strategy, dict) else {},
        "scale_summary": {
            "status": scale_summary.get("status"),
            "scale_class": scale_summary.get("scale_class"),
            "counts": scale_summary.get("counts", {}),
            "ratios": scale_summary.get("ratios", {}),
        },
        "gates": gates,
        "manual_items": manual_items,
        "next_actions": _next_actions(status),
    }


def render_markdown(checklist: dict[str, Any]) -> str:
    lines = [
        f"# Public Collection Acceptance Checklist {checklist.get('version')}",
        "",
        f"- Status: `{checklist.get('status')}`",
        f"- Release directory: `{checklist.get('release_dir')}`",
        "",
        "## Automated Gates",
        "",
    ]
    for name, gate in checklist.get("gates", {}).items():
        lines.append(f"- `{name}`: `{gate.get('passed')}` ({gate.get('evidence')})")
    lines.extend(["", "## Manual Items", ""])
    for item in checklist.get("manual_items", []):
        lines.append(f"- `{item.get('name')}`: `{item.get('status')}` - {item.get('description')}")
    lines.extend(["", "## Next Actions", ""])
    for action in checklist.get("next_actions", []):
        lines.append(f"- {action}")
    lines.append("")
    return "\n".join(lines)


def _gate(passed: bool, evidence: str) -> dict[str, Any]:
    return {"passed": bool(passed), "evidence": evidence}


def _required_public_artifacts_exist(release_dir: Path) -> bool:
    required = [
        "collection.json",
        "collections.tsv",
        "collections.jsonl",
        "datasets.tsv",
        "datasets.jsonl",
        "samples.tsv",
        "samples.jsonl",
        "assets.tsv",
        "assets.jsonl",
        "release_summary.json",
        "reproducibility_recipe.json",
        "reproducibility_recipe.md",
        "materialization_plan.json",
        "materialization_plan.md",
        "public_collection_data_body_manifest.json",
        "public_collection_data_body_manifest.md",
        "public_collection_scale_summary.json",
        "public_collection_scale_summary.md",
        "bundle_manifest.json",
        "bundle_verification.json",
        "checksums.json",
        "CITATION.cff",
        "README.md",
    ]
    return all((release_dir / name).exists() for name in required)


def _next_actions(status: str) -> list[str]:
    if status == "ready_for_curator_acceptance":
        return [
            "Curator should complete manual license/source checks.",
            "If accepted, run prepare_public_collection_publication.py with reviewer notes.",
        ]
    return ["Fix failed automated gates before curator acceptance."]


def _read_json_if_exists(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
