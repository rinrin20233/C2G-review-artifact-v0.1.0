"""Offline curated public asset watcher."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bioframe.datasetops import (
    DatasetOpsResult,
    build_layered_catalog,
    run_layered_monthly_release,
    update_release_index,
    validate_layered_catalog_file,
)
from bioframe.watchers.cellxgene import export_cellxgene_discover_api_manifest, watch_cellxgene_offline
from bioframe.watchers.geo import export_geo_search_manifest, export_geo_series_manifest, watch_geo_offline
from bioframe.watchers.htan import watch_htan_offline
from bioframe.watchers.zenodo import export_zenodo_records_manifest, export_zenodo_search_manifest


@dataclass(frozen=True)
class CuratedAssetWatchResult:
    output_dir: Path
    collections_path: Path
    datasets_path: Path
    samples_path: Path
    assets_path: Path
    layered_catalog_path: Path
    validation_report_path: Path
    collection_count: int
    dataset_count: int
    sample_count: int
    asset_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "output_dir": str(self.output_dir),
            "collections_path": str(self.collections_path),
            "datasets_path": str(self.datasets_path),
            "samples_path": str(self.samples_path),
            "assets_path": str(self.assets_path),
            "layered_catalog_path": str(self.layered_catalog_path),
            "validation_report_path": str(self.validation_report_path),
            "collection_count": self.collection_count,
            "dataset_count": self.dataset_count,
            "sample_count": self.sample_count,
            "asset_count": self.asset_count,
        }


@dataclass(frozen=True)
class CuratedAssetAuditResult:
    status: str
    manifest_paths: list[Path]
    report_path: Path | None
    row_count: int
    materializable_row_count: int
    dataset_count: int
    asset_count: int
    error_count: int
    warning_count: int
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        data = {
            "status": self.status,
            "manifest_paths": [str(path) for path in self.manifest_paths],
            "row_count": self.row_count,
            "materializable_row_count": self.materializable_row_count,
            "dataset_count": self.dataset_count,
            "asset_count": self.asset_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "errors": self.errors,
            "warnings": self.warnings,
        }
        if self.report_path is not None:
            data["report_path"] = str(self.report_path)
        return data


@dataclass(frozen=True)
class CuratedAssetEnrichmentResult:
    status: str
    input_path: Path
    output_path: Path
    row_count: int
    enriched_count: int
    skipped_count: int
    error_count: int
    warning_count: int
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "input_path": str(self.input_path),
            "output_path": str(self.output_path),
            "row_count": self.row_count,
            "enriched_count": self.enriched_count,
            "skipped_count": self.skipped_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "errors": self.errors,
            "warnings": self.warnings,
        }


@dataclass(frozen=True)
class CuratedAssetTriageResult:
    status: str
    manifest_paths: list[Path]
    report_path: Path | None
    row_count: int
    candidate_count: int
    recommended_materialize_count: int
    recipe_only_count: int
    blocked_count: int
    candidates: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        data = {
            "status": self.status,
            "manifest_paths": [str(path) for path in self.manifest_paths],
            "row_count": self.row_count,
            "candidate_count": self.candidate_count,
            "recommended_materialize_count": self.recommended_materialize_count,
            "recipe_only_count": self.recipe_only_count,
            "blocked_count": self.blocked_count,
            "candidates": self.candidates,
        }
        if self.report_path is not None:
            data["report_path"] = str(self.report_path)
        return data


@dataclass(frozen=True)
class CuratedAssetPolicyResult:
    status: str
    output_path: Path
    input_manifest_paths: list[Path]
    row_count: int
    materialize_row_count: int
    recipe_only_row_count: int
    selected_assets: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "output_path": str(self.output_path),
            "input_manifest_paths": [str(path) for path in self.input_manifest_paths],
            "row_count": self.row_count,
            "materialize_row_count": self.materialize_row_count,
            "recipe_only_row_count": self.recipe_only_row_count,
            "selected_assets": self.selected_assets,
        }


def triage_curated_asset_manifests(
    manifest_paths: list[Path],
    *,
    report_path: Path | None = None,
    max_recommended_bytes: int = 1_000_000_000,
    top_n: int | None = None,
) -> CuratedAssetTriageResult:
    """Score curated asset rows for monthly materialization decisions."""

    if not manifest_paths:
        raise ValueError("curated asset triage requires at least one manifest")
    rows: list[dict[str, str]] = []
    for manifest_path in manifest_paths:
        for index, row in enumerate(_read_table(manifest_path), start=2):
            rows.append({**row, "_source_manifest": str(manifest_path), "_source_line": str(index)})
    if not rows:
        raise ValueError("curated asset manifests did not contain any rows")

    candidates = [
        _triage_curated_asset_row(row, max_recommended_bytes=max_recommended_bytes)
        for row in rows
    ]
    candidates.sort(
        key=lambda item: (
            -int(item["score"]),
            int(item.get("bytes") or 0),
            str(item.get("dataset_id") or ""),
            str(item.get("asset_id") or ""),
        )
    )
    if top_n is not None:
        candidates = candidates[:top_n]
    recommended_count = sum(1 for item in candidates if item["recommendation"] == "materialize")
    recipe_count = sum(1 for item in candidates if item["recommendation"] == "recipe_only")
    blocked_count = sum(1 for item in candidates if item["recommendation"] == "blocked")
    result = CuratedAssetTriageResult(
        status="ok",
        manifest_paths=manifest_paths,
        report_path=report_path,
        row_count=len(rows),
        candidate_count=len(candidates),
        recommended_materialize_count=recommended_count,
        recipe_only_count=recipe_count,
        blocked_count=blocked_count,
        candidates=candidates,
    )
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(result.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
    return result


def apply_curated_asset_triage_policy(
    manifest_paths: list[Path],
    triage: CuratedAssetTriageResult,
    output_path: Path,
    *,
    materialize_top_n: int | None = None,
    materialize_tiers: list[str] | None = None,
) -> CuratedAssetPolicyResult:
    """Write a release-input manifest from triage materialization decisions."""

    rows: list[dict[str, str]] = []
    fieldnames: list[str] = []
    seen_fields: set[str] = set()
    for manifest_path in manifest_paths:
        delimiter = "\t" if manifest_path.suffix.lower() in {".tsv", ".tab"} else ","
        for field in _manifest_fieldnames(manifest_path, delimiter):
            if field not in seen_fields:
                seen_fields.add(field)
                fieldnames.append(field)
        for index, row in enumerate(_read_table(manifest_path), start=2):
            rows.append({**row, "_source_manifest": str(manifest_path), "_source_line": str(index)})
    for field in ("dataset_source_url", "dataset_notes", "release_policy_override"):
        if field not in seen_fields:
            seen_fields.add(field)
            fieldnames.append(field)
    if not rows:
        raise ValueError("curated asset policy requires at least one manifest row")

    allowed_tiers = set(materialize_tiers or ["high", "medium"])
    materialize_candidates = [
        candidate for candidate in triage.candidates
        if candidate.get("recommendation") == "materialize" and str(candidate.get("tier")) in allowed_tiers
    ]
    if materialize_top_n is not None:
        materialize_candidates = materialize_candidates[:materialize_top_n]
    selected_keys = {
        (str(candidate.get("source_manifest") or ""), str(candidate.get("source_line") or ""))
        for candidate in materialize_candidates
    }
    selected_assets_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for candidate in materialize_candidates:
        asset_key = (str(candidate.get("dataset_id") or ""), str(candidate.get("asset_id") or ""))
        selected_assets_by_key.setdefault(
            asset_key,
            {
                "dataset_id": candidate.get("dataset_id"),
                "asset_id": candidate.get("asset_id"),
                "tier": candidate.get("tier"),
                "score": candidate.get("score"),
                "bytes": candidate.get("bytes"),
                "source_url": candidate.get("source_url"),
            },
        )

    rows_by_asset: dict[tuple[str, str], dict[str, str]] = {}
    row_order: list[tuple[str, str]] = []
    for row in rows:
        key = (str(row.get("_source_manifest") or ""), str(row.get("_source_line") or ""))
        updated = {field: row.get(field, "") for field in fieldnames}
        if key in selected_keys:
            updated["release_policy_override"] = "materialize"
        else:
            _demote_curated_asset_row_to_recipe(updated)
        asset_key = _curated_asset_policy_key(updated)
        if asset_key not in rows_by_asset:
            rows_by_asset[asset_key] = updated
            row_order.append(asset_key)
            continue
        existing = rows_by_asset[asset_key]
        if (
            existing.get("release_policy_override") != "materialize"
            and updated.get("release_policy_override") == "materialize"
        ):
            rows_by_asset[asset_key] = updated

    output_rows = [rows_by_asset[key] for key in row_order]
    materialize_count = sum(1 for row in output_rows if row.get("release_policy_override") == "materialize")
    recipe_count = sum(1 for row in output_rows if row.get("release_policy_override") == "recipe_only")
    selected_assets = list(selected_assets_by_key.values())

    output_path.parent.mkdir(parents=True, exist_ok=True)
    delimiter = "\t" if output_path.suffix.lower() in {".tsv", ".tab"} else ","
    _write_table(output_path, output_rows, fieldnames=fieldnames, delimiter=delimiter)
    return CuratedAssetPolicyResult(
        status="ok",
        output_path=output_path,
        input_manifest_paths=manifest_paths,
        row_count=len(output_rows),
        materialize_row_count=materialize_count,
        recipe_only_row_count=recipe_count,
        selected_assets=selected_assets,
    )


def enrich_curated_asset_manifest(
    input_path: Path,
    output_path: Path,
    *,
    checksum_algorithm: str = "sha256",
    overwrite: bool = False,
    download_sources: bool = False,
    download_dir: Path | None = None,
    max_download_bytes: int | None = None,
) -> CuratedAssetEnrichmentResult:
    """Fill local_path/checksum/checksum_algorithm/bytes for curated asset rows."""

    if checksum_algorithm != "sha256":
        raise ValueError("only sha256 checksum enrichment is currently supported")

    rows = _read_table(input_path)
    if not rows:
        raise ValueError("curated asset manifest did not contain any rows")

    delimiter = "\t" if input_path.suffix.lower() in {".tsv", ".tab"} else ","
    fieldnames = _manifest_fieldnames(input_path, delimiter)
    for field in ("local_path", "checksum", "checksum_algorithm", "bytes"):
        if field not in fieldnames:
            fieldnames.append(field)
    if download_sources and download_dir is None:
        raise ValueError("download_dir is required when download_sources=True")
    if download_dir is not None:
        download_dir.mkdir(parents=True, exist_ok=True)

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    enriched_count = 0
    skipped_count = 0
    enriched_rows: list[dict[str, str]] = []

    for row_index, row in enumerate(rows, start=2):
        updated = dict(row)
        location = {
            "manifest": str(input_path),
            "line": row_index,
            "dataset_id": _row_value(row, "dataset_id", "dataset", "id"),
            "asset_id": _row_value(row, "asset_id", "file_id"),
        }
        local_path = _row_value(row, "local_path", "path", "file_path")
        source_url = _row_value(row, "asset_source_url", "source_url", "download_url", "url")
        if not local_path and download_sources and source_url and download_dir is not None:
            destination = download_dir / _source_url_filename(source_url, fallback=f"row_{row_index}")
            try:
                _download_source_url(source_url, destination, max_download_bytes=max_download_bytes, overwrite=overwrite)
            except Exception as exc:
                skipped_count += 1
                errors.append(_issue(location, "source_download_failed", f"source_url download failed: {exc}"))
                enriched_rows.append(updated)
                continue
            local_path = str(destination)
            updated["local_path"] = local_path
        if not local_path:
            skipped_count += 1
            warnings.append(_issue(location, "missing_local_path", "row has no local_path; enrichment skipped"))
            enriched_rows.append(updated)
            continue
        source = Path(local_path).expanduser()
        if not source.exists() or not source.is_file():
            skipped_count += 1
            errors.append(_issue(location, "local_path_not_found", f"local_path does not exist: {local_path}"))
            enriched_rows.append(updated)
            continue

        has_existing = bool(
            _row_value(row, "checksum", "sha256", "md5")
            and (_row_value(row, "checksum_algorithm") or _checksum_algorithm(row))
            and _row_int(row, "bytes", "size", "file_size") is not None
        )
        if has_existing and not overwrite:
            skipped_count += 1
            enriched_rows.append(updated)
            continue

        updated["checksum"] = _sha256_file(source)
        updated["checksum_algorithm"] = checksum_algorithm
        updated["bytes"] = str(source.stat().st_size)
        enriched_count += 1
        enriched_rows.append(updated)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    _write_table(output_path, enriched_rows, fieldnames=fieldnames, delimiter=delimiter)
    status = "ok" if not errors else "failed"
    return CuratedAssetEnrichmentResult(
        status=status,
        input_path=input_path,
        output_path=output_path,
        row_count=len(rows),
        enriched_count=enriched_count,
        skipped_count=skipped_count,
        error_count=len(errors),
        warning_count=len(warnings),
        errors=errors,
        warnings=warnings,
    )


def audit_curated_asset_manifests(
    manifest_paths: list[Path],
    *,
    report_path: Path | None = None,
    require_materializable: bool = True,
) -> CuratedAssetAuditResult:
    """Audit curated asset manifests before they enter the monthly pipeline."""

    if not manifest_paths:
        raise ValueError("curated asset audit requires at least one manifest")

    rows: list[dict[str, str]] = []
    for manifest_path in manifest_paths:
        for index, row in enumerate(_read_table(manifest_path), start=2):
            rows.append({**row, "_source_manifest": str(manifest_path), "_source_line": str(index)})
    if not rows:
        raise ValueError("curated asset manifests did not contain any rows")

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    materializable_rows = 0
    asset_ids: set[tuple[str, str]] = set()
    dataset_ids: set[str] = set()

    for row_index, row in enumerate(rows, start=1):
        location = {
            "manifest": _row_value(row, "_source_manifest"),
            "line": _row_value(row, "_source_line"),
            "row": row_index,
            "dataset_id": _row_value(row, "dataset_id", "dataset", "id"),
            "asset_id": _row_value(row, "asset_id", "file_id"),
        }
        dataset_id = _dataset_id(row)
        if dataset_id:
            dataset_ids.add(dataset_id)
        _require(row, errors, location, "dataset_id", "dataset")
        _require(row, errors, location, "title", "dataset_title", "name")
        _require(row, errors, location, "sample_id", "biosample_id", "sample")
        _require(row, errors, location, "organism", "species")
        _require(row, errors, location, "tissue", "organ")
        _require(row, errors, location, "assay", "assay_type", "technology")
        _require(row, errors, location, "modalities", "modality")
        _require(row, errors, location, "license", "license_id", "asset_license")

        source_url = _row_value(row, "asset_source_url", "source_url", "download_url", "url")
        local_path = _row_value(row, "local_path", "path", "file_path")
        has_asset = bool(source_url or local_path or _row_value(row, "asset_id", "file_id"))
        if has_asset:
            materializable_rows += 1
            asset_id = _safe_id(
                _row_value(row, "asset_id", "file_id")
                or _filename(source_url or local_path or "")
                or f"{dataset_id or 'unknown'}_asset"
            )
            if dataset_id:
                asset_key = (dataset_id, asset_id)
                if asset_key in asset_ids:
                    warnings.append(_issue(location, "duplicate_asset_id", f"duplicate asset_id after normalization: {asset_id}"))
                asset_ids.add(asset_key)
            if not source_url and not local_path:
                errors.append(_issue(location, "missing_asset_location", "asset row requires source_url or local_path"))
            if not _row_value(row, "checksum", "sha256", "md5"):
                errors.append(_issue(location, "missing_checksum", "materializable asset requires checksum"))
            if not (_row_value(row, "checksum_algorithm") or _checksum_algorithm(row)):
                errors.append(_issue(location, "missing_checksum_algorithm", "materializable asset requires checksum_algorithm"))
            if _row_int(row, "bytes", "size", "file_size") is None:
                errors.append(_issue(location, "missing_bytes", "materializable asset requires byte size"))
            if not _bool_value(_row_value(row, "asset_redistributable", "redistributable", "can_redistribute")):
                errors.append(_issue(location, "not_redistributable", "materializable asset must be explicitly redistributable"))
            if not _has_license_evidence(row):
                errors.append(
                    _issue(
                        location,
                        "missing_license_evidence",
                        "materializable asset requires license_url, terms_url, citation, DOI, or PMID",
                    )
                )

        placeholder_fields = _placeholder_fields(row)
        if placeholder_fields:
            warnings.append(
                _issue(
                    location,
                    "placeholder_values",
                    "manifest row contains placeholder/example values",
                    fields=placeholder_fields,
                )
            )

    if require_materializable and materializable_rows == 0:
        errors.append(
            {
                "code": "no_materializable_assets",
                "message": "curated asset manifest contains no rows with source_url/local_path/asset_id",
            }
        )

    status = "ok" if not errors else "failed"
    result = CuratedAssetAuditResult(
        status=status,
        manifest_paths=manifest_paths,
        report_path=report_path,
        row_count=len(rows),
        materializable_row_count=materializable_rows,
        dataset_count=len(dataset_ids),
        asset_count=len(asset_ids),
        error_count=len(errors),
        warning_count=len(warnings),
        errors=errors,
        warnings=warnings,
    )
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(result.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
    return result


def watch_curated_assets_offline(
    output_dir: Path,
    *,
    manifest_paths: list[Path],
    default_collection_id: str = "curated_public_assets",
    default_collection_title: str = "Curated public omics assets",
) -> CuratedAssetWatchResult:
    """Build a layered DatasetOps catalog from curator-maintained asset manifests."""

    if not manifest_paths:
        raise ValueError("curated asset watcher requires at least one --manifest")

    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, str]] = []
    for manifest_path in manifest_paths:
        for row in _read_table(manifest_path):
            rows.append({**row, "_source_manifest": str(manifest_path)})
    if not rows:
        raise ValueError("curated asset manifests did not contain any rows")

    collections = _collection_records(rows, default_collection_id, default_collection_title)
    datasets = _dataset_records(rows, default_collection_id)
    dataset_ids = {dataset["dataset_id"] for dataset in datasets}
    samples = _sample_records(rows, dataset_ids)
    assets = _asset_records(rows, dataset_ids)

    collections_path = output_dir / "collections.curated_assets.csv"
    datasets_path = output_dir / "datasets.curated_assets.csv"
    samples_path = output_dir / "samples.curated_assets.csv"
    assets_path = output_dir / "assets.curated_assets.csv"
    layered_catalog_path = output_dir / "layered_catalog.json"

    _write_csv(collections_path, collections)
    _write_csv(datasets_path, datasets)
    _write_csv(samples_path, samples)
    _write_csv(assets_path, assets)
    build_layered_catalog(
        collections_path=collections_path,
        datasets_path=datasets_path,
        samples_path=samples_path if samples else None,
        assets_path=assets_path if assets else None,
        output=layered_catalog_path,
    )
    validation = validate_layered_catalog_file(layered_catalog_path)
    validation_report_path = output_dir / "validation.json"
    validation_data = json.loads(validation.path.read_text(encoding="utf-8"))
    validation_report_path.write_text(
        json.dumps(validation_data, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    return CuratedAssetWatchResult(
        output_dir=output_dir,
        collections_path=collections_path,
        datasets_path=datasets_path,
        samples_path=samples_path,
        assets_path=assets_path,
        layered_catalog_path=layered_catalog_path,
        validation_report_path=validation_report_path,
        collection_count=len(collections),
        dataset_count=len(datasets),
        sample_count=len(samples),
        asset_count=len(assets),
    )


def run_curated_assets_monthly_release(
    root: Path,
    *,
    month: str,
    manifest_paths: list[Path],
    watcher_output_dir: Path | None = None,
    additional_layered_catalogs: list[Path] | None = None,
    version: str | None = None,
    allow_review_reason: list[str] | None = None,
    reviewer: str | None = None,
    notes: str | None = None,
    max_download_bytes: int | None = None,
    min_materialized: int = 0,
    min_spatial_materialized: int = 0,
    min_single_cell_records: int = 0,
    min_spatial_records: int = 0,
    require_recipe: bool = False,
) -> DatasetOpsResult:
    """Audit curated manifests, emit a layered catalog, then run a monthly release."""

    output_dir = watcher_output_dir or root / "watchers" / month / "curated_assets"
    output_dir.mkdir(parents=True, exist_ok=True)
    preflight = audit_curated_asset_manifests(
        manifest_paths,
        report_path=output_dir / "preflight_audit.json",
    )
    if preflight.status != "ok":
        return DatasetOpsResult(
            status="failed",
            path=preflight.report_path or output_dir / "preflight_audit.json",
            records=preflight.row_count,
            details={
                "message": "curated asset manifest preflight failed",
                "preflight": preflight.to_dict(),
            },
        )

    watched = watch_curated_assets_offline(output_dir, manifest_paths=manifest_paths)
    layered_catalogs = [watched.layered_catalog_path]
    if additional_layered_catalogs:
        layered_catalogs.extend(additional_layered_catalogs)

    released = run_layered_monthly_release(
        root,
        month=month,
        layered_catalogs=layered_catalogs,
        version=version,
        allow_review_reason=allow_review_reason,
        reviewer=reviewer,
        notes=notes,
        max_download_bytes=max_download_bytes,
        min_materialized=min_materialized,
        min_spatial_materialized=min_spatial_materialized,
        min_single_cell_records=min_single_cell_records,
        min_spatial_records=min_spatial_records,
        require_recipe=require_recipe,
    )
    details = dict(released.details)
    details["preflight"] = preflight.to_dict()
    details["watcher"] = watched.to_dict()
    return DatasetOpsResult(
        status=released.status,
        path=released.path,
        records=released.records,
        details=details,
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _compact_source_summary(generated_sources: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if "cellxgene_discover" in generated_sources:
        source = generated_sources["cellxgene_discover"]
        summary["cellxgene_discover"] = {
            "export": _pick_keys(
                source.get("export", {}),
                ("collection_count", "dataset_count", "asset_count", "row_count", "output_path"),
            ),
            "watcher": _pick_keys(
                source.get("watcher", {}),
                ("collection_count", "dataset_count", "sample_count", "asset_count", "layered_catalog_path"),
            ),
        }
    if "geo_series" in generated_sources:
        source = generated_sources["geo_series"]
        summary["geo_series"] = {
            "export": _pick_keys(
                source.get("export", {}),
                ("series_count", "sample_count", "asset_count", "row_count", "output_path"),
            ),
            "watcher": _pick_keys(
                source.get("watcher", {}),
                ("collection_count", "dataset_count", "sample_count", "asset_count", "layered_catalog_path"),
            ),
        }
    if "geo_search" in generated_sources:
        jobs = []
        for job in generated_sources["geo_search"].get("jobs", []):
            jobs.append(
                {
                    "search": _pick_keys(
                        job.get("search", {}),
                        ("query", "limit", "series_count", "uid_count", "output_path"),
                    ),
                    "export": _pick_keys(
                        job.get("export", {}),
                        ("series_count", "sample_count", "asset_count", "row_count", "output_path"),
                    ),
                    "watcher": _pick_keys(
                        job.get("watcher", {}),
                        ("collection_count", "dataset_count", "sample_count", "asset_count", "layered_catalog_path"),
                    ),
                }
            )
        summary["geo_search"] = {"jobs": jobs, "job_count": len(jobs)}
    if "htan_offline" in generated_sources:
        jobs = []
        for job in generated_sources["htan_offline"].get("jobs", []):
            jobs.append(
                _pick_keys(
                    job.get("watcher", {}),
                    (
                        "dataset_count",
                        "sample_count",
                        "component_count",
                        "file_asset_count",
                        "layered_catalog_path",
                        "metadata_discovery_path",
                    ),
                )
            )
        summary["htan_offline"] = {
            "job_count": len(jobs),
            "total_dataset_count": sum(int(job.get("dataset_count") or 0) for job in jobs),
            "total_sample_count": sum(int(job.get("sample_count") or 0) for job in jobs),
            "total_file_asset_count": sum(int(job.get("file_asset_count") or 0) for job in jobs),
            "jobs": jobs,
        }
    if "zenodo_records" in generated_sources:
        source = generated_sources["zenodo_records"]
        summary["zenodo_records"] = {
            "export": _pick_keys(
                source.get("export", {}),
                ("record_count", "dataset_count", "asset_count", "row_count", "output_path"),
            )
        }
    if "zenodo_search" in generated_sources:
        jobs = []
        for job in generated_sources["zenodo_search"].get("jobs", []):
            export = job.get("export", {})
            jobs.append(
                _pick_keys(
                    export,
                    (
                        "query",
                        "hit_count",
                        "candidate_file_count",
                        "skipped_file_count",
                        "skipped_by_reason",
                        "record_count",
                        "dataset_count",
                        "asset_count",
                        "row_count",
                        "output_path",
                    ),
                )
            )
        summary["zenodo_search"] = {
            "job_count": len(jobs),
            "total_hit_count": sum(int(job.get("hit_count") or 0) for job in jobs),
            "total_candidate_file_count": sum(int(job.get("candidate_file_count") or 0) for job in jobs),
            "total_skipped_file_count": sum(int(job.get("skipped_file_count") or 0) for job in jobs),
            "total_dataset_count": sum(int(job.get("dataset_count") or 0) for job in jobs),
            "total_asset_count": sum(int(job.get("asset_count") or 0) for job in jobs),
            "jobs": jobs,
        }
    return summary


def _pick_keys(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: data[key] for key in keys if key in data and data[key] not in (None, "")}


def _compact_triage_summary(triage: dict[str, Any] | None) -> dict[str, Any] | None:
    if triage is None:
        return None
    return _pick_keys(
        triage,
        (
            "status",
            "report_path",
            "row_count",
            "candidate_count",
            "recommended_materialize_count",
            "recipe_only_count",
            "blocked_count",
        ),
    )


def _compact_policy_summary(policy: dict[str, Any] | None) -> dict[str, Any] | None:
    if policy is None:
        return None
    summary = _pick_keys(
        policy,
        (
            "status",
            "output_path",
            "row_count",
            "materialize_row_count",
            "recipe_only_row_count",
        ),
    )
    summary["selected_assets"] = policy.get("selected_assets", [])
    return summary


def _release_dir_from_payload(payload: dict[str, Any]) -> str | None:
    for step in payload.get("steps", []):
        if isinstance(step, dict) and step.get("step") == "promote_release_candidate" and step.get("release_dir"):
            return str(step["release_dir"])
    return None


def _monthly_run_summary(
    *,
    config_path: Path,
    root: Path,
    month: str,
    version: str | None,
    work_dir: Path,
    result: DatasetOpsResult,
    generated_sources: dict[str, Any],
    enrichment: CuratedAssetEnrichmentResult | None = None,
    triage: CuratedAssetTriageResult | None = None,
    policy: CuratedAssetPolicyResult | None = None,
    materialization_plan_paths: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = result.to_dict()
    release_summary = payload.get("summary")
    final = payload.get("final")
    if release_summary is None and isinstance(final, dict):
        release_summary = final.get("summary")
    run_log_path = payload.get("path")
    audit_report_path = final.get("path") if isinstance(final, dict) else None
    release_dir = _release_dir_from_payload(payload)
    summary: dict[str, Any] = {
        "schema_version": "bioframe.monthly_run_summary.v1",
        "created_at": _utc_now(),
        "status": result.status,
        "month": month,
        "version": version,
        "config": str(config_path),
        "root": str(root),
        "work_dir": str(work_dir),
        "release": {
            "status": result.status,
            "path": release_dir or audit_report_path or run_log_path,
            "release_dir": release_dir,
            "audit_report_path": audit_report_path,
            "run_log_path": run_log_path,
            "records": payload.get("records", result.records),
            "summary": release_summary,
        },
        "sources": _compact_source_summary(generated_sources),
    }
    if enrichment is not None:
        summary["enrichment"] = _pick_keys(
            enrichment.to_dict(),
            ("status", "input_path", "output_path", "row_count", "enriched_count", "skipped_count", "error_count"),
        )
    triage_summary = _compact_triage_summary(triage.to_dict() if triage is not None else None)
    if triage_summary is not None:
        summary["triage"] = triage_summary
    policy_summary = _compact_policy_summary(policy.to_dict() if policy is not None else None)
    if policy_summary is not None:
        summary["triage_policy"] = policy_summary
    if materialization_plan_paths is not None:
        summary["materialization_plan"] = materialization_plan_paths
    return summary


def _write_monthly_run_summary(summary: dict[str, Any], *, work_dir: Path, root: Path, month: str) -> dict[str, str]:
    work_path = work_dir / "monthly_run_summary.json"
    log_path = root / "logs" / month / "monthly_run_summary.json"
    for path in (work_path, log_path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return {"work_path": str(work_path), "log_path": str(log_path)}


def _materialization_plan(
    *,
    config_path: Path,
    root: Path,
    month: str,
    version: str | None,
    triage: CuratedAssetTriageResult | None,
    policy: CuratedAssetPolicyResult | None,
    release_config: dict[str, Any],
) -> dict[str, Any]:
    candidates = list(triage.candidates) if triage is not None else []
    selected_keys = {
        (str(item.get("dataset_id") or ""), str(item.get("asset_id") or ""))
        for item in (policy.selected_assets if policy is not None else [])
    }
    plan_rows: list[dict[str, Any]] = []
    for candidate in candidates:
        dataset_id = str(candidate.get("dataset_id") or "")
        asset_id = str(candidate.get("asset_id") or "")
        recommendation = str(candidate.get("recommendation") or "")
        release_action = "materialize" if (dataset_id, asset_id) in selected_keys else recommendation
        if recommendation == "materialize" and release_action != "materialize":
            release_action = "recipe_only"
        source_state = _asset_source_materialization_state(candidate)
        plan_rows.append(
            {
                "dataset_id": dataset_id,
                "asset_id": asset_id,
                "release_action": release_action,
                "triage_recommendation": recommendation,
                "tier": candidate.get("tier"),
                "score": candidate.get("score"),
                "bytes": candidate.get("bytes"),
                "omics_domain": candidate.get("omics_domain"),
                "asset_format": candidate.get("asset_format"),
                "license": candidate.get("license"),
                "redistributable": candidate.get("redistributable"),
                "source_url": candidate.get("source_url"),
                "source_materialization_status": source_state["status"],
                "has_local_source": source_state["has_local_source"],
                "local_source_exists": source_state["local_source_exists"],
                "download_required": source_state["download_required"],
                "download_available": source_state["download_available"],
                "reasons": candidate.get("reasons", []),
                "risks": candidate.get("risks", []),
            }
        )
    materialize_rows = [row for row in plan_rows if row["release_action"] == "materialize"]
    recipe_rows = [row for row in plan_rows if row["release_action"] == "recipe_only"]
    blocked_rows = [row for row in plan_rows if row["release_action"] == "blocked"]
    planned_bytes = sum(int(row.get("bytes") or 0) for row in materialize_rows)
    ready_rows = [row for row in materialize_rows if row.get("source_materialization_status") == "local_ready"]
    download_rows = [row for row in materialize_rows if row.get("download_required")]
    missing_rows = [
        row
        for row in materialize_rows
        if str(row.get("source_materialization_status") or "").startswith("local_missing")
    ]
    return {
        "schema_version": "bioframe.public_collection_materialization_plan.v1",
        "created_at": _utc_now(),
        "config": str(config_path),
        "root": str(root),
        "month": month,
        "version": version,
        "policy": {
            "max_download_bytes": _config_int(release_config, "max_download_bytes"),
            "min_materialized": _config_int(release_config, "min_materialized") or 0,
            "min_spatial_materialized": _config_int(release_config, "min_spatial_materialized") or 0,
            "min_single_cell_records": _config_int(release_config, "min_single_cell_records") or 0,
            "min_spatial_records": _config_int(release_config, "min_spatial_records") or 0,
            "require_recipe": bool(release_config.get("require_recipe", False)),
        },
        "summary": {
            "candidate_count": len(plan_rows),
            "planned_materialize_count": len(materialize_rows),
            "planned_recipe_only_count": len(recipe_rows),
            "blocked_count": len(blocked_rows),
            "planned_download_bytes": planned_bytes,
            "local_ready_materialize_count": len(ready_rows),
            "download_required_materialize_count": len(download_rows),
            "local_missing_materialize_count": len(missing_rows),
            "local_ready_bytes": sum(int(row.get("bytes") or 0) for row in ready_rows),
            "download_required_bytes": sum(int(row.get("bytes") or 0) for row in download_rows),
        },
        "planned_materializations": materialize_rows,
        "recipe_only": recipe_rows,
        "blocked": blocked_rows,
    }


def _materialization_plan_markdown(plan: dict[str, Any]) -> str:
    summary = plan.get("summary", {})
    lines = [
        f"# Public Collection Materialization Plan {plan.get('version') or plan.get('month')}",
        "",
        f"- Month: `{plan.get('month')}`",
        f"- Candidate assets: `{summary.get('candidate_count', 0)}`",
        f"- Planned materializations: `{summary.get('planned_materialize_count', 0)}`",
        f"- Recipe-only assets: `{summary.get('planned_recipe_only_count', 0)}`",
        f"- Blocked assets: `{summary.get('blocked_count', 0)}`",
        f"- Planned download bytes: `{summary.get('planned_download_bytes', 0)}`",
        f"- Local-ready materializations: `{summary.get('local_ready_materialize_count', 0)}`",
        f"- Download-required materializations: `{summary.get('download_required_materialize_count', 0)}`",
        f"- Local-missing materializations: `{summary.get('local_missing_materialize_count', 0)}`",
        "",
        "## Planned Materializations",
        "",
    ]
    materializations = plan.get("planned_materializations", [])
    if materializations:
        for row in materializations:
            reasons = ", ".join(str(item) for item in row.get("reasons", [])) or "n/a"
            lines.append(
                f"- `{row.get('dataset_id')}` / `{row.get('asset_id')}`: "
                f"{row.get('bytes') or 0} bytes, tier `{row.get('tier')}`, "
                f"source `{row.get('source_materialization_status')}`, reasons: {reasons}"
            )
    else:
        lines.append("None.")
    lines.extend(["", "## Recipe-Only", ""])
    recipe_rows = plan.get("recipe_only", [])
    if recipe_rows:
        for row in recipe_rows[:50]:
            risks = ", ".join(str(item) for item in row.get("risks", [])) or "n/a"
            lines.append(
                f"- `{row.get('dataset_id')}` / `{row.get('asset_id')}`: "
                f"triage `{row.get('triage_recommendation')}`, risks: {risks}"
            )
        if len(recipe_rows) > 50:
            lines.append(f"- ... {len(recipe_rows) - 50} more recipe-only assets in JSON.")
    else:
        lines.append("None.")
    lines.extend(["", "## Blocked", ""])
    blocked_rows = plan.get("blocked", [])
    if blocked_rows:
        for row in blocked_rows[:50]:
            risks = ", ".join(str(item) for item in row.get("risks", [])) or "n/a"
            lines.append(f"- `{row.get('dataset_id')}` / `{row.get('asset_id')}`: {risks}")
        if len(blocked_rows) > 50:
            lines.append(f"- ... {len(blocked_rows) - 50} more blocked assets in JSON.")
    else:
        lines.append("None.")
    lines.append("")
    return "\n".join(lines)


def _asset_source_materialization_state(candidate: dict[str, Any]) -> dict[str, Any]:
    local_path = str(candidate.get("local_path") or "")
    source_url = str(candidate.get("source_url") or "")
    has_local = bool(local_path)
    local_exists = False
    if has_local:
        try:
            local_exists = Path(local_path).expanduser().is_file()
        except OSError:
            local_exists = False
    download_available = bool(source_url)
    download_required = False
    if local_exists:
        status = "local_ready"
    elif has_local and download_available:
        status = "local_missing_download_available"
        download_required = True
    elif has_local:
        status = "local_missing"
    elif download_available:
        status = "download_required"
        download_required = True
    else:
        status = "missing_source_location"
    return {
        "status": status,
        "has_local_source": has_local,
        "local_source_exists": local_exists,
        "download_required": download_required,
        "download_available": download_available,
    }


def _write_materialization_plan_artifacts(
    plan: dict[str, Any],
    *,
    work_dir: Path,
    root: Path,
    release_dir: Path | None,
) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    paths["summary"] = plan.get("summary", {})
    work_json = work_dir / "materialization_plan.json"
    work_md = work_dir / "materialization_plan.md"
    work_json.write_text(json.dumps(plan, indent=2, sort_keys=True), encoding="utf-8")
    work_md.write_text(_materialization_plan_markdown(plan), encoding="utf-8")
    paths["work_json"] = str(work_json)
    paths["work_markdown"] = str(work_md)
    if release_dir is not None and release_dir.exists():
        release_json = release_dir / "materialization_plan.json"
        release_md = release_dir / "materialization_plan.md"
        release_json.write_text(json.dumps(plan, indent=2, sort_keys=True), encoding="utf-8")
        release_md.write_text(_materialization_plan_markdown(plan), encoding="utf-8")
        _add_release_files_to_checksums_and_bundle(root, release_dir, [release_json, release_md])
        paths["release_json"] = str(release_json)
        paths["release_markdown"] = str(release_md)
    return paths


def _add_release_files_to_checksums_and_bundle(root: Path, release_dir: Path, paths: list[Path]) -> None:
    checksums_path = release_dir / "checksums.json"
    bundle_path = release_dir / "bundle_manifest.json"
    if not checksums_path.exists() or not bundle_path.exists():
        return
    checksums = json.loads(checksums_path.read_text(encoding="utf-8"))
    checksum_entries = {
        str(item.get("path") or ""): item
        for item in checksums.get("files", [])
        if isinstance(item, dict)
    }
    for path in paths:
        if path.exists() and path.is_file():
            relative = str(path.relative_to(root))
            checksum_entries[relative] = {"path": relative, "sha256": _sha256_file(path)}
    checksums["files"] = list(checksum_entries.values())
    checksums_path.write_text(json.dumps(checksums, indent=2, sort_keys=True), encoding="utf-8")

    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    files: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for item in checksums["files"]:
        relative = str(item.get("path") or "")
        file_path = root / relative
        if not relative or not file_path.exists() or not file_path.is_file():
            continue
        size = file_path.stat().st_size
        total_bytes += size
        files[relative] = {
            "path": relative,
            "bytes": size,
            "sha256": item.get("sha256"),
        }
    bundle["file_count"] = len(files)
    bundle["total_bytes"] = total_bytes
    bundle["files"] = list(files.values())
    bundle_path.write_text(json.dumps(bundle, indent=2, sort_keys=True), encoding="utf-8")


def run_curated_assets_monthly_release_config(config_path: Path) -> DatasetOpsResult:
    """Run an evidence-gated curated asset monthly release from a JSON config."""

    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("curated asset monthly release config must be a JSON object")

    root = _config_path(config, "root", base=config_path.parent, required=True)
    month = _config_string(config, "month", required=True)
    version = _config_string(config, "version")
    work_dir = _config_path(config, "work_dir", base=config_path.parent) or root / "runs" / str(month)
    work_dir.mkdir(parents=True, exist_ok=True)

    manifest_paths = _config_paths(config.get("manifests"), base=config_path.parent)
    generated_manifest_paths: list[Path] = []
    generated_layered_catalogs: list[Path] = []
    generated_sources: dict[str, Any] = {}

    cellxgene_config = config.get("cellxgene_discover") or {}
    if cellxgene_config:
        if not isinstance(cellxgene_config, dict):
            raise ValueError("config.cellxgene_discover must be an object")
        if bool(cellxgene_config.get("enabled", True)):
            cellxgene_manifest = _config_path(
                cellxgene_config,
                "manifest_output",
                base=config_path.parent,
            ) or work_dir / "cellxgene_discover.tsv"
            export_result = export_cellxgene_discover_api_manifest(
                cellxgene_manifest,
                api_url=_config_string(cellxgene_config, "api_url")
                or "https://api.cellxgene.cziscience.com/curation/v1/collections",
                collection_ids=_config_string_list(cellxgene_config.get("collection_id")),
                limit_collections=_config_int(cellxgene_config, "limit_collections"),
                limit_datasets=_config_int(cellxgene_config, "limit_datasets"),
                max_asset_bytes=_config_int(cellxgene_config, "max_asset_bytes"),
                redistributable=bool(cellxgene_config.get("redistributable", False)),
                license_id=_config_string(cellxgene_config, "license") or "unknown",
            )
            cellxgene_watch_dir = _config_path(
                cellxgene_config,
                "watcher_output_dir",
                base=config_path.parent,
            ) or work_dir / "cellxgene"
            cellxgene_watch = watch_cellxgene_offline(cellxgene_watch_dir, manifest_paths=[cellxgene_manifest])
            generated_layered_catalogs.append(cellxgene_watch.layered_catalog_path)
            generated_sources["cellxgene_discover"] = {
                "export": export_result,
                "watcher": cellxgene_watch.to_dict(),
            }

    geo_config = config.get("geo_series") or {}
    if geo_config:
        if not isinstance(geo_config, dict):
            raise ValueError("config.geo_series must be an object")
        if bool(geo_config.get("enabled", True)):
            geo_manifest = _config_path(
                geo_config,
                "manifest_output",
                base=config_path.parent,
            ) or work_dir / "geo_series.tsv"
            export_result = export_geo_series_manifest(
                geo_manifest,
                accessions=_config_string_list(geo_config.get("accession")),
                geo_text_url_template=_config_string(geo_config, "geo_text_url_template")
                or "https://ftp.ncbi.nlm.nih.gov/geo/series/{series_bucket}/{accession}/soft/{accession}_family.soft.gz",
            )
            geo_watch_dir = _config_path(
                geo_config,
                "watcher_output_dir",
                base=config_path.parent,
            ) or work_dir / "geo"
            geo_watch = watch_geo_offline(geo_watch_dir, manifest_paths=[geo_manifest])
            generated_layered_catalogs.append(geo_watch.layered_catalog_path)
            generated_sources["geo_series"] = {
                "export": export_result,
                "watcher": geo_watch.to_dict(),
            }

    geo_search_jobs = _config_object_list(config.get("geo_search"), name="config.geo_search")
    if geo_search_jobs:
        jobs: list[dict[str, Any]] = []
        default_search_manifest_name = "geo_search.tsv" if len(geo_search_jobs) == 1 else None
        default_series_manifest_name = "geo_search_series.tsv" if len(geo_search_jobs) == 1 else None
        default_watch_dir_name = "geo_search" if len(geo_search_jobs) == 1 else None
        for search_index, geo_search_config in enumerate(geo_search_jobs, start=1):
            if not bool(geo_search_config.get("enabled", True)):
                continue
            search_manifest = _config_path(
                geo_search_config,
                "search_manifest_output",
                base=config_path.parent,
            ) or work_dir / (default_search_manifest_name or f"geo_search_{search_index:03d}.tsv")
            search_result = export_geo_search_manifest(
                search_manifest,
                query=_config_string(geo_search_config, "query", required=True) or "",
                limit=_config_int(geo_search_config, "limit") or 25,
                esearch_url=_config_string(geo_search_config, "esearch_url")
                or "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                esummary_url=_config_string(geo_search_config, "esummary_url")
                or "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                email=_config_string(geo_search_config, "email"),
                api_key=_config_string(geo_search_config, "api_key"),
            )
            accessions = search_result.get("accessions", [])
            if not accessions:
                jobs.append({"search": search_result, "export": {"status": "skipped", "reason": "no_accessions"}})
                continue
            series_manifest = _config_path(
                geo_search_config,
                "manifest_output",
                base=config_path.parent,
            ) or work_dir / (default_series_manifest_name or f"geo_search_series_{search_index:03d}.tsv")
            export_result = export_geo_series_manifest(
                series_manifest,
                accessions=[str(accession) for accession in accessions],
                geo_text_url_template=_config_string(geo_search_config, "geo_text_url_template")
                or "https://ftp.ncbi.nlm.nih.gov/geo/series/{series_bucket}/{accession}/soft/{accession}_family.soft.gz",
            )
            geo_watch_dir = _config_path(
                geo_search_config,
                "watcher_output_dir",
                base=config_path.parent,
            ) or work_dir / (default_watch_dir_name or f"geo_search_{search_index:03d}")
            geo_watch = watch_geo_offline(geo_watch_dir, manifest_paths=[series_manifest])
            generated_layered_catalogs.append(geo_watch.layered_catalog_path)
            jobs.append(
                {
                    "search": search_result,
                    "export": export_result,
                    "watcher": geo_watch.to_dict(),
                }
            )
        if jobs:
            generated_sources["geo_search"] = {"jobs": jobs}

    htan_jobs = _config_object_list(config.get("htan_offline"), name="config.htan_offline")
    if htan_jobs:
        htan_results: list[dict[str, Any]] = []
        for htan_index, htan_config in enumerate(htan_jobs, start=1):
            if not bool(htan_config.get("enabled", True)):
                continue
            htan_watch_dir = _config_path(
                htan_config,
                "watcher_output_dir",
                base=config_path.parent,
            ) or work_dir / f"htan_{htan_index:03d}"
            htan_watch = watch_htan_offline(
                htan_watch_dir,
                biospecimens_path=_config_path(htan_config, "biospecimens", base=config_path.parent),
                portal_bundle_path=_config_path(htan_config, "portal_bundle", base=config_path.parent),
                component_index_path=_config_path(htan_config, "component_index", base=config_path.parent),
                file_manifest_paths=_config_paths(htan_config.get("file_manifest"), base=config_path.parent),
                metadata_dirs=_config_paths(htan_config.get("metadata_dir"), base=config_path.parent),
                atlas_id=_config_string(htan_config, "atlas_id"),
                atlas_name=_config_string(htan_config, "atlas_name"),
            )
            generated_layered_catalogs.append(htan_watch.layered_catalog_path)
            htan_results.append({"watcher": htan_watch.to_dict()})
        if htan_results:
            generated_sources["htan_offline"] = {"jobs": htan_results}

    zenodo_config = config.get("zenodo_records") or {}
    if zenodo_config:
        if not isinstance(zenodo_config, dict):
            raise ValueError("config.zenodo_records must be an object")
        if bool(zenodo_config.get("enabled", True)):
            zenodo_manifest = _config_path(
                zenodo_config,
                "manifest_output",
                base=config_path.parent,
            ) or work_dir / "zenodo_records.tsv"
            export_result = export_zenodo_records_manifest(
                zenodo_manifest,
                record_ids=_config_string_list(zenodo_config.get("record_id")),
                api_url_template=_config_string(zenodo_config, "api_url_template")
                or "https://zenodo.org/api/records/{record_id}",
                include_file_patterns=_config_string_list(zenodo_config.get("include_file_pattern")),
                max_asset_bytes=_config_int(zenodo_config, "max_asset_bytes"),
            )
            generated_manifest_paths.append(zenodo_manifest)
            generated_sources["zenodo_records"] = {"export": export_result}

    zenodo_search_jobs = _config_object_list(config.get("zenodo_search"), name="config.zenodo_search")
    if zenodo_search_jobs:
        search_results: list[dict[str, Any]] = []
        default_search_manifest_name = (
            "zenodo_search.tsv" if len(zenodo_search_jobs) == 1 else None
        )
        for search_index, zenodo_search_config in enumerate(zenodo_search_jobs, start=1):
            if not bool(zenodo_search_config.get("enabled", True)):
                continue
            zenodo_search_manifest = _config_path(
                zenodo_search_config,
                "manifest_output",
                base=config_path.parent,
            ) or work_dir / (default_search_manifest_name or f"zenodo_search_{search_index:03d}.tsv")
            export_result = export_zenodo_search_manifest(
                zenodo_search_manifest,
                query=_config_string(zenodo_search_config, "query", required=True) or "",
                search_url=_config_string(zenodo_search_config, "search_url")
                or "https://zenodo.org/api/records",
                size=_config_int(zenodo_search_config, "size") or 25,
                sort=_config_string(zenodo_search_config, "sort") or "mostrecent",
                include_file_patterns=_config_string_list(zenodo_search_config.get("include_file_pattern")),
                max_asset_bytes=_config_int(zenodo_search_config, "max_asset_bytes"),
                require_redistributable=bool(zenodo_search_config.get("require_redistributable", True)),
                require_complete_asset_metadata=bool(zenodo_search_config.get("require_complete_asset_metadata", True)),
            )
            generated_manifest_paths.append(zenodo_search_manifest)
            search_results.append({"export": export_result})
        if search_results:
            generated_sources["zenodo_search"] = {"jobs": search_results}

    enrichment_config = config.get("enrichment") or {}
    enrichment_result: CuratedAssetEnrichmentResult | None = None
    if enrichment_config:
        if not isinstance(enrichment_config, dict):
            raise ValueError("config.enrichment must be an object")
        enrichment_input = _config_path(enrichment_config, "input", base=config_path.parent, required=True)
        enrichment_output = _config_path(
            enrichment_config,
            "output",
            base=config_path.parent,
        ) or work_dir / "curated_assets.enriched.tsv"
        enrichment_result = enrich_curated_asset_manifest(
            enrichment_input,
            enrichment_output,
            overwrite=bool(enrichment_config.get("overwrite", False)),
            download_sources=bool(enrichment_config.get("download_sources", False)),
            download_dir=_config_path(enrichment_config, "download_dir", base=config_path.parent),
            max_download_bytes=_config_int(enrichment_config, "max_download_bytes"),
        )
        if enrichment_result.status != "ok":
            report_path = work_dir / "monthly_release_config_run.json"
            result = DatasetOpsResult(
                status="failed",
                path=report_path,
                records=enrichment_result.row_count,
                details={
                    "message": "curated asset manifest enrichment failed",
                    "config": str(config_path),
                    "enrichment": enrichment_result.to_dict(),
                },
            )
            summary = _monthly_run_summary(
                config_path=config_path,
                root=root,
                month=str(month),
                version=version,
                work_dir=work_dir,
                result=result,
                generated_sources=generated_sources,
                enrichment=enrichment_result,
                materialization_plan_paths=None,
            )
            summary_paths = _write_monthly_run_summary(
                summary,
                work_dir=work_dir,
                root=root,
                month=str(month),
            )
            result = DatasetOpsResult(
                status=result.status,
                path=result.path,
                records=result.records,
                details={**(result.details or {}), "monthly_run_summary": summary_paths},
            )
            report_path.write_text(json.dumps(result.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
            return result
        manifest_paths = [enrichment_output]
    manifest_paths.extend(generated_manifest_paths)

    if not manifest_paths and not generated_layered_catalogs and not _config_paths(
        config.get("additional_layered_catalogs"),
        base=config_path.parent,
    ):
        raise ValueError("config requires manifests, enrichment.output, cellxgene_discover, or additional_layered_catalogs")

    triage_config = config.get("triage") or {}
    triage_result: CuratedAssetTriageResult | None = None
    policy_result: CuratedAssetPolicyResult | None = None
    if triage_config:
        if not isinstance(triage_config, dict):
            raise ValueError("config.triage must be an object")
        if bool(triage_config.get("enabled", True)) and manifest_paths:
            triage_result = triage_curated_asset_manifests(
                manifest_paths,
                report_path=_config_path(triage_config, "report", base=config_path.parent)
                or work_dir / "curated_asset_triage.json",
                max_recommended_bytes=_config_int(triage_config, "max_recommended_bytes") or 1_000_000_000,
                top_n=_config_int(triage_config, "top_n"),
            )
            if bool(triage_config.get("apply_policy", False)):
                policy_output = _config_path(triage_config, "policy_output", base=config_path.parent) or (
                    work_dir / "curated_assets.policy.tsv"
                )
                policy_result = apply_curated_asset_triage_policy(
                    manifest_paths,
                    triage_result,
                    policy_output,
                    materialize_top_n=_config_int(triage_config, "materialize_top_n"),
                    materialize_tiers=_config_string_list(triage_config.get("materialize_tier")) or ["high", "medium"],
                )
                manifest_paths = [policy_output]

    release_config = config.get("release") or {}
    if release_config and not isinstance(release_config, dict):
        raise ValueError("config.release must be an object")
    additional_layered_catalogs = [
        *_config_paths(config.get("additional_layered_catalogs"), base=config_path.parent),
        *generated_layered_catalogs,
    ]
    release_kwargs = {
        "version": version,
        "allow_review_reason": _config_string_list(release_config.get("allow_review_reason")),
        "reviewer": _config_string(release_config, "reviewer"),
        "notes": _config_string(release_config, "notes"),
        "max_download_bytes": _config_int(release_config, "max_download_bytes"),
        "min_materialized": _config_int(release_config, "min_materialized") or 0,
        "min_spatial_materialized": _config_int(release_config, "min_spatial_materialized") or 0,
        "min_single_cell_records": _config_int(release_config, "min_single_cell_records") or 0,
        "min_spatial_records": _config_int(release_config, "min_spatial_records") or 0,
        "require_recipe": bool(release_config.get("require_recipe", False)),
    }
    if manifest_paths:
        result = run_curated_assets_monthly_release(
            root,
            month=str(month),
            manifest_paths=manifest_paths,
            watcher_output_dir=_config_path(config, "watcher_output_dir", base=config_path.parent),
            additional_layered_catalogs=additional_layered_catalogs,
            **release_kwargs,
        )
    else:
        result = run_layered_monthly_release(
            root,
            month=str(month),
            layered_catalogs=additional_layered_catalogs,
            **release_kwargs,
        )
    details = dict(result.details)
    details["config"] = str(config_path)
    if enrichment_result is not None:
        details["enrichment"] = enrichment_result.to_dict()
    if triage_result is not None:
        details["triage"] = _redact_local_paths_for_public_log(triage_result.to_dict())
    if policy_result is not None:
        details["triage_policy"] = policy_result.to_dict()
    if generated_sources:
        details["generated_sources"] = generated_sources
    materialization_plan_paths: dict[str, Any] | None = None
    configured = DatasetOpsResult(
        status=result.status,
        path=result.path,
        records=result.records,
        details=details,
    )
    if triage_result is not None:
        release_dir_text = _release_dir_from_payload(configured.to_dict())
        release_dir = Path(release_dir_text) if release_dir_text else None
        if release_dir is not None and not release_dir.is_absolute():
            release_dir = root / release_dir
        materialization_plan = _materialization_plan(
            config_path=config_path,
            root=root,
            month=str(month),
            version=version,
            triage=triage_result,
            policy=policy_result,
            release_config=release_config,
        )
        materialization_plan_paths = _write_materialization_plan_artifacts(
            materialization_plan,
            work_dir=work_dir,
            root=root,
            release_dir=release_dir,
        )
        if release_dir is not None and release_dir.exists():
            update_release_index(root)
        configured = DatasetOpsResult(
            status=configured.status,
            path=configured.path,
            records=configured.records,
            details={**(configured.details or {}), "materialization_plan": materialization_plan_paths},
        )
    summary = _monthly_run_summary(
        config_path=config_path,
        root=root,
        month=str(month),
        version=version,
        work_dir=work_dir,
        result=configured,
        generated_sources=generated_sources,
        enrichment=enrichment_result,
        triage=triage_result,
        policy=policy_result,
        materialization_plan_paths=materialization_plan_paths,
    )
    summary_paths = _write_monthly_run_summary(
        summary,
        work_dir=work_dir,
        root=root,
        month=str(month),
    )
    configured = DatasetOpsResult(
        status=configured.status,
        path=configured.path,
        records=configured.records,
        details={**(configured.details or {}), "monthly_run_summary": summary_paths},
    )
    report_path = work_dir / "monthly_release_config_run.json"
    report_path.write_text(json.dumps(configured.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
    return configured


def _collection_records(
    rows: list[dict[str, str]],
    default_collection_id: str,
    default_collection_title: str,
) -> list[dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for row in rows:
        collection_id = _safe_id(_row_value(row, "collection_id", "collection") or default_collection_id)
        records.setdefault(
            collection_id,
            _compact(
                {
                    "collection_id": collection_id,
                    "title": _row_value(row, "collection_title", "collection_name", "atlas_name")
                    or default_collection_title,
                    "source_type": _row_value(row, "source_type") or "curated_manifest",
                    "provider": _row_value(row, "provider", "source_provider") or "curated",
                    "landing_page": _row_value(row, "collection_landing_page", "landing_page", "source_landing_page"),
                    "download_page": _row_value(row, "collection_download_page", "download_page", "source_download_page"),
                    "description": _row_value(row, "collection_description", "description"),
                    "license": _row_value(row, "collection_license", "license") or "mixed",
                    "redistributable": _bool_value(_row_value(row, "collection_redistributable", "redistributable")),
                    "access_type": _row_value(row, "access_type") or "open",
                    "access_controlled": _bool_value(_row_value(row, "access_controlled")),
                    "release": _row_value(row, "collection_release", "release"),
                    "last_updated": _row_value(row, "collection_last_updated", "last_updated"),
                    "license_url": _row_value(row, "collection_license_url", "license_url", "license_evidence_url"),
                    "terms_url": _row_value(row, "collection_terms_url", "terms_url", "redistribution_terms_url"),
                    "citation": _row_value(row, "collection_citation", "citation"),
                    "publication_doi": _row_value(row, "collection_publication_doi", "publication_doi", "doi"),
                    "pmid": _row_value(row, "collection_pmid", "pmid"),
                    "notes": _join_notes(
                        {
                            "source_manifest": _row_value(row, "_source_manifest"),
                            "curation_notes": _row_value(row, "collection_notes", "notes"),
                        }
                    ),
                }
            ),
        )
    return list(records.values())


def _dataset_records(rows: list[dict[str, str]], default_collection_id: str) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        dataset_id = _dataset_id(row)
        if dataset_id:
            grouped.setdefault(dataset_id, []).append(row)

    records: list[dict[str, Any]] = []
    for dataset_id in sorted(grouped):
        group = grouped[dataset_id]
        first = group[0]
        modalities = _first_value(group, "modalities", "modality") or _infer_modalities(group)
        assay = _first_value(group, "assay", "assay_type", "technology") or _infer_assay(group)
        platform = _first_value(group, "platform", "technology", "instrument")
        omics_domain = _normalize_domain(
            _first_value(group, "omics_domain", "domain", "dataset_domain"),
            modalities=modalities,
            assay=assay,
            platform=platform,
        )
        records.append(
            _compact(
                {
                    "dataset_id": dataset_id,
                    "collection_id": _safe_id(
                        _first_value(group, "collection_id", "collection") or default_collection_id
                    ),
                    "title": _first_value(group, "title", "dataset_title", "name") or dataset_id,
                    "study_name": _first_value(group, "study_name", "study", "project"),
                    "accession": _first_value(group, "accession", "accession_id", "study_id"),
                    "omics_domain": omics_domain,
                    "data_level": _first_value(group, "data_level", "processing_level") or "processed",
                    "source_format": _first_value(group, "source_format", "format", "asset_format") or _infer_format(first),
                    "source_url": _first_value(group, "source_url", "dataset_source_url", "url"),
                    "release_policy_override": _group_release_policy_override(group),
                    "landing_page": _first_value(group, "landing_page", "source_landing_page"),
                    "download_page": _first_value(group, "download_page", "source_download_page"),
                    "license": _first_value(group, "license", "license_id") or "unknown",
                    "redistributable": _bool_value(_first_value(group, "redistributable", "can_redistribute")),
                    "license_url": _first_value(group, "license_url", "license_evidence_url", "license_page"),
                    "terms_url": _first_value(group, "terms_url", "redistribution_terms_url"),
                    "access_type": _first_value(group, "access_type", "access") or "open",
                    "access_controlled": _bool_value(_first_value(group, "access_controlled", "controlled_access")),
                    "organism": _first_value(group, "organism", "species"),
                    "organism_ontology_id": _first_value(group, "organism_ontology_id", "species_ontology_id"),
                    "tissue": _first_value(group, "tissue", "organ"),
                    "tissue_ontology_id": _first_value(group, "tissue_ontology_id"),
                    "disease": _first_value(group, "disease", "condition"),
                    "disease_ontology_id": _first_value(group, "disease_ontology_id"),
                    "sample_type": _first_value(group, "sample_type", "specimen_type"),
                    "platform": platform,
                    "technology": _first_value(group, "technology"),
                    "assay": assay,
                    "modalities": modalities,
                    "has_spatial_coordinates": _bool_value(_first_value(group, "has_spatial_coordinates", "spatial_coordinates"))
                    or omics_domain == "spatial_omics",
                    "has_morphology_image": _bool_value(_first_value(group, "has_morphology_image", "has_image")),
                    "has_segmentation": _bool_value(_first_value(group, "has_segmentation", "segmentation")),
                    "has_cell_boundaries": _bool_value(_first_value(group, "has_cell_boundaries", "cell_boundaries")),
                    "has_annotations": _bool_value(_first_value(group, "has_annotations", "annotations")) or True,
                    "reference_genome": _first_value(group, "reference_genome", "genome"),
                    "matrix_unit": _first_value(group, "matrix_unit") or "counts",
                    "coordinate_unit": _first_value(group, "coordinate_unit"),
                    "donor_count": _first_int(group, "donor_count", "donors"),
                    "sample_count": _first_int(group, "sample_count", "samples") or len(group),
                    "cell_count": _first_int(group, "cell_count", "cells", "n_obs"),
                    "spot_count": _first_int(group, "spot_count", "spots"),
                    "feature_count": _first_int(group, "feature_count", "genes", "n_vars"),
                    "citation": _first_value(group, "citation", "publication"),
                    "publication_doi": _first_value(group, "publication_doi", "doi"),
                    "pmid": _first_value(group, "pmid", "pubmed_id"),
                    "release": _first_value(group, "release", "dataset_version"),
                    "last_updated": _first_value(group, "last_updated", "updated_at"),
                    "notes": _join_notes(
                        {
                            "source_manifest": _first_value(group, "_source_manifest"),
                            "curation_notes": _first_value(group, "notes", "dataset_notes"),
                        }
                    ),
                    "priority": _first_value(group, "priority") or "high",
                }
            )
        )
    return records


def _sample_records(rows: list[dict[str, str]], dataset_ids: set[str]) -> list[dict[str, Any]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        dataset_id = _dataset_id(row)
        if not dataset_id or dataset_id not in dataset_ids:
            continue
        sample_id = _row_value(row, "sample_id", "biosample_id", "sample") or f"{dataset_id}_sample"
        key = (dataset_id, sample_id)
        records.setdefault(
            key,
            _compact(
                {
                    "sample_id": sample_id,
                    "dataset_id": dataset_id,
                    "donor_id": _row_value(row, "donor_id", "subject_id"),
                    "biospecimen_id": _row_value(row, "biospecimen_id", "specimen_id"),
                    "organism": _row_value(row, "organism", "species"),
                    "tissue": _row_value(row, "tissue", "organ"),
                    "disease": _row_value(row, "disease", "condition"),
                    "sample_type": _row_value(row, "sample_type", "specimen_type"),
                    "development_stage": _row_value(row, "development_stage"),
                    "preservation": _row_value(row, "preservation"),
                    "sex": _row_value(row, "sex"),
                    "age": _row_value(row, "age"),
                    "notes": _join_notes(
                        {
                            "sample_title": _row_value(row, "sample_title"),
                            "source_manifest": _row_value(row, "_source_manifest"),
                        }
                    ),
                }
            ),
        )
    return list(records.values())


def _asset_records(rows: list[dict[str, str]], dataset_ids: set[str]) -> list[dict[str, Any]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        dataset_id = _dataset_id(row)
        if not dataset_id or dataset_id not in dataset_ids:
            continue
        source_url = _row_value(row, "asset_source_url", "source_url", "download_url", "url")
        local_path = _row_value(row, "local_path", "path", "file_path")
        if not source_url and not local_path:
            continue
        asset_id = _safe_id(
            _row_value(row, "asset_id", "file_id")
            or _filename(source_url or local_path or "")
            or f"{dataset_id}_asset"
        )
        key = (dataset_id, asset_id)
        records.setdefault(
            key,
            _compact(
                {
                    "asset_id": asset_id,
                    "dataset_id": dataset_id,
                    "sample_id": _row_value(row, "sample_id", "biosample_id", "sample") or f"{dataset_id}_sample",
                    "asset_type": _row_value(row, "asset_type") or _infer_asset_type(source_url, local_path),
                    "asset_format": _row_value(row, "asset_format", "format") or _infer_format(row),
                    "local_path": local_path,
                    "source_url": source_url,
                    "release_policy_override": _row_value(row, "release_policy_override"),
                    "source_download_page": _row_value(row, "source_download_page", "download_page"),
                    "checksum": _row_value(row, "checksum", "sha256", "md5"),
                    "checksum_algorithm": _row_value(row, "checksum_algorithm") or _checksum_algorithm(row),
                    "bytes": _row_int(row, "bytes", "size", "file_size"),
                    "access_type": _row_value(row, "access_type", "access") or "open",
                    "access_controlled": _bool_value(_row_value(row, "access_controlled", "controlled_access")),
                    "license": _row_value(row, "asset_license", "license", "license_id") or "unknown",
                    "redistributable": _bool_value(_row_value(row, "asset_redistributable", "redistributable", "can_redistribute")),
                    "license_url": _row_value(row, "asset_license_url", "license_url", "license_evidence_url"),
                    "terms_url": _row_value(row, "asset_terms_url", "terms_url", "redistribution_terms_url"),
                    "is_primary": _bool_value(_row_value(row, "is_primary", "primary")) or True,
                    "notes": _join_notes(
                        {
                            "source_manifest": _row_value(row, "_source_manifest"),
                            "curation_notes": _row_value(row, "asset_notes", "notes"),
                        }
                    ),
                }
            ),
        )
    return list(records.values())


def _triage_curated_asset_row(row: dict[str, str], *, max_recommended_bytes: int) -> dict[str, Any]:
    dataset_id = _dataset_id(row) or _safe_id(_row_value(row, "title", "dataset_title", "name") or "unknown_dataset")
    source_url = _row_value(row, "asset_source_url", "source_url", "download_url", "url")
    local_path = _row_value(row, "local_path", "path", "file_path")
    filename = _filename(source_url or local_path or _row_value(row, "asset_id", "file_id") or "")
    asset_format = (_row_value(row, "asset_format", "format") or _infer_format(row) or "").lower()
    asset_type = (_row_value(row, "asset_type") or _infer_asset_type(source_url, local_path) or "").lower()
    bytes_value = _row_int(row, "bytes", "size", "file_size")
    license_id = _row_value(row, "asset_license", "license", "license_id")
    modalities_text = _row_value(row, "modalities", "modality") or ""
    modalities = _split_multi(modalities_text)
    omics_domain = _normalize_domain(
        _row_value(row, "omics_domain", "domain"),
        modalities=modalities_text,
        assay=_row_value(row, "assay", "assay_type", "technology"),
        platform=_row_value(row, "platform"),
    )
    score = 0
    reasons: list[str] = []
    risks: list[str] = []

    if source_url or local_path:
        score += 10
        reasons.append("has_asset_location")
    else:
        risks.append("missing_asset_location")
    if _row_value(row, "checksum", "sha256", "md5") and (_row_value(row, "checksum_algorithm") or _checksum_algorithm(row)):
        score += 15
        reasons.append("has_checksum")
    else:
        risks.append("missing_checksum")
    if bytes_value is not None:
        score += 10
        reasons.append("has_bytes")
        if bytes_value <= max_recommended_bytes:
            score += 15
            reasons.append("within_size_limit")
        else:
            risks.append("large_asset")
    else:
        risks.append("missing_bytes")
    if _bool_value(_row_value(row, "asset_redistributable", "redistributable", "can_redistribute")):
        score += 20
        reasons.append("redistributable")
    else:
        risks.append("not_redistributable")
    if _has_license_evidence(row):
        score += 10
        reasons.append("has_license_evidence")
    else:
        risks.append("missing_license_evidence")
    if _is_preferred_materialized_format(asset_format, asset_type, filename):
        score += 10
        reasons.append("preferred_format")
    else:
        risks.append("non_preferred_format")
    if omics_domain in {"spatial_omics", "single_cell_omics"}:
        score += 5
        reasons.append(f"domain:{omics_domain}")
    if "spatial_coordinates" in modalities or omics_domain == "spatial_omics":
        score += 5
        reasons.append("spatial_priority")
    if "chromatin_accessibility" in modalities:
        score += 5
        reasons.append("multiome_priority")
    if _is_redistributable_license(license_id):
        score += 5
        reasons.append("allowlisted_license")

    if any(risk in risks for risk in ("missing_asset_location", "missing_checksum", "missing_bytes", "not_redistributable", "missing_license_evidence")):
        recommendation = "blocked"
        tier = "blocked"
    elif bytes_value is not None and bytes_value > max_recommended_bytes:
        recommendation = "recipe_only"
        tier = "large_recipe"
    elif score >= 80:
        recommendation = "materialize"
        tier = "high"
    elif score >= 60:
        recommendation = "materialize"
        tier = "medium"
    else:
        recommendation = "recipe_only"
        tier = "low"

    return {
        "dataset_id": dataset_id,
        "asset_id": _safe_id(_row_value(row, "asset_id", "file_id") or filename or f"{dataset_id}_asset"),
        "title": _row_value(row, "title", "dataset_title", "name") or dataset_id,
        "omics_domain": omics_domain,
        "modalities": modalities,
        "asset_format": asset_format,
        "asset_type": asset_type,
        "bytes": bytes_value,
        "license": license_id or "unknown",
        "redistributable": _bool_value(_row_value(row, "asset_redistributable", "redistributable", "can_redistribute")),
        "score": score,
        "tier": tier,
        "recommendation": recommendation,
        "reasons": reasons,
        "risks": risks,
        "source_url": source_url,
        "local_path": local_path,
        "source_manifest": _row_value(row, "_source_manifest"),
        "source_line": _row_value(row, "_source_line"),
    }


def _demote_curated_asset_row_to_recipe(row: dict[str, str]) -> None:
    asset_url = _row_value(row, "asset_source_url", "source_url", "download_url", "url")
    if asset_url and not _row_value(row, "dataset_source_url"):
        row["dataset_source_url"] = asset_url
    notes = _row_value(row, "notes", "dataset_notes")
    policy_note = "triage_policy=recipe_only"
    row["dataset_notes"] = f"{notes}; {policy_note}" if notes else policy_note
    row["release_policy_override"] = "recipe_only"


def _curated_asset_policy_key(row: dict[str, str]) -> tuple[str, str]:
    dataset_id = _dataset_id(row) or _safe_id(_row_value(row, "title", "dataset_title", "name") or "unknown_dataset")
    asset_id = _row_value(row, "asset_id", "file_id")
    if not asset_id:
        asset_id = _filename(_row_value(row, "asset_source_url", "source_url", "download_url", "url") or "")
    return (_safe_id(dataset_id), _safe_id(asset_id or f"{dataset_id}_asset"))


def _is_preferred_materialized_format(asset_format: str, asset_type: str, filename: str | None) -> bool:
    text = f"{asset_format} {asset_type} {filename or ''}".lower()
    return any(term in text for term in ("h5ad", "zarr"))


def _is_redistributable_license(license_id: str | None) -> bool:
    normalized = str(license_id or "").lower().replace("_", "-")
    return normalized in {
        "cc0-1.0",
        "cc-by-4.0",
        "cc-by-3.0",
        "cc-by-sa-4.0",
        "apache-2.0",
        "mit",
        "bsd-3-clause",
        "bsd-2-clause",
        "public-domain",
    }


def _read_table(path: Path) -> list[dict[str, str]]:
    delimiter = "\t" if path.suffix.lower() in {".tsv", ".tab"} else ","
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle, delimiter=delimiter)]


def _manifest_fieldnames(path: Path, delimiter: str) -> list[str]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        return list(reader.fieldnames or [])


def _write_table(path: Path, rows: list[dict[str, Any]], *, fieldnames: list[str], delimiter: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter=delimiter, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _config_path(
    config: dict[str, Any],
    key: str,
    *,
    base: Path,
    required: bool = False,
) -> Path | None:
    value = config.get(key)
    if value in (None, ""):
        if required:
            raise ValueError(f"config missing required path: {key}")
        return None
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else base / path


def _config_paths(value: Any, *, base: Path) -> list[Path]:
    if value in (None, ""):
        return []
    if isinstance(value, (str, Path)):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        raise ValueError("config path list must be a string or list")
    paths: list[Path] = []
    for item in values:
        path = Path(str(item)).expanduser()
        paths.append(path if path.is_absolute() else base / path)
    return paths


def _config_string(config: dict[str, Any], key: str, *, required: bool = False) -> str | None:
    value = config.get(key)
    if value in (None, ""):
        if required:
            raise ValueError(f"config missing required string: {key}")
        return None
    return str(value)


def _config_string_list(value: Any) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    raise ValueError("config string list must be a string or list")


def _config_object_list(value: Any, *, name: str) -> list[dict[str, Any]]:
    if value in (None, ""):
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        objects: list[dict[str, Any]] = []
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                raise ValueError(f"{name}[{index}] must be an object")
            objects.append(item)
        return objects
    raise ValueError(f"{name} must be an object or list of objects")


def _config_int(config: dict[str, Any], key: str) -> int | None:
    value = config.get(key)
    if value in (None, ""):
        return None
    return int(value)


def _require(row: dict[str, str], errors: list[dict[str, Any]], location: dict[str, Any], *keys: str) -> None:
    if not _row_value(row, *keys):
        errors.append(_issue(location, "missing_required_field", f"missing required field: {'/'.join(keys)}"))


def _issue(location: dict[str, Any], code: str, message: str, **extra: Any) -> dict[str, Any]:
    issue = {key: value for key, value in location.items() if value not in (None, "")}
    issue.update({"code": code, "message": message})
    issue.update(extra)
    return issue


def _redact_local_paths_for_public_log(value: Any) -> Any:
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            if key == "local_path":
                if item not in (None, "", []):
                    redacted["local_path_redacted"] = True
                continue
            redacted[key] = _redact_local_paths_for_public_log(item)
        return redacted
    if isinstance(value, list):
        return [_redact_local_paths_for_public_log(item) for item in value]
    return value


def _has_license_evidence(row: dict[str, str]) -> bool:
    return any(
        _row_value(row, *keys)
        for keys in (
            ("asset_license_url", "license_url", "license_evidence_url", "license_page"),
            ("asset_terms_url", "terms_url", "redistribution_terms_url"),
            ("citation", "publication"),
            ("publication_doi", "doi"),
            ("pmid", "pubmed_id"),
        )
    )


def _placeholder_fields(row: dict[str, str]) -> list[str]:
    fields: list[str] = []
    for key, value in row.items():
        cleaned = _clean(value)
        if not cleaned or key.startswith("_"):
            continue
        lowered = cleaned.lower()
        if "replace" in lowered or "example.org" in lowered or "/example/" in lowered:
            fields.append(key)
    return fields


def _split_multi(value: str) -> list[str]:
    parts = re.split(r"[|;,]\s*", value)
    return [part.strip() for part in parts if part.strip()]


def _dataset_id(row: dict[str, str]) -> str | None:
    value = _row_value(row, "dataset_id", "dataset", "id")
    return _safe_id(value) if value else None


def _normalize_domain(value: str | None, *, modalities: str | None, assay: str | None, platform: str | None) -> str:
    text = " ".join(part for part in (value, modalities, assay, platform) if part).lower()
    if any(term in text for term in ("spatial", "visium", "xenium", "cosmx", "merscope", "stereoseq", "slide-seq")):
        return "spatial_omics"
    if any(term in text for term in ("single", "scrna", "snrna", "10x", "cellxgene", "multiome")):
        return "single_cell_omics"
    return value or "single_cell_omics"


def _infer_modalities(group: list[dict[str, str]]) -> str:
    text = " ".join(
        value
        for row in group
        for value in (
            _row_value(row, "title", "dataset_title"),
            _row_value(row, "assay", "technology", "platform"),
            _row_value(row, "asset_format", "format"),
        )
        if value
    ).lower()
    modalities = ["transcriptomics"]
    if any(term in text for term in ("spatial", "visium", "xenium", "cosmx", "merscope")):
        modalities.append("spatial_coordinates")
    if any(term in text for term in ("atac", "chromatin", "multiome")):
        modalities.append("chromatin_accessibility")
    if any(term in text for term in ("protein", "cite-seq", "cite_seq", "adt")):
        modalities.append("proteomics")
    return "|".join(dict.fromkeys(modalities))


def _infer_assay(group: list[dict[str, str]]) -> str:
    text = " ".join(
        value
        for row in group
        for value in (_row_value(row, "title", "dataset_title"), _row_value(row, "platform", "technology"))
        if value
    ).lower()
    if "xenium" in text:
        return "xenium"
    if "visium" in text:
        return "visium"
    if "multiome" in text:
        return "single_cell_multiome"
    return "single_cell_rna_seq"


def _infer_asset_type(source_url: str | None, local_path: str | None) -> str:
    value = source_url or local_path or ""
    lower = value.lower()
    if lower.startswith(("s3://", "gs://")):
        return "cloud_object"
    if lower.endswith(".h5ad"):
        return "h5ad"
    return "file"


def _infer_format(row: dict[str, str]) -> str:
    value = _row_value(row, "asset_source_url", "source_url", "download_url", "url", "local_path", "path")
    if value:
        filename = _filename(value)
        if filename and "." in filename:
            return filename.rsplit(".", 1)[-1].lower()
    return "unknown"


def _checksum_algorithm(row: dict[str, str]) -> str | None:
    if _row_value(row, "sha256"):
        return "sha256"
    if _row_value(row, "md5"):
        return "md5"
    checksum = _row_value(row, "checksum")
    if not checksum:
        return None
    if re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
        return "sha256"
    if re.fullmatch(r"[0-9a-fA-F]{32}", checksum):
        return "md5"
    return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_url_filename(source_url: str, *, fallback: str) -> str:
    parsed = urllib.parse.urlparse(source_url)
    name = Path(urllib.parse.unquote(parsed.path)).name
    if not name:
        name = fallback
    return _safe_id(name.rsplit(".", 1)[0]) + (f".{name.rsplit('.', 1)[1]}" if "." in name else "")


def _download_source_url(
    source_url: str,
    destination: Path,
    *,
    max_download_bytes: int | None,
    overwrite: bool,
) -> None:
    if destination.exists() and not overwrite:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(source_url, timeout=60) as response:
        content_length = response.headers.get("Content-Length")
        if content_length and max_download_bytes is not None and int(content_length) > max_download_bytes:
            raise ValueError(f"source exceeds max_download_bytes before download: {content_length} > {max_download_bytes}")
        bytes_written = 0
        tmp = destination.with_suffix(destination.suffix + ".tmp")
        with tmp.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                bytes_written += len(chunk)
                if max_download_bytes is not None and bytes_written > max_download_bytes:
                    raise ValueError(
                        f"source exceeds max_download_bytes during download: {bytes_written} > {max_download_bytes}"
                    )
                handle.write(chunk)
        tmp.replace(destination)


def _filename(value: str) -> str | None:
    cleaned = value.rstrip("/")
    if "/" in cleaned:
        return cleaned.rsplit("/", 1)[-1]
    return cleaned or None


def _first_value(rows: list[dict[str, str]], *keys: str) -> str | None:
    for row in rows:
        value = _row_value(row, *keys)
        if value:
            return value
    return None


def _first_int(rows: list[dict[str, str]], *keys: str) -> int | None:
    for row in rows:
        value = _row_int(row, *keys)
        if value is not None:
            return value
    return None


def _group_release_policy_override(rows: list[dict[str, str]]) -> str | None:
    policies = {
        str(_row_value(row, "release_policy_override") or "").strip().lower()
        for row in rows
    }
    if "materialize" in policies:
        return "materialize"
    if "recipe_only" in policies:
        return "recipe_only"
    if "blocked" in policies:
        return "blocked"
    return None


def _row_value(row: dict[str, str], *keys: str) -> str | None:
    lowered = {key.lower(): key for key in row}
    for key in keys:
        if key in row:
            value = _clean(row.get(key))
            if value:
                return value
        actual = lowered.get(key.lower())
        if actual:
            value = _clean(row.get(actual))
            if value:
                return value
    return None


def _row_int(row: dict[str, str], *keys: str) -> int | None:
    value = _row_value(row, *keys)
    if not value:
        return None
    try:
        return int(value.replace(",", ""))
    except ValueError:
        return None


def _bool_value(value: str | None) -> bool:
    return bool(value and value.lower() in {"1", "true", "yes", "y"})


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"unknown", "not reported", "not specified", "not applicable", "na", "n/a"}:
        return None
    return text


def _join_notes(values: dict[str, str | None]) -> str:
    return "; ".join(f"{key}={value}" for key, value in values.items() if _clean(value))


def _safe_id(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "_" for char in value.strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "curated"


def _compact(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if value not in (None, "")}


def _csv_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value
