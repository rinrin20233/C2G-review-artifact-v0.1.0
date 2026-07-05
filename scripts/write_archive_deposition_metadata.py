#!/usr/bin/env python
"""Write archive deposition metadata for an approved public collection package."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_CREATORS = ("Anonymous Authors",)
DEFAULT_KEYWORDS = (
    "single-cell omics",
    "spatial omics",
    "multi-omics",
    "BioFrame",
    "public collection",
    "h5ad",
    "recipe-only metadata",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_manifest", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--creator", action="append", dest="creators")
    args = parser.parse_args()

    metadata = build_deposition_metadata(args.archive_manifest, creators=args.creators)
    output = args.output or args.archive_manifest.with_name(
        args.archive_manifest.name.replace(".publication_archive_manifest.json", ".deposition_metadata.json")
    )
    output.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"status": metadata["status"], "json": str(output)}, sort_keys=True))


def build_deposition_metadata(archive_manifest_path: Path, *, creators: list[str] | None = None) -> dict[str, Any]:
    archive_manifest_path = archive_manifest_path.resolve()
    manifest = _read_json(archive_manifest_path)
    if manifest.get("status") != "packaged":
        raise ValueError(f"archive manifest is not packaged: {manifest.get('status')}")

    approval_path = Path(str(manifest.get("approval", ""))).expanduser()
    if not approval_path.exists():
        raise FileNotFoundError(f"publication approval not found: {approval_path}")
    approval = _read_json(approval_path)
    if approval.get("status") != "approved" or approval.get("decision") != "approved_for_mirroring":
        raise ValueError(f"release is not approved for deposition: {approval.get('status')} / {approval.get('decision')}")
    expected_approval_sha = manifest.get("approval_sha256")
    actual_approval_sha = _sha256_file(approval_path)
    if expected_approval_sha and actual_approval_sha != expected_approval_sha:
        raise ValueError("publication approval sha256 does not match archive manifest")

    archive_path = Path(str(manifest.get("archive_path", ""))).expanduser()
    if not archive_path.exists():
        raise FileNotFoundError(f"archive tarball not found: {archive_path}")
    expected_archive_sha = manifest.get("archive_sha256")
    actual_archive_sha = _sha256_file(archive_path)
    if expected_archive_sha and actual_archive_sha != expected_archive_sha:
        raise ValueError("archive sha256 does not match archive manifest")

    release_version = str(manifest.get("release_version") or approval.get("version") or archive_path.stem)
    creator_records = [{"name": name} for name in (creators or list(DEFAULT_CREATORS))]
    release_counts = approval.get("release_counts", {})
    release_dir = Path(str(manifest.get("release_dir") or ""))
    data_body_manifest = _read_json_if_exists(release_dir / "public_collection_data_body_manifest.json")
    scale_summary = _read_json_if_exists(release_dir / "public_collection_scale_summary.json")
    data_body_summary = data_body_manifest.get("summary", {}) if isinstance(data_body_manifest.get("summary"), dict) else {}
    description = _description(release_version, release_counts, data_body_summary)
    notes = (
        "This package may contain both materialized datasets and recipe-only records. "
        "Dataset-level source, checksum, access, and redistribution evidence are recorded "
        "inside the release bundle, including data_access_manifest.tsv, "
        "redistribution_evidence.tsv, and public_collection_data_body_manifest.json. "
        "Scale and growth claims are recorded in public_collection_scale_summary.json. "
        "Do not infer one global dataset license from this "
        "deposition metadata."
    )
    zenodo_metadata = {
        "upload_type": "dataset",
        "title": f"BioFrame Public Collection {release_version}",
        "creators": creator_records,
        "description": description,
        "access_right": "open",
        "keywords": list(DEFAULT_KEYWORDS),
        "version": release_version,
        "notes": notes,
    }
    return {
        "schema_version": "bioframe.archive_deposition_metadata.v1",
        "status": "ready_for_deposition",
        "created_at": _utc_now(),
        "archive_manifest": str(archive_manifest_path),
        "archive_manifest_sha256": _sha256_file(archive_manifest_path),
        "release_version": release_version,
        "title": zenodo_metadata["title"],
        "creators": creator_records,
        "keywords": list(DEFAULT_KEYWORDS),
        "license_policy": {
            "global_license": None,
            "reason": "Mixed upstream dataset licenses are tracked at dataset/asset level.",
            "evidence_files": [
                "data_access_manifest.tsv",
                "redistribution_evidence.tsv",
                "public_collection_data_body_manifest.json",
                "public_collection_scale_summary.json",
            ],
        },
        "data_body_summary": data_body_summary,
        "scale_summary": {
            "status": scale_summary.get("status"),
            "scale_class": scale_summary.get("scale_class"),
            "counts": scale_summary.get("counts", {}),
            "ratios": scale_summary.get("ratios", {}),
        },
        "release_counts": release_counts,
        "archive": {
            "path": str(archive_path),
            "filename": archive_path.name,
            "bytes": archive_path.stat().st_size,
            "sha256": actual_archive_sha,
            "file_count": manifest.get("file_count"),
            "total_uncompressed_member_bytes": manifest.get("total_bytes"),
        },
        "review": {
            "approval": str(approval_path),
            "approval_sha256": actual_approval_sha,
            "reviewer": approval.get("reviewer"),
            "approved_at": approval.get("approved_at"),
            "review_packet_sha256": approval.get("review_packet_sha256"),
        },
        "zenodo_metadata": {"metadata": zenodo_metadata},
    }


def _description(release_version: str, counts: dict[str, Any], data_body_summary: dict[str, Any]) -> str:
    count_parts = []
    for key in ("datasets", "materialized", "recipe_only", "samples", "assets"):
        if key in counts:
            count_parts.append(f"{key}: {counts[key]}")
    count_text = "; ".join(count_parts) if count_parts else "counts recorded in the release bundle"
    data_body_text = ""
    if data_body_summary:
        data_body_text = (
            " Materialized data body summary: "
            f"datasets: {data_body_summary.get('data_body_dataset_count', 0)}; "
            f"payload files: {data_body_summary.get('payload_file_count', 0)}; "
            f"payload bytes: {data_body_summary.get('payload_bytes', 0)}."
        )
    return (
        f"BioFrame Public Collection {release_version} is a curated monthly release for "
        f"single-cell, spatial, and multi-omics dataset discovery and reuse. Release counts: "
        f"{count_text}. The archive contains machine-readable metadata, checksums, review "
        f"evidence, access recipes, and any approved redistributable materialized assets."
        f"{data_body_text}"
    )


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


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
