#!/usr/bin/env python
"""Build an auditable manifest of materialized data body files in a release."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--min-materialized", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    report = build_data_body_manifest(args.release_dir, min_materialized=args.min_materialized)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["status"] == "ok" else 1)


def build_data_body_manifest(release_dir: Path, *, min_materialized: int = 1) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    datasets = _read_jsonl(release_dir / "datasets.jsonl")
    assets = _read_jsonl(release_dir / "assets.jsonl")
    access_rows = _read_jsonl(release_dir / "data_access_manifest.jsonl")
    evidence_rows = _read_jsonl(release_dir / "redistribution_evidence.jsonl")
    bundle = _read_json_if_exists(release_dir / "bundle_manifest.json")
    checksums = _read_json_if_exists(release_dir / "checksums.json")
    release_summary = _read_json_if_exists(release_dir / "release_summary.json")

    access_by_id = _by_dataset_id(access_rows)
    evidence_by_id = _by_dataset_id(evidence_rows)
    assets_by_dataset = _group_by_dataset_id(assets)
    bundle_files = _bundle_files(bundle)
    checksum_by_path = {
        str(item.get("path")): str(item.get("sha256"))
        for item in checksums.get("files", [])
        if isinstance(item, dict) and item.get("path") and item.get("sha256")
    }

    errors: list[str] = []
    warnings: list[str] = []
    materialized = [item for item in datasets if item.get("release_policy") == "materialize"]
    if len(materialized) < min_materialized:
        errors.append(f"materialized dataset count {len(materialized)} < required {min_materialized}")

    data_body_entries = []
    total_payload_files = 0
    total_payload_bytes = 0
    total_packaged_source_bytes = 0

    for dataset in materialized:
        dataset_id = str(dataset.get("dataset_id") or "")
        access = access_by_id.get(dataset_id, {})
        evidence = evidence_by_id.get(dataset_id, {})
        release_manifest = str(access.get("release_manifest") or dataset.get("release_manifest") or "")
        release_canonical_dir = str(access.get("release_canonical_dir") or dataset.get("release_canonical_dir") or "")
        payload_files = _files_under(bundle_files, release_canonical_dir)
        manifest_file = _find_file(bundle_files, release_manifest)

        dataset_errors: list[str] = []
        dataset_warnings: list[str] = []
        if not dataset_id:
            dataset_errors.append("materialized dataset row has no dataset_id")
        if access.get("access_mode") != "packaged_canonical":
            dataset_errors.append("data_access_manifest access_mode is not packaged_canonical")
        if not release_manifest:
            dataset_errors.append("release_manifest is missing")
        if not release_canonical_dir:
            dataset_errors.append("release_canonical_dir is missing")
        if release_manifest and manifest_file is None:
            dataset_errors.append("release_manifest is missing from bundle_manifest")
        if release_canonical_dir and not payload_files:
            dataset_errors.append("release_canonical_dir has no files in bundle_manifest")
        if evidence.get("redistribution_status") != "redistributed_in_release":
            dataset_errors.append("redistribution_status is not redistributed_in_release")
        if evidence.get("redistributable") is not True:
            dataset_errors.append("redistribution evidence does not mark dataset redistributable")
        if not evidence.get("has_license_evidence"):
            dataset_errors.append("license evidence is missing")
        if not evidence.get("packaged_source_sha256"):
            dataset_errors.append("packaged_source_sha256 is missing")
        if evidence.get("packaged_source_bytes") in {None, ""}:
            dataset_errors.append("packaged_source_bytes is missing")

        payload_entries = []
        missing_checksum_paths = []
        for file_row in payload_files:
            path = str(file_row.get("path") or "")
            checksum = str(file_row.get("sha256") or checksum_by_path.get(path) or "")
            if not checksum:
                missing_checksum_paths.append(path)
            payload_entries.append(
                {
                    "path": path,
                    "bytes": file_row.get("bytes"),
                    "sha256": checksum or None,
                    "role": "canonical_manifest" if _same_path(path, release_manifest) else "canonical_payload",
                }
            )
        if missing_checksum_paths:
            dataset_errors.append(
                "bundle payload files missing sha256: " + ", ".join(missing_checksum_paths[:5])
            )
        if not assets_by_dataset.get(dataset_id):
            dataset_warnings.append("no asset rows found for materialized dataset")

        payload_bytes = sum(int(item.get("bytes") or 0) for item in payload_files)
        packaged_source_bytes = _as_int(evidence.get("packaged_source_bytes"))
        total_payload_files += len(payload_files)
        total_payload_bytes += payload_bytes
        total_packaged_source_bytes += packaged_source_bytes

        for error in dataset_errors:
            errors.append(f"{dataset_id}: {error}" if dataset_id else error)
        for warning in dataset_warnings:
            warnings.append(f"{dataset_id}: {warning}" if dataset_id else warning)

        data_body_entries.append(
            {
                "dataset_id": dataset_id,
                "title": dataset.get("title"),
                "omics_domain": dataset.get("omics_domain"),
                "modalities": dataset.get("modalities"),
                "license": evidence.get("license") or dataset.get("license"),
                "redistributable": evidence.get("redistributable"),
                "release_policy": dataset.get("release_policy"),
                "access_mode": access.get("access_mode"),
                "primary_access": access.get("primary_access"),
                "release_canonical_dir": release_canonical_dir or None,
                "release_manifest": release_manifest or None,
                "source_provider": evidence.get("source_provider"),
                "source_url": evidence.get("source_url") or dataset.get("source_url"),
                "source_download_page": evidence.get("source_download_page") or dataset.get("source_download_page"),
                "source_landing_page": evidence.get("source_landing_page") or dataset.get("source_landing_page"),
                "source_format": dataset.get("source_format") or access.get("source_format"),
                "source_sha256": dataset.get("source_sha256") or access.get("source_sha256"),
                "packaged_source_sha256": evidence.get("packaged_source_sha256"),
                "packaged_source_bytes": packaged_source_bytes,
                "has_license_evidence": evidence.get("has_license_evidence"),
                "license_evidence": evidence.get("license_evidence", {}),
                "asset_count": len(assets_by_dataset.get(dataset_id, [])),
                "payload_file_count": len(payload_files),
                "payload_bytes": payload_bytes,
                "payload_sha256_count": sum(1 for item in payload_entries if item.get("sha256")),
                "payload_files": payload_entries,
                "errors": dataset_errors,
                "warnings": dataset_warnings,
            }
        )

    gates = {
        "has_materialized_data_body": len(materialized) >= min_materialized,
        "all_materialized_are_packaged_canonical": not any(
            "access_mode is not packaged_canonical" in error for error in errors
        ),
        "all_materialized_have_bundle_payloads": not any(
            "missing from bundle_manifest" in error or "no files in bundle_manifest" in error for error in errors
        ),
        "all_payloads_have_sha256": not any("missing sha256" in error for error in errors),
        "all_materialized_have_redistribution_evidence": not any(
            "redistribution_status" in error
            or "redistributable" in error
            or "license evidence" in error
            or "packaged_source" in error
            for error in errors
        ),
    }
    return {
        "schema_version": "bioframe.public_collection_data_body_manifest.v1",
        "status": "ok" if not errors else "failed",
        "created_at": _utc_now(),
        "release_dir": str(release_dir),
        "requirements": {"min_materialized": min_materialized},
        "summary": {
            "materialized_dataset_count": len(materialized),
            "data_body_dataset_count": len(data_body_entries),
            "payload_file_count": total_payload_files,
            "payload_bytes": total_payload_bytes,
            "packaged_source_bytes": total_packaged_source_bytes,
            "release_summary_counts": release_summary.get("counts", {}),
        },
        "gates": gates,
        "data_body": data_body_entries,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Public Collection Data Body Manifest",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Release: `{report.get('release_dir')}`",
        f"- Errors: `{report.get('error_count')}`",
        f"- Warnings: `{report.get('warning_count')}`",
        "",
        "## Summary",
        "",
    ]
    for key, value in sorted(report.get("summary", {}).items()):
        if isinstance(value, dict):
            continue
        lines.append(f"- `{key}`: `{value}`")
    lines.extend(["", "## Gates", ""])
    for key, value in sorted(report.get("gates", {}).items()):
        lines.append(f"- `{key}`: `{value}`")
    lines.extend(
        [
            "",
            "## Materialized Data Body",
            "",
            "| dataset_id | domain | license | payload files | payload bytes | packaged source sha256 |",
            "| --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for item in report.get("data_body", []):
        lines.append(
            "| {dataset_id} | {domain} | {license} | {count} | {bytes} | {sha} |".format(
                dataset_id=_md_cell(item.get("dataset_id")),
                domain=_md_cell(item.get("omics_domain")),
                license=_md_cell(item.get("license")),
                count=item.get("payload_file_count") or 0,
                bytes=item.get("payload_bytes") or 0,
                sha=_md_cell(item.get("packaged_source_sha256")),
            )
        )
    if report.get("errors"):
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- {item}" for item in report["errors"])
    if report.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in report["warnings"])
    lines.append("")
    return "\n".join(lines)


def _bundle_files(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in bundle.get("files", []) if isinstance(item, dict) and item.get("path")]


def _files_under(files: list[dict[str, Any]], prefix: str) -> list[dict[str, Any]]:
    if not prefix:
        return []
    prefix = prefix.strip("/")
    return [item for item in files if _path_under(str(item.get("path") or ""), prefix)]


def _find_file(files: list[dict[str, Any]], path: str) -> dict[str, Any] | None:
    if not path:
        return None
    for item in files:
        if _same_path(str(item.get("path") or ""), path):
            return item
    return None


def _path_under(path: str, prefix: str) -> bool:
    path = path.strip("/")
    prefix = prefix.strip("/")
    return path == prefix or path.startswith(prefix + "/")


def _same_path(left: str, right: str) -> bool:
    return left.strip("/") == right.strip("/")


def _by_dataset_id(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item.get("dataset_id") or ""): item for item in rows if item.get("dataset_id")}


def _group_by_dataset_id(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in rows:
        dataset_id = str(item.get("dataset_id") or "")
        if dataset_id:
            grouped.setdefault(dataset_id, []).append(item)
    return grouped


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _md_cell(value: Any) -> str:
    if value in {None, ""}:
        return ""
    return str(value).replace("|", "\\|")


def _read_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
