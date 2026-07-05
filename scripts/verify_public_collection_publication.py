#!/usr/bin/env python
"""Verify end-to-end publication readiness for a public collection release."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PASSING_STATUSES = {"ready_for_review", "approved", "archived_verified", "ready_for_deposition", "published"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--archive-manifest", type=Path)
    parser.add_argument("--deposition-metadata", type=Path)
    parser.add_argument("--publication-record", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = verify_publication_readiness(
        args.release_dir,
        archive_manifest=args.archive_manifest,
        deposition_metadata=args.deposition_metadata,
        publication_record=args.publication_record,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["status"] in PASSING_STATUSES else 1)


def verify_publication_readiness(
    release_dir: Path,
    *,
    archive_manifest: Path | None = None,
    deposition_metadata: Path | None = None,
    publication_record: Path | None = None,
) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    errors: list[str] = []
    warnings: list[str] = []

    lifecycle = _load_script("audit_public_collection_lifecycle.py").audit_lifecycle(
        release_dir, archive_manifest=archive_manifest
    )
    gates = {
        "review_packet_ready": lifecycle.get("gates", {}).get("review_packet_ready") is True,
        "approved_for_mirroring": lifecycle.get("gates", {}).get("approved_for_mirroring") is True,
        "archive_verified": lifecycle.get("gates", {}).get("archive_verified") is True,
        "deposition_metadata_ready": False,
        "publication_record_valid": False,
    }

    deposition_report = None
    if deposition_metadata is not None:
        deposition_report = _verify_deposition_metadata(deposition_metadata.resolve(), archive_manifest)
        errors.extend(deposition_report["errors"])
        warnings.extend(deposition_report["warnings"])
        gates["deposition_metadata_ready"] = deposition_report["status"] == "ok"

    publication_report = None
    if publication_record is not None:
        publication_report = _verify_publication_record(
            publication_record.resolve(),
            deposition_metadata.resolve() if deposition_metadata is not None else None,
            deposition_report,
        )
        errors.extend(publication_report["errors"])
        warnings.extend(publication_report["warnings"])
        gates["publication_record_valid"] = publication_report["status"] == "ok"

    status = _status_from_gates(gates, errors)
    return {
        "schema_version": "bioframe.public_collection_publication_readiness.v1",
        "status": status,
        "created_at": _utc_now(),
        "release_dir": str(release_dir),
        "archive_manifest": str(archive_manifest.resolve()) if archive_manifest is not None else None,
        "deposition_metadata": str(deposition_metadata.resolve()) if deposition_metadata is not None else None,
        "publication_record": str(publication_record.resolve()) if publication_record is not None else None,
        "gates": gates,
        "errors": errors,
        "warnings": warnings,
        "lifecycle": lifecycle,
        "deposition_report": deposition_report,
        "publication_report": publication_report,
        "next_actions": _next_actions(status),
    }


def _verify_deposition_metadata(path: Path, archive_manifest: Path | None) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if not path.exists():
        return _subreport("failed", errors=[f"deposition metadata does not exist: {path}"], warnings=warnings)

    metadata = _read_json(path)
    if metadata.get("status") != "ready_for_deposition":
        errors.append(f"deposition metadata status is not ready_for_deposition: {metadata.get('status')}")
    archive = metadata.get("archive", {})
    if not isinstance(archive, dict):
        errors.append("deposition metadata archive block is missing")
        archive = {}
    archive_path = Path(str(archive.get("path") or "")).expanduser()
    if not archive_path.exists():
        errors.append(f"archive tarball does not exist: {archive_path}")
        archive_sha = None
    else:
        archive_sha = _sha256_file(archive_path)
        if archive_sha != archive.get("sha256"):
            errors.append("archive sha256 does not match deposition metadata")

    if archive_manifest is not None:
        manifest = _read_json(archive_manifest)
        if metadata.get("archive_manifest_sha256") != _sha256_file(archive_manifest):
            errors.append("archive manifest sha256 does not match deposition metadata")
        if manifest.get("archive_sha256") and archive_sha and manifest.get("archive_sha256") != archive_sha:
            errors.append("archive sha256 does not match archive manifest")
    else:
        warnings.append("archive_manifest_not_provided")

    return {
        "status": "ok" if not errors else "failed",
        "path": str(path),
        "release_version": metadata.get("release_version"),
        "archive_sha256": archive_sha,
        "errors": errors,
        "warnings": warnings,
    }


def _verify_publication_record(
    path: Path,
    deposition_metadata: Path | None,
    deposition_report: dict[str, Any] | None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if not path.exists():
        return _subreport("failed", errors=[f"publication record does not exist: {path}"], warnings=warnings)

    record = _read_json(path)
    if record.get("status") != "published":
        errors.append(f"publication record status is not published: {record.get('status')}")
    if not record.get("landing_url"):
        errors.append("publication record missing landing_url")
    if not record.get("doi") and not record.get("archive_url"):
        errors.append("publication record requires either doi or archive_url")
    if deposition_metadata is not None:
        expected_deposition_sha = _sha256_file(deposition_metadata)
        if record.get("deposition_metadata_sha256") != expected_deposition_sha:
            errors.append("publication record deposition metadata sha256 mismatch")
    else:
        warnings.append("deposition_metadata_not_provided")
    if deposition_report is not None and deposition_report.get("archive_sha256"):
        archive = record.get("archive", {})
        if not isinstance(archive, dict) or archive.get("sha256") != deposition_report.get("archive_sha256"):
            errors.append("publication record archive sha256 mismatch")

    return {
        "status": "ok" if not errors else "failed",
        "path": str(path),
        "release_version": record.get("release_version"),
        "platform": record.get("platform"),
        "doi": record.get("doi"),
        "landing_url": record.get("landing_url"),
        "errors": errors,
        "warnings": warnings,
    }


def _status_from_gates(gates: dict[str, bool], errors: list[str]) -> str:
    if errors:
        return "failed"
    if gates["publication_record_valid"]:
        return "published"
    if gates["deposition_metadata_ready"]:
        return "ready_for_deposition"
    if gates["archive_verified"]:
        return "archived_verified"
    if gates["approved_for_mirroring"]:
        return "approved"
    if gates["review_packet_ready"]:
        return "ready_for_review"
    return "not_ready"


def _next_actions(status: str) -> list[str]:
    if status == "not_ready":
        return ["Run or fix the monthly collection build until the review packet is ready."]
    if status == "ready_for_review":
        return ["Curator should review evidence and record approval."]
    if status == "approved":
        return ["Package and verify the approved release archive."]
    if status == "archived_verified":
        return ["Write deposition metadata for the verified archive."]
    if status == "ready_for_deposition":
        return ["Upload the archive externally, then record DOI/URL publication evidence."]
    if status == "published":
        return ["Publication evidence is complete; mirror the publication index where downstream users can discover it."]
    return ["Fix publication readiness errors before publishing."]


def _subreport(status: str, *, errors: list[str], warnings: list[str]) -> dict[str, Any]:
    return {"status": status, "errors": errors, "warnings": warnings}


def _load_script(name: str):
    path = Path(__file__).resolve().parent / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load script: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
