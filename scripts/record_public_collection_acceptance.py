#!/usr/bin/env python
"""Record curator acceptance of a public collection candidate."""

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
    parser.add_argument("--completed-manual-item", action="append", dest="completed_manual_items")
    parser.add_argument("--decision", choices=("accepted_for_publication", "rejected"), default="accepted_for_publication")
    args = parser.parse_args()

    decision = build_acceptance_decision(
        args.release_dir,
        reviewer=args.reviewer,
        notes=args.notes,
        completed_manual_items=args.completed_manual_items or [],
        decision=args.decision,
    )
    json_path = args.release_dir / "publication_acceptance_decision.json"
    md_path = args.release_dir / "publication_acceptance_decision.md"
    json_path.write_text(json.dumps(decision, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(decision), encoding="utf-8")
    print(json.dumps({"status": decision["status"], "json": str(json_path), "markdown": str(md_path)}, sort_keys=True))


def build_acceptance_decision(
    release_dir: Path,
    *,
    reviewer: str,
    notes: str,
    completed_manual_items: list[str],
    decision: str,
) -> dict[str, Any]:
    checklist_path = release_dir / "publication_acceptance_checklist.json"
    if not checklist_path.exists():
        raise FileNotFoundError(f"publication acceptance checklist not found: {checklist_path}")
    checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
    checklist_status = checklist.get("status")
    if decision == "accepted_for_publication" and checklist_status != "ready_for_curator_acceptance":
        raise ValueError(f"cannot accept release with checklist status: {checklist_status}")

    required_now = [
        item.get("name")
        for item in checklist.get("manual_items", [])
        if isinstance(item, dict) and item.get("status") == "required"
    ]
    completed = sorted(set(completed_manual_items))
    missing = sorted(name for name in required_now if name and name not in completed)
    if decision == "accepted_for_publication" and missing:
        raise ValueError(f"cannot accept release with incomplete manual items: {', '.join(missing)}")

    status = "accepted" if decision == "accepted_for_publication" else "rejected"
    return {
        "schema_version": "bioframe.public_collection_acceptance_decision.v1",
        "status": status,
        "decision": decision,
        "accepted_at": _utc_now(),
        "reviewer": reviewer,
        "notes": notes,
        "release_dir": str(release_dir),
        "version": checklist.get("version") or release_dir.name,
        "checklist_status": checklist_status,
        "checklist_sha256": _sha256_file(checklist_path),
        "completed_manual_items": completed,
        "missing_manual_items": missing,
        "automated_gates": checklist.get("gates", {}),
    }


def render_markdown(decision: dict[str, Any]) -> str:
    lines = [
        f"# Public Collection Acceptance Decision {decision.get('version')}",
        "",
        f"- Status: `{decision.get('status')}`",
        f"- Decision: `{decision.get('decision')}`",
        f"- Reviewer: `{decision.get('reviewer')}`",
        f"- Accepted at: `{decision.get('accepted_at')}`",
        f"- Checklist status: `{decision.get('checklist_status')}`",
        "",
        "## Completed Manual Items",
        "",
    ]
    for item in decision.get("completed_manual_items", []):
        lines.append(f"- `{item}`")
    if decision.get("missing_manual_items"):
        lines.extend(["", "## Missing Manual Items", ""])
        for item in decision.get("missing_manual_items", []):
            lines.append(f"- `{item}`")
    lines.extend(["", "## Notes", "", decision.get("notes") or "", ""])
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
