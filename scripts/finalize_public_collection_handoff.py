#!/usr/bin/env python
"""Build and verify the final public collection handoff package."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-version", required=True)
    parser.add_argument("--archive-manifest", type=Path, required=True)
    parser.add_argument("--public-registry-dir", type=Path, required=True)
    parser.add_argument("--handoff-dir", type=Path, required=True)
    parser.add_argument("--handoff-archive", type=Path)
    parser.add_argument("--publication-readiness", type=Path, required=True)
    parser.add_argument("--archive-verification", type=Path, required=True)
    parser.add_argument("--public-archive-verification", type=Path, required=True)
    parser.add_argument("--publication-record", type=Path)
    parser.add_argument("--deposition-metadata", type=Path)
    parser.add_argument("--require-published", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = finalize_handoff(
        release_version=args.release_version,
        archive_manifest=args.archive_manifest,
        public_registry_dir=args.public_registry_dir,
        handoff_dir=args.handoff_dir,
        handoff_archive=args.handoff_archive,
        publication_readiness=args.publication_readiness,
        archive_verification=args.archive_verification,
        public_archive_verification=args.public_archive_verification,
        publication_record=args.publication_record,
        deposition_metadata=args.deposition_metadata,
        require_published=args.require_published,
    )
    output = args.output or args.handoff_dir.parent / f"{args.release_version}.handoff_finalize_report.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "json": str(output)}, sort_keys=True))
    raise SystemExit(0 if report["status"] in {"published", "ready_for_publication"} else 1)


def finalize_handoff(
    *,
    release_version: str,
    archive_manifest: Path,
    public_registry_dir: Path,
    handoff_dir: Path,
    publication_readiness: Path,
    archive_verification: Path,
    public_archive_verification: Path,
    handoff_archive: Path | None = None,
    publication_record: Path | None = None,
    deposition_metadata: Path | None = None,
    require_published: bool = False,
) -> dict[str, Any]:
    handoff_dir = handoff_dir.resolve()
    handoff_archive = (handoff_archive or handoff_dir.parent / f"{release_version}.handoff.tar.gz").resolve()
    handoff_dir.mkdir(parents=True, exist_ok=True)

    handoff_module = _load_script("build_public_collection_handoff_bundle.py")
    archive_module = _load_script("archive_public_collection_handoff_bundle.py")
    verify_archive_module = _load_script("verify_public_collection_handoff_archive.py")
    completion_module = _load_script("verify_public_collection_release_completion.py")

    manifest = handoff_module.build_handoff_bundle(
        release_version=release_version,
        archive_manifest=archive_manifest,
        public_registry_dir=public_registry_dir,
        output_dir=handoff_dir,
        publication_readiness=publication_readiness,
        publication_record=publication_record,
        deposition_metadata=deposition_metadata,
        archive_verification=archive_verification,
        public_archive_verification=public_archive_verification,
    )
    handoff_manifest_path = handoff_dir / "public_collection_handoff_manifest.json"
    _write_json(handoff_manifest_path, manifest)
    (handoff_dir / "public_collection_handoff_manifest.md").write_text(
        handoff_module.render_markdown(manifest),
        encoding="utf-8",
    )

    handoff_verification = handoff_module.verify_handoff_bundle(handoff_manifest_path)
    handoff_verification_path = handoff_dir / "public_collection_handoff_verification.json"
    _write_json(handoff_verification_path, handoff_verification)

    handoff_archive_report = archive_module.build_handoff_archive(
        handoff_dir=handoff_dir,
        archive_path=handoff_archive,
    )
    handoff_archive_report_path = handoff_dir.parent / f"{release_version}.handoff_archive.json"
    _write_json(handoff_archive_report_path, handoff_archive_report)

    handoff_archive_verification = verify_archive_module.verify_handoff_archive(handoff_archive_report_path)
    handoff_archive_verification_path = handoff_dir.parent / f"{release_version}.handoff_archive_verification.json"
    _write_json(handoff_archive_verification_path, handoff_archive_verification)

    registry_verification = handoff_dir / "public_registry" / "public_collection_public_registry_verification.json"
    release_completion = completion_module.verify_release_completion(
        release_version=release_version,
        publication_readiness=publication_readiness,
        archive_verification=archive_verification,
        public_archive_verification=public_archive_verification,
        public_registry_verification=registry_verification,
        handoff_verification=handoff_verification_path,
        handoff_archive_verification=handoff_archive_verification_path,
        publication_record=publication_record,
        require_published=require_published,
    )
    release_completion_path = handoff_dir.parent / f"{release_version}.release_completion.json"
    release_completion_md_path = handoff_dir.parent / f"{release_version}.release_completion.md"
    _write_json(release_completion_path, release_completion)
    release_completion_md_path.write_text(completion_module.render_markdown(release_completion), encoding="utf-8")

    return {
        "schema_version": "bioframe.public_collection_handoff_finalize_report.v1",
        "status": release_completion["status"],
        "release_version": release_version,
        "require_published": require_published,
        "artifacts": {
            "handoff_dir": str(handoff_dir),
            "handoff_manifest": str(handoff_manifest_path),
            "handoff_verification": str(handoff_verification_path),
            "handoff_archive": str(handoff_archive),
            "handoff_archive_report": str(handoff_archive_report_path),
            "handoff_archive_verification": str(handoff_archive_verification_path),
            "release_completion": str(release_completion_path),
            "release_completion_md": str(release_completion_md_path),
        },
        "handoff_verification_status": handoff_verification.get("status"),
        "handoff_archive_verification_status": handoff_archive_verification.get("status"),
        "release_completion_status": release_completion.get("status"),
        "error_count": release_completion.get("error_count", 0),
        "warning_count": release_completion.get("warning_count", 0),
        "next_actions": release_completion.get("next_actions", []),
    }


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


if __name__ == "__main__":
    main()
