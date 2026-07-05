#!/usr/bin/env python
"""Build a website/API manifest for BioFrame public collection releases."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--dashboard", type=Path)
    parser.add_argument("--release-delta", action="append", type=Path, default=[])
    parser.add_argument("--title", default="BioFrame Public Collection")
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    manifest = build_portal_manifest(
        registry_path=args.registry,
        dashboard_path=args.dashboard,
        release_delta_paths=args.release_delta,
        title=args.title,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(manifest), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": manifest["status"],
                "json": str(args.output_json),
                "markdown": str(args.output_md) if args.output_md else None,
                "published_releases": manifest["summary"]["published_releases"],
                "candidate_releases": manifest["summary"]["candidate_releases"],
            },
            sort_keys=True,
        )
    )


def build_portal_manifest(
    *,
    registry_path: Path | None = None,
    dashboard_path: Path | None = None,
    release_delta_paths: list[Path] | None = None,
    title: str = "BioFrame Public Collection",
) -> dict[str, Any]:
    release_delta_paths = release_delta_paths or []
    if registry_path is None and dashboard_path is None and not release_delta_paths:
        raise ValueError("at least one registry, dashboard, or release delta artifact is required")

    registry = _read_json(registry_path) if registry_path is not None else None
    dashboard = _read_json(dashboard_path) if dashboard_path is not None else None
    release_notes = [_release_note(path) for path in release_delta_paths]
    published = _published_releases(registry, registry_path)
    candidates = _candidate_releases(dashboard, dashboard_path)
    latest_published = registry.get("latest_release_version") if isinstance(registry, dict) else None
    latest_candidate = candidates[-1]["version"] if candidates else None

    return {
        "schema_version": "bioframe.public_collection_portal_manifest.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "title": title,
        "latest_published_release": latest_published,
        "latest_candidate_release": latest_candidate,
        "summary": {
            "published_releases": len(published),
            "candidate_releases": len(candidates),
            "release_notes": len(release_notes),
            "datasets": _published_count(published, "datasets"),
            "materialized": _published_count(published, "materialized"),
            "recipe_only": _published_count(published, "recipe_only"),
        },
        "artifacts": _artifacts(registry_path=registry_path, dashboard_path=dashboard_path, release_delta_paths=release_delta_paths),
        "published_releases": published,
        "candidate_releases": candidates,
        "release_notes": release_notes,
    }


def render_markdown(manifest: dict[str, Any]) -> str:
    summary = manifest.get("summary", {})
    lines = [
        f"# {manifest.get('title') or 'BioFrame Public Collection'}",
        "",
        f"- Status: `{manifest.get('status')}`",
        f"- Latest published release: `{manifest.get('latest_published_release') or 'none'}`",
        f"- Latest candidate release: `{manifest.get('latest_candidate_release') or 'none'}`",
        f"- Published releases: `{summary.get('published_releases', 0)}`",
        f"- Candidate releases: `{summary.get('candidate_releases', 0)}`",
        f"- Release notes: `{summary.get('release_notes', 0)}`",
        "",
        "## Published Releases",
        "",
    ]
    published = manifest.get("published_releases", [])
    if published:
        lines.extend(
            [
                "| Version | Published | DOI | Landing page | Datasets | Materialized | Recipe-only |",
                "| --- | --- | --- | --- | ---: | ---: | ---: |",
            ]
        )
        for release in published:
            counts = release.get("release_counts", {}) if isinstance(release.get("release_counts"), dict) else {}
            doi = release.get("doi") or ""
            doi_cell = f"[{doi}](https://doi.org/{doi})" if doi else ""
            landing = release.get("landing_url") or ""
            landing_cell = f"[link]({landing})" if landing else ""
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{release.get('release_version')}`",
                        f"`{release.get('published_at') or ''}`",
                        doi_cell,
                        landing_cell,
                        str(counts.get("datasets", "")),
                        str(counts.get("materialized", "")),
                        str(counts.get("recipe_only", "")),
                    ]
                )
                + " |"
            )
    else:
        lines.append("No published releases recorded.")
    lines.extend(["", "## Candidate Releases", ""])
    candidates = manifest.get("candidate_releases", [])
    if candidates:
        lines.extend(["| Version | Status | Readiness | DOI | Next action |", "| --- | --- | --- | --- | --- |"])
        for release in candidates:
            doi = release.get("doi") or ""
            doi_cell = f"[{doi}](https://doi.org/{doi})" if doi else ""
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{release.get('version')}`",
                        f"`{release.get('status')}`",
                        f"`{release.get('readiness_status') or ''}`",
                        doi_cell,
                        str(release.get("next_action") or ""),
                    ]
                )
                + " |"
            )
    else:
        lines.append("No candidate releases recorded.")
    lines.extend(["", "## Release Notes", ""])
    notes = manifest.get("release_notes", [])
    if notes:
        lines.extend(["| Version | Status | Added | Removed | Changed | Artifact |", "| --- | --- | ---: | ---: | ---: | --- |"])
        for note in notes:
            summary = note.get("summary", {})
            artifact = note.get("artifact") or {}
            artifact_cell = f"[json]({artifact.get('path')})" if artifact.get("path") else ""
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{note.get('version')}`",
                        f"`{note.get('status')}`",
                        str(summary.get("datasets_added", 0)),
                        str(summary.get("datasets_removed", 0)),
                        str(summary.get("datasets_changed", 0)),
                        artifact_cell,
                    ]
                )
                + " |"
            )
    else:
        lines.append("No release notes recorded.")
    lines.append("")
    return "\n".join(lines)


def _published_releases(registry: dict[str, Any] | None, registry_path: Path | None) -> list[dict[str, Any]]:
    if not isinstance(registry, dict):
        return []
    records = registry.get("records", [])
    if not isinstance(records, list):
        return []
    releases = []
    for record in records:
        if not isinstance(record, dict):
            continue
        releases.append(
            {
                "release_version": record.get("release_version"),
                "title": record.get("title"),
                "published_at": record.get("published_at"),
                "doi": record.get("doi"),
                "landing_url": record.get("landing_url"),
                "archive_url": record.get("archive_url"),
                "archive_sha256": record.get("archive_sha256"),
                "data_body_summary": record.get("data_body_summary", {}),
                "release_counts": record.get("release_counts", {}),
                "publication_record": record.get("publication_record"),
                "source_registry": str(registry_path) if registry_path is not None else None,
            }
        )
    releases.sort(key=lambda item: (str(item.get("published_at") or ""), str(item.get("release_version") or "")))
    return releases


def _candidate_releases(dashboard: dict[str, Any] | None, dashboard_path: Path | None) -> list[dict[str, Any]]:
    if not isinstance(dashboard, dict):
        return []
    records = dashboard.get("releases", [])
    if not isinstance(records, list):
        return []
    releases = []
    for record in records:
        if not isinstance(record, dict):
            continue
        releases.append(
            {
                "version": record.get("version"),
                "status": record.get("status"),
                "readiness_status": record.get("readiness_status"),
                "prepare_status": record.get("prepare_status"),
                "deposition_status": record.get("deposition_status"),
                "public_archive_verification_status": record.get("public_archive_verification_status"),
                "publication_record_status": record.get("publication_record_status"),
                "doi": record.get("doi"),
                "landing_url": record.get("landing_url"),
                "archive": record.get("archive", {}),
                "data_body_summary": record.get("data_body_summary", {}),
                "release_counts": record.get("release_counts", {}),
                "next_action": record.get("next_action"),
                "source_dashboard": str(dashboard_path) if dashboard_path is not None else None,
            }
        )
    releases.sort(key=lambda item: str(item.get("version") or ""))
    return releases


def _release_note(path: Path) -> dict[str, Any]:
    path = path.resolve()
    data = _read_json(path)
    current = data.get("current_release", {}) if isinstance(data.get("current_release"), dict) else {}
    previous = data.get("previous_release", {}) if isinstance(data.get("previous_release"), dict) else {}
    return {
        "version": current.get("version"),
        "status": data.get("status"),
        "previous_version": previous.get("version") if isinstance(previous, dict) else None,
        "created_at": data.get("created_at"),
        "summary": data.get("summary", {}),
        "counts_delta": data.get("counts_delta", {}),
        "artifact": {
            "path": str(path),
            "sha256": _sha256_file(path),
        },
    }


def _published_count(releases: list[dict[str, Any]], key: str) -> int:
    total = 0
    for release in releases:
        counts = release.get("release_counts", {})
        if not isinstance(counts, dict):
            continue
        total += int(counts.get(key) or 0)
    return total


def _artifacts(
    *,
    registry_path: Path | None,
    dashboard_path: Path | None,
    release_delta_paths: list[Path],
) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    if registry_path is not None:
        artifacts["registry"] = _artifact_record(registry_path)
    if dashboard_path is not None:
        artifacts["operations_dashboard"] = _artifact_record(dashboard_path)
    if release_delta_paths:
        artifacts["release_deltas"] = [_artifact_record(path) for path in release_delta_paths]
    return artifacts


def _artifact_record(path: Path) -> dict[str, Any]:
    path = path.resolve()
    return {"path": str(path), "sha256": _sha256_file(path)}


def _read_json(path: Path | None) -> dict[str, Any]:
    if path is None:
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
