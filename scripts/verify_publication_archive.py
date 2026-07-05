#!/usr/bin/env python
"""Verify a packaged public collection archive against its archive manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()

    result = verify_archive(args.manifest)
    print(json.dumps(result, indent=2, sort_keys=True))
    raise SystemExit(0 if result["status"] == "ok" else 1)


def verify_archive(manifest_path: Path) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    archive_path = Path(str(manifest.get("archive_path") or ""))
    if not archive_path.is_absolute():
        archive_path = manifest_path.parent / archive_path

    errors: list[str] = []
    if not archive_path.exists():
        errors.append(f"archive does not exist: {archive_path}")
        return _result(manifest_path, archive_path, errors)

    expected_archive_sha = str(manifest.get("archive_sha256") or "")
    actual_archive_sha = _sha256_file(archive_path)
    if expected_archive_sha != actual_archive_sha:
        errors.append("archive_sha256 mismatch")

    expected_files = {
        str(item.get("path") or ""): item
        for item in manifest.get("files", [])
        if isinstance(item, dict) and item.get("path")
    }
    extracted: dict[str, dict[str, Any]] = {}
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                handle = archive.extractfile(member)
                if handle is None:
                    errors.append(f"could not read archive member: {member.name}")
                    continue
                data = handle.read()
                extracted[member.name] = {
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
    except Exception as exc:
        errors.append(f"archive is not readable: {type(exc).__name__}: {exc}")
        return _result(manifest_path, archive_path, errors)

    for path, expected in expected_files.items():
        actual = extracted.get(path)
        if actual is None:
            errors.append(f"missing archive member: {path}")
            continue
        if int(expected.get("bytes") or -1) != int(actual["bytes"]):
            errors.append(f"byte mismatch for archive member: {path}")
        if str(expected.get("sha256") or "") != str(actual["sha256"]):
            errors.append(f"sha256 mismatch for archive member: {path}")
    for path in sorted(set(extracted) - set(expected_files)):
        errors.append(f"unexpected archive member: {path}")

    if int(manifest.get("file_count") or -1) != len(expected_files):
        errors.append("manifest file_count does not match files list")
    total_bytes = sum(int(item.get("bytes") or 0) for item in expected_files.values())
    if int(manifest.get("total_bytes") or -1) != total_bytes:
        errors.append("manifest total_bytes does not match files list")

    return _result(manifest_path, archive_path, errors, file_count=len(extracted), total_bytes=total_bytes)


def _result(
    manifest_path: Path,
    archive_path: Path,
    errors: list[str],
    *,
    file_count: int = 0,
    total_bytes: int = 0,
) -> dict[str, Any]:
    return {
        "status": "ok" if not errors else "failed",
        "manifest": str(manifest_path),
        "archive": str(archive_path),
        "file_count": file_count,
        "total_bytes": total_bytes,
        "error_count": len(errors),
        "errors": errors,
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    main()
