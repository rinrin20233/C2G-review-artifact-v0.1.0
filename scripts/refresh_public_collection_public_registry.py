#!/usr/bin/env python
"""Refresh public registry, operations dashboard, and portal manifest artifacts."""

from __future__ import annotations

import argparse
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publication-record", action="append", type=Path, default=[])
    parser.add_argument("--release-dir", action="append", type=Path, default=[])
    parser.add_argument("--archive-dir", action="append", type=Path, default=[])
    parser.add_argument("--release-delta", action="append", type=Path, default=[])
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--title", default="BioFrame Public Collection")
    args = parser.parse_args()

    report = refresh_public_registry(
        publication_records=args.publication_record,
        release_dirs=args.release_dir,
        archive_dirs=args.archive_dir,
        release_deltas=args.release_delta,
        output_dir=args.output_dir,
        title=args.title,
    )
    report_path = args.output_dir / "public_collection_registry_refresh_report.json"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": report["status"],
                "report": str(report_path),
                "registry": report["artifacts"].get("registry"),
                "dashboard": report["artifacts"].get("operations_dashboard"),
                "portal_manifest": report["artifacts"].get("portal_manifest"),
            },
            sort_keys=True,
        )
    )


def refresh_public_registry(
    *,
    publication_records: list[Path],
    release_dirs: list[Path],
    archive_dirs: list[Path],
    release_deltas: list[Path],
    output_dir: Path,
    title: str = "BioFrame Public Collection",
) -> dict[str, Any]:
    if not publication_records and not release_dirs and not archive_dirs and not release_deltas:
        raise ValueError("at least one publication record, release dir, archive dir, or release delta is required")

    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    existing_release_deltas = [path.resolve() for path in release_deltas if path.exists()]
    missing_release_deltas = [str(path.resolve()) for path in release_deltas if not path.exists()]

    artifacts: dict[str, str] = {}
    registry_json: Path | None = None
    if publication_records:
        registry_module = _load_script_module("build_public_collection_registry.py")
        registry = registry_module.build_registry([path.resolve() for path in publication_records])
        registry_json = output_dir / "public_collection_registry.json"
        registry_md = output_dir / "public_collection_registry.md"
        registry_json.write_text(json.dumps(registry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        registry_md.write_text(registry_module.render_markdown(registry), encoding="utf-8")
        artifacts["registry"] = str(registry_json)
        artifacts["registry_markdown"] = str(registry_md)

    dashboard_module = _load_script_module("build_public_collection_operations_dashboard.py")
    dashboard = dashboard_module.build_dashboard(
        release_dirs=[path.resolve() for path in release_dirs],
        archive_dirs=[path.resolve() for path in archive_dirs],
    )
    dashboard_json = output_dir / "public_collection_operations_dashboard.json"
    dashboard_md = output_dir / "public_collection_operations_dashboard.md"
    dashboard_json.write_text(json.dumps(dashboard, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    dashboard_md.write_text(dashboard_module.render_markdown(dashboard), encoding="utf-8")
    artifacts["operations_dashboard"] = str(dashboard_json)
    artifacts["operations_dashboard_markdown"] = str(dashboard_md)

    state_audit_module = _load_script_module("audit_public_collection_release_states.py")
    state_audit = state_audit_module.audit_release_states(dashboard_json)
    state_audit_json = output_dir / "public_collection_release_state_audit.json"
    state_audit_md = output_dir / "public_collection_release_state_audit.md"
    state_audit_json.write_text(json.dumps(state_audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    state_audit_md.write_text(state_audit_module.render_markdown(state_audit), encoding="utf-8")
    artifacts["release_state_audit"] = str(state_audit_json)
    artifacts["release_state_audit_markdown"] = str(state_audit_md)

    portal_module = _load_script_module("build_public_collection_portal_manifest.py")
    portal = portal_module.build_portal_manifest(
        registry_path=registry_json,
        dashboard_path=dashboard_json,
        release_delta_paths=existing_release_deltas,
        title=title,
    )
    portal_json = output_dir / "public_collection_portal_manifest.json"
    portal_md = output_dir / "public_collection_portal_manifest.md"
    portal_json.write_text(json.dumps(portal, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    portal_md.write_text(portal_module.render_markdown(portal), encoding="utf-8")
    artifacts["portal_manifest"] = str(portal_json)
    artifacts["portal_manifest_markdown"] = str(portal_md)

    history_module = _load_script_module("build_public_collection_release_history.py")
    history = history_module.build_release_history(
        registry_path=registry_json,
        dashboard_path=dashboard_json,
        release_delta_paths=existing_release_deltas,
        release_dirs=[path.resolve() for path in release_dirs],
    )
    history_json = output_dir / "public_collection_release_history.json"
    history_md = output_dir / "public_collection_release_history.md"
    history_json.write_text(json.dumps(history, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    history_md.write_text(history_module.render_markdown(history), encoding="utf-8")
    artifacts["release_history"] = str(history_json)
    artifacts["release_history_markdown"] = str(history_md)

    verifier_module = _load_script_module("verify_public_collection_public_registry.py")
    verification = verifier_module.verify_public_registry(output_dir)
    verification_json = output_dir / "public_collection_public_registry_verification.json"
    verification_json.write_text(json.dumps(verification, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    artifacts["public_registry_verification"] = str(verification_json)

    return {
        "schema_version": "bioframe.public_collection_registry_refresh.v1",
        "status": "ok" if verification.get("status") == "ok" else "failed",
        "created_at": _utc_now(),
        "inputs": {
            "publication_records": [str(path.resolve()) for path in publication_records],
            "release_dirs": [str(path.resolve()) for path in release_dirs],
            "archive_dirs": [str(path.resolve()) for path in archive_dirs],
            "release_deltas": [str(path.resolve()) for path in release_deltas],
        },
        "summary": {
            "published_releases": portal["summary"]["published_releases"],
            "candidate_releases": portal["summary"]["candidate_releases"],
            "release_notes": portal["summary"]["release_notes"],
            "release_history_entries": history.get("release_count"),
            "latest_published_release": portal.get("latest_published_release"),
            "latest_candidate_release": portal.get("latest_candidate_release"),
            "verification_status": verification.get("status"),
        },
        "warnings": [f"release_delta_not_found: {path}" for path in missing_release_deltas],
        "artifacts": artifacts,
    }


def _load_script_module(name: str):
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load script module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
