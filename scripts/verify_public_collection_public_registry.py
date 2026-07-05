#!/usr/bin/env python
"""Verify public registry artifacts for website/API publication."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_registry_dir", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = verify_public_registry(args.public_registry_dir)
    output = args.output or args.public_registry_dir / "public_collection_public_registry_verification.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": report["status"],
                "errors": len(report["errors"]),
                "warnings": len(report["warnings"]),
                "json": str(output),
            },
            sort_keys=True,
        )
    )


def verify_public_registry(public_registry_dir: Path) -> dict[str, Any]:
    public_registry_dir = public_registry_dir.resolve()
    errors: list[str] = []
    warnings: list[str] = []

    portal_path = public_registry_dir / "public_collection_portal_manifest.json"
    dashboard_path = public_registry_dir / "public_collection_operations_dashboard.json"
    registry_path = public_registry_dir / "public_collection_registry.json"
    refresh_report_path = public_registry_dir / "public_collection_registry_refresh_report.json"
    release_history_path = public_registry_dir / "public_collection_release_history.json"

    portal = _read_required_json(portal_path, errors)
    release_history = _read_required_json(release_history_path, errors)
    dashboard = _read_optional_json(dashboard_path, warnings)
    registry = _read_optional_json(registry_path, warnings)
    refresh_report = _read_optional_json(refresh_report_path, warnings)

    if portal:
        _verify_portal_schema(portal, errors)
        _verify_artifact_hashes(portal, errors)
        _verify_portal_counts(portal, registry=registry, dashboard=dashboard, errors=errors, warnings=warnings)
        _verify_release_notes(portal, errors=errors)
        _verify_published_release_records(portal, errors=errors)
    if dashboard:
        _verify_dashboard(dashboard, errors=errors)
    if registry:
        _verify_registry(registry, errors=errors)
    if release_history:
        _verify_release_history(
            release_history,
            portal=portal,
            registry=registry,
            dashboard=dashboard,
            refresh_report=refresh_report,
            errors=errors,
        )
    if refresh_report:
        _verify_refresh_report(refresh_report, portal=portal, release_history=release_history, errors=errors)

    status = "ok" if not errors else "failed"
    return {
        "schema_version": "bioframe.public_collection_public_registry_verification.v1",
        "status": status,
        "created_at": _utc_now(),
        "public_registry_dir": str(public_registry_dir),
        "artifacts": {
            "portal_manifest": str(portal_path) if portal_path.exists() else None,
            "operations_dashboard": str(dashboard_path) if dashboard_path.exists() else None,
            "registry": str(registry_path) if registry_path.exists() else None,
            "refresh_report": str(refresh_report_path) if refresh_report_path.exists() else None,
            "release_history": str(release_history_path) if release_history_path.exists() else None,
        },
        "summary": {
            "published_releases": _summary_count(portal, "published_releases"),
            "candidate_releases": _summary_count(portal, "candidate_releases"),
            "release_notes": _summary_count(portal, "release_notes"),
            "release_history_entries": int(release_history.get("release_count") or 0) if release_history else 0,
            "latest_published_release": portal.get("latest_published_release") if portal else None,
            "latest_candidate_release": portal.get("latest_candidate_release") if portal else None,
        },
        "errors": errors,
        "warnings": warnings,
    }


def _verify_portal_schema(portal: dict[str, Any], errors: list[str]) -> None:
    if portal.get("schema_version") != "bioframe.public_collection_portal_manifest.v1":
        errors.append("portal manifest has unexpected schema_version")
    if portal.get("status") != "ok":
        errors.append(f"portal manifest status is not ok: {portal.get('status')}")
    for key in ("summary", "artifacts", "published_releases", "candidate_releases", "release_notes"):
        if key not in portal:
            errors.append(f"portal manifest missing {key}")


def _verify_artifact_hashes(portal: dict[str, Any], errors: list[str]) -> None:
    artifacts = portal.get("artifacts", {})
    if not isinstance(artifacts, dict):
        errors.append("portal artifacts must be an object")
        return
    records: list[dict[str, Any]] = []
    for key in ("registry", "operations_dashboard"):
        value = artifacts.get(key)
        if isinstance(value, dict):
            records.append(value)
    release_deltas = artifacts.get("release_deltas", [])
    if isinstance(release_deltas, list):
        records.extend(item for item in release_deltas if isinstance(item, dict))
    elif release_deltas:
        errors.append("portal artifacts.release_deltas must be a list")
    for record in records:
        path = Path(str(record.get("path") or ""))
        expected = record.get("sha256")
        if not path.exists():
            errors.append(f"portal artifact does not exist: {path}")
            continue
        if not expected:
            errors.append(f"portal artifact missing sha256: {path}")
            continue
        actual = _sha256_file(path)
        if actual != expected:
            errors.append(f"portal artifact sha256 mismatch: {path}")


def _verify_portal_counts(
    portal: dict[str, Any],
    *,
    registry: dict[str, Any],
    dashboard: dict[str, Any],
    errors: list[str],
    warnings: list[str],
) -> None:
    summary = portal.get("summary", {})
    if not isinstance(summary, dict):
        errors.append("portal summary must be an object")
        return
    published = portal.get("published_releases", [])
    candidates = portal.get("candidate_releases", [])
    notes = portal.get("release_notes", [])
    if summary.get("published_releases") != len(published):
        errors.append("portal summary.published_releases does not match published_releases length")
    if summary.get("candidate_releases") != len(candidates):
        errors.append("portal summary.candidate_releases does not match candidate_releases length")
    if summary.get("release_notes") != len(notes):
        errors.append("portal summary.release_notes does not match release_notes length")
    if registry:
        records = registry.get("records", [])
        if isinstance(records, list) and len(records) != len(published):
            errors.append("portal published_releases count does not match registry records")
        latest = registry.get("latest_release_version")
        if latest != portal.get("latest_published_release"):
            errors.append("portal latest_published_release does not match registry latest_release_version")
    elif published:
        warnings.append("portal has published releases but public_collection_registry.json is absent")
    if dashboard:
        releases = dashboard.get("releases", [])
        if isinstance(releases, list) and len(releases) != len(candidates):
            errors.append("portal candidate_releases count does not match dashboard releases")
    elif candidates:
        warnings.append("portal has candidate releases but public_collection_operations_dashboard.json is absent")


def _verify_release_notes(portal: dict[str, Any], *, errors: list[str]) -> None:
    notes = portal.get("release_notes", [])
    if not isinstance(notes, list):
        errors.append("portal release_notes must be a list")
        return
    for note in notes:
        if not isinstance(note, dict):
            errors.append("portal release note must be an object")
            continue
        artifact = note.get("artifact", {})
        if not isinstance(artifact, dict) or not artifact.get("path"):
            errors.append("portal release note missing artifact path")
            continue
        path = Path(str(artifact["path"]))
        if not path.exists():
            errors.append(f"release note artifact does not exist: {path}")
            continue
        if artifact.get("sha256") and _sha256_file(path) != artifact["sha256"]:
            errors.append(f"release note artifact sha256 mismatch: {path}")
        if note.get("status") not in {"ok", "first_release"}:
            errors.append(f"release note has unexpected status: {note.get('status')}")


def _verify_published_release_records(portal: dict[str, Any], *, errors: list[str]) -> None:
    published = portal.get("published_releases", [])
    if not isinstance(published, list):
        errors.append("portal published_releases must be a list")
        return
    for release in published:
        if not isinstance(release, dict):
            errors.append("portal published release must be an object")
            continue
        version = release.get("release_version") or "unknown"
        if not release.get("landing_url"):
            errors.append(f"published release missing landing_url: {version}")
        if not release.get("doi") and not release.get("archive_url"):
            errors.append(f"published release missing DOI/archive URL: {version}")
        if not release.get("archive_sha256"):
            errors.append(f"published release missing archive_sha256: {version}")


def _verify_dashboard(dashboard: dict[str, Any], *, errors: list[str]) -> None:
    if dashboard.get("schema_version") != "bioframe.public_collection_operations_dashboard.v1":
        errors.append("operations dashboard has unexpected schema_version")
    if dashboard.get("status") != "ok":
        errors.append(f"operations dashboard status is not ok: {dashboard.get('status')}")
    releases = dashboard.get("releases", [])
    if not isinstance(releases, list):
        errors.append("operations dashboard releases must be a list")


def _verify_registry(registry: dict[str, Any], *, errors: list[str]) -> None:
    if registry.get("schema_version") != "bioframe.public_collection_registry.v1":
        errors.append("public registry has unexpected schema_version")
    if registry.get("status") != "ok":
        errors.append(f"public registry status is not ok: {registry.get('status')}")
    records = registry.get("records", [])
    if not isinstance(records, list):
        errors.append("public registry records must be a list")
        return
    versions = [str(record.get("release_version") or "") for record in records if isinstance(record, dict)]
    duplicates = sorted({version for version in versions if versions.count(version) > 1})
    if duplicates:
        errors.append(f"public registry has duplicate release versions: {', '.join(duplicates)}")


def _verify_release_history(
    release_history: dict[str, Any],
    *,
    portal: dict[str, Any],
    registry: dict[str, Any],
    dashboard: dict[str, Any],
    refresh_report: dict[str, Any],
    errors: list[str],
) -> None:
    if release_history.get("schema_version") != "bioframe.public_collection_release_history.v1":
        errors.append("release history has unexpected schema_version")
    if release_history.get("status") != "ok":
        errors.append(f"release history status is not ok: {release_history.get('status')}")
    timeline = release_history.get("timeline", [])
    if not isinstance(timeline, list):
        errors.append("release history timeline must be a list")
        return
    versions: list[str] = []
    published_count = 0
    candidate_count = 0
    for entry in timeline:
        if not isinstance(entry, dict):
            errors.append("release history timeline entry must be an object")
            continue
        version = str(entry.get("release_version") or "")
        if not version:
            errors.append("release history timeline entry missing release_version")
            continue
        versions.append(version)
        if entry.get("status") == "published":
            published_count += 1
        else:
            candidate_count += 1
    duplicates = sorted({version for version in versions if versions.count(version) > 1})
    if duplicates:
        errors.append(f"release history has duplicate release versions: {', '.join(duplicates)}")
    if release_history.get("release_count") != len(timeline):
        errors.append("release history release_count does not match timeline length")
    if release_history.get("published_release_count") != published_count:
        errors.append("release history published_release_count does not match timeline")
    if release_history.get("candidate_release_count") != candidate_count:
        errors.append("release history candidate_release_count does not match timeline")
    if versions and release_history.get("latest_release_version") != versions[-1]:
        errors.append("release history latest_release_version does not match final timeline entry")

    version_set = set(versions)
    if portal:
        published_versions = _release_versions(portal.get("published_releases", []), key="release_version")
        candidate_versions = _release_versions(portal.get("candidate_releases", []), key="version")
        missing = sorted((published_versions | candidate_versions) - version_set)
        if missing:
            errors.append(f"release history missing portal releases: {', '.join(missing)}")
    if registry:
        registry_versions = _release_versions(registry.get("records", []), key="release_version")
        missing = sorted(registry_versions - version_set)
        if missing:
            errors.append(f"release history missing public registry releases: {', '.join(missing)}")
        if published_count != len(registry_versions):
            errors.append("release history published count does not match public registry records")
    if dashboard:
        dashboard_versions = _release_versions(dashboard.get("releases", []), key="version")
        missing = sorted(dashboard_versions - version_set)
        if missing:
            errors.append(f"release history missing dashboard releases: {', '.join(missing)}")
    if refresh_report:
        report_entries = refresh_report.get("summary", {}).get("release_history_entries")
        if report_entries is not None and report_entries != release_history.get("release_count"):
            errors.append("refresh report summary.release_history_entries does not match release history")


def _verify_refresh_report(
    refresh_report: dict[str, Any],
    *,
    portal: dict[str, Any],
    release_history: dict[str, Any],
    errors: list[str],
) -> None:
    if refresh_report.get("schema_version") != "bioframe.public_collection_registry_refresh.v1":
        errors.append("registry refresh report has unexpected schema_version")
    if refresh_report.get("status") != "ok":
        errors.append(f"registry refresh report status is not ok: {refresh_report.get('status')}")
    if portal:
        report_summary = refresh_report.get("summary", {})
        portal_summary = portal.get("summary", {})
        for key in ("published_releases", "candidate_releases", "release_notes"):
            if report_summary.get(key) != portal_summary.get(key):
                errors.append(f"refresh report summary.{key} does not match portal manifest")
    if release_history:
        report_entries = refresh_report.get("summary", {}).get("release_history_entries")
        if report_entries is not None and report_entries != release_history.get("release_count"):
            errors.append("refresh report summary.release_history_entries does not match release history")


def _release_versions(records: Any, *, key: str) -> set[str]:
    if not isinstance(records, list):
        return set()
    versions = set()
    for record in records:
        if isinstance(record, dict) and record.get(key):
            versions.add(str(record[key]))
    return versions


def _read_required_json(path: Path, errors: list[str]) -> dict[str, Any]:
    if not path.exists():
        errors.append(f"required artifact not found: {path}")
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(f"could not read JSON artifact {path}: {exc}")
        return {}


def _read_optional_json(path: Path, warnings: list[str]) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        warnings.append(f"could not read optional JSON artifact {path}: {exc}")
        return {}


def _summary_count(portal: dict[str, Any], key: str) -> int:
    if not portal:
        return 0
    summary = portal.get("summary", {})
    if not isinstance(summary, dict):
        return 0
    return int(summary.get(key) or 0)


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
