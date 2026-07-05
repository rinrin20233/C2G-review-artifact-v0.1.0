#!/usr/bin/env python
"""Record external archive deposition evidence for a public collection release."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


SUPPORTED_PLATFORMS = ("zenodo", "osf", "huggingface", "s3", "institutional", "other")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deposition_metadata", type=Path)
    parser.add_argument("--platform", required=True, choices=SUPPORTED_PLATFORMS)
    parser.add_argument("--landing-url", required=True)
    parser.add_argument("--doi")
    parser.add_argument("--archive-url")
    parser.add_argument("--accession")
    parser.add_argument("--published-at")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--index", type=Path)
    args = parser.parse_args()

    record = build_publication_record(
        args.deposition_metadata,
        platform=args.platform,
        landing_url=args.landing_url,
        doi=args.doi,
        archive_url=args.archive_url,
        accession=args.accession,
        published_at=args.published_at,
    )
    output = args.output or args.deposition_metadata.with_name(
        args.deposition_metadata.name.replace(".deposition_metadata.json", ".publication_record.json")
    )
    output.write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")
    if args.index is not None:
        index = update_publication_index(args.index, record)
        args.index.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": record["status"], "json": str(output), "index": str(args.index) if args.index else None}, sort_keys=True))


def build_publication_record(
    deposition_metadata_path: Path,
    *,
    platform: str,
    landing_url: str,
    doi: str | None = None,
    archive_url: str | None = None,
    accession: str | None = None,
    published_at: str | None = None,
) -> dict[str, Any]:
    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError(f"unsupported platform: {platform}")
    if not _is_http_url(landing_url):
        raise ValueError("landing_url must be an http(s) URL")
    if archive_url is not None and not _is_http_url(archive_url):
        raise ValueError("archive_url must be an http(s) URL")
    if not doi and not archive_url:
        raise ValueError("publication record requires either doi or archive_url")

    deposition_metadata_path = deposition_metadata_path.resolve()
    metadata = _read_json(deposition_metadata_path)
    if metadata.get("status") != "ready_for_deposition":
        raise ValueError(f"deposition metadata is not ready_for_deposition: {metadata.get('status')}")
    archive = metadata.get("archive", {})
    if not isinstance(archive, dict) or not archive.get("sha256"):
        raise ValueError("deposition metadata is missing archive sha256")
    archive_path = Path(str(archive.get("path") or "")).expanduser()
    if not archive_path.exists():
        raise FileNotFoundError(f"archive tarball not found: {archive_path}")
    archive_sha256 = _sha256_file(archive_path)
    if archive_sha256 != archive.get("sha256"):
        raise ValueError("archive sha256 does not match deposition metadata")

    normalized_doi = _normalize_doi(doi) if doi else None
    return {
        "schema_version": "bioframe.public_collection_publication_record.v1",
        "status": "published",
        "created_at": _utc_now(),
        "published_at": published_at or _utc_now(),
        "release_version": metadata.get("release_version"),
        "title": metadata.get("title"),
        "platform": platform,
        "accession": accession,
        "doi": normalized_doi,
        "landing_url": landing_url,
        "archive_url": archive_url,
        "deposition_metadata": str(deposition_metadata_path),
        "deposition_metadata_sha256": _sha256_file(deposition_metadata_path),
        "archive": {
            "filename": archive.get("filename"),
            "bytes": archive.get("bytes"),
            "sha256": archive_sha256,
            "file_count": archive.get("file_count"),
            "total_uncompressed_member_bytes": archive.get("total_uncompressed_member_bytes"),
        },
        "data_body_summary": metadata.get("data_body_summary", {}),
        "release_counts": metadata.get("release_counts", {}),
        "review": metadata.get("review", {}),
        "license_policy": metadata.get("license_policy", {}),
    }


def update_publication_index(index_path: Path, record: dict[str, Any]) -> dict[str, Any]:
    if record.get("status") != "published":
        raise ValueError(f"cannot index unpublished record: {record.get('status')}")
    if index_path.exists():
        index = _read_json(index_path)
        records = [item for item in index.get("records", []) if isinstance(item, dict)]
    else:
        records = []

    version = str(record.get("release_version") or "")
    records = [item for item in records if item.get("release_version") != version]
    records.append(
        {
            "release_version": version,
            "platform": record.get("platform"),
            "doi": record.get("doi"),
            "landing_url": record.get("landing_url"),
            "archive_url": record.get("archive_url"),
            "archive_sha256": record.get("archive", {}).get("sha256") if isinstance(record.get("archive"), dict) else None,
            "published_at": record.get("published_at"),
            "publication_record_sha256": _sha256_json(record),
        }
    )
    records.sort(key=lambda item: (str(item.get("published_at") or ""), str(item.get("release_version") or "")))
    latest = records[-1] if records else None
    return {
        "schema_version": "bioframe.public_collection_publication_index.v1",
        "status": "ok",
        "updated_at": _utc_now(),
        "latest_release_version": latest.get("release_version") if latest else None,
        "record_count": len(records),
        "records": records,
    }


def _normalize_doi(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :]
            break
    if "/" not in text or text.endswith("/"):
        raise ValueError(f"invalid DOI: {value}")
    return text


def _is_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_json(payload: dict[str, Any]) -> str:
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
