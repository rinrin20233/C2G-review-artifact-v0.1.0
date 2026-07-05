#!/usr/bin/env python
"""Package an approved public collection release for archive deposition."""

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
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    manifest = package_release(args.release_dir, output_dir=args.output_dir)
    manifest_path = args.output_dir / f"{args.release_dir.name}.publication_archive_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"status": manifest["status"], "archive": manifest["archive_path"], "manifest": str(manifest_path)}, sort_keys=True))


def package_release(release_dir: Path, *, output_dir: Path) -> dict[str, Any]:
    approval_path = release_dir / "publication_approval.json"
    if not approval_path.exists():
        raise FileNotFoundError(f"publication approval not found: {approval_path}")
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    if approval.get("status") != "approved" or approval.get("decision") != "approved_for_mirroring":
        raise ValueError(f"release is not approved for mirroring: {approval.get('status')} / {approval.get('decision')}")

    output_dir.mkdir(parents=True, exist_ok=True)
    archive_path = output_dir / f"{release_dir.name}.tar.gz"
    file_paths = sorted(path for path in release_dir.rglob("*") if path.is_file())
    with archive_path.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gzip_file:
            with tarfile.open(fileobj=gzip_file, mode="w") as archive:
                for path in file_paths:
                    arcname = Path(release_dir.name) / path.relative_to(release_dir)
                    info = archive.gettarinfo(str(path), arcname=str(arcname))
                    _normalize_tarinfo(info)
                    with path.open("rb") as handle:
                        archive.addfile(info, handle)

    files = [
        {
            "path": str((Path(release_dir.name) / path.relative_to(release_dir))),
            "bytes": path.stat().st_size,
            "sha256": _sha256_file(path),
        }
        for path in file_paths
    ]
    return {
        "schema_version": "bioframe.publication_archive_manifest.v1",
        "status": "packaged",
        "created_at": _utc_now(),
        "release_version": release_dir.name,
        "release_dir": str(release_dir),
        "approval": str(approval_path),
        "approval_sha256": _sha256_file(approval_path),
        "archive_path": str(archive_path),
        "archive_sha256": _sha256_file(archive_path),
        "file_count": len(files),
        "total_bytes": sum(int(item["bytes"]) for item in files),
        "files": files,
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_tarinfo(info: tarfile.TarInfo) -> None:
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
