#!/usr/bin/env python
"""Verify that a packaged public collection archive is reusable and redacted."""

from __future__ import annotations

import argparse
import csv
import io
import json
import tarfile
from pathlib import Path
from typing import Any


REQUIRED_PUBLIC_MEMBERS = (
    "collection.json",
    "release_summary.json",
    "collections.tsv",
    "collections.jsonl",
    "datasets.tsv",
    "datasets.jsonl",
    "samples.tsv",
    "samples.jsonl",
    "assets.tsv",
    "assets.jsonl",
    "data_access_manifest.tsv",
    "data_access_manifest.jsonl",
    "redistribution_evidence.tsv",
    "redistribution_evidence.jsonl",
    "public_collection_data_body_manifest.json",
    "public_collection_data_body_manifest.md",
    "public_collection_scale_summary.json",
    "public_collection_scale_summary.md",
    "reproducibility_recipe.json",
    "reproducibility_recipe.md",
    "materialization_plan.json",
    "materialization_plan.md",
    "bundle_manifest.json",
    "bundle_verification.json",
    "checksums.json",
    "CITATION.cff",
    "README.md",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = verify_public_archive(args.archive_manifest)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["status"] == "ok" else 1)


def verify_public_archive(archive_manifest_path: Path) -> dict[str, Any]:
    manifest = json.loads(archive_manifest_path.read_text(encoding="utf-8"))
    archive_path = Path(str(manifest.get("archive_path") or ""))
    if not archive_path.is_absolute():
        archive_path = archive_manifest_path.parent / archive_path
    release_version = str(manifest.get("release_version") or archive_path.name.removesuffix(".tar.gz"))
    prefix = f"{release_version}/"
    errors: list[str] = []
    warnings: list[str] = []

    if not archive_path.exists():
        return _result(archive_manifest_path, archive_path, release_version, [f"archive does not exist: {archive_path}"], warnings)

    members: dict[str, bytes] = {}
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                handle = archive.extractfile(member)
                if handle is None:
                    errors.append(f"could not read archive member: {member.name}")
                    continue
                members[member.name] = handle.read()
    except Exception as exc:
        return _result(
            archive_manifest_path,
            archive_path,
            release_version,
            [f"archive is not readable: {type(exc).__name__}: {exc}"],
            warnings,
        )

    for name in REQUIRED_PUBLIC_MEMBERS:
        if f"{prefix}{name}" not in members:
            errors.append(f"missing required public member: {prefix}{name}")

    release_summary = _json_member(members, f"{prefix}release_summary.json", errors)
    counts = release_summary.get("counts", {}) if isinstance(release_summary.get("counts"), dict) else {}
    materialized_count = int(counts.get("materialized") or 0)
    recipe_only_count = int(counts.get("recipe_only") or 0)
    if materialized_count < 1:
        errors.append("release_summary.counts.materialized must be >= 1")
    if recipe_only_count < 1:
        errors.append("release_summary.counts.recipe_only must be >= 1")

    data_members = [name for name in members if name.startswith(f"{prefix}data/")]
    if materialized_count > 0 and not data_members:
        errors.append("materialized release has no data/ members in archive")

    data_body_manifest = _json_member(members, f"{prefix}public_collection_data_body_manifest.json", errors)
    if data_body_manifest:
        _check_data_body_manifest(data_body_manifest, members, prefix, release_version, materialized_count, errors)
    scale_summary = _json_member(members, f"{prefix}public_collection_scale_summary.json", errors)
    if scale_summary:
        _check_scale_summary(scale_summary, counts, materialized_count, errors)

    _check_tsv_no_local_path(members, f"{prefix}assets.tsv", errors)
    for name, data in members.items():
        relative = name.removeprefix(prefix)
        if relative.endswith(".json"):
            payload = _parse_json_bytes(data, name, errors)
            if _contains_key(payload, "local_path"):
                errors.append(f"JSON member exposes local_path key: {name}")
        elif relative.endswith(".jsonl"):
            for line_number, line in enumerate(data.decode("utf-8").splitlines(), start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as exc:
                    errors.append(f"JSONL member is invalid: {name}:{line_number}: {exc}")
                    continue
                if _contains_key(payload, "local_path"):
                    errors.append(f"JSONL member exposes local_path key: {name}:{line_number}")

    access_records = _jsonl_member(members, f"{prefix}data_access_manifest.jsonl", errors)
    recognized_modes = {"materialized", "recipe", "release_materialized", "packaged_canonical", "external_recipe"}
    if access_records and not any(record.get("access_mode") in recognized_modes for record in access_records):
        warnings.append("data_access_manifest.jsonl has no recognized access_mode values")

    return _result(archive_manifest_path, archive_path, release_version, errors, warnings, member_count=len(members))


def _check_data_body_manifest(
    manifest: dict[str, Any],
    members: dict[str, bytes],
    prefix: str,
    release_version: str,
    materialized_count: int,
    errors: list[str],
) -> None:
    if manifest.get("status") != "ok":
        errors.append(f"public_collection_data_body_manifest status is not ok: {manifest.get('status')}")
    summary = manifest.get("summary", {}) if isinstance(manifest.get("summary"), dict) else {}
    body_count = int(summary.get("materialized_dataset_count") or 0)
    if body_count != materialized_count:
        errors.append(
            "public_collection_data_body_manifest materialized_dataset_count "
            f"{body_count} != release_summary.counts.materialized {materialized_count}"
        )
    if materialized_count > 0 and int(summary.get("payload_file_count") or 0) < 1:
        errors.append("public_collection_data_body_manifest has no payload files")
    data_body = manifest.get("data_body", [])
    if not isinstance(data_body, list):
        errors.append("public_collection_data_body_manifest data_body must be a list")
        return
    for dataset in data_body:
        if not isinstance(dataset, dict):
            errors.append("public_collection_data_body_manifest data_body entry must be an object")
            continue
        dataset_id = str(dataset.get("dataset_id") or "")
        if dataset.get("errors"):
            errors.append(f"public_collection_data_body_manifest dataset {dataset_id} has embedded errors")
        for payload in dataset.get("payload_files", []):
            if not isinstance(payload, dict):
                errors.append(f"public_collection_data_body_manifest dataset {dataset_id} payload entry is invalid")
                continue
            rel_path = str(payload.get("path") or "")
            if not rel_path:
                errors.append(f"public_collection_data_body_manifest dataset {dataset_id} payload path is missing")
                continue
            member_names = _archive_member_candidates(rel_path, prefix, release_version)
            if not any(member_name in members for member_name in member_names):
                errors.append(f"data body payload missing from archive: {member_names[0]}")
            if not payload.get("sha256"):
                errors.append(f"data body payload missing sha256: {rel_path}")


def _archive_member_candidates(rel_path: str, prefix: str, release_version: str) -> list[str]:
    rel_path = rel_path.strip("/")
    candidates = [rel_path if rel_path.startswith(prefix) else f"{prefix}{rel_path}"]
    release_prefix = f"releases/{release_version}/"
    if rel_path.startswith(release_prefix):
        candidates.append(f"{prefix}{rel_path.removeprefix(release_prefix)}")
    version_prefix = f"{release_version}/"
    if rel_path.startswith(version_prefix):
        candidates.append(rel_path)
    return list(dict.fromkeys(candidates))


def _check_scale_summary(
    summary: dict[str, Any],
    release_counts: dict[str, Any],
    materialized_count: int,
    errors: list[str],
) -> None:
    if summary.get("status") not in {"ok", "small_seed"}:
        errors.append(f"public_collection_scale_summary status is not acceptable: {summary.get('status')}")
    counts = summary.get("counts", {}) if isinstance(summary.get("counts"), dict) else {}
    for key in ("datasets", "samples", "assets", "recipe_only"):
        if key in release_counts and int(counts.get(key) or 0) != int(release_counts.get(key) or 0):
            errors.append(
                f"public_collection_scale_summary counts.{key} "
                f"{counts.get(key)} != release_summary.counts.{key} {release_counts.get(key)}"
            )
    if int(counts.get("materialized") or 0) != materialized_count:
        errors.append(
            "public_collection_scale_summary counts.materialized "
            f"{counts.get('materialized')} != release_summary.counts.materialized {materialized_count}"
        )
    if not summary.get("scale_class"):
        errors.append("public_collection_scale_summary missing scale_class")


def _check_tsv_no_local_path(members: dict[str, bytes], name: str, errors: list[str]) -> None:
    if name not in members:
        return
    reader = csv.DictReader(io.StringIO(members[name].decode("utf-8")), delimiter="\t")
    if reader.fieldnames and "local_path" in reader.fieldnames:
        errors.append(f"TSV member exposes local_path column: {name}")


def _json_member(members: dict[str, bytes], name: str, errors: list[str]) -> dict[str, Any]:
    if name not in members:
        return {}
    payload = _parse_json_bytes(members[name], name, errors)
    return payload if isinstance(payload, dict) else {}


def _jsonl_member(members: dict[str, bytes], name: str, errors: list[str]) -> list[dict[str, Any]]:
    if name not in members:
        return []
    records = []
    for line_number, line in enumerate(members[name].decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"JSONL member is invalid: {name}:{line_number}: {exc}")
            continue
        if isinstance(payload, dict):
            records.append(payload)
    return records


def _parse_json_bytes(data: bytes, name: str, errors: list[str]) -> Any:
    try:
        return json.loads(data.decode("utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"JSON member is invalid: {name}: {exc}")
        return {}


def _contains_key(value: Any, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_contains_key(item, key) for item in value.values())
    if isinstance(value, list):
        return any(_contains_key(item, key) for item in value)
    return False


def _result(
    archive_manifest_path: Path,
    archive_path: Path,
    release_version: str,
    errors: list[str],
    warnings: list[str],
    *,
    member_count: int = 0,
) -> dict[str, Any]:
    return {
        "schema_version": "bioframe.public_collection_public_archive_verification.v1",
        "status": "ok" if not errors else "failed",
        "archive_manifest": str(archive_manifest_path),
        "archive": str(archive_path),
        "release_version": release_version,
        "member_count": member_count,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


if __name__ == "__main__":
    main()
