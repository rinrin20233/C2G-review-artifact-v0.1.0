#!/usr/bin/env python
"""Build a final handoff bundle for a BioFrame public collection release."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-version", required=True)
    parser.add_argument("--archive-manifest", type=Path, required=True)
    parser.add_argument("--public-registry-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--publication-readiness", type=Path)
    parser.add_argument("--publication-record", type=Path)
    parser.add_argument("--deposition-metadata", type=Path)
    parser.add_argument("--archive-verification", type=Path)
    parser.add_argument("--public-archive-verification", type=Path)
    args = parser.parse_args()

    manifest = build_handoff_bundle(
        release_version=args.release_version,
        archive_manifest=args.archive_manifest,
        public_registry_dir=args.public_registry_dir,
        output_dir=args.output_dir,
        publication_readiness=args.publication_readiness,
        publication_record=args.publication_record,
        deposition_metadata=args.deposition_metadata,
        archive_verification=args.archive_verification,
        public_archive_verification=args.public_archive_verification,
    )
    manifest_path = args.output_dir / "public_collection_handoff_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.output_dir / "public_collection_handoff_manifest.md").write_text(render_markdown(manifest), encoding="utf-8")
    print(json.dumps({"status": manifest["status"], "manifest": str(manifest_path)}, sort_keys=True))


def build_handoff_bundle(
    *,
    release_version: str,
    archive_manifest: Path,
    public_registry_dir: Path,
    output_dir: Path,
    publication_readiness: Path | None = None,
    publication_record: Path | None = None,
    deposition_metadata: Path | None = None,
    archive_verification: Path | None = None,
    public_archive_verification: Path | None = None,
) -> dict[str, Any]:
    output_dir = output_dir.resolve()
    evidence_dir = output_dir / "evidence"
    registry_out = output_dir / "public_registry"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    registry_out.mkdir(parents=True, exist_ok=True)

    copied: list[dict[str, Any]] = []
    copied.append(_copy_artifact(archive_manifest, evidence_dir / archive_manifest.name, output_dir))
    for path in (publication_readiness, publication_record, deposition_metadata, archive_verification, public_archive_verification):
        if path is not None:
            copied.append(_copy_artifact(path, evidence_dir / path.name, output_dir))

    registry_files = sorted(path for path in public_registry_dir.resolve().iterdir() if path.is_file())
    for path in registry_files:
        copied.append(_copy_artifact(path, registry_out / path.name, output_dir))

    archive_reference = _archive_reference(archive_manifest)
    public_registry_verification = registry_out / "public_collection_public_registry_verification.json"
    readiness_status = _json_status(publication_readiness)
    publication_status = _json_status(publication_record)
    registry_verification_status = _json_status(public_registry_verification if public_registry_verification.exists() else None)
    archive_verification_status = _json_status(archive_verification)
    public_archive_verification_status = _json_status(public_archive_verification)
    publication_record_payload = _read_json_if_exists(publication_record)
    deposition_payload = _read_json_if_exists(deposition_metadata)
    portal_payload = _read_json_if_exists(registry_out / "public_collection_portal_manifest.json")
    release_history_payload = _read_json_if_exists(registry_out / "public_collection_release_history.json")
    published_release = _published_release_summary(portal_payload, release_version)
    release_counts = (
        publication_record_payload.get("release_counts")
        or deposition_payload.get("release_counts")
        or published_release.get("release_counts")
        or {}
    )
    data_body_summary = (
        publication_record_payload.get("data_body_summary")
        or deposition_payload.get("data_body_summary")
        or published_release.get("data_body_summary")
        or {}
    )

    return {
        "schema_version": "bioframe.public_collection_handoff_manifest.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "release_version": release_version,
        "archive_reference": archive_reference,
        "summary": {
            "file_count": len(copied),
            "publication_readiness_status": readiness_status,
            "publication_record_status": publication_status,
            "public_registry_verification_status": registry_verification_status,
            "archive_verification_status": archive_verification_status,
            "public_archive_verification_status": public_archive_verification_status,
            "release_history_status": release_history_payload.get("status"),
            "release_history_entries": release_history_payload.get("release_count"),
            "latest_release_version": release_history_payload.get("latest_release_version"),
            "release_counts": release_counts,
            "data_body_summary": data_body_summary,
            "doi": publication_record_payload.get("doi") or published_release.get("doi"),
            "landing_url": publication_record_payload.get("landing_url") or published_release.get("landing_url"),
            "archive_url": publication_record_payload.get("archive_url") or published_release.get("archive_url"),
        },
        "files": copied,
    }


def verify_handoff_bundle(handoff_manifest: Path) -> dict[str, Any]:
    manifest = json.loads(handoff_manifest.read_text(encoding="utf-8"))
    root = handoff_manifest.parent.resolve()
    errors: list[str] = []
    files = manifest.get("files", [])
    if not isinstance(files, list):
        errors.append("handoff files must be a list")
        files = []
    for record in files:
        if not isinstance(record, dict):
            errors.append("handoff file record must be an object")
            continue
        rel = str(record.get("path") or "")
        path = root / rel
        if not path.exists():
            errors.append(f"handoff file missing: {rel}")
            continue
        if int(record.get("bytes") or -1) != path.stat().st_size:
            errors.append(f"handoff file byte mismatch: {rel}")
        if str(record.get("sha256") or "") != _sha256_file(path):
            errors.append(f"handoff file sha256 mismatch: {rel}")
    summary = manifest.get("summary", {})
    if isinstance(summary, dict):
        if summary.get("public_registry_verification_status") not in {"ok", None}:
            errors.append("public registry verification is not ok")
        if summary.get("archive_verification_status") not in {"ok", None}:
            errors.append("archive verification is not ok")
        if summary.get("public_archive_verification_status") not in {"ok", None}:
            errors.append("public archive verification is not ok")
        if summary.get("release_history_status") not in {"ok", None}:
            errors.append("release history is not ok")
        if summary.get("release_history_status") == "ok" and summary.get("release_history_entries") in {None, 0}:
            errors.append("release history has no timeline entries")
    return {
        "schema_version": "bioframe.public_collection_handoff_verification.v1",
        "status": "ok" if not errors else "failed",
        "created_at": _utc_now(),
        "handoff_manifest": str(handoff_manifest),
        "error_count": len(errors),
        "errors": errors,
    }


def render_markdown(manifest: dict[str, Any]) -> str:
    summary = manifest.get("summary", {})
    lines = [
        f"# Public Collection Handoff {manifest.get('release_version')}",
        "",
        f"- Status: `{manifest.get('status')}`",
        f"- Files: `{summary.get('file_count', 0)}`",
        f"- Publication readiness: `{summary.get('publication_readiness_status') or 'not included'}`",
        f"- Publication record: `{summary.get('publication_record_status') or 'not included'}`",
        f"- Public registry verification: `{summary.get('public_registry_verification_status') or 'not included'}`",
        f"- Release history: `{summary.get('release_history_status') or 'not included'}`",
        f"- Release history entries: `{summary.get('release_history_entries') or 0}`",
        f"- DOI: `{summary.get('doi') or 'not published'}`",
        f"- Landing URL: `{summary.get('landing_url') or 'not published'}`",
        "",
        "## Archive Reference",
        "",
    ]
    archive = manifest.get("archive_reference", {})
    for key in ("path", "sha256", "bytes", "file_count"):
        if archive.get(key) is not None:
            lines.append(f"- {key}: `{archive.get(key)}`")
    data_body = summary.get("data_body_summary", {}) if isinstance(summary.get("data_body_summary"), dict) else {}
    if data_body:
        lines.extend(["", "## Data Body", ""])
        for key in ("data_body_dataset_count", "payload_file_count", "payload_bytes", "packaged_source_bytes"):
            if key in data_body:
                lines.append(f"- {key}: `{data_body.get(key)}`")
    lines.extend(["", "## Files", "", "| Path | Bytes | SHA-256 |", "| --- | ---: | --- |"])
    for item in manifest.get("files", []):
        sha = str(item.get("sha256") or "")
        lines.append(f"| `{item.get('path')}` | {item.get('bytes')} | `{sha[:12]}...` |")
    lines.append("")
    return "\n".join(lines)


def _copy_artifact(source: Path, destination: Path, root: Path) -> dict[str, Any]:
    source = source.resolve()
    if not source.exists():
        raise FileNotFoundError(f"handoff artifact not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return {
        "path": str(destination.relative_to(root)),
        "source": str(source),
        "bytes": destination.stat().st_size,
        "sha256": _sha256_file(destination),
    }


def _archive_reference(archive_manifest: Path) -> dict[str, Any]:
    manifest = json.loads(archive_manifest.read_text(encoding="utf-8"))
    archive_path = Path(str(manifest.get("archive_path") or ""))
    return {
        "path": str(archive_path),
        "sha256": manifest.get("archive_sha256"),
        "bytes": archive_path.stat().st_size if archive_path.exists() else None,
        "file_count": manifest.get("file_count"),
        "manifest_sha256": _sha256_file(archive_manifest),
    }


def _json_status(path: Path | None) -> str | None:
    if path is None or not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return "invalid"
    value = payload.get("status")
    return str(value) if value is not None else None


def _read_json_if_exists(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _published_release_summary(portal: dict[str, Any], release_version: str) -> dict[str, Any]:
    for item in portal.get("published_releases", []):
        if isinstance(item, dict) and item.get("release_version") == release_version:
            return item
    return {}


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
