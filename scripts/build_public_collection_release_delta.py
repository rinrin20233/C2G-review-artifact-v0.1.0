#!/usr/bin/env python
"""Build a public-facing delta report between two BioFrame collection releases."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DATASET_CHANGE_FIELDS = [
    "title",
    "provider",
    "omics_domain",
    "license",
    "redistributable",
    "release_policy",
    "status",
    "source_url",
    "source_download_page",
]
ASSET_CHANGE_FIELDS = [
    "dataset_id",
    "asset_format",
    "asset_type",
    "bytes",
    "checksum",
    "checksum_algorithm",
    "license",
    "redistributable",
    "release_policy",
    "status",
    "source_url",
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous_release_dir", type=Path)
    parser.add_argument("current_release_dir", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    delta = build_release_delta(args.previous_release_dir, args.current_release_dir)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(delta, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(delta), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": delta["status"],
                "json": str(args.output_json),
                "markdown": str(args.output_md) if args.output_md else None,
            },
            sort_keys=True,
        )
    )


def build_release_delta(previous_release_dir: Path, current_release_dir: Path) -> dict[str, Any]:
    previous = _load_release(previous_release_dir)
    current = _load_release(current_release_dir)

    dataset_delta = _records_delta(
        previous["datasets"],
        current["datasets"],
        key="dataset_id",
        change_fields=DATASET_CHANGE_FIELDS,
    )
    asset_delta = _records_delta(
        previous["assets"],
        current["assets"],
        key="asset_id",
        change_fields=ASSET_CHANGE_FIELDS,
    )
    previous_counts = _release_counts(previous)
    current_counts = _release_counts(current)
    count_keys = sorted(set(previous_counts) | set(current_counts))

    return {
        "schema_version": "bioframe.public_collection_release_delta.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "previous_release": {
            "version": previous["version"],
            "path": str(previous["path"]),
            "counts": previous_counts,
        },
        "current_release": {
            "version": current["version"],
            "path": str(current["path"]),
            "counts": current_counts,
        },
        "counts_delta": {
            key: int(current_counts.get(key, 0)) - int(previous_counts.get(key, 0))
            for key in count_keys
        },
        "datasets": dataset_delta,
        "assets": asset_delta,
        "summary": {
            "datasets_added": len(dataset_delta["added"]),
            "datasets_removed": len(dataset_delta["removed"]),
            "datasets_changed": len(dataset_delta["changed"]),
            "datasets_unchanged": len(dataset_delta["unchanged"]),
            "assets_added": len(asset_delta["added"]),
            "assets_removed": len(asset_delta["removed"]),
            "assets_changed": len(asset_delta["changed"]),
            "assets_unchanged": len(asset_delta["unchanged"]),
        },
    }


def render_markdown(delta: dict[str, Any]) -> str:
    previous = delta.get("previous_release", {})
    current = delta.get("current_release", {})
    summary = delta.get("summary", {})
    lines = [
        f"# Public Collection Release Delta {current.get('version')}",
        "",
        f"- Status: `{delta.get('status')}`",
        f"- Previous release: `{previous.get('version')}`",
        f"- Current release: `{current.get('version')}`",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Datasets added | {summary.get('datasets_added', 0)} |",
        f"| Datasets removed | {summary.get('datasets_removed', 0)} |",
        f"| Datasets changed | {summary.get('datasets_changed', 0)} |",
        f"| Assets added | {summary.get('assets_added', 0)} |",
        f"| Assets removed | {summary.get('assets_removed', 0)} |",
        f"| Assets changed | {summary.get('assets_changed', 0)} |",
        "",
        "## Count Delta",
        "",
        "| Count | Previous | Current | Delta |",
        "| --- | ---: | ---: | ---: |",
    ]
    previous_counts = previous.get("counts", {}) if isinstance(previous.get("counts"), dict) else {}
    current_counts = current.get("counts", {}) if isinstance(current.get("counts"), dict) else {}
    for key, value in sorted(delta.get("counts_delta", {}).items()):
        lines.append(f"| `{key}` | {previous_counts.get(key, 0)} | {current_counts.get(key, 0)} | {value:+d} |")

    lines.extend(["", "## Dataset Changes", ""])
    _append_record_list(lines, "Added", delta.get("datasets", {}).get("added", []), "dataset_id")
    _append_record_list(lines, "Removed", delta.get("datasets", {}).get("removed", []), "dataset_id")
    _append_changed_table(lines, "Changed", delta.get("datasets", {}).get("changed", []), "dataset_id")

    lines.extend(["", "## Asset Changes", ""])
    _append_record_list(lines, "Added", delta.get("assets", {}).get("added", []), "asset_id")
    _append_record_list(lines, "Removed", delta.get("assets", {}).get("removed", []), "asset_id")
    _append_changed_table(lines, "Changed", delta.get("assets", {}).get("changed", []), "asset_id")
    return "\n".join(lines) + "\n"


def _load_release(release_dir: Path) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    if not release_dir.exists():
        raise FileNotFoundError(f"release directory not found: {release_dir}")
    summary = _read_json(release_dir / "release_summary.json")
    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    samples = _read_jsonl(release_dir / "samples.jsonl") if (release_dir / "samples.jsonl").exists() else []
    return {
        "path": release_dir,
        "version": summary.get("collection_version") or release_dir.name,
        "summary": summary,
        "datasets": _records_by_id(datasets, "dataset_id", release_dir / "datasets.jsonl"),
        "assets": _records_by_id(assets, "asset_id", release_dir / "assets.jsonl"),
        "samples": samples,
    }


def _release_counts(release: dict[str, Any]) -> dict[str, int]:
    counts = release.get("summary", {}).get("counts", {})
    result = {
        key: int(value)
        for key, value in counts.items()
        if isinstance(value, int) or (isinstance(value, str) and value.isdigit())
    }
    result.setdefault("datasets", len(release["datasets"]))
    result.setdefault("assets", len(release["assets"]))
    result.setdefault("samples", len(release["samples"]))
    result.setdefault(
        "materialized",
        sum(1 for record in release["datasets"].values() if record.get("release_policy") == "materialize"),
    )
    result.setdefault(
        "recipe_only",
        sum(1 for record in release["datasets"].values() if record.get("release_policy") == "recipe_only"),
    )
    return result


def _records_delta(
    previous: dict[str, dict[str, Any]],
    current: dict[str, dict[str, Any]],
    *,
    key: str,
    change_fields: list[str],
) -> dict[str, Any]:
    previous_ids = set(previous)
    current_ids = set(current)
    added = [_record_summary(current[item], key) for item in sorted(current_ids - previous_ids)]
    removed = [_record_summary(previous[item], key) for item in sorted(previous_ids - current_ids)]
    changed = []
    unchanged = []
    for record_id in sorted(previous_ids & current_ids):
        changes = _field_changes(previous[record_id], current[record_id], change_fields)
        if changes:
            changed.append({key: record_id, "changes": changes})
        else:
            unchanged.append(record_id)
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
    }


def _field_changes(previous: dict[str, Any], current: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for field in fields:
        previous_value = previous.get(field)
        current_value = current.get(field)
        if previous_value != current_value:
            changes[field] = {"previous": previous_value, "current": current_value}
    return changes


def _record_summary(record: dict[str, Any], key: str) -> dict[str, Any]:
    summary = {key: record.get(key)}
    for field in ("title", "dataset_id", "provider", "omics_domain", "release_policy", "status", "license", "asset_format"):
        if field != key and field in record:
            summary[field] = record.get(field)
    return summary


def _append_record_list(lines: list[str], title: str, records: list[dict[str, Any]], key: str) -> None:
    lines.extend([f"### {title}", ""])
    if not records:
        lines.extend(["None.", ""])
        return
    for record in records:
        label = record.get("title") or record.get(key)
        policy = record.get("release_policy")
        suffix = f" ({policy})" if policy else ""
        lines.append(f"- `{record.get(key)}`: {label}{suffix}")
    lines.append("")


def _append_changed_table(lines: list[str], title: str, records: list[dict[str, Any]], key: str) -> None:
    lines.extend([f"### {title}", ""])
    if not records:
        lines.extend(["None.", ""])
        return
    lines.extend(["| ID | Changed fields |", "| --- | --- |"])
    for record in records:
        changed_fields = ", ".join(f"`{field}`" for field in sorted(record.get("changes", {})))
        lines.append(f"| `{record.get(key)}` | {changed_fields} |")
    lines.append("")


def _records_by_id(records: list[dict[str, Any]], key: str, path: Path) -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    duplicates: list[str] = []
    for record in records:
        record_id = str(record.get(key) or "")
        if not record_id:
            raise ValueError(f"missing {key} in {path}")
        if record_id in by_id:
            duplicates.append(record_id)
        by_id[record_id] = record
    if duplicates:
        raise ValueError(f"duplicate {key} values in {path}: {', '.join(sorted(set(duplicates)))}")
    return by_id


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSONL at {path}:{line_number}: {exc}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"JSONL row must be an object at {path}:{line_number}")
            records.append(value)
    return records


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
