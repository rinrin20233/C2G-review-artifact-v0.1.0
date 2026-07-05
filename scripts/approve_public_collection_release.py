#!/usr/bin/env python
"""Record curator approval for mirroring a public collection release candidate."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--notes", required=True)
    parser.add_argument(
        "--decision",
        choices=("approved_for_mirroring", "rejected"),
        default="approved_for_mirroring",
    )
    args = parser.parse_args()

    approval = build_approval(args.release_dir, reviewer=args.reviewer, notes=args.notes, decision=args.decision)
    json_path = args.release_dir / "publication_approval.json"
    md_path = args.release_dir / "publication_approval.md"
    json_path.write_text(json.dumps(approval, indent=2, sort_keys=True), encoding="utf-8")
    md_path.write_text(render_markdown(approval), encoding="utf-8")
    print(json.dumps({"status": approval["status"], "json": str(json_path), "markdown": str(md_path)}, sort_keys=True))


def build_approval(release_dir: Path, *, reviewer: str, notes: str, decision: str) -> dict[str, Any]:
    packet_path = release_dir / "publication_review_packet.json"
    if not packet_path.exists():
        raise FileNotFoundError(f"publication review packet not found: {packet_path}")
    packet = json.loads(packet_path.read_text(encoding="utf-8"))
    packet_status = packet.get("status")
    if decision == "approved_for_mirroring" and packet_status != "ready_for_curator_review":
        raise ValueError(f"cannot approve release with review packet status: {packet_status}")
    acceptance_path = release_dir / "publication_acceptance_decision.json"
    acceptance = json.loads(acceptance_path.read_text(encoding="utf-8")) if acceptance_path.exists() else {}
    if decision == "approved_for_mirroring" and acceptance.get("status") != "accepted":
        raise ValueError("cannot approve release without accepted publication_acceptance_decision.json")

    required_artifacts = [
        "collection.json",
        "audit_report.json",
        "release_summary.json",
        "materialization_plan.json",
        "materialization_plan.md",
        "reproducibility_recipe.json",
        "reproducibility_recipe.md",
        "collections.tsv",
        "collections.jsonl",
        "datasets.tsv",
        "datasets.jsonl",
        "samples.tsv",
        "samples.jsonl",
        "assets.tsv",
        "assets.jsonl",
        "data_access_manifest.tsv",
        "data_access_manifest.jsonl",
        "redistribution_evidence.tsv",
        "redistribution_evidence.jsonl",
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
    artifact_hashes = {
        name: _sha256_file(release_dir / name)
        for name in required_artifacts
        if (release_dir / name).exists() and (release_dir / name).is_file()
    }
    missing = [name for name in required_artifacts if name not in artifact_hashes]
    if decision == "approved_for_mirroring" and missing:
        raise ValueError(f"cannot approve release with missing artifacts: {', '.join(missing)}")

    status = "approved" if decision == "approved_for_mirroring" else "rejected"
    return {
        "schema_version": "bioframe.publication_approval.v1",
        "status": status,
        "decision": decision,
        "approved_at": _utc_now(),
        "reviewer": reviewer,
        "notes": notes,
        "release_dir": str(release_dir),
        "month": packet.get("month"),
        "version": packet.get("version"),
        "review_packet_status": packet_status,
        "review_packet_sha256": _sha256_file(packet_path),
        "acceptance_decision": str(acceptance_path) if acceptance else None,
        "acceptance_decision_sha256": _sha256_file(acceptance_path) if acceptance else None,
        "gates": packet.get("gates", {}),
        "release_counts": packet.get("release_counts", {}),
        "artifact_hashes": artifact_hashes,
        "missing_artifacts": missing,
    }


def render_markdown(approval: dict[str, Any]) -> str:
    lines = [
        f"# Publication Approval {approval.get('version')}",
        "",
        f"- Status: `{approval['status']}`",
        f"- Decision: `{approval['decision']}`",
        f"- Reviewer: `{approval['reviewer']}`",
        f"- Approved at: `{approval['approved_at']}`",
        f"- Review packet status: `{approval['review_packet_status']}`",
        "",
        "## Notes",
        "",
        approval["notes"],
        "",
        "## Counts",
        "",
    ]
    for key, value in sorted(approval.get("release_counts", {}).items()):
        lines.append(f"- `{key}`: `{value}`")
    lines.extend(["", "## Artifact Hashes", ""])
    for name, digest in sorted(approval.get("artifact_hashes", {}).items()):
        lines.append(f"- `{name}`: `{digest}`")
    if approval.get("missing_artifacts"):
        lines.extend(["", "## Missing Artifacts", ""])
        for name in approval["missing_artifacts"]:
            lines.append(f"- `{name}`")
    lines.append("")
    return "\n".join(lines)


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
