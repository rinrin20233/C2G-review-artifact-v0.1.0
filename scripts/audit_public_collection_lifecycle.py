#!/usr/bin/env python
"""Audit public collection release lifecycle state from review through archive."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--archive-manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = audit_lifecycle(args.release_dir, archive_manifest=args.archive_manifest)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        if args.archive_manifest is not None and _is_relative_to(args.output.resolve(), args.release_dir.resolve()):
            raise ValueError(
                "archive lifecycle audit output must be outside release_dir; "
                "writing it inside the release would mutate the already-packaged tree"
            )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["status"] in {"ready_for_review", "approved", "archived_verified"} else 1)


def audit_lifecycle(release_dir: Path, *, archive_manifest: Path | None = None) -> dict[str, Any]:
    packet = _read_json(release_dir / "publication_review_packet.json")
    approval = _read_json(release_dir / "publication_approval.json")
    archive_report = None
    if archive_manifest is not None:
        verifier = _load_archive_verifier()
        archive_report = verifier.verify_archive(archive_manifest)

    gates = {
        "review_packet_ready": packet.get("status") == "ready_for_curator_review",
        "approved_for_mirroring": approval.get("status") == "approved"
        and approval.get("decision") == "approved_for_mirroring",
        "archive_verified": archive_report is not None and archive_report.get("status") == "ok",
    }
    if gates["archive_verified"]:
        status = "archived_verified"
    elif gates["approved_for_mirroring"]:
        status = "approved"
    elif gates["review_packet_ready"]:
        status = "ready_for_review"
    else:
        status = "not_ready"

    return {
        "schema_version": "bioframe.public_collection_lifecycle_audit.v1",
        "status": status,
        "release_dir": str(release_dir),
        "review_packet": str(release_dir / "publication_review_packet.json"),
        "approval": str(release_dir / "publication_approval.json") if approval else None,
        "archive_manifest": str(archive_manifest) if archive_manifest is not None else None,
        "gates": gates,
        "release_counts": packet.get("release_counts", {}),
        "archive_report": archive_report,
        "next_actions": _next_actions(status),
    }


def _next_actions(status: str) -> list[str]:
    if status == "not_ready":
        return ["Run or fix the monthly build until publication_review_packet.json is ready_for_curator_review."]
    if status == "ready_for_review":
        return ["Curator should review evidence and run approve_public_collection_release.py."]
    if status == "approved":
        return ["Run package_approved_public_collection.py and verify_publication_archive.py before deposition."]
    return ["Archive package is verified and ready for deposition or post-download integrity reporting."]


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _load_archive_verifier():
    path = Path(__file__).resolve().parent / "verify_publication_archive.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load verifier: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


if __name__ == "__main__":
    main()
