#!/usr/bin/env python
"""Build a public registry from published BioFrame collection records."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("publication_record", nargs="+", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    registry = build_registry(args.publication_record)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(registry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(registry), encoding="utf-8")
    print(json.dumps({"status": registry["status"], "json": str(args.output_json), "markdown": str(args.output_md) if args.output_md else None}, sort_keys=True))


def build_registry(record_paths: list[Path]) -> dict[str, Any]:
    if not record_paths:
        raise ValueError("at least one publication record is required")
    records = [_registry_record(path.resolve()) for path in record_paths]
    seen: set[str] = set()
    duplicates: list[str] = []
    for record in records:
        version = str(record.get("release_version") or "")
        if version in seen:
            duplicates.append(version)
        seen.add(version)
    if duplicates:
        raise ValueError(f"duplicate release versions: {', '.join(sorted(duplicates))}")
    records.sort(key=lambda item: (str(item.get("published_at") or ""), str(item.get("release_version") or "")))
    latest = records[-1]
    return {
        "schema_version": "bioframe.public_collection_registry.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "latest_release_version": latest.get("release_version"),
        "record_count": len(records),
        "summary": _summary(records),
        "records": records,
    }


def render_markdown(registry: dict[str, Any]) -> str:
    lines = [
        "# BioFrame Public Collection Registry",
        "",
        f"- Status: `{registry.get('status')}`",
        f"- Latest release: `{registry.get('latest_release_version')}`",
        f"- Release count: `{registry.get('record_count')}`",
        "",
        "| Version | Published | DOI | Landing page | Datasets | Materialized | Recipe-only | Archive SHA-256 |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for record in registry.get("records", []):
        counts = record.get("release_counts", {}) if isinstance(record.get("release_counts"), dict) else {}
        doi = record.get("doi") or ""
        landing = record.get("landing_url") or ""
        doi_cell = f"[{doi}](https://doi.org/{doi})" if doi else ""
        landing_cell = f"[link]({landing})" if landing else ""
        sha = str(record.get("archive_sha256") or "")
        sha_cell = f"`{sha[:12]}...`" if sha else ""
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{record.get('release_version')}`",
                    f"`{record.get('published_at')}`",
                    doi_cell,
                    landing_cell,
                    str(counts.get("datasets", "")),
                    str(counts.get("materialized", "")),
                    str(counts.get("recipe_only", "")),
                    sha_cell,
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def _registry_record(path: Path) -> dict[str, Any]:
    record = _read_json(path)
    if record.get("status") != "published":
        raise ValueError(f"publication record is not published: {path}")
    archive = record.get("archive", {})
    if not isinstance(archive, dict) or not archive.get("sha256"):
        raise ValueError(f"publication record missing archive sha256: {path}")
    if not record.get("landing_url"):
        raise ValueError(f"publication record missing landing_url: {path}")
    if not record.get("doi") and not record.get("archive_url"):
        raise ValueError(f"publication record missing DOI/archive URL: {path}")
    return {
        "release_version": record.get("release_version"),
        "title": record.get("title"),
        "published_at": record.get("published_at"),
        "platform": record.get("platform"),
        "accession": record.get("accession"),
        "doi": record.get("doi"),
        "landing_url": record.get("landing_url"),
        "archive_url": record.get("archive_url"),
        "archive_filename": archive.get("filename"),
        "archive_bytes": archive.get("bytes"),
        "archive_sha256": archive.get("sha256"),
        "archive_file_count": archive.get("file_count"),
        "data_body_summary": record.get("data_body_summary", {}),
        "release_counts": record.get("release_counts", {}),
        "license_policy": record.get("license_policy", {}),
        "publication_record": str(path),
        "publication_record_sha256": _sha256_file(path),
    }


def _summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {"datasets": 0, "materialized": 0, "recipe_only": 0}
    for record in records:
        counts = record.get("release_counts", {})
        if not isinstance(counts, dict):
            continue
        for key in totals:
            totals[key] += int(counts.get(key) or 0)
    return totals


def _read_json(path: Path) -> dict[str, Any]:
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
