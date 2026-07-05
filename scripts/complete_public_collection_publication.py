#!/usr/bin/env python
"""Complete post-publication registry and handoff artifacts for a public collection."""

from __future__ import annotations

import argparse
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--archive-dir", type=Path, required=True)
    parser.add_argument("--public-registry-dir", type=Path, required=True)
    parser.add_argument("--handoff-dir", type=Path, required=True)
    parser.add_argument("--publication-record", type=Path, required=True)
    parser.add_argument("--archive-manifest", type=Path)
    parser.add_argument("--deposition-metadata", type=Path)
    parser.add_argument("--archive-verification", type=Path)
    parser.add_argument("--public-archive-verification", type=Path)
    parser.add_argument("--release-delta", action="append", type=Path, default=[])
    parser.add_argument("--handoff-archive", type=Path)
    parser.add_argument("--title", default="BioFrame Public Collection")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = complete_publication(
        release_dir=args.release_dir,
        archive_dir=args.archive_dir,
        public_registry_dir=args.public_registry_dir,
        handoff_dir=args.handoff_dir,
        publication_record=args.publication_record,
        archive_manifest=args.archive_manifest,
        deposition_metadata=args.deposition_metadata,
        archive_verification=args.archive_verification,
        public_archive_verification=args.public_archive_verification,
        release_deltas=args.release_delta,
        handoff_archive=args.handoff_archive,
        title=args.title,
    )
    output = args.output or args.archive_dir / f"{args.release_dir.name}.publication_complete_report.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "json": str(output)}, sort_keys=True))
    raise SystemExit(0 if report["status"] == "published" else 1)


def complete_publication(
    *,
    release_dir: Path,
    archive_dir: Path,
    public_registry_dir: Path,
    handoff_dir: Path,
    publication_record: Path,
    archive_manifest: Path | None = None,
    deposition_metadata: Path | None = None,
    archive_verification: Path | None = None,
    public_archive_verification: Path | None = None,
    release_deltas: list[Path] | None = None,
    handoff_archive: Path | None = None,
    title: str = "BioFrame Public Collection",
) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    archive_dir = archive_dir.resolve()
    public_registry_dir = public_registry_dir.resolve()
    handoff_dir = handoff_dir.resolve()
    release_version = release_dir.name

    archive_manifest = (archive_manifest or archive_dir / f"{release_version}.publication_archive_manifest.json").resolve()
    deposition_metadata = (deposition_metadata or archive_dir / f"{release_version}.deposition_metadata.json").resolve()
    archive_verification = (archive_verification or archive_dir / f"{release_version}.publication_archive_verification.json").resolve()
    public_archive_verification = (
        public_archive_verification or archive_dir / f"{release_version}.public_archive_verification.json"
    ).resolve()
    publication_record = publication_record.resolve()
    release_deltas = [path.resolve() for path in (release_deltas or [])]

    readiness_module = _load_script("verify_public_collection_publication.py")
    refresh_module = _load_script("refresh_public_collection_public_registry.py")
    finalize_module = _load_script("finalize_public_collection_handoff.py")

    readiness = readiness_module.verify_publication_readiness(
        release_dir,
        archive_manifest=archive_manifest,
        deposition_metadata=deposition_metadata,
        publication_record=publication_record,
    )
    readiness_path = archive_dir / f"{release_version}.publication_readiness.json"
    _write_json(readiness_path, readiness)

    refresh = refresh_module.refresh_public_registry(
        publication_records=[publication_record],
        release_dirs=[release_dir],
        archive_dirs=[archive_dir],
        release_deltas=release_deltas,
        output_dir=public_registry_dir,
        title=title,
    )
    refresh_path = public_registry_dir / "public_collection_registry_refresh_report.json"
    _write_json(refresh_path, refresh)

    finalize = finalize_module.finalize_handoff(
        release_version=release_version,
        archive_manifest=archive_manifest,
        public_registry_dir=public_registry_dir,
        handoff_dir=handoff_dir,
        handoff_archive=handoff_archive,
        publication_readiness=readiness_path,
        publication_record=publication_record,
        deposition_metadata=deposition_metadata,
        archive_verification=archive_verification,
        public_archive_verification=public_archive_verification,
        require_published=True,
    )
    finalize_path = handoff_dir.parent / f"{release_version}.handoff_finalize_report.json"
    _write_json(finalize_path, finalize)

    status = "published" if (
        readiness.get("status") == "published"
        and refresh.get("status") == "ok"
        and finalize.get("status") == "published"
    ) else "failed"
    return {
        "schema_version": "bioframe.public_collection_publication_complete_report.v1",
        "status": status,
        "created_at": _utc_now(),
        "release_version": release_version,
        "artifacts": {
            "publication_readiness": str(readiness_path),
            "public_registry_refresh": str(refresh_path),
            "handoff_finalize": str(finalize_path),
            "release_completion": finalize.get("artifacts", {}).get("release_completion"),
            "handoff_archive": finalize.get("artifacts", {}).get("handoff_archive"),
        },
        "publication_readiness_status": readiness.get("status"),
        "public_registry_status": refresh.get("status"),
        "handoff_finalize_status": finalize.get("status"),
        "next_actions": _next_actions(status),
    }


def _next_actions(status: str) -> list[str]:
    if status == "published":
        return ["Publish the public registry and handoff archive links on the project website or data portal."]
    return ["Inspect publication readiness, public registry refresh, and handoff finalize reports before announcement."]


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _load_script(name: str):
    path = Path(__file__).resolve().parent / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load script: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
