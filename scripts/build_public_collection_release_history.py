#!/usr/bin/env python
"""Build a cross-release history and growth timeline for public collections."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--dashboard", type=Path)
    parser.add_argument("--release-delta", action="append", type=Path, default=[])
    parser.add_argument("--release-dir", action="append", type=Path, default=[])
    parser.add_argument("--monthly-handoff", action="append", type=Path, default=[])
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    history = build_release_history(
        registry_path=args.registry,
        dashboard_path=args.dashboard,
        release_delta_paths=args.release_delta,
        release_dirs=args.release_dir,
        monthly_handoff_paths=args.monthly_handoff,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(history, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(history), encoding="utf-8")
    print(json.dumps({"status": history["status"], "json": str(args.output_json), "markdown": str(args.output_md) if args.output_md else None}, sort_keys=True))


def build_release_history(
    *,
    registry_path: Path | None = None,
    dashboard_path: Path | None = None,
    release_delta_paths: list[Path] | None = None,
    release_dirs: list[Path] | None = None,
    monthly_handoff_paths: list[Path] | None = None,
) -> dict[str, Any]:
    records: dict[str, dict[str, Any]] = {}
    release_delta_paths = release_delta_paths or []
    release_dirs = release_dirs or []
    monthly_handoff_paths = monthly_handoff_paths or []

    registry = _read_json_if_exists(registry_path)
    for record in registry.get("records", []) if isinstance(registry.get("records"), list) else []:
        if not isinstance(record, dict):
            continue
        version = str(record.get("release_version") or "")
        if not version:
            continue
        entry = records.setdefault(version, _base_entry(version))
        entry["status"] = "published"
        entry["published_at"] = record.get("published_at")
        entry["doi"] = record.get("doi")
        entry["landing_url"] = record.get("landing_url")
        entry["archive_url"] = record.get("archive_url")
        entry["release_counts"].update(record.get("release_counts", {}) if isinstance(record.get("release_counts"), dict) else {})
        entry["data_body_summary"].update(record.get("data_body_summary", {}) if isinstance(record.get("data_body_summary"), dict) else {})

    dashboard = _read_json_if_exists(dashboard_path)
    for record in dashboard.get("releases", []) if isinstance(dashboard.get("releases"), list) else []:
        if not isinstance(record, dict):
            continue
        version = str(record.get("version") or "")
        if not version:
            continue
        entry = records.setdefault(version, _base_entry(version))
        if entry.get("status") != "published":
            entry["status"] = record.get("status") or entry.get("status") or "candidate"
        entry["readiness_status"] = record.get("readiness_status")
        entry["next_action"] = record.get("next_action")
        entry["release_counts"].update(record.get("release_counts", {}) if isinstance(record.get("release_counts"), dict) else {})
        entry["data_body_summary"].update(record.get("data_body_summary", {}) if isinstance(record.get("data_body_summary"), dict) else {})

    for release_dir in release_dirs:
        release_dir = release_dir.resolve()
        version = release_dir.name
        entry = records.setdefault(version, _base_entry(version))
        entry["release_dir"] = str(release_dir)
        summary = _read_json_if_exists(release_dir / "release_summary.json")
        scale = _read_json_if_exists(release_dir / "public_collection_scale_summary.json")
        data_body = _read_json_if_exists(release_dir / "public_collection_data_body_manifest.json")
        entry["release_counts"].update(summary.get("counts", {}) if isinstance(summary.get("counts"), dict) else {})
        if scale:
            entry["scale_summary"] = {
                "status": scale.get("status"),
                "scale_class": scale.get("scale_class"),
                "counts": scale.get("counts", {}),
                "ratios": scale.get("ratios", {}),
            }
            entry["release_counts"].update(scale.get("counts", {}) if isinstance(scale.get("counts"), dict) else {})
        entry["data_body_summary"].update(data_body.get("summary", {}) if isinstance(data_body.get("summary"), dict) else {})

    for handoff_path in monthly_handoff_paths:
        handoff = _read_json_if_exists(handoff_path)
        version = str(handoff.get("release_version") or "")
        if not version:
            continue
        entry = records.setdefault(version, _base_entry(version))
        entry["monthly_handoff_status"] = handoff.get("status")
        if entry.get("status") != "published" and handoff.get("status") == "not_ready":
            entry["status"] = "not_ready"
        entry["next_action"] = (handoff.get("next_actions") or [entry.get("next_action")])[0]

    deltas = []
    for path in release_delta_paths:
        if not path.exists():
            continue
        delta = _read_json_if_exists(path)
        current = delta.get("current_release", {}) if isinstance(delta.get("current_release"), dict) else {}
        version = str(current.get("version") or "")
        if not version:
            continue
        entry = records.setdefault(version, _base_entry(version))
        entry["release_delta_summary"] = delta.get("summary", {})
        entry["counts_delta"] = delta.get("counts_delta", {})
        deltas.append({"version": version, "status": delta.get("status"), "summary": delta.get("summary", {})})

    timeline = sorted(records.values(), key=lambda item: str(item.get("release_version") or ""))
    return {
        "schema_version": "bioframe.public_collection_release_history.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "release_count": len(timeline),
        "published_release_count": sum(1 for item in timeline if item.get("status") == "published"),
        "candidate_release_count": sum(1 for item in timeline if item.get("status") != "published"),
        "latest_release_version": timeline[-1]["release_version"] if timeline else None,
        "summary": _history_summary(timeline),
        "timeline": timeline,
        "release_deltas": deltas,
    }


def render_markdown(history: dict[str, Any]) -> str:
    summary = history.get("summary", {})
    lines = [
        "# Public Collection Release History",
        "",
        f"- Status: `{history.get('status')}`",
        f"- Releases: `{history.get('release_count', 0)}`",
        f"- Published releases: `{history.get('published_release_count', 0)}`",
        f"- Candidate releases: `{history.get('candidate_release_count', 0)}`",
        f"- Latest release: `{history.get('latest_release_version') or 'none'}`",
        f"- Latest dataset count: `{summary.get('latest_datasets', 0)}`",
        f"- Latest payload bytes: `{summary.get('latest_payload_bytes', 0)}`",
        "",
        "| Version | Status | Datasets | Samples | Assets | Materialized | Recipe-only | Payload bytes | Scale |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for entry in history.get("timeline", []):
        counts = entry.get("release_counts", {}) if isinstance(entry.get("release_counts"), dict) else {}
        data_body = entry.get("data_body_summary", {}) if isinstance(entry.get("data_body_summary"), dict) else {}
        scale = entry.get("scale_summary", {}) if isinstance(entry.get("scale_summary"), dict) else {}
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{entry.get('release_version')}`",
                    f"`{entry.get('status')}`",
                    str(counts.get("datasets", "")),
                    str(counts.get("samples", "")),
                    str(counts.get("assets", "")),
                    str(counts.get("materialized", "")),
                    str(counts.get("recipe_only", "")),
                    str(data_body.get("payload_bytes", "")),
                    f"`{scale.get('scale_class') or ''}`",
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def _base_entry(version: str) -> dict[str, Any]:
    return {
        "release_version": version,
        "status": "candidate",
        "release_counts": {},
        "data_body_summary": {},
        "scale_summary": {},
        "release_delta_summary": {},
        "counts_delta": {},
    }


def _history_summary(timeline: list[dict[str, Any]]) -> dict[str, Any]:
    if not timeline:
        return {}
    latest = timeline[-1]
    counts = latest.get("release_counts", {}) if isinstance(latest.get("release_counts"), dict) else {}
    data_body = latest.get("data_body_summary", {}) if isinstance(latest.get("data_body_summary"), dict) else {}
    return {
        "latest_datasets": _int(counts.get("datasets")),
        "latest_samples": _int(counts.get("samples")),
        "latest_assets": _int(counts.get("assets")),
        "latest_materialized": _int(counts.get("materialized")),
        "latest_recipe_only": _int(counts.get("recipe_only")),
        "latest_payload_files": _int(data_body.get("payload_file_count")),
        "latest_payload_bytes": _int(data_body.get("payload_bytes")),
    }


def _read_json_if_exists(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
