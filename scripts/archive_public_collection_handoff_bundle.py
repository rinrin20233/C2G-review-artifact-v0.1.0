#!/usr/bin/env python
"""Archive a BioFrame public collection handoff directory into a portable tar.gz."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff_dir", type=Path)
    parser.add_argument("archive_path", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = build_handoff_archive(handoff_dir=args.handoff_dir, archive_path=args.archive_path)
    output = args.output or args.archive_path.with_suffix(args.archive_path.suffix + ".json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "archive": str(args.archive_path), "report": str(output)}, sort_keys=True))


def build_handoff_archive(*, handoff_dir: Path, archive_path: Path) -> dict[str, Any]:
    handoff_dir = handoff_dir.resolve()
    if not handoff_dir.exists() or not handoff_dir.is_dir():
        raise FileNotFoundError(f"handoff directory not found: {handoff_dir}")
    manifest_path = handoff_dir / "public_collection_handoff_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"handoff manifest not found: {manifest_path}")

    archive_path = archive_path.resolve()
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(path for path in handoff_dir.rglob("*") if path.is_file())
    root_name = handoff_dir.name
    with archive_path.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gzip_file:
            with tarfile.open(fileobj=gzip_file, mode="w") as archive:
                for path in files:
                    arcname = Path(root_name) / path.relative_to(handoff_dir)
                    info = archive.gettarinfo(str(path), arcname=str(arcname))
                    _normalize_tarinfo(info)
                    with path.open("rb") as handle:
                        archive.addfile(info, handle)
    member_records = [
        {
            "path": str(Path(root_name) / path.relative_to(handoff_dir)),
            "bytes": path.stat().st_size,
            "sha256": _sha256_file(path),
        }
        for path in files
    ]
    return {
        "schema_version": "bioframe.public_collection_handoff_archive.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "handoff_dir": str(handoff_dir),
        "archive": {
            "path": str(archive_path),
            "filename": archive_path.name,
            "bytes": archive_path.stat().st_size,
            "sha256": _sha256_file(archive_path),
        },
        "member_count": len(member_records),
        "members": member_records,
    }


def _normalize_tarinfo(info: tarfile.TarInfo) -> None:
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""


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
