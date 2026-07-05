#!/usr/bin/env python
"""Verify a portable BioFrame public collection handoff archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_report", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = verify_handoff_archive(args.archive_report)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(0 if report["status"] == "ok" else 1)


def verify_handoff_archive(archive_report: Path) -> dict[str, Any]:
    archive_report = archive_report.resolve()
    payload = json.loads(archive_report.read_text(encoding="utf-8"))
    archive_info = payload.get("archive", {})
    archive_path = Path(str(archive_info.get("path") or ""))
    if not archive_path.is_absolute():
        archive_path = archive_report.parent / archive_path
    errors: list[str] = []
    if not archive_path.exists():
        return _result(archive_report, archive_path, [f"handoff archive not found: {archive_path}"])
    expected_sha = str(archive_info.get("sha256") or "")
    if expected_sha != _sha256_file(archive_path):
        errors.append("handoff archive sha256 mismatch")
    expected_members = {
        str(item.get("path") or ""): item
        for item in payload.get("members", [])
        if isinstance(item, dict) and item.get("path")
    }
    actual_members: dict[str, dict[str, Any]] = {}
    has_manifest = False
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                handle = archive.extractfile(member)
                if handle is None:
                    errors.append(f"could not read handoff archive member: {member.name}")
                    continue
                data = handle.read()
                if member.name.endswith("/public_collection_handoff_manifest.json"):
                    has_manifest = True
                actual_members[member.name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    except Exception as exc:
        return _result(archive_report, archive_path, [f"handoff archive is not readable: {type(exc).__name__}: {exc}"])
    for path, expected in expected_members.items():
        actual = actual_members.get(path)
        if actual is None:
            errors.append(f"missing handoff archive member: {path}")
            continue
        if int(expected.get("bytes") or -1) != int(actual["bytes"]):
            errors.append(f"handoff archive member byte mismatch: {path}")
        if str(expected.get("sha256") or "") != str(actual["sha256"]):
            errors.append(f"handoff archive member sha256 mismatch: {path}")
    for path in sorted(set(actual_members) - set(expected_members)):
        errors.append(f"unexpected handoff archive member: {path}")
    if int(payload.get("member_count") or -1) != len(expected_members):
        errors.append("handoff archive member_count does not match members list")
    if not has_manifest:
        errors.append("handoff archive missing public_collection_handoff_manifest.json")
    return _result(archive_report, archive_path, errors, member_count=len(actual_members))


def _result(archive_report: Path, archive_path: Path, errors: list[str], *, member_count: int = 0) -> dict[str, Any]:
    return {
        "schema_version": "bioframe.public_collection_handoff_archive_verification.v1",
        "status": "ok" if not errors else "failed",
        "created_at": _utc_now(),
        "archive_report": str(archive_report),
        "archive": str(archive_path),
        "member_count": member_count,
        "error_count": len(errors),
        "errors": errors,
    }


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
