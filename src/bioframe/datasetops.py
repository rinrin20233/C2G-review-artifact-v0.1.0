"""DatasetOps pipeline for curated BioFrame collections."""

from __future__ import annotations

import hashlib
import csv
import json
import shutil
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bioframe.manifest import validate_manifest
from bioframe.materialize import materialize_h5ad_analysis


DATASETOPS_VERSION = "0.1"
REGISTRY_VERSION = "0.1"
DEFAULT_REGISTRY = {
    "registry_version": REGISTRY_VERSION,
    "datasets": [],
}

REDISTRIBUTABLE_LICENSES = {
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

CATALOG_VERSION = "0.1"
LAYERED_CATALOG_VERSION = "0.1"
OMICS_DOMAINS = {"spatial_omics", "single_cell_omics", "bulk_omics", "metadata"}
ACCESS_TYPES = {"open", "controlled", "mixed", "unknown"}
COLLECTION_REQUIRED_FIELDS = {"collection_id", "title", "provider", "landing_page"}
DATASET_REQUIRED_FIELDS = {
    "dataset_id",
    "collection_id",
    "title",
    "omics_domain",
    "assay",
    "modalities",
}
SAMPLE_REQUIRED_FIELDS = {"sample_id", "dataset_id"}
ASSET_REQUIRED_FIELDS = {"asset_id", "dataset_id", "asset_type", "asset_format"}
SOURCE_METADATA_KEYS = (
    "omics_domain",
    "collection_name",
    "study_name",
    "study_design",
    "data_level",
    "access_type",
    "access_controlled",
    "organism",
    "organism_ontology_id",
    "tissue",
    "tissue_ontology_id",
    "disease",
    "disease_ontology_id",
    "cancer_type",
    "tumor_site",
    "sample_type",
    "preservation",
    "development_stage",
    "donor_count",
    "sample_count",
    "biospecimen_count",
    "cell_count",
    "spot_count",
    "feature_count",
    "platform",
    "technology",
    "assay",
    "assay_ontology_id",
    "modalities",
    "has_spatial_coordinates",
    "has_morphology_image",
    "has_segmentation",
    "has_cell_boundaries",
    "has_annotations",
    "reference_genome",
    "matrix_unit",
    "coordinate_unit",
    "citation",
    "publication_doi",
    "pmid",
    "release",
    "last_updated",
    "license_url",
    "terms_url",
    "source_landing_page",
    "source_download_page",
    "controlled_access_repository",
    "notes",
)


@dataclass(frozen=True)
class DatasetOpsResult:
    status: str
    path: Path | None = None
    records: int = 0
    details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "records": self.records,
        }
        if self.path is not None:
            payload["path"] = str(self.path)
        if self.details:
            payload.update(self.details)
        return payload


def init_datasetops(root: Path) -> DatasetOpsResult:
    """Create the DatasetOps workspace skeleton."""

    for relative in (
        "candidates",
        "registry",
        "raw",
        "canonical",
        "qc",
        "review",
        "releases",
        "logs",
    ):
        (root / relative).mkdir(parents=True, exist_ok=True)

    registry_path = _registry_path(root)
    if not registry_path.exists():
        _write_json(registry_path, DEFAULT_REGISTRY)

    source_catalog_path = root / "registry" / "source_catalog.example.json"
    if not source_catalog_path.exists():
        _write_json(source_catalog_path, _example_source_catalog())

    return DatasetOpsResult(
        status="ok",
        path=root,
        records=len(_load_registry(root)["datasets"]),
        details={"registry_path": str(registry_path)},
    )


def build_source_catalog(inputs: list[Path], output: Path) -> DatasetOpsResult:
    """Build a normalized source catalog from curated JSON or CSV files."""

    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for input_path in inputs:
        for row in _read_source_rows(input_path):
            source = _normalize_source_row(row, source_file=input_path)
            dataset_id = str(source["dataset_id"])
            if dataset_id in seen:
                raise ValueError(f"duplicate dataset_id in source catalog inputs: {dataset_id}")
            seen.add(dataset_id)
            sources.append(source)

    sources = sorted(sources, key=lambda item: str(item["dataset_id"]))
    catalog = {
        "catalog_version": CATALOG_VERSION,
        "created_at": _utc_now(),
        "sources": sources,
        "summary": _source_catalog_summary(sources),
    }
    _write_json(output, catalog)
    return DatasetOpsResult(
        status="ok",
        path=output,
        records=len(sources),
        details={"summary": catalog["summary"]},
    )


def build_layered_catalog(
    *,
    collections_path: Path,
    datasets_path: Path,
    samples_path: Path | None,
    assets_path: Path | None,
    output: Path,
) -> DatasetOpsResult:
    """Build a layered collection/dataset/sample/asset catalog."""

    collections = [
        _normalize_collection_row(row, source_file=collections_path)
        for row in _read_source_rows(collections_path)
    ]
    datasets = [
        _normalize_layered_dataset_row(row, source_file=datasets_path)
        for row in _read_source_rows(datasets_path)
    ]
    samples = [
        _normalize_sample_row(row, source_file=samples_path)
        for row in (_read_source_rows(samples_path) if samples_path else [])
    ]
    assets = [
        _normalize_asset_row(row, source_file=assets_path)
        for row in (_read_source_rows(assets_path) if assets_path else [])
    ]

    _validate_layered_catalog(collections, datasets, samples, assets)
    catalog = {
        "layered_catalog_version": LAYERED_CATALOG_VERSION,
        "created_at": _utc_now(),
        "collections": sorted(collections, key=lambda item: str(item["collection_id"])),
        "datasets": sorted(datasets, key=lambda item: str(item["dataset_id"])),
        "samples": sorted(samples, key=lambda item: (str(item["dataset_id"]), str(item["sample_id"]))),
        "assets": sorted(assets, key=lambda item: (str(item["dataset_id"]), str(item["asset_id"]))),
        "summary": _layered_catalog_summary(collections, datasets, samples, assets),
    }
    _write_json(output, catalog)
    return DatasetOpsResult(
        status="ok",
        path=output,
        records=len(datasets),
        details={"summary": catalog["summary"]},
    )


def layered_catalog_to_source_catalog(layered_catalog: Path, output: Path) -> DatasetOpsResult:
    """Project a layered catalog into the legacy DatasetOps sources format."""

    catalog = _read_json(layered_catalog)
    datasets = catalog.get("datasets", [])
    collections_by_id = {
        str(collection["collection_id"]): collection
        for collection in catalog.get("collections", [])
    }
    assets_by_dataset: dict[str, list[dict[str, Any]]] = {}
    for asset in catalog.get("assets", []):
        assets_by_dataset.setdefault(str(asset["dataset_id"]), []).append(asset)

    sources: list[dict[str, Any]] = []
    for dataset in datasets:
        collection = collections_by_id.get(str(dataset.get("collection_id")), {})
        assets = assets_by_dataset.get(str(dataset["dataset_id"]), [])
        primary_asset = _primary_asset(assets)
        source = {
            "dataset_id": dataset["dataset_id"],
            "title": dataset.get("title") or dataset["dataset_id"],
            "source_type": collection.get("source_type", "layered_catalog"),
            "source_provider": collection.get("provider"),
            "source_format": primary_asset.get("asset_format") or dataset.get("source_format", "unknown"),
            "local_path": primary_asset.get("local_path"),
            "source_url": primary_asset.get("source_url") or dataset.get("source_url") or collection.get("landing_page"),
            "release_policy_override": dataset.get("release_policy_override"),
            "source_landing_page": dataset.get("landing_page") or collection.get("landing_page"),
            "source_download_page": primary_asset.get("source_download_page") or dataset.get("download_page"),
            "checksum": primary_asset.get("checksum"),
            "checksum_algorithm": primary_asset.get("checksum_algorithm"),
            "bytes": primary_asset.get("bytes"),
            "accession": dataset.get("accession"),
            "license": dataset.get("license") or collection.get("license") or "unknown",
            "redistributable": dataset.get("redistributable", collection.get("redistributable")),
            "omics_domain": dataset.get("omics_domain"),
            "collection_name": collection.get("title"),
            "study_name": dataset.get("study_name"),
            "access_type": dataset.get("access_type") or collection.get("access_type"),
            "access_controlled": dataset.get("access_controlled", collection.get("access_controlled")),
            "organism": dataset.get("organism"),
            "tissue": dataset.get("tissue"),
            "disease": dataset.get("disease"),
            "cancer_type": dataset.get("cancer_type"),
            "tumor_site": dataset.get("tumor_site"),
            "sample_type": dataset.get("sample_type"),
            "platform": dataset.get("platform"),
            "technology": dataset.get("technology"),
            "assay": dataset.get("assay"),
            "modalities": dataset.get("modalities", []),
            "has_spatial_coordinates": dataset.get("has_spatial_coordinates"),
            "has_morphology_image": dataset.get("has_morphology_image"),
            "has_segmentation": dataset.get("has_segmentation"),
            "has_cell_boundaries": dataset.get("has_cell_boundaries"),
            "has_annotations": dataset.get("has_annotations"),
            "reference_genome": dataset.get("reference_genome"),
            "matrix_unit": dataset.get("matrix_unit"),
            "coordinate_unit": dataset.get("coordinate_unit"),
            "citation": dataset.get("citation") or collection.get("citation"),
            "publication_doi": dataset.get("publication_doi"),
            "pmid": dataset.get("pmid"),
            "release": dataset.get("release") or collection.get("release"),
            "last_updated": dataset.get("last_updated") or collection.get("last_updated"),
            "license_url": primary_asset.get("license_url") or dataset.get("license_url") or collection.get("license_url"),
            "terms_url": primary_asset.get("terms_url") or dataset.get("terms_url") or collection.get("terms_url"),
            "controlled_access_repository": dataset.get("controlled_access_repository")
            or collection.get("controlled_access_repository"),
            "notes": dataset.get("notes"),
            "priority": dataset.get("priority", "medium"),
        }
        sources.append({key: value for key, value in source.items() if value not in (None, "", [])})

    source_catalog = {
        "catalog_version": CATALOG_VERSION,
        "created_at": _utc_now(),
        "sources": sorted(sources, key=lambda item: str(item["dataset_id"])),
        "summary": _source_catalog_summary(sources),
        "derived_from": str(layered_catalog),
    }
    _write_json(output, source_catalog)
    return DatasetOpsResult(
        status="ok",
        path=output,
        records=len(sources),
        details={"summary": source_catalog["summary"]},
    )


def validate_layered_catalog_file(path: Path) -> DatasetOpsResult:
    """Validate a layered catalog JSON file and write a validation report beside it."""

    catalog = _read_json(path)
    collections = catalog.get("collections", [])
    datasets = catalog.get("datasets", [])
    samples = catalog.get("samples", [])
    assets = catalog.get("assets", [])
    errors = _layered_catalog_errors(collections, datasets, samples, assets)
    warnings = _layered_catalog_warnings(collections, datasets, samples, assets)
    report = {
        "status": "ok" if not errors else "invalid",
        "path": str(path),
        "validated_at": _utc_now(),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "summary": _layered_catalog_summary(collections, datasets, samples, assets),
    }
    report_path = path.with_suffix(path.suffix + ".validation.json")
    _write_json(report_path, report)
    return DatasetOpsResult(
        status=report["status"],
        path=report_path,
        records=report["summary"]["dataset_count"],
        details={
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
    )


def merge_layered_catalogs(inputs: list[Path], output: Path, *, review_dir: Path | None = None) -> DatasetOpsResult:
    """Merge multiple layered catalogs into one validated layered catalog."""

    if not inputs:
        raise ValueError("merge_layered_catalogs requires at least one input catalog")

    collections: list[dict[str, Any]] = []
    datasets: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    assets: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    input_summaries: list[dict[str, Any]] = []

    stores = {
        "collection": (collections, "collection_id"),
        "dataset": (datasets, "dataset_id"),
        "sample": (samples, ("dataset_id", "sample_id")),
        "asset": (assets, ("dataset_id", "asset_id")),
    }
    seen: dict[str, dict[str, dict[str, Any]]] = {layer: {} for layer in stores}

    for input_path in inputs:
        catalog = _read_json(input_path)
        input_summaries.append({"path": str(input_path), "summary": catalog.get("summary", {})})
        for layer, rows_key in (
            ("collection", "collections"),
            ("dataset", "datasets"),
            ("sample", "samples"),
            ("asset", "assets"),
        ):
            rows, key_fields = stores[layer]
            for row in catalog.get(rows_key, []):
                item = _with_merge_provenance(row, input_path)
                key = _merge_key(item, key_fields)
                existing = seen[layer].get(key)
                if existing is None:
                    seen[layer][key] = item
                    rows.append(item)
                    continue
                if _without_merge_provenance(existing) != _without_merge_provenance(item):
                    conflicts.append(
                        {
                            "layer": layer,
                            "key": key,
                            "kept_source": existing.get("curation", {}).get("source_catalog"),
                            "conflict_source": str(input_path),
                            "differences": _record_differences(
                                _without_merge_provenance(existing),
                                _without_merge_provenance(item),
                            ),
                        }
                    )
                else:
                    _merge_provenance(existing, input_path)

    _validate_layered_catalog(collections, datasets, samples, assets)
    catalog = {
        "layered_catalog_version": LAYERED_CATALOG_VERSION,
        "created_at": _utc_now(),
        "collections": sorted(collections, key=lambda item: str(item["collection_id"])),
        "datasets": sorted(datasets, key=lambda item: str(item["dataset_id"])),
        "samples": sorted(samples, key=lambda item: (str(item["dataset_id"]), str(item["sample_id"]))),
        "assets": sorted(assets, key=lambda item: (str(item["dataset_id"]), str(item["asset_id"]))),
        "summary": _layered_catalog_summary(collections, datasets, samples, assets),
        "merge": {
            "input_count": len(inputs),
            "inputs": input_summaries,
            "conflict_count": len(conflicts),
        },
    }
    _write_json(output, catalog)
    validation = validate_layered_catalog_file(output)
    validation_data = _read_json(validation.path)
    warnings = validation_data.get("warnings", [])

    if review_dir is not None:
        review_dir.mkdir(parents=True, exist_ok=True)
        merge_status = "ok" if not conflicts and not warnings and validation.status == "ok" else "review_required"
        _write_json(review_dir / "conflicts.json", {"conflict_count": len(conflicts), "conflicts": conflicts})
        _write_json(review_dir / "warnings.json", {"warning_count": len(warnings), "warnings": warnings})
        _write_json(
            review_dir / "merge_report.json",
            {
                "status": merge_status,
                "output": str(output),
                "input_count": len(inputs),
                "inputs": input_summaries,
                "summary": catalog["summary"],
                "conflict_count": len(conflicts),
                "warning_count": len(warnings),
                "validation_report": str(validation.path),
            },
        )

    status = "ok" if not conflicts and not warnings and validation.status == "ok" else "review_required"
    return DatasetOpsResult(
        status=status,
        path=output,
        records=len(datasets),
        details={
            "summary": catalog["summary"],
            "conflict_count": len(conflicts),
            "warning_count": len(warnings),
            "validation_report": str(validation.path),
            "review_dir": str(review_dir) if review_dir is not None else None,
        },
    )


def assemble_monthly_layered_catalog(
    root: Path,
    *,
    month: str,
    layered_catalogs: list[Path],
) -> DatasetOpsResult:
    """Assemble watcher layered catalogs into a monthly registry and review gate."""

    _assert_month(month)
    if not layered_catalogs:
        raise ValueError("assemble_monthly_layered_catalog requires at least one --layered-catalog")

    registry_dir = root / "registry" / month
    review_dir = root / "review" / month
    merge_review_dir = review_dir / "layered_merge"
    layered_output = registry_dir / "layered_catalog.json"
    source_output = registry_dir / "source_catalog.json"
    assembly_report_path = review_dir / "assembly_report.json"

    registry_dir.mkdir(parents=True, exist_ok=True)
    review_dir.mkdir(parents=True, exist_ok=True)

    merge_result = merge_layered_catalogs(layered_catalogs, layered_output, review_dir=merge_review_dir)
    source_result = layered_catalog_to_source_catalog(layered_output, source_output)

    validation_path = Path(str(layered_output) + ".validation.json")
    validation = _read_json(validation_path)
    conflicts_data = _read_json(merge_review_dir / "conflicts.json")
    warnings_data = _read_json(merge_review_dir / "warnings.json")
    gate = _assembly_gate(validation, conflicts_data, warnings_data)

    report = {
        "status": gate["status"],
        "month": month,
        "assembled_at": _utc_now(),
        "root": str(root),
        "layered_catalog": str(layered_output),
        "source_catalog": str(source_output),
        "validation_report": str(validation_path),
        "merge_review_dir": str(merge_review_dir),
        "inputs": [str(path) for path in layered_catalogs],
        "summary": _read_json(layered_output).get("summary", {}),
        "gate": gate,
        "merge": {
            "status": merge_result.status,
            "conflict_count": conflicts_data.get("conflict_count", 0),
            "warning_count": warnings_data.get("warning_count", 0),
        },
        "source_projection": source_result.to_dict(),
    }
    _write_json(assembly_report_path, report)

    return DatasetOpsResult(
        status=gate["status"],
        path=assembly_report_path,
        records=source_result.records,
        details={
            "month": month,
            "layered_catalog": str(layered_output),
            "source_catalog": str(source_output),
            "validation_report": str(validation_path),
            "merge_review_dir": str(merge_review_dir),
            "summary": report["summary"],
            "gate": gate,
        },
    )


def build_release_candidate(root: Path, *, month: str, version: str | None = None) -> DatasetOpsResult:
    """Build a reviewable release candidate from monthly assembly artifacts."""

    _assert_month(month)
    candidate_version = version or month.replace("-", ".")
    registry_dir = root / "registry" / month
    review_dir = root / "review" / month
    assembly_report_path = review_dir / "assembly_report.json"
    layered_catalog_path = registry_dir / "layered_catalog.json"
    source_catalog_path = registry_dir / "source_catalog.json"
    validation_report_path = Path(str(layered_catalog_path) + ".validation.json")
    candidate_dir = root / "release_candidates" / candidate_version
    candidate_dir.mkdir(parents=True, exist_ok=True)

    if not assembly_report_path.exists():
        raise FileNotFoundError(f"monthly assembly report not found: {assembly_report_path}")
    if not source_catalog_path.exists():
        raise FileNotFoundError(f"monthly source catalog not found: {source_catalog_path}")

    assembly_report = _read_json(assembly_report_path)
    gate = assembly_report.get("gate", {})
    gate_status = str(gate.get("status") or assembly_report.get("status") or "blocked")
    materialization_report_path = review_dir / "materialization_report.json"
    materialization_report = _read_json(materialization_report_path) if materialization_report_path.exists() else None
    if gate_status == "ready" and isinstance(materialization_report, dict):
        materialization_summary = materialization_report.get("summary", {})
        materialization_status = str(materialization_report.get("status") or "")
        if materialization_status not in {"", "ok"} or int(materialization_summary.get("error_count") or 0):
            gate = {
                **gate,
                "status": "review_required",
                "review_reasons": sorted(
                    set(list(gate.get("review_reasons", [])) + ["materialization_errors"])
                ),
            }
            gate_status = "review_required"
    if gate_status == "blocked":
        report = {
            "status": "blocked",
            "month": month,
            "candidate_version": candidate_version,
            "created_at": _utc_now(),
            "assembly_report": str(assembly_report_path),
            "gate": gate,
            "message": "Release candidate was not built because the monthly assembly gate is blocked.",
        }
        report_path = candidate_dir / "candidate_report.json"
        _write_json(report_path, report)
        return DatasetOpsResult(
            status="blocked",
            path=report_path,
            records=0,
            details={"candidate_dir": str(candidate_dir), "gate": gate},
        )

    source_catalog = _read_json(source_catalog_path)
    sources = source_catalog.get("sources", [])
    if not isinstance(sources, list):
        raise ValueError(f"monthly source catalog has no sources list: {source_catalog_path}")

    registry_records = _monthly_registry_records(root, month)
    datasets = [
        _release_candidate_dataset(source, registry_records.get(str(source.get("dataset_id"))))
        for source in sources
        if isinstance(source, dict)
    ]
    if gate_status == "ready":
        evidence_missing = [
            str(dataset["dataset_id"])
            for dataset in datasets
            if dataset.get("release_policy") == "materialize"
            and not _has_license_evidence(
                dataset.get("license", {}),
                dataset.get("source", {}),
                dataset.get("metadata", {}),
            )
        ]
        if evidence_missing:
            gate = {
                **gate,
                "status": "review_required",
                "review_reasons": sorted(
                    set(list(gate.get("review_reasons", [])) + ["missing_materialization_license_evidence"])
                ),
                "evidence_missing_dataset_ids": evidence_missing,
            }
            gate_status = "review_required"
    layered_catalog = _read_json(layered_catalog_path)
    collection = {
        "collection_id": "bioframe-public-collection",
        "collection_version": candidate_version,
        "month": month,
        "created_at": _utc_now(),
        "datasetops_version": DATASETOPS_VERSION,
        "candidate_status": gate_status,
        "gate": gate,
        "assembly_report": str(assembly_report_path.relative_to(root)),
        "layered_catalog": str(layered_catalog_path.relative_to(root)),
        "source_catalog": str(source_catalog_path.relative_to(root)),
        "collections": layered_catalog.get("collections", []),
        "samples": layered_catalog.get("samples", []),
        "assets": layered_catalog.get("assets", []),
        "datasets": datasets,
        "summary": _release_summary(datasets),
    }
    candidate_path = candidate_dir / "candidate.json"
    _write_json(candidate_path, collection)

    copied_paths = _copy_candidate_artifacts(
        root,
        candidate_dir,
        [
            layered_catalog_path,
            source_catalog_path,
            validation_report_path,
            assembly_report_path,
            review_dir / "layered_merge" / "conflicts.json",
            review_dir / "layered_merge" / "warnings.json",
            review_dir / "layered_merge" / "merge_report.json",
            review_dir / "materialization_report.json",
        ],
    )
    card_paths = _write_dataset_cards(candidate_dir, collection)
    notes_path = candidate_dir / "candidate_notes.md"
    license_path = candidate_dir / "license_report.md"
    _write_text(notes_path, _release_candidate_notes(collection))
    _write_text(license_path, _license_report(collection))
    _write_json(
        candidate_dir / "checksums.json",
        _release_checksums(
            root,
            datasets,
            candidate_path,
            extra_paths=copied_paths + card_paths + [notes_path, license_path],
        ),
    )

    return DatasetOpsResult(
        status=gate_status,
        path=candidate_path,
        records=len(datasets),
        details={
            "candidate_dir": str(candidate_dir),
            "gate": gate,
            "summary": collection["summary"],
        },
    )


def resolve_monthly_review(
    root: Path,
    *,
    month: str,
    allow_reason: list[str] | None = None,
    reviewer: str | None = None,
    notes: str | None = None,
) -> DatasetOpsResult:
    """Record review overrides and update the monthly assembly gate."""

    _assert_month(month)
    review_dir = root / "review" / month
    assembly_report_path = review_dir / "assembly_report.json"
    overrides_path = review_dir / "review_overrides.json"
    if not assembly_report_path.exists():
        raise FileNotFoundError(f"monthly assembly report not found: {assembly_report_path}")

    assembly_report = _read_json(assembly_report_path)
    gate = assembly_report.get("gate", {})
    if not isinstance(gate, dict):
        raise ValueError(f"assembly report has no gate object: {assembly_report_path}")

    existing = _read_json(overrides_path) if overrides_path.exists() else {}
    allowed = set(existing.get("allowed_review_reasons", []))
    allowed.update(reason for reason in (allow_reason or []) if reason)
    override = {
        "month": month,
        "updated_at": _utc_now(),
        "reviewer": reviewer,
        "notes": notes,
        "allowed_review_reasons": sorted(allowed),
    }
    _write_json(overrides_path, override)

    resolved_gate = _apply_review_overrides(gate, override)
    assembly_report["gate_before_overrides"] = gate
    assembly_report["gate"] = resolved_gate
    assembly_report["status"] = resolved_gate["status"]
    assembly_report["review_overrides"] = str(overrides_path)
    assembly_report["review_resolved_at"] = override["updated_at"]
    _write_json(assembly_report_path, assembly_report)

    return DatasetOpsResult(
        status=resolved_gate["status"],
        path=assembly_report_path,
        records=0,
        details={
            "month": month,
            "overrides_path": str(overrides_path),
            "gate": resolved_gate,
        },
    )


def promote_release_candidate(root: Path, *, version: str) -> DatasetOpsResult:
    """Promote a ready release candidate into the formal releases directory."""

    candidate_dir = root / "release_candidates" / version
    candidate_path = candidate_dir / "candidate.json"
    if not candidate_path.exists():
        raise FileNotFoundError(f"release candidate not found: {candidate_path}")

    candidate = _read_json(candidate_path)
    candidate_status = str(candidate.get("candidate_status") or "")
    if candidate_status != "ready":
        report_path = candidate_dir / "promotion_report.json"
        report = {
            "status": "blocked",
            "version": version,
            "candidate_status": candidate_status,
            "created_at": _utc_now(),
            "message": "Only ready release candidates can be promoted.",
            "gate": candidate.get("gate", {}),
        }
        _write_json(report_path, report)
        return DatasetOpsResult(
            status="blocked",
            path=report_path,
            records=0,
            details={"candidate_status": candidate_status, "candidate_dir": str(candidate_dir)},
        )

    release_dir = root / "releases" / version
    release_dir.mkdir(parents=True, exist_ok=True)
    datasets = _copy_release_dataset_artifacts(root, release_dir, candidate.get("datasets", []))
    collection = {
        **candidate,
        "release_status": "released",
        "released_at": _utc_now(),
        "promoted_from": str(candidate_path.relative_to(root)),
        "datasets": datasets,
        "summary": _release_summary(datasets),
    }
    collection.pop("candidate_status", None)
    _sanitize_public_release_paths(collection)
    collection_path = release_dir / "collection.json"
    _write_json(collection_path, collection)

    copied_paths = _copy_release_candidate_files(candidate_dir, release_dir)
    _sanitize_public_release_artifact_files(copied_paths)
    card_paths = _write_dataset_cards(release_dir, collection)
    diff = _release_diff(root, version, collection)
    diff_json_path = release_dir / "diff.json"
    diff_md_path = release_dir / "diff.md"
    changelog_path = release_dir / "changelog.md"
    license_path = release_dir / "license_report.md"
    readme_path = release_dir / "README.md"
    citation_path = release_dir / "CITATION.cff"
    release_summary_path = release_dir / "release_summary.json"
    reproducibility_json_path = release_dir / "reproducibility_recipe.json"
    reproducibility_md_path = release_dir / "reproducibility_recipe.md"
    collections_tsv_path = release_dir / "collections.tsv"
    collections_jsonl_path = release_dir / "collections.jsonl"
    datasets_tsv_path = release_dir / "datasets.tsv"
    datasets_jsonl_path = release_dir / "datasets.jsonl"
    samples_tsv_path = release_dir / "samples.tsv"
    samples_jsonl_path = release_dir / "samples.jsonl"
    assets_tsv_path = release_dir / "assets.tsv"
    assets_jsonl_path = release_dir / "assets.jsonl"
    data_access_tsv_path = release_dir / "data_access_manifest.tsv"
    data_access_jsonl_path = release_dir / "data_access_manifest.jsonl"
    redistribution_tsv_path = release_dir / "redistribution_evidence.tsv"
    redistribution_jsonl_path = release_dir / "redistribution_evidence.jsonl"
    promotion_report_path = release_dir / "promotion_report.json"
    _write_json(diff_json_path, diff)
    _write_text(diff_md_path, _diff_report(diff))
    _write_text(changelog_path, _release_changelog(collection))
    _write_text(license_path, _license_report(collection))
    _write_text(readme_path, _release_readme(collection))
    _write_text(citation_path, _release_citation_cff(collection))
    _write_json(release_summary_path, _release_summary_artifact(collection))
    _write_release_layer_tables(
        collections_tsv_path,
        collections_jsonl_path,
        samples_tsv_path,
        samples_jsonl_path,
        assets_tsv_path,
        assets_jsonl_path,
        collection,
    )
    _write_release_dataset_tables(datasets_tsv_path, datasets_jsonl_path, collection)
    _write_data_access_manifest(data_access_tsv_path, data_access_jsonl_path, collection)
    _write_redistribution_evidence_manifest(redistribution_tsv_path, redistribution_jsonl_path, collection)
    reproducibility_recipe = _release_reproducibility_recipe(root, release_dir, collection)
    _write_json(reproducibility_json_path, reproducibility_recipe)
    _write_text(reproducibility_md_path, _release_reproducibility_markdown(reproducibility_recipe))
    _write_json(
        promotion_report_path,
        {
            "status": "released",
            "version": version,
            "released_at": collection["released_at"],
            "candidate": str(candidate_path),
            "release": str(collection_path),
            "dataset_count": len(collection.get("datasets", [])),
        },
    )
    checksums_path = release_dir / "checksums.json"
    _write_json(
        checksums_path,
        _release_checksums(
            root,
            collection.get("datasets", []),
            collection_path,
            extra_paths=copied_paths
            + card_paths
            + [
                diff_json_path,
                diff_md_path,
                changelog_path,
                license_path,
                readme_path,
                citation_path,
                release_summary_path,
                reproducibility_json_path,
                reproducibility_md_path,
                collections_tsv_path,
                collections_jsonl_path,
                datasets_tsv_path,
                datasets_jsonl_path,
                samples_tsv_path,
                samples_jsonl_path,
                assets_tsv_path,
                assets_jsonl_path,
                data_access_tsv_path,
                data_access_jsonl_path,
                redistribution_tsv_path,
                redistribution_jsonl_path,
                promotion_report_path,
            ],
        ),
    )
    _write_release_bundle_manifest(root, release_dir)

    return DatasetOpsResult(
        status="released",
        path=collection_path,
        records=len(collection.get("datasets", [])),
        details={"release_dir": str(release_dir), "candidate_dir": str(candidate_dir)},
    )


def audit_release(
    root: Path,
    *,
    version: str,
    min_materialized: int = 0,
    min_spatial_materialized: int = 0,
    min_single_cell_records: int = 0,
    min_spatial_records: int = 0,
    require_recipe: bool = False,
    require_license_evidence: bool = True,
    require_checksums: bool = True,
) -> DatasetOpsResult:
    """Audit a promoted release for publication gates."""

    release_dir = root / "releases" / version
    collection_path = release_dir / "collection.json"
    if not collection_path.exists():
        raise FileNotFoundError(f"release collection not found: {collection_path}")

    collection = _read_json(collection_path)
    datasets = collection.get("datasets", [])
    errors: list[str] = []
    warnings: list[str] = []
    if collection.get("release_status") != "released":
        errors.append("collection.release_status is not 'released'")
    if not isinstance(datasets, list) or not datasets:
        errors.append("collection.datasets is empty or not a list")
        datasets = []

    materialized = [dataset for dataset in datasets if dataset.get("release_policy") == "materialize"]
    recipe_only = [dataset for dataset in datasets if dataset.get("release_policy") == "recipe_only"]
    spatial_materialized = [dataset for dataset in materialized if _dataset_has_spatial_materialization(dataset)]
    single_cell_records = [dataset for dataset in datasets if _dataset_omics_domain(dataset) == "single_cell_omics"]
    spatial_records = [dataset for dataset in datasets if _dataset_omics_domain(dataset) == "spatial_omics"]
    if len(materialized) < min_materialized:
        errors.append(f"materialized dataset count {len(materialized)} is below required minimum {min_materialized}")
    if len(spatial_materialized) < min_spatial_materialized:
        errors.append(
            f"spatial materialized dataset count {len(spatial_materialized)} is below required minimum "
            f"{min_spatial_materialized}"
        )
    if len(single_cell_records) < min_single_cell_records:
        errors.append(
            f"single-cell omics dataset count {len(single_cell_records)} is below required minimum "
            f"{min_single_cell_records}"
        )
    if len(spatial_records) < min_spatial_records:
        errors.append(
            f"spatial omics dataset count {len(spatial_records)} is below required minimum {min_spatial_records}"
        )
    if require_recipe and not recipe_only:
        errors.append("release has no recipe_only datasets")

    for path_name in (
        "changelog.md",
        "diff.json",
        "diff.md",
        "license_report.md",
        "README.md",
        "CITATION.cff",
        "release_summary.json",
        "reproducibility_recipe.json",
        "reproducibility_recipe.md",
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
        "promotion_report.json",
        "checksums.json",
        "bundle_manifest.json",
    ):
        if not (release_dir / path_name).exists():
            errors.append(f"missing release artifact: {path_name}")

    for dataset in datasets:
        dataset_id = str(dataset.get("dataset_id", "unknown"))
        if require_license_evidence and not _has_license_evidence(
            dataset.get("license", {}),
            dataset.get("source", {}),
            dataset.get("metadata", {}),
        ):
            errors.append(f"dataset {dataset_id} has no license evidence")
        if dataset.get("errors"):
            warnings.append(f"dataset {dataset_id} has pipeline errors recorded")
        if dataset.get("release_policy") != "materialize":
            continue
        artifacts = dataset.get("artifacts", {})
        release_manifest = artifacts.get("release_manifest")
        release_canonical_dir = artifacts.get("release_canonical_dir")
        if not release_manifest:
            errors.append(f"materialized dataset {dataset_id} missing release_manifest artifact")
        else:
            manifest_path = root / str(release_manifest)
            if not manifest_path.exists():
                errors.append(f"materialized dataset {dataset_id} release_manifest does not exist: {release_manifest}")
            else:
                try:
                    validate_manifest(_read_json(manifest_path))
                except Exception as exc:
                    errors.append(f"materialized dataset {dataset_id} release_manifest is invalid: {exc}")
        if not release_canonical_dir:
            errors.append(f"materialized dataset {dataset_id} missing release_canonical_dir artifact")
        elif not (root / str(release_canonical_dir)).is_dir():
            errors.append(
                f"materialized dataset {dataset_id} release_canonical_dir does not exist: {release_canonical_dir}"
            )
        if not artifacts.get("source_sha256"):
            errors.append(f"materialized dataset {dataset_id} missing source_sha256")
        if artifacts.get("source_bytes") in (None, ""):
            errors.append(f"materialized dataset {dataset_id} missing source_bytes")

    errors.extend(_audit_data_access_manifest(release_dir, datasets))
    errors.extend(_audit_redistribution_evidence_manifest(release_dir, datasets))
    errors.extend(_audit_layered_release_tables(release_dir, collection))
    errors.extend(_audit_no_public_local_paths(collection))
    errors.extend(_audit_no_artifact_local_paths(release_dir))

    checksum_errors: list[str] = []
    if require_checksums:
        checksum_errors = _audit_release_checksums(root, release_dir)
        errors.extend(checksum_errors)
        errors.extend(_audit_release_bundle_manifest(root, release_dir))
        errors.extend(_audit_materialized_payloads_in_bundle(root, release_dir, materialized))

    status = "ok" if not errors else "failed"
    report = {
        "status": status,
        "version": version,
        "created_at": _utc_now(),
        "collection": str(collection_path),
        "summary": {
            "dataset_count": len(datasets),
            "materialized_count": len(materialized),
            "recipe_only_count": len(recipe_only),
            "single_cell_record_count": len(single_cell_records),
            "spatial_record_count": len(spatial_records),
            "spatial_materialized_count": len(spatial_materialized),
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
        "requirements": {
            "min_materialized": min_materialized,
            "min_spatial_materialized": min_spatial_materialized,
            "min_single_cell_records": min_single_cell_records,
            "min_spatial_records": min_spatial_records,
            "require_recipe": require_recipe,
            "require_license_evidence": require_license_evidence,
            "require_checksums": require_checksums,
        },
        "errors": errors,
        "warnings": warnings,
    }
    report_path = release_dir / "audit_report.json"
    _write_json(report_path, report)
    index_result = update_release_index(root)
    return DatasetOpsResult(
        status=status,
        path=report_path,
        records=len(datasets),
        details={
            "summary": report["summary"],
            "errors": errors,
            "warnings": warnings,
            "release_index": index_result.to_dict(),
        },
    )


def update_release_index(root: Path) -> DatasetOpsResult:
    """Write a public release index and latest pointer for promoted releases."""

    releases_dir = root / "releases"
    releases_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for release_dir in sorted(path for path in releases_dir.iterdir() if path.is_dir()):
        collection_path = release_dir / "collection.json"
        if not collection_path.exists():
            continue
        try:
            collection = _read_json(collection_path)
        except Exception:
            continue
        version = str(collection.get("version") or release_dir.name)
        audit_path = release_dir / "audit_report.json"
        audit_status = "missing"
        audit_summary: dict[str, Any] = {}
        if audit_path.exists():
            try:
                audit = _read_json(audit_path)
                audit_status = str(audit.get("status") or "unknown")
                audit_summary = dict(audit.get("summary") or {})
            except Exception as exc:
                audit_status = f"invalid: {exc}"
        materialization_plan_path = release_dir / "materialization_plan.json"
        materialization_plan_summary: dict[str, Any] = {}
        if materialization_plan_path.exists():
            try:
                materialization_plan = _read_json(materialization_plan_path)
                materialization_plan_summary = dict(materialization_plan.get("summary") or {})
            except Exception:
                materialization_plan_summary = {}
        entry = {
            "version": version,
            "release_status": collection.get("release_status"),
            "audit_status": audit_status,
            "released_at": collection.get("released_at"),
            "dataset_count": collection.get("summary", {}).get("dataset_count"),
            "materialized_count": collection.get("summary", {}).get("materialized_count"),
            "recipe_only_count": collection.get("summary", {}).get("recipe_only_count"),
            "spatial_materialized_count": collection.get("summary", {}).get("spatial_materialized_count"),
            "collection": str(collection_path.relative_to(root)),
            "checksums": str((release_dir / "checksums.json").relative_to(root)),
            "bundle_manifest": str((release_dir / "bundle_manifest.json").relative_to(root)),
            "audit_report": str(audit_path.relative_to(root)) if audit_path.exists() else None,
            "readme": str((release_dir / "README.md").relative_to(root)),
            "citation": str((release_dir / "CITATION.cff").relative_to(root)),
            "release_summary": str((release_dir / "release_summary.json").relative_to(root)),
            "materialization_plan": str(materialization_plan_path.relative_to(root))
            if materialization_plan_path.exists()
            else None,
            "materialization_plan_md": str((release_dir / "materialization_plan.md").relative_to(root))
            if (release_dir / "materialization_plan.md").exists()
            else None,
            "collections_tsv": str((release_dir / "collections.tsv").relative_to(root)),
            "collections_jsonl": str((release_dir / "collections.jsonl").relative_to(root)),
            "datasets_tsv": str((release_dir / "datasets.tsv").relative_to(root)),
            "datasets_jsonl": str((release_dir / "datasets.jsonl").relative_to(root)),
            "samples_tsv": str((release_dir / "samples.tsv").relative_to(root)),
            "samples_jsonl": str((release_dir / "samples.jsonl").relative_to(root)),
            "assets_tsv": str((release_dir / "assets.tsv").relative_to(root)),
            "assets_jsonl": str((release_dir / "assets.jsonl").relative_to(root)),
            "data_access_tsv": str((release_dir / "data_access_manifest.tsv").relative_to(root)),
            "data_access_jsonl": str((release_dir / "data_access_manifest.jsonl").relative_to(root)),
            "redistribution_evidence_tsv": str((release_dir / "redistribution_evidence.tsv").relative_to(root)),
            "redistribution_evidence_jsonl": str((release_dir / "redistribution_evidence.jsonl").relative_to(root)),
            "changelog": str((release_dir / "changelog.md").relative_to(root)),
            "license_report": str((release_dir / "license_report.md").relative_to(root)),
            "summary": collection.get("summary", {}),
            "audit_summary": audit_summary,
            "materialization_plan_summary": materialization_plan_summary,
        }
        entries.append(_compact(entry))

    public_entries = [
        entry for entry in entries
        if entry.get("release_status") == "released" and entry.get("audit_status") == "ok"
    ]
    latest = None
    if public_entries:
        latest = sorted(
            public_entries,
            key=lambda entry: (str(entry.get("released_at") or ""), str(entry.get("version") or "")),
        )[-1]
    index = {
        "datasetops_version": DATASETOPS_VERSION,
        "updated_at": _utc_now(),
        "latest_version": latest.get("version") if latest else None,
        "release_count": len(entries),
        "public_release_count": len(public_entries),
        "releases": entries,
    }
    index_path = releases_dir / "index.json"
    latest_path = releases_dir / "latest.json"
    _write_json(index_path, index)
    _write_json(
        latest_path,
        {
            "datasetops_version": DATASETOPS_VERSION,
            "updated_at": index["updated_at"],
            "latest": latest,
        },
    )
    return DatasetOpsResult(
        status="ok",
        path=index_path,
        records=len(entries),
        details={
            "latest_version": index["latest_version"],
            "public_release_count": len(public_entries),
            "latest_path": str(latest_path),
        },
    )


def verify_release_bundle(root: Path, *, version: str) -> DatasetOpsResult:
    """Verify release package files against bundle_manifest.json."""

    release_dir = root / "releases" / version
    if not release_dir.exists():
        raise FileNotFoundError(f"release directory not found: {release_dir}")
    errors = _audit_release_bundle_manifest(root, release_dir)
    status = "ok" if not errors else "failed"
    bundle_path = release_dir / "bundle_manifest.json"
    summary: dict[str, Any] = {}
    if bundle_path.exists():
        try:
            bundle = _read_json(bundle_path)
            summary = {
                "file_count": bundle.get("file_count"),
                "total_bytes": bundle.get("total_bytes"),
            }
        except Exception:
            summary = {}
    report = {
        "status": status,
        "version": version,
        "created_at": _utc_now(),
        "bundle_manifest": str(bundle_path),
        "summary": summary,
        "errors": errors,
    }
    report_path = release_dir / "bundle_verification.json"
    _write_json(report_path, report)
    return DatasetOpsResult(
        status=status,
        path=report_path,
        records=int(summary.get("file_count") or 0),
        details={"summary": summary, "errors": errors},
    )


def discover_sources(root: Path, source_catalog: Path, *, month: str) -> DatasetOpsResult:
    """Convert a source catalog into a monthly candidate set."""

    _assert_month(month)
    data = _read_json(source_catalog)
    sources = data.get("sources")
    if not isinstance(sources, list):
        raise ValueError("source catalog must contain a 'sources' list")

    candidates: list[dict[str, Any]] = []
    detected_at = _utc_now()
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise ValueError(f"source record {index} must be an object")
        dataset_id = str(source.get("dataset_id") or source.get("id") or "").strip()
        if not dataset_id:
            raise ValueError(f"source record {index} is missing dataset_id")
        candidates.append(
            {
                "candidate_id": f"{dataset_id}_{month}",
                "dataset_id": dataset_id,
                "title": str(source.get("title") or dataset_id),
                "detected_at": detected_at,
                "detected_month": month,
                "status": "discovered",
                "priority": str(source.get("priority", "medium")),
                "source": {
                    "source_type": str(source.get("source_type", "local")),
                    "source_format": str(source.get("source_format", "h5ad")),
                    "source_provider": source.get("source_provider"),
                    "local_path": source.get("local_path"),
                    "source_url": source.get("source_url"),
                    "release_policy_override": source.get("release_policy_override"),
                    "source_landing_page": source.get("source_landing_page"),
                    "source_download_page": source.get("source_download_page"),
                    "checksum": source.get("checksum"),
                    "checksum_algorithm": source.get("checksum_algorithm"),
                    "bytes": source.get("bytes"),
                    "accession": source.get("accession"),
                    "terms_url": source.get("terms_url"),
                },
                "license": {
                    "id": source.get("license"),
                    "redistributable": source.get("redistributable"),
                    "evidence": _license_evidence(source),
                },
                "metadata": _source_metadata(source),
            }
        )

    path = _candidates_path(root, month)
    _write_json(path, {"datasetops_version": DATASETOPS_VERSION, "month": month, "candidates": candidates})
    return DatasetOpsResult(status="ok", path=path, records=len(candidates))


def triage_candidates(root: Path, *, month: str) -> DatasetOpsResult:
    """Promote monthly candidates into the registry with release policies."""

    _assert_month(month)
    candidate_data = _read_json(_candidates_path(root, month))
    registry = _load_registry(root)
    by_id = {str(record["dataset_id"]): record for record in registry["datasets"]}

    promoted = 0
    for candidate in candidate_data.get("candidates", []):
        dataset_id = str(candidate["dataset_id"])
        license_info = candidate.get("license", {})
        source = candidate.get("source", {})
        redistributable = _is_redistributable(license_info)
        source_format = str(source.get("source_format", "")).lower()
        local_path = source.get("local_path")
        source_url = source.get("source_url")
        has_materializable_source = bool(local_path or source_url) and source_format in {"h5ad"}
        release_policy_override = str(source.get("release_policy_override") or "").strip().lower()

        if release_policy_override in {"materialize", "recipe_only", "blocked"}:
            release_policy = release_policy_override
            status = "accepted" if release_policy != "blocked" else "manual_review_required"
        elif redistributable and has_materializable_source:
            status = "accepted"
            release_policy = "materialize"
        elif source.get("source_url") or local_path:
            status = "accepted"
            release_policy = "recipe_only"
        else:
            status = "manual_review_required"
            release_policy = "blocked"

        record = {
            "dataset_id": dataset_id,
            "title": candidate.get("title", dataset_id),
            "status": status,
            "release_policy": release_policy,
            "first_seen_month": month,
            "last_seen_month": month,
            "source": source,
            "license": license_info,
            "metadata": candidate.get("metadata", {}),
            "pipeline": {
                "discovered_at": candidate.get("detected_at"),
                "triaged_at": _utc_now(),
                "ingested_at": None,
                "converted_at": None,
                "validated_at": None,
            },
            "artifacts": {},
            "errors": [],
        }

        existing = by_id.get(dataset_id)
        if existing:
            record["first_seen_month"] = existing.get("first_seen_month", month)
            record["artifacts"] = existing.get("artifacts", {})
            record["errors"] = existing.get("errors", [])
            record["pipeline"] = {**existing.get("pipeline", {}), **record["pipeline"]}
            registry["datasets"][registry["datasets"].index(existing)] = record
        else:
            registry["datasets"].append(record)
        promoted += 1

    registry["datasets"] = sorted(registry["datasets"], key=lambda item: str(item["dataset_id"]))
    _write_json(_registry_path(root), registry)
    review_path = _write_review_queue(root, month, registry["datasets"])
    return DatasetOpsResult(
        status="ok",
        path=_registry_path(root),
        records=promoted,
        details={"review_queue_path": str(review_path)},
    )


def ingest_month(root: Path, *, month: str, max_download_bytes: int | None = None) -> DatasetOpsResult:
    """Archive source files for materializable datasets."""

    _assert_month(month)
    registry = _load_registry(root)
    ingested = 0
    for record in registry["datasets"]:
        if record.get("last_seen_month") != month:
            continue
        if record.get("release_policy") != "materialize":
            continue
        source = record.get("source", {})
        raw_dir = root / "raw" / str(record["dataset_id"]) / "source"
        raw_dir.mkdir(parents=True, exist_ok=True)
        try:
            source_path = _archive_source(source, raw_dir, max_download_bytes=max_download_bytes)
        except Exception as exc:
            _record_error(record, "ingest", str(exc))
            continue

        checksum = _sha256_file(source_path)
        try:
            _verify_source_integrity(source, source_path, checksum)
        except Exception as exc:
            _record_error(record, "ingest", str(exc))
            continue
        metadata = {
            "dataset_id": record["dataset_id"],
            "source_path": str(source.get("local_path") or source.get("source_url")),
            "archived_path": str(source_path.relative_to(root)),
            "sha256": checksum,
            "bytes": source_path.stat().st_size,
            "ingested_at": _utc_now(),
            "license": record.get("license", {}),
            "source_url": source.get("source_url"),
        }
        _write_json(root / "raw" / str(record["dataset_id"]) / "source_metadata.json", metadata)
        record["pipeline"]["ingested_at"] = metadata["ingested_at"]
        record["artifacts"]["raw_source"] = metadata["archived_path"]
        record["artifacts"]["raw_metadata"] = str(
            (root / "raw" / str(record["dataset_id"]) / "source_metadata.json").relative_to(root)
        )
        record["artifacts"]["source_sha256"] = checksum
        record["artifacts"]["source_bytes"] = source_path.stat().st_size
        ingested += 1

    _write_json(_registry_path(root), registry)
    return DatasetOpsResult(status="ok", path=_registry_path(root), records=ingested)


def convert_month(root: Path, *, month: str) -> DatasetOpsResult:
    """Convert materializable datasets into canonical BioFrame layouts."""

    _assert_month(month)
    registry = _load_registry(root)
    converted = 0
    for record in registry["datasets"]:
        if record.get("last_seen_month") != month:
            continue
        if record.get("release_policy") != "materialize":
            continue
        raw_source = record.get("artifacts", {}).get("raw_source")
        if not raw_source:
            _record_error(record, "convert", "missing raw_source artifact; run ingest first")
            continue
        source_path = root / raw_source
        output_dir = root / "canonical" / str(record["dataset_id"])
        try:
            result = materialize_h5ad_analysis(
                source_path,
                output_dir,
                dataset_id=str(record["dataset_id"]),
                dataset_version=month,
                created_at=_month_created_at(month),
            )
        except Exception as exc:
            _record_error(record, "convert", str(exc))
            continue
        record["pipeline"]["converted_at"] = _utc_now()
        record["artifacts"]["canonical_dir"] = str(output_dir.relative_to(root))
        record["artifacts"]["manifest"] = str(result.manifest_path.relative_to(root))
        converted += 1

    _write_json(_registry_path(root), registry)
    return DatasetOpsResult(status="ok", path=_registry_path(root), records=converted)


def validate_month(root: Path, *, month: str) -> DatasetOpsResult:
    """Validate canonical manifests and emit lightweight QC summaries."""

    _assert_month(month)
    registry = _load_registry(root)
    validated = 0
    qc_dir = root / "qc" / month
    qc_dir.mkdir(parents=True, exist_ok=True)

    for record in registry["datasets"]:
        if record.get("last_seen_month") != month:
            continue
        if record.get("release_policy") == "recipe_only":
            record["pipeline"]["validated_at"] = _utc_now()
            validated += 1
            continue
        manifest_ref = record.get("artifacts", {}).get("manifest")
        if not manifest_ref:
            _record_error(record, "validate", "missing manifest artifact")
            continue
        manifest_path = root / manifest_ref
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            validate_manifest(manifest)
            qc = _qc_summary(manifest, record)
        except Exception as exc:
            _record_error(record, "validate", str(exc))
            continue

        qc_path = qc_dir / f"{record['dataset_id']}.json"
        _write_json(qc_path, qc)
        record["pipeline"]["validated_at"] = qc["validated_at"]
        record["artifacts"]["qc"] = str(qc_path.relative_to(root))
        record["qc"] = qc
        validated += 1

    _write_json(_registry_path(root), registry)
    return DatasetOpsResult(status="ok", path=qc_dir, records=validated)


def write_review_queue(root: Path, *, month: str) -> DatasetOpsResult:
    """Write the monthly manual review queue from the current registry."""

    _assert_month(month)
    registry = _load_registry(root)
    path = _write_review_queue(root, month, registry["datasets"])
    data = _read_json(path)
    return DatasetOpsResult(status="ok", path=path, records=len(data.get("items", [])))


def release_month(root: Path, *, month: str, version: str | None = None) -> DatasetOpsResult:
    """Build a versioned monthly collection release."""

    _assert_month(month)
    release_version = version or month.replace("-", ".")
    registry = _load_registry(root)
    release_dir = root / "releases" / release_version
    release_dir.mkdir(parents=True, exist_ok=True)

    datasets: list[dict[str, Any]] = []
    for record in registry["datasets"]:
        if record.get("last_seen_month") != month:
            continue
        if record.get("status") != "accepted":
            continue
        dataset_entry = {
            "dataset_id": record["dataset_id"],
            "title": record.get("title"),
            "release_policy": record.get("release_policy"),
            "status": _release_status(record),
            "source": record.get("source", {}),
            "license": record.get("license", {}),
            "metadata": record.get("metadata", {}),
            "artifacts": record.get("artifacts", {}),
            "pipeline": record.get("pipeline", {}),
            "qc": record.get("qc", {}),
            "errors": record.get("errors", []),
        }
        datasets.append(dataset_entry)

    collection = {
        "collection_id": "bioframe-open-collection",
        "collection_version": release_version,
        "month": month,
        "created_at": _utc_now(),
        "datasetops_version": DATASETOPS_VERSION,
        "registry_version": registry.get("registry_version", REGISTRY_VERSION),
        "datasets": datasets,
        "summary": _release_summary(datasets),
    }
    _sanitize_public_release_paths(collection)
    collection_path = release_dir / "collection.json"
    _write_json(collection_path, collection)
    card_paths = _write_dataset_cards(release_dir, collection)
    diff = _release_diff(root, release_version, collection)
    _write_json(release_dir / "diff.json", diff)
    _write_text(release_dir / "diff.md", _diff_report(diff))
    _write_text(release_dir / "changelog.md", _release_changelog(collection))
    _write_text(release_dir / "license_report.md", _license_report(collection))
    _write_text(release_dir / "README.md", _release_readme(collection))
    _write_text(release_dir / "CITATION.cff", _release_citation_cff(collection))
    _write_json(release_dir / "release_summary.json", _release_summary_artifact(collection))
    reproducibility_recipe = _release_reproducibility_recipe(root, release_dir, collection)
    _write_json(release_dir / "reproducibility_recipe.json", reproducibility_recipe)
    _write_text(release_dir / "reproducibility_recipe.md", _release_reproducibility_markdown(reproducibility_recipe))
    _write_release_layer_tables(
        release_dir / "collections.tsv",
        release_dir / "collections.jsonl",
        release_dir / "samples.tsv",
        release_dir / "samples.jsonl",
        release_dir / "assets.tsv",
        release_dir / "assets.jsonl",
        collection,
    )
    _write_release_dataset_tables(release_dir / "datasets.tsv", release_dir / "datasets.jsonl", collection)
    _write_data_access_manifest(
        release_dir / "data_access_manifest.tsv",
        release_dir / "data_access_manifest.jsonl",
        collection,
    )
    _write_redistribution_evidence_manifest(
        release_dir / "redistribution_evidence.tsv",
        release_dir / "redistribution_evidence.jsonl",
        collection,
    )
    checksums_path = release_dir / "checksums.json"
    _write_json(
        checksums_path,
        _release_checksums(root, datasets, collection_path, extra_paths=card_paths + [
            release_dir / "diff.json",
            release_dir / "diff.md",
            release_dir / "changelog.md",
            release_dir / "license_report.md",
            release_dir / "README.md",
            release_dir / "CITATION.cff",
            release_dir / "release_summary.json",
            release_dir / "reproducibility_recipe.json",
            release_dir / "reproducibility_recipe.md",
            release_dir / "collections.tsv",
            release_dir / "collections.jsonl",
            release_dir / "datasets.tsv",
            release_dir / "datasets.jsonl",
            release_dir / "samples.tsv",
            release_dir / "samples.jsonl",
            release_dir / "assets.tsv",
            release_dir / "assets.jsonl",
            release_dir / "data_access_manifest.tsv",
            release_dir / "data_access_manifest.jsonl",
            release_dir / "redistribution_evidence.tsv",
            release_dir / "redistribution_evidence.jsonl",
        ]),
    )
    _write_release_bundle_manifest(root, release_dir)

    return DatasetOpsResult(
        status="ok",
        path=collection_path,
        records=len(datasets),
        details={"release_dir": str(release_dir)},
    )


def diff_release(root: Path, *, version: str) -> DatasetOpsResult:
    """Rebuild diff artifacts for an existing collection release."""

    collection_path = root / "releases" / version / "collection.json"
    if not collection_path.exists():
        raise FileNotFoundError(f"release collection not found: {collection_path}")
    collection = _read_json(collection_path)
    release_dir = collection_path.parent
    diff = _release_diff(root, version, collection)
    diff_json_path = release_dir / "diff.json"
    _write_json(diff_json_path, diff)
    _write_text(release_dir / "diff.md", _diff_report(diff))
    return DatasetOpsResult(
        status="ok",
        path=diff_json_path,
        records=(
            diff["summary"]["added"]
            + diff["summary"]["removed"]
            + diff["summary"]["changed"]
        ),
        details={"previous_collection_version": diff.get("previous_collection_version")},
    )


def run_monthly(root: Path, source_catalog: Path, *, month: str, version: str | None = None) -> DatasetOpsResult:
    """Run the local monthly DatasetOps MVP end to end."""

    init_datasetops(root)
    steps = [
        discover_sources(root, source_catalog, month=month),
        triage_candidates(root, month=month),
        ingest_month(root, month=month),
        convert_month(root, month=month),
        validate_month(root, month=month),
        release_month(root, month=month, version=version),
    ]
    final = steps[-1]
    return DatasetOpsResult(
        status=final.status,
        path=final.path,
        records=final.records,
        details={"steps": [step.to_dict() for step in steps]},
    )


def materialize_monthly_assembly(
    root: Path,
    *,
    month: str,
    max_download_bytes: int | None = None,
) -> DatasetOpsResult:
    """Materialize eligible datasets from a monthly layered assembly."""

    _assert_month(month)
    source_catalog = root / "registry" / month / "source_catalog.json"
    review_dir = root / "review" / month
    if not source_catalog.exists():
        raise FileNotFoundError(f"monthly source catalog not found: {source_catalog}")

    init_datasetops(root)
    steps = [
        discover_sources(root, source_catalog, month=month),
        triage_candidates(root, month=month),
        ingest_month(root, month=month, max_download_bytes=max_download_bytes),
        convert_month(root, month=month),
        validate_month(root, month=month),
        write_review_queue(root, month=month),
    ]
    registry = _load_registry(root)
    current_records = [
        record for record in registry.get("datasets", [])
        if record.get("last_seen_month") == month
    ]
    materialized = [
        record for record in current_records
        if record.get("release_policy") == "materialize" and record.get("artifacts", {}).get("manifest")
    ]
    errored = [
        record for record in current_records
        if record.get("errors")
    ]
    status = "review_required" if errored else "ok"
    report = {
        "datasetops_version": DATASETOPS_VERSION,
        "month": month,
        "status": status,
        "created_at": _utc_now(),
        "source_catalog": str(source_catalog.relative_to(root)),
        "steps": [step.to_dict() for step in steps],
        "summary": {
            "dataset_count": len(current_records),
            "materialized_count": len(materialized),
            "recipe_only_count": sum(1 for record in current_records if record.get("release_policy") == "recipe_only"),
            "error_count": len(errored),
        },
        "datasets": [
            {
                "dataset_id": record.get("dataset_id"),
                "release_policy": record.get("release_policy"),
                "status": _release_status(record),
                "artifacts": record.get("artifacts", {}),
                "errors": record.get("errors", []),
            }
            for record in current_records
        ],
    }
    review_dir.mkdir(parents=True, exist_ok=True)
    report_path = review_dir / "materialization_report.json"
    _write_json(report_path, report)
    return DatasetOpsResult(
        status=status,
        path=report_path,
        records=len(materialized),
        details={"summary": report["summary"], "steps": [step.to_dict() for step in steps]},
    )


def run_layered_monthly_release(
    root: Path,
    *,
    month: str,
    layered_catalogs: list[Path],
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
    """Run the layered monthly release pipeline end to end."""

    _assert_month(month)
    release_version = version or month.replace("-", ".")
    run_dir = root / "logs" / month
    run_dir.mkdir(parents=True, exist_ok=True)
    report_path = run_dir / "monthly_release_run.json"
    steps: list[dict[str, Any]] = []

    def record(step_name: str, result: DatasetOpsResult) -> None:
        steps.append({"step": step_name, **result.to_dict()})

    def finish(status: str, message: str | None = None, final_result: DatasetOpsResult | None = None) -> DatasetOpsResult:
        report = {
            "datasetops_version": DATASETOPS_VERSION,
            "month": month,
            "version": release_version,
            "status": status,
            "created_at": _utc_now(),
            "message": message,
            "steps": steps,
        }
        _write_json(report_path, report)
        return DatasetOpsResult(
            status=status,
            path=report_path,
            records=final_result.records if final_result else 0,
            details={
                "month": month,
                "version": release_version,
                "message": message,
                "steps": steps,
                "final": final_result.to_dict() if final_result else None,
            },
        )

    assembly = assemble_monthly_layered_catalog(root, month=month, layered_catalogs=layered_catalogs)
    record("assemble_monthly", assembly)
    if assembly.status == "blocked":
        return finish("blocked", "monthly assembly gate is blocked", assembly)

    if allow_review_reason:
        review = resolve_monthly_review(
            root,
            month=month,
            allow_reason=allow_review_reason,
            reviewer=reviewer,
            notes=notes,
        )
        record("resolve_review", review)
        if review.status == "blocked":
            return finish("blocked", "monthly review resolution left the gate blocked", review)

    materialized = materialize_monthly_assembly(root, month=month, max_download_bytes=max_download_bytes)
    record("materialize_monthly", materialized)
    if materialized.status not in {"ok", "review_required"}:
        return finish("blocked", "monthly materialization failed", materialized)

    candidate = build_release_candidate(root, month=month, version=release_version)
    record("build_release_candidate", candidate)
    if candidate.status != "ready":
        return finish(candidate.status, "release candidate is not ready for promotion", candidate)

    promoted = promote_release_candidate(root, version=release_version)
    record("promote_release_candidate", promoted)
    if promoted.status != "released":
        return finish("blocked", "release candidate promotion failed", promoted)

    audited = audit_release(
        root,
        version=release_version,
        min_materialized=min_materialized,
        min_spatial_materialized=min_spatial_materialized,
        min_single_cell_records=min_single_cell_records,
        min_spatial_records=min_spatial_records,
        require_recipe=require_recipe,
    )
    record("audit_release", audited)
    if audited.status != "ok":
        return finish("failed", "release audit failed", audited)

    return finish("released", "monthly layered release completed", audited)


def _registry_path(root: Path) -> Path:
    return root / "registry" / "datasets.json"


def _candidates_path(root: Path, month: str) -> Path:
    return root / "candidates" / f"{month}.json"


def _load_registry(root: Path) -> dict[str, Any]:
    path = _registry_path(root)
    if not path.exists():
        return {"registry_version": REGISTRY_VERSION, "datasets": []}
    data = _read_json(path)
    data.setdefault("registry_version", REGISTRY_VERSION)
    data.setdefault("datasets", [])
    if not isinstance(data["datasets"], list):
        raise ValueError("registry datasets must be a list")
    return data


def _read_source_rows(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = _read_json(path)
        if isinstance(data, dict):
            rows = data.get("sources", data.get("datasets"))
        else:
            rows = data
        if not isinstance(rows, list):
            raise ValueError(f"JSON source input must be a list or contain sources/datasets: {path}")
        return [_ensure_source_row(row, path, index) for index, row in enumerate(rows)]
    if suffix == ".csv":
        with path.open("r", encoding="utf-8", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    raise ValueError(f"unsupported source input format: {path.suffix}")


def _ensure_source_row(row: Any, path: Path, index: int) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ValueError(f"source row {index} in {path} must be an object")
    return row


def _normalize_collection_row(row: dict[str, Any], *, source_file: Path | None) -> dict[str, Any]:
    collection_id = _string_field(row, "collection_id", "id", "collection", "atlas_id")
    if not collection_id:
        raise ValueError(f"collection row in {source_file} is missing collection_id")
    normalized = {
        "collection_id": collection_id,
        "title": _string_field(row, "title", "name", "collection_name", "atlas") or collection_id,
        "source_type": _string_field(row, "source_type", "source", "repository") or "curated",
        "provider": _string_field(row, "provider", "source_provider", "portal"),
        "landing_page": _string_field(row, "landing_page", "source_landing_page", "url"),
        "download_page": _string_field(row, "download_page", "source_download_page"),
        "description": _string_field(row, "description", "summary"),
        "license": _string_field(row, "license", "license_id") or "unknown",
        "redistributable": _bool_field(row, "redistributable", "can_redistribute"),
        "access_type": _string_field(row, "access_type", "access"),
        "access_controlled": _bool_field(row, "access_controlled", "controlled_access"),
        "release": _string_field(row, "release", "release_version"),
        "last_updated": _string_field(row, "last_updated", "updated_at"),
        "license_url": _string_field(row, "license_url", "license_evidence_url", "license_page"),
        "terms_url": _string_field(row, "terms_url", "terms_of_use_url", "redistribution_terms_url"),
        "controlled_access_repository": _string_field(row, "controlled_access_repository"),
        "citation": _string_field(row, "citation"),
        "publication_doi": _string_field(row, "publication_doi", "doi"),
        "pmid": _string_field(row, "pmid", "pubmed_id"),
        "notes": _string_field(row, "notes", "comment"),
        "curation": _curation(source_file),
    }
    return _compact(normalized)


def _normalize_layered_dataset_row(row: dict[str, Any], *, source_file: Path | None) -> dict[str, Any]:
    dataset_id = _string_field(row, "dataset_id", "id", "dataset")
    if not dataset_id:
        raise ValueError(f"dataset row in {source_file} is missing dataset_id")
    collection_id = _string_field(row, "collection_id", "collection", "atlas_id")
    if not collection_id:
        raise ValueError(f"dataset row {dataset_id} in {source_file} is missing collection_id")

    modalities = _list_field(row, "modalities", "modality", "data_modalities")
    assay = _string_field(row, "assay", "assay_type", "technology")
    platform = _string_field(row, "platform", "platform_name", "instrument")
    normalized = {
        "dataset_id": dataset_id,
        "collection_id": collection_id,
        "title": _string_field(row, "title", "name", "dataset_title") or dataset_id,
        "study_name": _string_field(row, "study_name", "study", "project"),
        "study_design": _string_field(row, "study_design"),
        "accession": _string_field(row, "accession", "accession_id", "study_id"),
        "omics_domain": _normalize_omics_domain(
            _string_field(row, "omics_domain", "domain", "dataset_domain"),
            modalities=modalities,
            assay=assay,
            platform=platform,
        ),
        "data_level": _string_field(row, "data_level", "processing_level"),
        "source_format": _string_field(row, "source_format", "format", "file_format"),
        "source_url": _string_field(row, "source_url", "dataset_source_url", "url", "download_url"),
        "release_policy_override": _string_field(row, "release_policy_override"),
        "landing_page": _string_field(row, "landing_page", "source_landing_page"),
        "download_page": _string_field(row, "download_page", "source_download_page"),
        "license": _string_field(row, "license", "license_id"),
        "redistributable": _bool_field(row, "redistributable", "can_redistribute"),
        "access_type": _string_field(row, "access_type", "access"),
        "access_controlled": _bool_field(row, "access_controlled", "controlled_access"),
        "organism": _string_field(row, "organism", "species"),
        "organism_ontology_id": _string_field(row, "organism_ontology_id", "species_ontology_id"),
        "tissue": _string_field(row, "tissue", "organ"),
        "tissue_ontology_id": _string_field(row, "tissue_ontology_id", "organ_ontology_id"),
        "disease": _string_field(row, "disease", "condition"),
        "disease_ontology_id": _string_field(row, "disease_ontology_id", "condition_ontology_id"),
        "cancer_type": _string_field(row, "cancer_type", "tumor_type"),
        "tumor_site": _string_field(row, "tumor_site", "primary_site"),
        "sample_type": _string_field(row, "sample_type", "specimen_type"),
        "preservation": _string_field(row, "preservation", "preservation_method"),
        "development_stage": _string_field(row, "development_stage", "age_group"),
        "platform": platform,
        "technology": _string_field(row, "technology", "technology_name"),
        "assay": assay,
        "assay_ontology_id": _string_field(row, "assay_ontology_id"),
        "modalities": modalities,
        "has_spatial_coordinates": _bool_field(row, "has_spatial_coordinates", "spatial_coordinates"),
        "has_morphology_image": _bool_field(row, "has_morphology_image", "has_image", "image"),
        "has_segmentation": _bool_field(row, "has_segmentation", "segmentation"),
        "has_cell_boundaries": _bool_field(row, "has_cell_boundaries", "cell_boundaries"),
        "has_annotations": _bool_field(row, "has_annotations", "annotations"),
        "reference_genome": _string_field(row, "reference_genome", "genome"),
        "matrix_unit": _string_field(row, "matrix_unit", "expression_unit"),
        "coordinate_unit": _string_field(row, "coordinate_unit"),
        "donor_count": _int_field(row, "donor_count", "donors", "case_count", "cases"),
        "sample_count": _int_field(row, "sample_count", "samples"),
        "biospecimen_count": _int_field(row, "biospecimen_count", "biospecimens"),
        "cell_count": _int_field(row, "cell_count", "cells", "n_cells"),
        "spot_count": _int_field(row, "spot_count", "spots", "n_spots"),
        "feature_count": _int_field(row, "feature_count", "features", "genes", "n_features"),
        "citation": _string_field(row, "citation", "publication", "paper"),
        "publication_doi": _string_field(row, "publication_doi", "doi"),
        "pmid": _string_field(row, "pmid", "pubmed_id"),
        "release": _string_field(row, "release", "release_version"),
        "last_updated": _string_field(row, "last_updated", "updated_at"),
        "license_url": _string_field(row, "license_url", "license_evidence_url", "license_page"),
        "terms_url": _string_field(row, "terms_url", "terms_of_use_url", "redistribution_terms_url"),
        "controlled_access_repository": _string_field(row, "controlled_access_repository"),
        "notes": _string_field(row, "notes", "comment"),
        "priority": _string_field(row, "priority") or "medium",
        "curation": _curation(source_file),
    }
    return _compact(normalized)


def _normalize_sample_row(row: dict[str, Any], *, source_file: Path | None) -> dict[str, Any]:
    sample_id = _string_field(row, "sample_id", "biospecimen_id", "specimen_id", "id")
    dataset_id = _string_field(row, "dataset_id", "dataset")
    if not sample_id or not dataset_id:
        raise ValueError(f"sample row in {source_file} must include sample_id and dataset_id")
    normalized = {
        "sample_id": sample_id,
        "dataset_id": dataset_id,
        "donor_id": _string_field(row, "donor_id", "case_id", "subject_id"),
        "biospecimen_id": _string_field(row, "biospecimen_id", "specimen_id"),
        "section_id": _string_field(row, "section_id", "slide_id"),
        "organism": _string_field(row, "organism", "species"),
        "tissue": _string_field(row, "tissue", "organ"),
        "disease": _string_field(row, "disease", "condition"),
        "cancer_type": _string_field(row, "cancer_type", "tumor_type"),
        "tumor_site": _string_field(row, "tumor_site", "primary_site"),
        "sample_type": _string_field(row, "sample_type", "specimen_type"),
        "preservation": _string_field(row, "preservation", "preservation_method"),
        "sex": _string_field(row, "sex"),
        "age": _string_field(row, "age", "age_at_collection"),
        "development_stage": _string_field(row, "development_stage", "age_group"),
        "spatial_region": _string_field(row, "spatial_region", "region"),
        "notes": _string_field(row, "notes", "comment"),
        "curation": _curation(source_file),
    }
    return _compact(normalized)


def _normalize_asset_row(row: dict[str, Any], *, source_file: Path | None) -> dict[str, Any]:
    asset_id = _string_field(row, "asset_id", "file_id", "id")
    dataset_id = _string_field(row, "dataset_id", "dataset")
    if not asset_id or not dataset_id:
        raise ValueError(f"asset row in {source_file} must include asset_id and dataset_id")
    normalized = {
        "asset_id": asset_id,
        "dataset_id": dataset_id,
        "sample_id": _string_field(row, "sample_id", "biospecimen_id", "specimen_id"),
        "asset_type": _string_field(row, "asset_type", "file_type", "data_type") or "unknown",
        "asset_format": _string_field(row, "asset_format", "format", "file_format") or "unknown",
        "local_path": _string_field(row, "local_path", "path", "file_path"),
        "source_url": _string_field(row, "source_url", "url", "download_url"),
        "release_policy_override": _string_field(row, "release_policy_override"),
        "source_download_page": _string_field(row, "source_download_page", "download_page"),
        "checksum": _string_field(row, "checksum", "sha256", "md5"),
        "checksum_algorithm": _string_field(row, "checksum_algorithm") or _infer_checksum_algorithm(row),
        "bytes": _int_field(row, "bytes", "size_bytes"),
        "access_type": _string_field(row, "access_type", "access"),
        "access_controlled": _bool_field(row, "access_controlled", "controlled_access"),
        "license": _string_field(row, "license", "license_id"),
        "redistributable": _bool_field(row, "redistributable", "can_redistribute"),
        "license_url": _string_field(row, "license_url", "license_evidence_url", "license_page"),
        "terms_url": _string_field(row, "terms_url", "terms_of_use_url", "redistribution_terms_url"),
        "is_primary": _bool_field(row, "is_primary", "primary"),
        "notes": _string_field(row, "notes", "comment"),
        "curation": _curation(source_file),
    }
    return _compact(normalized)


def _validate_layered_catalog(
    collections: list[dict[str, Any]],
    datasets: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    assets: list[dict[str, Any]],
) -> None:
    errors = _layered_catalog_errors(collections, datasets, samples, assets)
    if errors:
        raise ValueError("\n".join(errors))


def _layered_catalog_errors(
    collections: Any,
    datasets: Any,
    samples: Any,
    assets: Any,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(collections, list):
        return ["collections must be a list"]
    if not isinstance(datasets, list):
        return ["datasets must be a list"]
    if not isinstance(samples, list):
        return ["samples must be a list"]
    if not isinstance(assets, list):
        return ["assets must be a list"]

    _require_fields(collections, COLLECTION_REQUIRED_FIELDS, "collection", "collection_id", errors)
    _require_fields(datasets, DATASET_REQUIRED_FIELDS, "dataset", "dataset_id", errors)
    _require_fields(samples, SAMPLE_REQUIRED_FIELDS, "sample", "sample_id", errors)
    _require_fields(assets, ASSET_REQUIRED_FIELDS, "asset", "asset_id", errors)

    collection_ids = _unique_values(collections, "collection_id", "collection", errors)
    dataset_ids = _unique_values(datasets, "dataset_id", "dataset", errors)
    _unique_composite(samples, ("dataset_id", "sample_id"), "sample", errors)
    _unique_composite(assets, ("dataset_id", "asset_id"), "asset", errors)

    for dataset in datasets:
        if dataset.get("collection_id") not in collection_ids:
            errors.append(
                f"dataset {dataset.get('dataset_id')!r} references unknown collection_id "
                f"{dataset.get('collection_id')!r}"
            )
    for sample in samples:
        if sample.get("dataset_id") not in dataset_ids:
            errors.append(
                f"sample {sample.get('sample_id')!r} references unknown dataset_id "
                f"{sample.get('dataset_id')!r}"
            )
    for asset in assets:
        if asset.get("dataset_id") not in dataset_ids:
            errors.append(
                f"asset {asset.get('asset_id')!r} references unknown dataset_id "
                f"{asset.get('dataset_id')!r}"
            )
        if not asset.get("source_url") and not asset.get("local_path") and not asset.get("checksum"):
            errors.append(
                f"asset {asset.get('asset_id')!r} should include source_url, local_path, or checksum"
            )
    sample_keys = {(str(sample.get("dataset_id")), str(sample.get("sample_id"))) for sample in samples}
    for asset in assets:
        sample_id = asset.get("sample_id")
        if sample_id and (str(asset.get("dataset_id")), str(sample_id)) not in sample_keys:
            errors.append(
                f"asset {asset.get('asset_id')!r} references unknown sample_id {sample_id!r} "
                f"within dataset {asset.get('dataset_id')!r}"
            )

    for dataset in datasets:
        domain = dataset.get("omics_domain")
        if domain and domain not in OMICS_DOMAINS:
            errors.append(f"dataset {dataset.get('dataset_id')!r} has invalid omics_domain {domain!r}")
        if not isinstance(dataset.get("modalities", []), list):
            errors.append(f"dataset {dataset.get('dataset_id')!r} modalities must be a list")
    for collection in collections:
        _validate_access_type(collection, "collection", collection.get("collection_id"), errors)
    for dataset in datasets:
        _validate_access_type(dataset, "dataset", dataset.get("dataset_id"), errors)
    for asset in assets:
        _validate_access_type(asset, "asset", asset.get("asset_id"), errors)
    return errors


def _layered_catalog_warnings(
    collections: list[dict[str, Any]],
    datasets: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    assets: list[dict[str, Any]],
) -> list[str]:
    warnings: list[str] = []
    assets_by_dataset: dict[str, int] = {}
    samples_by_dataset: dict[str, int] = {}
    for asset in assets:
        assets_by_dataset[str(asset.get("dataset_id"))] = assets_by_dataset.get(str(asset.get("dataset_id")), 0) + 1
    for sample in samples:
        samples_by_dataset[str(sample.get("dataset_id"))] = samples_by_dataset.get(str(sample.get("dataset_id")), 0) + 1
    for dataset in datasets:
        dataset_id = str(dataset.get("dataset_id"))
        if assets_by_dataset.get(dataset_id, 0) == 0:
            warnings.append(f"dataset {dataset_id!r} has no assets")
        if samples_by_dataset.get(dataset_id, 0) == 0:
            warnings.append(f"dataset {dataset_id!r} has no samples")
        if not dataset.get("license"):
            warnings.append(f"dataset {dataset_id!r} has no dataset-level license override")
        if dataset.get("omics_domain") == "spatial_omics" and not dataset.get("has_spatial_coordinates"):
            warnings.append(f"spatial dataset {dataset_id!r} does not declare has_spatial_coordinates=true")
    for collection in collections:
        if not collection.get("license") or collection.get("license") == "unknown":
            warnings.append(f"collection {collection.get('collection_id')!r} has unknown license")
    return warnings


def _layered_catalog_summary(
    collections: list[dict[str, Any]],
    datasets: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    assets: list[dict[str, Any]],
) -> dict[str, Any]:
    by_domain: dict[str, int] = {}
    by_collection: dict[str, int] = {}
    modalities: set[str] = set()
    asset_types: dict[str, int] = {}
    for dataset in datasets:
        domain = str(dataset.get("omics_domain", "unknown"))
        by_domain[domain] = by_domain.get(domain, 0) + 1
        collection_id = str(dataset.get("collection_id", "unknown"))
        by_collection[collection_id] = by_collection.get(collection_id, 0) + 1
        for modality in dataset.get("modalities", []):
            modalities.add(str(modality))
    for asset in assets:
        asset_type = str(asset.get("asset_type", "unknown"))
        asset_types[asset_type] = asset_types.get(asset_type, 0) + 1
    return {
        "collection_count": len(collections),
        "dataset_count": len(datasets),
        "sample_count": len(samples),
        "asset_count": len(assets),
        "by_omics_domain": dict(sorted(by_domain.items())),
        "by_collection": dict(sorted(by_collection.items())),
        "modalities": sorted(modalities),
        "asset_types": dict(sorted(asset_types.items())),
    }


def _primary_asset(assets: list[dict[str, Any]]) -> dict[str, Any]:
    if not assets:
        return {}
    for asset in assets:
        if str(asset.get("release_policy_override") or "").strip().lower() == "materialize":
            return asset
    for asset in assets:
        if asset.get("is_primary"):
            return asset
    return assets[0]


def _with_merge_provenance(row: dict[str, Any], input_path: Path) -> dict[str, Any]:
    item = json.loads(json.dumps(row))
    curation = item.get("curation")
    if not isinstance(curation, dict):
        curation = {}
    source_catalogs = curation.get("source_catalogs")
    if not isinstance(source_catalogs, list):
        source_catalogs = []
    if str(input_path) not in source_catalogs:
        source_catalogs.append(str(input_path))
    curation["source_catalog"] = curation.get("source_catalog") or str(input_path)
    curation["source_catalogs"] = source_catalogs
    item["curation"] = curation
    return item


def _merge_provenance(existing: dict[str, Any], input_path: Path) -> None:
    curation = existing.setdefault("curation", {})
    if not isinstance(curation, dict):
        curation = {}
        existing["curation"] = curation
    source_catalogs = curation.get("source_catalogs")
    if not isinstance(source_catalogs, list):
        source_catalogs = []
    if str(input_path) not in source_catalogs:
        source_catalogs.append(str(input_path))
    curation["source_catalogs"] = source_catalogs


def _without_merge_provenance(row: dict[str, Any]) -> dict[str, Any]:
    item = json.loads(json.dumps(row))
    curation = item.get("curation")
    if isinstance(curation, dict):
        curation.pop("source_catalog", None)
        curation.pop("source_catalogs", None)
        if not curation:
            item.pop("curation", None)
    return item


def _merge_key(row: dict[str, Any], key_fields: str | tuple[str, ...]) -> str:
    if isinstance(key_fields, str):
        return str(row.get(key_fields))
    return "::".join(str(row.get(field)) for field in key_fields)


def _record_differences(left: dict[str, Any], right: dict[str, Any]) -> dict[str, dict[str, Any]]:
    differences: dict[str, dict[str, Any]] = {}
    for key in sorted(set(left) | set(right)):
        if left.get(key) != right.get(key):
            differences[key] = {"kept": left.get(key), "conflict": right.get(key)}
    return differences


def _assembly_gate(
    validation: dict[str, Any],
    conflicts_data: dict[str, Any],
    warnings_data: dict[str, Any],
) -> dict[str, Any]:
    blocked_reasons: list[str] = []
    review_reasons: list[str] = []

    conflict_count = int(conflicts_data.get("conflict_count") or 0)
    error_count = int(validation.get("error_count") or 0)
    warnings = warnings_data.get("warnings", [])
    if not isinstance(warnings, list):
        warnings = []

    if conflict_count:
        blocked_reasons.append("merge_conflicts")
    if error_count:
        blocked_reasons.append("validation_errors")
    for error in validation.get("errors", []) if isinstance(validation.get("errors", []), list) else []:
        blocked_reasons.append(str(error))

    for warning in warnings:
        text = str(warning)
        if "unknown license" in text:
            review_reasons.append("unknown_license")
        elif "has no assets" in text:
            review_reasons.append("dataset_without_assets")
        elif "has no samples" in text:
            review_reasons.append("dataset_without_samples")
        elif "does not declare has_spatial_coordinates=true" in text:
            review_reasons.append("spatial_coordinates_not_declared")
        elif "no dataset-level license" in text:
            review_reasons.append("missing_dataset_license")
        else:
            review_reasons.append("validation_warning")

    if blocked_reasons:
        status = "blocked"
    elif review_reasons:
        status = "review_required"
    else:
        status = "ready"

    return {
        "status": status,
        "blocked_reasons": sorted(set(blocked_reasons)),
        "review_reasons": sorted(set(review_reasons)),
        "conflict_count": conflict_count,
        "error_count": error_count,
        "warning_count": len(warnings),
    }


def _monthly_registry_records(root: Path, month: str) -> dict[str, dict[str, Any]]:
    registry_path = _registry_path(root)
    if not registry_path.exists():
        return {}
    registry = _load_registry(root)
    records: dict[str, dict[str, Any]] = {}
    for record in registry.get("datasets", []):
        if record.get("last_seen_month") == month and record.get("dataset_id"):
            records[str(record["dataset_id"])] = record
    return records


def _release_candidate_dataset(source: dict[str, Any], record: dict[str, Any] | None = None) -> dict[str, Any]:
    redistributable = source.get("redistributable")
    source_format = str(source.get("source_format", "")).lower()
    release_policy_override = str(source.get("release_policy_override") or "").strip().lower()
    if release_policy_override in {"materialize", "recipe_only", "blocked"}:
        release_policy = release_policy_override
    else:
        release_policy = (
            "materialize"
            if redistributable is True and (source.get("local_path") or source.get("source_url")) and source_format == "h5ad"
            else "recipe_only"
        )
    metadata = {key: source[key] for key in SOURCE_METADATA_KEYS if key in source}
    dataset = {
        "dataset_id": source["dataset_id"],
        "title": source.get("title") or source["dataset_id"],
        "status": "candidate",
        "release_policy": release_policy,
        "source": {
            key: source.get(key)
            for key in (
                "source_type",
                "source_provider",
                "source_format",
                "local_path",
                "source_url",
                "release_policy_override",
                "source_landing_page",
                "source_download_page",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "accession",
                "terms_url",
            )
            if source.get(key) not in (None, "", [])
        },
        "license": {
            "id": source.get("license", "unknown"),
            "redistributable": redistributable,
            "evidence": _license_evidence(source),
        },
        "metadata": metadata,
        "artifacts": {},
        "pipeline": {},
        "qc": {},
        "errors": [],
    }
    if record:
        dataset["status"] = _release_status(record)
        dataset["release_policy"] = record.get("release_policy") or dataset["release_policy"]
        dataset["source"] = record.get("source", dataset["source"])
        dataset["license"] = record.get("license", dataset["license"])
        dataset["metadata"] = record.get("metadata", dataset["metadata"])
        dataset["artifacts"] = record.get("artifacts", {})
        dataset["pipeline"] = record.get("pipeline", {})
        dataset["qc"] = record.get("qc", {})
        dataset["errors"] = record.get("errors", [])
    return dataset


def _copy_candidate_artifacts(root: Path, candidate_dir: Path, paths: list[Path]) -> list[Path]:
    artifacts_dir = candidate_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    seen_names: set[str] = set()
    for path in paths:
        if not path.exists() or not path.is_file():
            continue
        name = path.name
        if name in seen_names:
            name = _safe_filename(str(path.relative_to(root))).replace("/", "_")
        seen_names.add(name)
        destination = artifacts_dir / name
        shutil.copy2(path, destination)
        copied.append(destination)
    return copied


def _copy_release_dataset_artifacts(
    root: Path,
    release_dir: Path,
    datasets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    copied_datasets: list[dict[str, Any]] = []
    for dataset in datasets:
        copied = json.loads(json.dumps(dataset))
        artifacts = copied.get("artifacts")
        if not isinstance(artifacts, dict):
            copied["artifacts"] = {}
            copied_datasets.append(copied)
            continue
        canonical_dir = artifacts.get("canonical_dir")
        if canonical_dir:
            source_dir = root / str(canonical_dir)
            if source_dir.exists() and source_dir.is_dir():
                dataset_dir = release_dir / "data" / _safe_filename(str(copied["dataset_id"])) / "canonical"
                if dataset_dir.exists():
                    shutil.rmtree(dataset_dir)
                shutil.copytree(source_dir, dataset_dir)
                artifacts["release_canonical_dir"] = str(dataset_dir.relative_to(root))
                release_manifest = dataset_dir / "manifest.json"
                if release_manifest.exists():
                    artifacts["release_manifest"] = str(release_manifest.relative_to(root))
        for key in ("qc", "raw_metadata"):
            artifact = artifacts.get(key)
            if not artifact:
                continue
            source_path = root / str(artifact)
            if not source_path.exists() or not source_path.is_file():
                continue
            destination = release_dir / "data" / _safe_filename(str(copied["dataset_id"])) / source_path.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, destination)
            artifacts[f"release_{key}"] = str(destination.relative_to(root))
        copied_datasets.append(copied)
    return copied_datasets


def _copy_release_candidate_files(candidate_dir: Path, release_dir: Path) -> list[Path]:
    copied: list[Path] = []
    for filename in ("candidate_notes.md", "license_report.md"):
        source = candidate_dir / filename
        if source.exists() and source.is_file():
            destination = release_dir / filename
            shutil.copy2(source, destination)
            copied.append(destination)
    source_artifacts = candidate_dir / "artifacts"
    if source_artifacts.exists() and source_artifacts.is_dir():
        destination_artifacts = release_dir / "artifacts"
        destination_artifacts.mkdir(parents=True, exist_ok=True)
        for source in source_artifacts.iterdir():
            if source.is_file():
                destination = destination_artifacts / source.name
                shutil.copy2(source, destination)
                copied.append(destination)
    return copied


def _sanitize_public_release_paths(collection: dict[str, Any]) -> None:
    for dataset in collection.get("datasets", []):
        if not isinstance(dataset, dict):
            continue
        source = dataset.get("source")
        if isinstance(source, dict) and "local_path" in source:
            local_path = source.pop("local_path", None)
            if local_path not in (None, "", []):
                source["local_path_redacted"] = True
    for asset in collection.get("assets", []):
        if not isinstance(asset, dict):
            continue
        if "local_path" in asset:
            local_path = asset.pop("local_path", None)
            if local_path not in (None, "", []):
                asset["local_path_redacted"] = True


def _sanitize_public_release_artifact_files(paths: list[Path]) -> None:
    for path in paths:
        if not path.exists() or not path.is_file() or path.suffix.lower() != ".json":
            continue
        try:
            data = _read_json(path)
        except Exception:
            continue
        redacted = _redact_local_paths(data)
        if redacted != data:
            _write_json(path, redacted)


def _redact_local_paths(value: Any) -> Any:
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            if key == "local_path":
                if item not in (None, "", []):
                    redacted["local_path_redacted"] = True
                continue
            redacted[key] = _redact_local_paths(item)
        return redacted
    if isinstance(value, list):
        return [_redact_local_paths(item) for item in value]
    return value


def _release_reproducibility_recipe(root: Path, release_dir: Path, collection: dict[str, Any]) -> dict[str, Any]:
    version = str(collection.get("collection_version") or collection.get("version") or release_dir.name)
    month = str(collection.get("month") or "")
    candidate_artifacts = _release_artifact_inventory(root, release_dir / "artifacts")
    release_tables = [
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
    ]
    return {
        "schema_version": "bioframe.public_collection_reproducibility_recipe.v1",
        "created_at": _utc_now(),
        "datasetops_version": DATASETOPS_VERSION,
        "release_version": version,
        "month": month,
        "collection": str((release_dir / "collection.json").relative_to(root)),
        "release_summary": str((release_dir / "release_summary.json").relative_to(root)),
        "release_tables": [
            _artifact_inventory_item(root, release_dir / name)
            for name in release_tables
            if (release_dir / name).exists()
        ],
        "provenance_artifacts": candidate_artifacts,
        "source_inputs": {
            "layered_catalog": collection.get("layered_catalog"),
            "source_catalog": collection.get("source_catalog"),
            "assembly_report": collection.get("assembly_report"),
            "promoted_from": collection.get("promoted_from"),
        },
        "release_requirements": {
            "materialized_count": collection.get("summary", {}).get("materialized_count"),
            "recipe_only_count": collection.get("summary", {}).get("recipe_only_count"),
            "spatial_materialized_count": collection.get("summary", {}).get("spatial_materialized_count"),
            "local_paths_redacted": True,
        },
        "artifact_publication_boundary": {
            "public_release_dir": str(release_dir.relative_to(root)),
            "public_artifacts": [
                "collection.json",
                "release_summary.json",
                "materialization_plan.json",
                "materialization_plan.md",
                "reproducibility_recipe.json",
                "reproducibility_recipe.md",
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
                "checksums.json",
                "bundle_manifest.json",
                "CITATION.cff",
                "README.md",
            ],
            "private_or_local_run_artifacts": [
                "run/*.tsv",
                "run/downloads/*",
                "raw curator exports containing local_path",
            ],
            "policy": "Publish release_dir artifacts and sanitized run JSON; keep source-intermediate TSVs local unless separately redacted and approved.",
        },
        "rerun_commands": [
            (
                "PYTHONPATH=src python -m bioframe.cli datasets-run-curated-assets-config "
                "<monthly_config.json>"
            ),
            (
                "PYTHONPATH=src python -m bioframe.cli datasets-verify-release-bundle "
                f"<datasetops_root> --version {version}"
            ),
            (
                "PYTHONPATH=src python -m bioframe.cli datasets-audit-release "
                f"<datasetops_root> --version {version} --min-materialized 1 --require-recipe"
            ),
        ],
        "notes": [
            "Public release metadata redacts local staging paths.",
            "Use source URLs/pages, checksums, bytes, and release-local canonical paths for reproducible access.",
            "Candidate provenance artifacts are included for auditability after local_path redaction.",
        ],
    }


def _release_reproducibility_markdown(recipe: dict[str, Any]) -> str:
    lines = [
        f"# Reproducibility Recipe {recipe.get('release_version')}",
        "",
        f"- Schema: `{recipe.get('schema_version')}`",
        f"- Month: `{recipe.get('month')}`",
        f"- DatasetOps version: `{recipe.get('datasetops_version')}`",
        f"- Collection: `{recipe.get('collection')}`",
        "",
        "## Release Tables",
        "",
    ]
    for item in recipe.get("release_tables", []):
        lines.append(f"- `{item.get('path')}` (`sha256={item.get('sha256')}`)")
    lines.extend(["", "## Provenance Artifacts", ""])
    artifacts = recipe.get("provenance_artifacts", [])
    if artifacts:
        for item in artifacts:
            lines.append(f"- `{item.get('path')}` (`sha256={item.get('sha256')}`)")
    else:
        lines.append("None recorded.")
    boundary = recipe.get("artifact_publication_boundary", {})
    if isinstance(boundary, dict) and boundary:
        lines.extend(["", "## Publication Boundary", ""])
        lines.append(f"- Public release directory: `{boundary.get('public_release_dir')}`")
        lines.append(f"- Policy: {boundary.get('policy')}")
        if boundary.get("private_or_local_run_artifacts"):
            lines.append("- Private/local run artifacts:")
            for item in boundary.get("private_or_local_run_artifacts", []):
                lines.append(f"  - `{item}`")
    lines.extend(["", "## Rerun Commands", ""])
    for command in recipe.get("rerun_commands", []):
        lines.append(f"```bash\n{command}\n```")
    lines.extend(["", "## Notes", ""])
    for note in recipe.get("notes", []):
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def _release_artifact_inventory(root: Path, directory: Path) -> list[dict[str, Any]]:
    if not directory.exists() or not directory.is_dir():
        return []
    return [
        _artifact_inventory_item(root, path)
        for path in sorted(item for item in directory.rglob("*") if item.is_file())
    ]


def _artifact_inventory_item(root: Path, path: Path) -> dict[str, Any]:
    return {
        "path": str(path.relative_to(root)),
        "bytes": path.stat().st_size,
        "sha256": _sha256_file(path),
    }


def _release_candidate_notes(collection: dict[str, Any]) -> str:
    gate = collection.get("gate", {})
    summary = collection.get("summary", {})
    lines = [
        f"# BioFrame Release Candidate {collection.get('collection_version')}",
        "",
        f"- Month: `{collection.get('month')}`",
        f"- Candidate status: `{collection.get('candidate_status')}`",
        f"- Dataset count: `{summary.get('dataset_count', 0)}`",
        f"- Gate conflict count: `{gate.get('conflict_count', 0)}`",
        f"- Gate warning count: `{gate.get('warning_count', 0)}`",
        "",
        "## Review Reasons",
        "",
    ]
    review_reasons = gate.get("review_reasons", [])
    if review_reasons:
        lines.extend(f"- `{reason}`" for reason in review_reasons)
    else:
        lines.append("None.")
    lines.extend(["", "## Blocked Reasons", ""])
    blocked_reasons = gate.get("blocked_reasons", [])
    if blocked_reasons:
        lines.extend(f"- `{reason}`" for reason in blocked_reasons)
    else:
        lines.append("None.")
    lines.extend(["", "## Datasets", ""])
    for dataset in collection.get("datasets", []):
        lines.append(
            f"- `{dataset.get('dataset_id')}`: {dataset.get('title')} "
            f"({dataset.get('release_policy')})"
        )
    lines.append("")
    return "\n".join(lines)


def _apply_review_overrides(gate: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    allowed = set(override.get("allowed_review_reasons", []))
    review_reasons = [reason for reason in gate.get("review_reasons", []) if reason not in allowed]
    blocked_reasons = list(gate.get("blocked_reasons", []))
    if blocked_reasons:
        status = "blocked"
    elif review_reasons:
        status = "review_required"
    else:
        status = "ready"
    return {
        **gate,
        "status": status,
        "review_reasons": sorted(set(review_reasons)),
        "allowed_review_reasons": sorted(allowed),
        "blocked_reasons": sorted(set(blocked_reasons)),
    }


def _license_evidence(source: dict[str, Any]) -> dict[str, Any]:
    evidence = {
        "license_url": source.get("license_url"),
        "terms_url": source.get("terms_url"),
        "source_landing_page": source.get("source_landing_page"),
        "source_download_page": source.get("source_download_page"),
        "citation": source.get("citation"),
        "publication_doi": source.get("publication_doi"),
        "pmid": source.get("pmid"),
    }
    return {key: value for key, value in evidence.items() if value not in (None, "", [])}


def _has_license_evidence(
    license_info: dict[str, Any],
    source: dict[str, Any],
    metadata: dict[str, Any],
) -> bool:
    evidence = license_info.get("evidence")
    if isinstance(evidence, dict) and any(value not in (None, "", []) for value in evidence.values()):
        return True
    for key in (
        "license_url",
        "terms_url",
        "source_landing_page",
        "source_download_page",
        "citation",
        "publication_doi",
        "pmid",
    ):
        if source.get(key) or metadata.get(key):
            return True
    return False


def _archive_source(source: dict[str, Any], raw_dir: Path, *, max_download_bytes: int | None) -> Path:
    local_path = source.get("local_path")
    if local_path:
        source_path = Path(str(local_path)).expanduser()
        if not source_path.exists():
            raise FileNotFoundError(f"source file does not exist: {source_path}")
        destination = raw_dir / source_path.name
        if source_path.resolve() != destination.resolve():
            shutil.copy2(source_path, destination)
        return destination

    source_url = str(source.get("source_url") or "").strip()
    if not source_url:
        raise ValueError("missing local_path or source_url for materializable source")
    destination = raw_dir / _source_url_filename(source_url)
    _download_source_url(source_url, destination, max_download_bytes=max_download_bytes)
    return destination


def _source_url_filename(source_url: str) -> str:
    parsed = urllib.parse.urlparse(source_url)
    name = Path(urllib.parse.unquote(parsed.path)).name
    if not name:
        name = "source"
    return _safe_filename(name)


def _download_source_url(source_url: str, destination: Path, *, max_download_bytes: int | None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(source_url, timeout=60) as response:
        content_length = response.headers.get("Content-Length")
        if content_length and max_download_bytes is not None and int(content_length) > max_download_bytes:
            raise ValueError(
                f"source exceeds max_download_bytes before download: {content_length} > {max_download_bytes}"
            )
        bytes_written = 0
        with destination.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                bytes_written += len(chunk)
                if max_download_bytes is not None and bytes_written > max_download_bytes:
                    destination.unlink(missing_ok=True)
                    raise ValueError(
                        f"source exceeds max_download_bytes during download: {bytes_written} > {max_download_bytes}"
                    )
                handle.write(chunk)


def _verify_source_integrity(source: dict[str, Any], path: Path, sha256: str) -> None:
    expected_bytes = source.get("bytes")
    if expected_bytes is not None and int(expected_bytes) != path.stat().st_size:
        raise ValueError(f"source byte size mismatch: expected {expected_bytes}, observed {path.stat().st_size}")

    expected_checksum = source.get("checksum")
    if not expected_checksum:
        return
    algorithm = str(source.get("checksum_algorithm") or "").lower()
    if not algorithm:
        algorithm = "sha256" if len(str(expected_checksum)) == 64 else "md5"
    if algorithm == "sha256":
        observed = sha256
    elif algorithm == "md5":
        observed = _hash_file(path, "md5")
    else:
        raise ValueError(f"unsupported checksum algorithm: {algorithm}")
    if observed.lower() != str(expected_checksum).lower():
        raise ValueError(f"source checksum mismatch for {algorithm}: expected {expected_checksum}, observed {observed}")


def _infer_checksum_algorithm(row: dict[str, Any]) -> str | None:
    if _string_field(row, "sha256"):
        return "sha256"
    if _string_field(row, "md5"):
        return "md5"
    return None


def _curation(source_file: Path | None) -> dict[str, Any]:
    return {
        "curated_from": str(source_file) if source_file else None,
        "normalized_at": _utc_now(),
    }


def _compact(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if value not in (None, "", [])}


def _unique_values(
    records: list[dict[str, Any]],
    key: str,
    label: str,
    errors: list[str],
) -> set[str]:
    seen: set[str] = set()
    for record in records:
        value = str(record.get(key))
        if value in seen:
            errors.append(f"duplicate {label} {key}: {value!r}")
        seen.add(value)
    return seen


def _require_fields(
    records: list[dict[str, Any]],
    required: set[str],
    label: str,
    id_key: str,
    errors: list[str],
) -> None:
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            errors.append(f"{label} record {index} must be an object")
            continue
        missing = [key for key in sorted(required) if record.get(key) in (None, "", [])]
        if missing:
            errors.append(
                f"{label} {record.get(id_key, index)!r} missing required fields: {missing}"
            )


def _validate_access_type(
    record: dict[str, Any],
    label: str,
    record_id: Any,
    errors: list[str],
) -> None:
    access_type = record.get("access_type")
    if access_type and access_type not in ACCESS_TYPES:
        errors.append(f"{label} {record_id!r} has invalid access_type {access_type!r}")


def _unique_composite(
    records: list[dict[str, Any]],
    keys: tuple[str, ...],
    label: str,
    errors: list[str],
) -> None:
    seen: set[tuple[str, ...]] = set()
    for record in records:
        value = tuple(str(record.get(key)) for key in keys)
        if value in seen:
            errors.append(f"duplicate {label} key: {value!r}")
        seen.add(value)


def _normalize_source_row(row: dict[str, Any], *, source_file: Path) -> dict[str, Any]:
    dataset_id = _string_field(row, "dataset_id", "id", "dataset", "collection_id")
    if not dataset_id:
        raise ValueError(f"source row in {source_file} is missing dataset_id")

    modalities = _list_field(row, "modalities", "modality", "data_modalities")
    assay = _string_field(row, "assay", "assay_type", "technology")
    platform = _string_field(row, "platform", "platform_name", "instrument")
    omics_domain = _normalize_omics_domain(
        _string_field(row, "omics_domain", "domain", "dataset_domain"),
        modalities=modalities,
        assay=assay,
        platform=platform,
    )

    normalized = {
        "dataset_id": dataset_id,
        "title": _string_field(row, "title", "name", "dataset_title") or dataset_id,
        "source_type": _string_field(row, "source_type", "source", "repository") or "curated",
        "source_provider": _string_field(row, "source_provider", "provider", "portal"),
        "source_format": _string_field(row, "source_format", "format", "file_format") or "unknown",
        "local_path": _string_field(row, "local_path", "path", "file_path"),
        "source_url": _string_field(row, "source_url", "url", "download_url", "landing_url"),
        "checksum": _string_field(row, "checksum", "sha256", "md5"),
        "checksum_algorithm": _string_field(row, "checksum_algorithm") or _infer_checksum_algorithm(row),
        "bytes": _int_field(row, "bytes", "size_bytes"),
        "accession": _string_field(row, "accession", "accession_id", "study_id"),
        "license": _string_field(row, "license", "license_id") or "unknown",
        "redistributable": _bool_field(row, "redistributable", "can_redistribute"),
        "omics_domain": omics_domain,
        "collection_name": _string_field(row, "collection_name", "collection", "atlas"),
        "study_name": _string_field(row, "study_name", "study", "project"),
        "study_design": _string_field(row, "study_design"),
        "data_level": _string_field(row, "data_level", "processing_level"),
        "access_type": _string_field(row, "access_type", "access"),
        "access_controlled": _bool_field(row, "access_controlled", "controlled_access"),
        "organism": _string_field(row, "organism", "species"),
        "organism_ontology_id": _string_field(row, "organism_ontology_id", "species_ontology_id"),
        "tissue": _string_field(row, "tissue", "organ"),
        "tissue_ontology_id": _string_field(row, "tissue_ontology_id", "organ_ontology_id"),
        "disease": _string_field(row, "disease", "condition"),
        "disease_ontology_id": _string_field(row, "disease_ontology_id", "condition_ontology_id"),
        "cancer_type": _string_field(row, "cancer_type", "tumor_type"),
        "tumor_site": _string_field(row, "tumor_site", "primary_site"),
        "sample_type": _string_field(row, "sample_type", "specimen_type"),
        "preservation": _string_field(row, "preservation", "preservation_method"),
        "development_stage": _string_field(row, "development_stage", "age_group"),
        "donor_count": _int_field(row, "donor_count", "donors", "case_count", "cases"),
        "sample_count": _int_field(row, "sample_count", "samples"),
        "biospecimen_count": _int_field(row, "biospecimen_count", "biospecimens"),
        "cell_count": _int_field(row, "cell_count", "cells", "n_cells"),
        "spot_count": _int_field(row, "spot_count", "spots", "n_spots"),
        "feature_count": _int_field(row, "feature_count", "features", "genes", "n_features"),
        "platform": platform,
        "technology": _string_field(row, "technology", "technology_name"),
        "assay": assay,
        "assay_ontology_id": _string_field(row, "assay_ontology_id"),
        "modalities": modalities,
        "has_spatial_coordinates": _bool_field(row, "has_spatial_coordinates", "spatial_coordinates"),
        "has_morphology_image": _bool_field(row, "has_morphology_image", "has_image", "image"),
        "has_segmentation": _bool_field(row, "has_segmentation", "segmentation"),
        "has_cell_boundaries": _bool_field(row, "has_cell_boundaries", "cell_boundaries"),
        "has_annotations": _bool_field(row, "has_annotations", "annotations"),
        "reference_genome": _string_field(row, "reference_genome", "genome"),
        "matrix_unit": _string_field(row, "matrix_unit", "expression_unit"),
        "coordinate_unit": _string_field(row, "coordinate_unit"),
        "citation": _string_field(row, "citation", "publication", "paper"),
        "publication_doi": _string_field(row, "publication_doi", "doi"),
        "pmid": _string_field(row, "pmid", "pubmed_id"),
        "release": _string_field(row, "release", "release_version"),
        "last_updated": _string_field(row, "last_updated", "updated_at"),
        "license_url": _string_field(row, "license_url", "license_evidence_url", "license_page"),
        "terms_url": _string_field(row, "terms_url", "terms_of_use_url", "redistribution_terms_url"),
        "source_landing_page": _string_field(row, "source_landing_page", "landing_page"),
        "source_download_page": _string_field(row, "source_download_page", "download_page"),
        "controlled_access_repository": _string_field(row, "controlled_access_repository"),
        "notes": _string_field(row, "notes", "comment"),
        "priority": _string_field(row, "priority") or "medium",
        "curation": _curation(source_file),
    }
    return _compact(normalized)


def _string_field(row: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _list_field(row: dict[str, Any], *keys: str) -> list[str]:
    for key in keys:
        value = row.get(key)
        if value is None or value == "":
            continue
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        text = str(value).strip()
        if not text:
            continue
        for separator in ("|", ";", ","):
            if separator in text:
                return [item.strip() for item in text.split(separator) if item.strip()]
        return [text]
    return []


def _bool_field(row: dict[str, Any], *keys: str) -> bool | None:
    for key in keys:
        value = row.get(key)
        if value is None or value == "":
            continue
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"true", "yes", "y", "1"}:
            return True
        if text in {"false", "no", "n", "0"}:
            return False
    return None


def _int_field(row: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = row.get(key)
        if value is None or value == "":
            continue
        try:
            return int(str(value).strip().replace(",", ""))
        except ValueError:
            return None
    return None


def _normalize_omics_domain(
    value: str | None,
    *,
    modalities: list[str],
    assay: str | None,
    platform: str | None,
) -> str:
    if value:
        normalized = value.strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "spatial": "spatial_omics",
            "spatial_multiomics": "spatial_omics",
            "spatial_multi_omics": "spatial_omics",
            "spatial_omics": "spatial_omics",
            "single_cell": "single_cell_omics",
            "single_cell_multiomics": "single_cell_omics",
            "single_cell_multi_omics": "single_cell_omics",
            "single_cell_omics": "single_cell_omics",
            "singlecell": "single_cell_omics",
            "sc": "single_cell_omics",
            "bulk": "bulk_omics",
            "bulk_omics": "bulk_omics",
            "metadata": "metadata",
        }
        if normalized in aliases:
            return aliases[normalized]
        if normalized in OMICS_DOMAINS:
            return normalized
        raise ValueError(f"unknown omics_domain: {value}")

    haystack = " ".join([platform or "", assay or "", " ".join(modalities)]).lower()
    spatial_terms = (
        "spatial",
        "visium",
        "xenium",
        "cosmx",
        "geomx",
        "merfish",
        "seqfish",
        "slide-seq",
        "slideseq",
        "stereo-seq",
        "stereoseq",
        "imc",
        "mibi",
    )
    if any(term in haystack for term in spatial_terms):
        return "spatial_omics"
    bulk_terms = ("bulk", "rna-seq", "rnaseq", "dna-seq", "dnaseq", "wes", "wgs")
    if any(term in haystack for term in bulk_terms):
        return "bulk_omics"
    metadata_terms = ("metadata", "biospecimen", "demographics", "diagnosis", "therapy", "followup")
    if any(term in haystack for term in metadata_terms):
        return "metadata"
    return "single_cell_omics"


def _source_catalog_summary(sources: list[dict[str, Any]]) -> dict[str, Any]:
    by_domain: dict[str, int] = {}
    modalities: set[str] = set()
    platforms: set[str] = set()
    for source in sources:
        domain = str(source.get("omics_domain", "unknown"))
        by_domain[domain] = by_domain.get(domain, 0) + 1
        for modality in source.get("modalities", []):
            modalities.add(str(modality))
        if source.get("platform"):
            platforms.add(str(source["platform"]))
    return {
        "source_count": len(sources),
        "by_omics_domain": dict(sorted(by_domain.items())),
        "modalities": sorted(modalities),
        "platforms": sorted(platforms),
    }


def _source_metadata(source: dict[str, Any]) -> dict[str, Any]:
    metadata = {key: source[key] for key in SOURCE_METADATA_KEYS if key in source}
    metadata.setdefault(
        "omics_domain",
        _normalize_omics_domain(
            None,
            modalities=_list_field(source, "modalities", "modality", "data_modalities"),
            assay=source.get("assay"),
            platform=source.get("platform"),
        ),
    )
    if "modalities" in metadata and not isinstance(metadata["modalities"], list):
        metadata["modalities"] = _list_field(source, "modalities", "modality", "data_modalities")
    return metadata


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _month_created_at(month: str) -> str:
    return f"{month}-01T00:00:00Z"


def _assert_month(month: str) -> None:
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError as exc:
        raise ValueError("month must use YYYY-MM format") from exc


def _is_redistributable(license_info: dict[str, Any]) -> bool:
    explicit = license_info.get("redistributable")
    if explicit is not None:
        return bool(explicit)
    license_id = license_info.get("id")
    if license_id is None:
        return False
    return str(license_id).strip().lower() in REDISTRIBUTABLE_LICENSES


def _sha256_file(path: Path) -> str:
    return _hash_file(path, "sha256")


def _hash_file(path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record_error(record: dict[str, Any], stage: str, message: str) -> None:
    record.setdefault("errors", []).append(
        {
            "stage": stage,
            "message": message,
            "created_at": _utc_now(),
        }
    )


def _qc_summary(manifest: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    spatial_point_artifact_count = sum(
        1
        for artifact in manifest.get("analysis_artifacts", [])
        if isinstance(artifact, dict) and artifact.get("artifact_type") == "spatial_points"
    )
    coordinate_view_source_map_count = sum(
        1
        for source_map in manifest.get("source_maps", [])
        if isinstance(source_map, dict) and source_map.get("bioframe_object_type") == "coordinate_view"
    )
    return {
        "dataset_id": record["dataset_id"],
        "validated_at": _utc_now(),
        "manifest_dataset_version": manifest.get("dataset_version"),
        "layout_count": len(manifest.get("physical_layouts", [])),
        "source_map_count": len(manifest.get("source_maps", [])),
        "foreign_payload_count": len(manifest.get("foreign_payloads", [])),
        "analysis_artifact_count": len(manifest.get("analysis_artifacts", [])),
        "spatial_point_artifact_count": spatial_point_artifact_count,
        "coordinate_view_source_map_count": coordinate_view_source_map_count,
        "has_spatial_points": spatial_point_artifact_count > 0 or coordinate_view_source_map_count > 0,
        "quality_gate_count": len(manifest.get("quality_gates", [])),
        "release_policy": record.get("release_policy"),
        "license": record.get("license", {}),
    }


def _release_status(record: dict[str, Any]) -> str:
    if record.get("errors"):
        return "released_with_warnings"
    if record.get("release_policy") == "recipe_only":
        return "recipe_only"
    if record.get("pipeline", {}).get("validated_at"):
        return "released"
    return "not_validated"


def _release_summary(datasets: list[dict[str, Any]]) -> dict[str, Any]:
    by_policy: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_domain: dict[str, int] = {}
    modalities: set[str] = set()
    platforms: set[str] = set()
    tissues: set[str] = set()
    spatial_materialized_count = 0
    materialized_with_qc_count = 0
    for dataset in datasets:
        policy = str(dataset.get("release_policy", "unknown"))
        status = str(dataset.get("status", "unknown"))
        by_policy[policy] = by_policy.get(policy, 0) + 1
        by_status[status] = by_status.get(status, 0) + 1
        if policy == "materialize" and dataset.get("artifacts", {}).get("qc"):
            materialized_with_qc_count += 1
        if _dataset_has_spatial_materialization(dataset):
            spatial_materialized_count += 1
        metadata = dataset.get("metadata", {})
        domain = str(metadata.get("omics_domain", "unknown"))
        by_domain[domain] = by_domain.get(domain, 0) + 1
        for modality in metadata.get("modalities", []):
            modalities.add(str(modality))
        if metadata.get("platform"):
            platforms.add(str(metadata["platform"]))
        if metadata.get("tissue"):
            tissues.add(str(metadata["tissue"]))
    return {
        "dataset_count": len(datasets),
        "materialized_count": by_policy.get("materialize", 0),
        "recipe_only_count": by_policy.get("recipe_only", 0),
        "by_release_policy": by_policy,
        "by_status": by_status,
        "by_omics_domain": dict(sorted(by_domain.items())),
        "modalities": sorted(modalities),
        "platform_count": len(platforms),
        "tissue_count": len(tissues),
        "materialized_with_qc_count": materialized_with_qc_count,
        "spatial_materialized_count": spatial_materialized_count,
        "platforms": sorted(platforms),
        "tissues": sorted(tissues),
    }


def _release_summary_artifact(collection: dict[str, Any]) -> dict[str, Any]:
    datasets = collection.get("datasets", [])
    if not isinstance(datasets, list):
        datasets = []

    by_provider: dict[str, int] = {}
    by_license: dict[str, int] = {}
    by_policy: dict[str, int] = {}
    by_domain: dict[str, int] = {}
    by_access_type: dict[str, int] = {}
    materialized_bytes = 0
    recipe_source_count = 0
    redistributable_count = 0
    license_evidence_count = 0
    dataset_summaries: list[dict[str, Any]] = []

    for dataset in datasets:
        source = dataset.get("source") if isinstance(dataset.get("source"), dict) else {}
        metadata = dataset.get("metadata") if isinstance(dataset.get("metadata"), dict) else {}
        license_info = dataset.get("license") if isinstance(dataset.get("license"), dict) else {}
        artifacts = dataset.get("artifacts") if isinstance(dataset.get("artifacts"), dict) else {}
        policy = str(dataset.get("release_policy") or "unknown")
        provider = str(source.get("source_provider") or source.get("source_type") or "unknown")
        license_id = str(license_info.get("id") or "unknown")
        domain = str(metadata.get("omics_domain") or "unknown")
        access_type = str(metadata.get("access_type") or "unknown")

        by_policy[policy] = by_policy.get(policy, 0) + 1
        by_provider[provider] = by_provider.get(provider, 0) + 1
        by_license[license_id] = by_license.get(license_id, 0) + 1
        by_domain[domain] = by_domain.get(domain, 0) + 1
        by_access_type[access_type] = by_access_type.get(access_type, 0) + 1
        if license_info.get("redistributable") is True:
            redistributable_count += 1
        if _has_license_evidence(license_info, source, metadata):
            license_evidence_count += 1
        if policy == "materialize":
            materialized_bytes += int(artifacts.get("source_bytes") or source.get("bytes") or 0)
        elif source.get("source_url") or source.get("source_download_page") or metadata.get("source_landing_page"):
            recipe_source_count += 1

        dataset_summaries.append(
            _compact(
                {
                    "dataset_id": dataset.get("dataset_id"),
                    "title": dataset.get("title"),
                    "release_policy": policy,
                    "status": dataset.get("status"),
                    "provider": provider,
                    "omics_domain": domain,
                    "modalities": metadata.get("modalities"),
                    "license": license_id,
                    "redistributable": license_info.get("redistributable"),
                    "source_url": source.get("source_url"),
                    "source_download_page": source.get("source_download_page"),
                    "release_manifest": artifacts.get("release_manifest"),
                    "release_canonical_dir": artifacts.get("release_canonical_dir"),
                    "source_bytes": artifacts.get("source_bytes") or source.get("bytes"),
                }
            )
        )

    return {
        "datasetops_version": DATASETOPS_VERSION,
        "collection_id": collection.get("collection_id"),
        "collection_version": collection.get("collection_version") or collection.get("version"),
        "month": collection.get("month"),
        "release_status": collection.get("release_status"),
        "released_at": collection.get("released_at") or collection.get("created_at"),
        "summary": collection.get("summary") or _release_summary(datasets),
        "counts": {
            "datasets": len(datasets),
            "materialized": by_policy.get("materialize", 0),
            "recipe_only": by_policy.get("recipe_only", 0),
            "redistributable": redistributable_count,
            "with_license_evidence": license_evidence_count,
            "recipe_with_source": recipe_source_count,
        },
        "bytes": {
            "materialized_source_bytes": materialized_bytes,
        },
        "by_provider": dict(sorted(by_provider.items())),
        "by_license": dict(sorted(by_license.items())),
        "by_release_policy": dict(sorted(by_policy.items())),
        "by_omics_domain": dict(sorted(by_domain.items())),
        "by_access_type": dict(sorted(by_access_type.items())),
        "datasets": dataset_summaries,
    }


def _dataset_has_spatial_materialization(dataset: dict[str, Any]) -> bool:
    if dataset.get("release_policy") != "materialize":
        return False
    qc = dataset.get("qc")
    if isinstance(qc, dict) and qc.get("has_spatial_points"):
        return True
    metadata = dataset.get("metadata", {})
    if metadata.get("has_spatial_coordinates") is True:
        return True
    return False


def _dataset_omics_domain(dataset: dict[str, Any]) -> str:
    metadata = dataset.get("metadata")
    if isinstance(metadata, dict):
        return str(metadata.get("omics_domain") or "unknown")
    return "unknown"


def _release_changelog(collection: dict[str, Any]) -> str:
    lines = [
        f"# BioFrame Collection {collection['collection_version']}",
        "",
        f"- Month: `{collection['month']}`",
        f"- Dataset count: `{collection['summary']['dataset_count']}`",
        "",
        "## Datasets",
        "",
    ]
    for dataset in collection["datasets"]:
        lines.append(
            f"- `{dataset['dataset_id']}`: {dataset.get('title')} "
            f"({dataset.get('release_policy')}, {dataset.get('status')})"
        )
    lines.append("")
    return "\n".join(lines)


def _license_report(collection: dict[str, Any]) -> str:
    lines = [
        f"# License Report {collection['collection_version']}",
        "",
        "| Dataset | License | Redistributable | Release Policy | Evidence |",
        "| --- | --- | --- | --- | --- |",
    ]
    for dataset in collection["datasets"]:
        license_info = dataset.get("license", {})
        evidence = license_info.get("evidence", {})
        evidence_text = ", ".join(f"{key}: {value}" for key, value in sorted(evidence.items())) if isinstance(evidence, dict) and evidence else "not recorded"
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{dataset['dataset_id']}`",
                    str(license_info.get("id", "unknown")),
                    str(license_info.get("redistributable", "unknown")),
                    str(dataset.get("release_policy", "unknown")),
                    evidence_text,
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def _release_readme(collection: dict[str, Any]) -> str:
    version = collection.get("collection_version") or collection.get("version") or "unknown"
    summary = collection.get("summary", {})
    datasets = collection.get("datasets", [])
    materialized = [dataset for dataset in datasets if dataset.get("release_policy") == "materialize"]
    recipe_only = [dataset for dataset in datasets if dataset.get("release_policy") == "recipe_only"]
    spatial_materialized = [dataset for dataset in materialized if _dataset_has_spatial_materialization(dataset)]
    lines = [
        f"# BioFrame Public Collection {version}",
        "",
        "This release contains curated single-cell and spatial omics dataset records prepared by DatasetOps.",
        "",
        "## Summary",
        "",
        f"- Dataset count: `{summary.get('dataset_count', len(datasets))}`",
        f"- Materialized datasets: `{len(materialized)}`",
        f"- Recipe-only datasets: `{len(recipe_only)}`",
        f"- Spatial materialized datasets: `{len(spatial_materialized)}`",
        f"- Released at: `{collection.get('released_at') or collection.get('created_at') or 'unknown'}`",
        "",
        "## Files",
        "",
        "- `collection.json`: machine-readable release manifest.",
        "- `CITATION.cff`: citation metadata for archive and repository platforms.",
        "- `release_summary.json`: compact release summary for websites, indexes, and dashboards.",
        "- `reproducibility_recipe.json`: machine-readable run recipe and provenance inventory.",
        "- `reproducibility_recipe.md`: human-readable reproduction notes and rerun commands.",
        "- `collections.tsv`: flat source collection table.",
        "- `collections.jsonl`: one source collection object per line for streaming tools.",
        "- `datasets.tsv`: flat dataset table for spreadsheets, pandas, and R.",
        "- `datasets.jsonl`: one dataset summary object per line for streaming tools.",
        "- `samples.tsv`: flat sample/specimen table.",
        "- `samples.jsonl`: one sample/specimen object per line for streaming tools.",
        "- `assets.tsv`: flat file/asset table with source and release packaging metadata.",
        "- `assets.jsonl`: one file/asset object per line for streaming tools.",
        "- `data_access_manifest.tsv`: dataset access entry points for materialized and recipe-only records.",
        "- `data_access_manifest.jsonl`: one dataset access object per line for automation.",
        "- `redistribution_evidence.tsv`: redistribution and recipe evidence for each dataset.",
        "- `redistribution_evidence.jsonl`: one redistribution evidence object per line for automation.",
        "- `checksums.json`: SHA-256 checksums for release artifacts.",
        "- `bundle_manifest.json`: release package file list with byte sizes and SHA-256 checksums.",
        "- `audit_report.json`: publication gate results, written after audit.",
        "- `license_report.md`: license, redistribution, and evidence summary.",
        "- `changelog.md`: changes relative to the previous release.",
        "- `cards/`: per-dataset human-readable dataset cards.",
        "- `data/`: release-local canonical BioFrame data for materialized datasets.",
        "",
        "## Dataset Highlights",
        "",
    ]
    if not datasets:
        lines.append("No datasets are recorded in this release.")
        lines.append("")
    else:
        for dataset in datasets[:20]:
            metadata = dataset.get("metadata", {})
            lines.append(
                f"- `{dataset.get('dataset_id')}`: {dataset.get('title') or 'untitled'} "
                f"({dataset.get('release_policy')}; {metadata.get('omics_domain') or 'unknown domain'})"
            )
        if len(datasets) > 20:
            lines.append(f"- ... {len(datasets) - 20} additional datasets in `collection.json`.")
        lines.append("")
    lines.extend(
        [
            "## Usage",
            "",
            "Use `collection.json` as the authoritative machine-readable entry point. "
            "For the latest audited release, read `../latest.json`; for all versions, read `../index.json`.",
            "",
            "Materialized datasets include release-local canonical artifacts under `data/<dataset_id>/canonical/`. "
            "Recipe-only datasets retain source metadata and acquisition/conversion evidence without redistributing data files.",
            "",
            "## License And Citation",
            "",
            "Dataset-level license and evidence are recorded in `collection.json` and summarized in `license_report.md`. "
            "Cite the original data sources listed for each dataset, and cite BioFrame/DatasetOps when referencing this collection.",
            "",
        ]
    )
    return "\n".join(lines)


def _release_citation_cff(collection: dict[str, Any]) -> str:
    version = str(collection.get("collection_version") or collection.get("version") or "unknown")
    released_at = str(collection.get("released_at") or collection.get("created_at") or "")
    date_released = released_at[:10] if len(released_at) >= 10 else None
    summary = collection.get("summary", {})
    datasets = collection.get("datasets", [])
    materialized_count = sum(1 for dataset in datasets if dataset.get("release_policy") == "materialize")
    recipe_only_count = sum(1 for dataset in datasets if dataset.get("release_policy") == "recipe_only")
    title = f"BioFrame Public Collection {version}"
    abstract = (
        "A curated BioFrame public collection release for single-cell and spatial omics datasets, "
        f"including {summary.get('dataset_count', len(datasets))} dataset records, "
        f"{materialized_count} materialized datasets, and "
        f"{recipe_only_count} recipe-only datasets."
    )
    lines = [
        "cff-version: 1.2.0",
        'message: "If you use this BioFrame public collection release, please cite the original dataset sources and this release."',
        "type: dataset",
        f'title: "{_cff_escape(title)}"',
        f'version: "{_cff_escape(version)}"',
    ]
    if date_released:
        lines.append(f"date-released: {date_released}")
    lines.extend(
        [
            "authors:",
            "  - name: BioFrame DatasetOps Curators",
            f'abstract: "{_cff_escape(abstract)}"',
            "keywords:",
            "  - single-cell omics",
            "  - spatial omics",
            "  - BioFrame",
            "  - DatasetOps",
            "references:",
        ]
    )
    references = _release_citation_references(collection)
    if references:
        lines.extend(references)
    else:
        lines.append("  []")
    lines.append("")
    return "\n".join(lines)


def _release_citation_references(collection: dict[str, Any]) -> list[str]:
    references: list[str] = []
    seen: set[str] = set()
    for dataset in collection.get("datasets", []):
        metadata = dataset.get("metadata", {})
        doi = metadata.get("publication_doi")
        citation = metadata.get("citation")
        pmid = metadata.get("pmid")
        key = str(doi or pmid or citation or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        references.append("  - type: dataset")
        references.append(f'    title: "{_cff_escape(dataset.get("title") or dataset.get("dataset_id") or "Dataset source")}"')
        if doi:
            references.append(f'    doi: "{_cff_escape(str(doi))}"')
        if citation:
            references.append(f'    notes: "{_cff_escape(str(citation))}"')
    return references


def _cff_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


RELEASE_DATASET_TABLE_FIELDS = [
    "dataset_id",
    "title",
    "release_policy",
    "status",
    "omics_domain",
    "organism",
    "tissue",
    "disease",
    "assay",
    "platform",
    "modalities",
    "cell_count",
    "spot_count",
    "feature_count",
    "has_spatial_coordinates",
    "has_morphology_image",
    "license",
    "redistributable",
    "source_format",
    "source_url",
    "source_landing_page",
    "source_download_page",
    "publication_doi",
    "pmid",
    "citation",
    "manifest",
    "release_manifest",
    "release_canonical_dir",
    "source_sha256",
    "source_bytes",
]


RELEASE_COLLECTION_TABLE_FIELDS = [
    "collection_id",
    "title",
    "provider",
    "landing_page",
    "license",
    "redistributable",
    "access_type",
    "access_controlled",
    "controlled_access_repository",
    "dataset_count",
    "sample_count",
    "asset_count",
    "citation",
    "publication_doi",
    "pmid",
    "release",
    "last_updated",
    "notes",
]


RELEASE_SAMPLE_TABLE_FIELDS = [
    "sample_id",
    "dataset_id",
    "donor_id",
    "biospecimen_id",
    "section_id",
    "organism",
    "tissue",
    "disease",
    "sample_type",
    "assay",
    "platform",
    "spatial_region",
    "development_stage",
    "sex",
    "age",
    "pathology",
    "notes",
]


RELEASE_ASSET_TABLE_FIELDS = [
    "asset_id",
    "dataset_id",
    "sample_id",
    "asset_type",
    "asset_format",
    "is_primary",
    "source_url",
    "source_download_page",
    "local_path_redacted",
    "checksum",
    "checksum_algorithm",
    "bytes",
    "license",
    "redistributable",
    "access_type",
    "access_controlled",
    "release_policy",
    "status",
    "release_manifest",
    "release_canonical_dir",
    "source_sha256",
    "source_bytes",
    "notes",
]


DATA_ACCESS_MANIFEST_FIELDS = [
    "dataset_id",
    "title",
    "release_policy",
    "status",
    "access_mode",
    "primary_access",
    "release_manifest",
    "release_canonical_dir",
    "source_url",
    "source_download_page",
    "source_landing_page",
    "source_format",
    "license",
    "redistributable",
    "source_sha256",
    "source_bytes",
    "omics_domain",
    "modalities",
    "citation",
]


REDISTRIBUTION_EVIDENCE_FIELDS = [
    "dataset_id",
    "title",
    "release_policy",
    "redistribution_status",
    "license",
    "redistributable",
    "has_license_evidence",
    "license_evidence",
    "source_provider",
    "source_url",
    "source_download_page",
    "source_landing_page",
    "source_checksum",
    "source_checksum_algorithm",
    "source_bytes",
    "packaged_source_sha256",
    "packaged_source_bytes",
    "release_manifest",
    "release_canonical_dir",
    "publication_doi",
    "pmid",
    "citation",
]


def _write_release_layer_tables(
    collections_tsv_path: Path,
    collections_jsonl_path: Path,
    samples_tsv_path: Path,
    samples_jsonl_path: Path,
    assets_tsv_path: Path,
    assets_jsonl_path: Path,
    collection: dict[str, Any],
) -> list[Path]:
    _write_table_pair(
        collections_tsv_path,
        collections_jsonl_path,
        RELEASE_COLLECTION_TABLE_FIELDS,
        [_release_collection_table_row(item) for item in collection.get("collections", [])],
    )
    _write_table_pair(
        samples_tsv_path,
        samples_jsonl_path,
        RELEASE_SAMPLE_TABLE_FIELDS,
        [_release_sample_table_row(item) for item in collection.get("samples", [])],
    )
    datasets_by_id = {
        str(dataset.get("dataset_id")): dataset
        for dataset in collection.get("datasets", [])
        if isinstance(dataset, dict)
    }
    _write_table_pair(
        assets_tsv_path,
        assets_jsonl_path,
        RELEASE_ASSET_TABLE_FIELDS,
        [_release_asset_table_row(item, datasets_by_id=datasets_by_id) for item in collection.get("assets", [])],
    )
    return [
        collections_tsv_path,
        collections_jsonl_path,
        samples_tsv_path,
        samples_jsonl_path,
        assets_tsv_path,
        assets_jsonl_path,
    ]


def _write_table_pair(
    tsv_path: Path,
    jsonl_path: Path,
    fields: list[str],
    rows: list[dict[str, Any]],
) -> None:
    with tsv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _table_value(row.get(field)) for field in fields})
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _release_collection_table_row(collection: dict[str, Any]) -> dict[str, Any]:
    return {field: collection.get(field) for field in RELEASE_COLLECTION_TABLE_FIELDS}


def _release_sample_table_row(sample: dict[str, Any]) -> dict[str, Any]:
    return {field: sample.get(field) for field in RELEASE_SAMPLE_TABLE_FIELDS}


def _release_asset_table_row(asset: dict[str, Any], *, datasets_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    dataset = datasets_by_id.get(str(asset.get("dataset_id")), {})
    artifacts = dataset.get("artifacts") if isinstance(dataset.get("artifacts"), dict) else {}
    return {
        **{field: asset.get(field) for field in RELEASE_ASSET_TABLE_FIELDS},
        "release_policy": dataset.get("release_policy"),
        "status": dataset.get("status"),
        "release_manifest": artifacts.get("release_manifest"),
        "release_canonical_dir": artifacts.get("release_canonical_dir"),
        "source_sha256": artifacts.get("source_sha256"),
        "source_bytes": artifacts.get("source_bytes") or asset.get("bytes"),
    }


def _write_release_dataset_tables(tsv_path: Path, jsonl_path: Path, collection: dict[str, Any]) -> list[Path]:
    rows = [_release_dataset_table_row(dataset) for dataset in collection.get("datasets", [])]
    with tsv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=RELEASE_DATASET_TABLE_FIELDS, delimiter="\t")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _table_value(row.get(field)) for field in RELEASE_DATASET_TABLE_FIELDS})
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    return [tsv_path, jsonl_path]


def _write_redistribution_evidence_manifest(
    tsv_path: Path,
    jsonl_path: Path,
    collection: dict[str, Any],
) -> list[Path]:
    rows = [_redistribution_evidence_row(dataset) for dataset in collection.get("datasets", [])]
    with tsv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REDISTRIBUTION_EVIDENCE_FIELDS, delimiter="\t")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _table_value(row.get(field)) for field in REDISTRIBUTION_EVIDENCE_FIELDS})
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    return [tsv_path, jsonl_path]


def _redistribution_evidence_row(dataset: dict[str, Any]) -> dict[str, Any]:
    metadata = dataset.get("metadata", {})
    source = dataset.get("source", {})
    license_info = dataset.get("license", {})
    artifacts = dataset.get("artifacts", {})
    policy = str(dataset.get("release_policy") or "")
    evidence = license_info.get("evidence") if isinstance(license_info.get("evidence"), dict) else {}
    has_evidence = _has_license_evidence(license_info, source, metadata)
    if policy == "materialize":
        redistribution_status = "redistributed_in_release" if license_info.get("redistributable") is True and has_evidence else "needs_review"
    elif policy == "recipe_only":
        redistribution_status = "not_redistributed_recipe_only"
    else:
        redistribution_status = "not_redistributed"
    return {
        "dataset_id": dataset.get("dataset_id"),
        "title": dataset.get("title"),
        "release_policy": policy,
        "redistribution_status": redistribution_status,
        "license": license_info.get("id"),
        "redistributable": license_info.get("redistributable"),
        "has_license_evidence": has_evidence,
        "license_evidence": evidence,
        "source_provider": source.get("source_provider") or source.get("source_type"),
        "source_url": source.get("source_url"),
        "source_download_page": source.get("source_download_page"),
        "source_landing_page": source.get("source_landing_page"),
        "source_checksum": source.get("checksum"),
        "source_checksum_algorithm": source.get("checksum_algorithm"),
        "source_bytes": source.get("bytes"),
        "packaged_source_sha256": artifacts.get("source_sha256"),
        "packaged_source_bytes": artifacts.get("source_bytes"),
        "release_manifest": artifacts.get("release_manifest"),
        "release_canonical_dir": artifacts.get("release_canonical_dir"),
        "publication_doi": metadata.get("publication_doi"),
        "pmid": metadata.get("pmid"),
        "citation": metadata.get("citation"),
    }


def _write_data_access_manifest(tsv_path: Path, jsonl_path: Path, collection: dict[str, Any]) -> list[Path]:
    rows = [_data_access_manifest_row(dataset) for dataset in collection.get("datasets", [])]
    with tsv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=DATA_ACCESS_MANIFEST_FIELDS, delimiter="\t")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _table_value(row.get(field)) for field in DATA_ACCESS_MANIFEST_FIELDS})
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    return [tsv_path, jsonl_path]


def _data_access_manifest_row(dataset: dict[str, Any]) -> dict[str, Any]:
    metadata = dataset.get("metadata", {})
    source = dataset.get("source", {})
    license_info = dataset.get("license", {})
    artifacts = dataset.get("artifacts", {})
    policy = str(dataset.get("release_policy") or "")
    release_manifest = artifacts.get("release_manifest")
    release_canonical_dir = artifacts.get("release_canonical_dir")
    source_url = source.get("source_url")
    source_download_page = source.get("source_download_page")
    source_landing_page = source.get("source_landing_page")
    if policy == "materialize":
        access_mode = "packaged_canonical"
        primary_access = release_manifest or release_canonical_dir
    else:
        access_mode = "external_recipe"
        primary_access = source_url or source_download_page or source_landing_page
    return {
        "dataset_id": dataset.get("dataset_id"),
        "title": dataset.get("title"),
        "release_policy": policy,
        "status": dataset.get("status"),
        "access_mode": access_mode,
        "primary_access": primary_access,
        "release_manifest": release_manifest,
        "release_canonical_dir": release_canonical_dir,
        "source_url": source_url,
        "source_download_page": source_download_page,
        "source_landing_page": source_landing_page,
        "source_format": source.get("source_format"),
        "license": license_info.get("id"),
        "redistributable": license_info.get("redistributable"),
        "source_sha256": artifacts.get("source_sha256"),
        "source_bytes": artifacts.get("source_bytes") or source.get("bytes"),
        "omics_domain": metadata.get("omics_domain"),
        "modalities": metadata.get("modalities"),
        "citation": metadata.get("citation"),
    }


def _release_dataset_table_row(dataset: dict[str, Any]) -> dict[str, Any]:
    metadata = dataset.get("metadata", {})
    source = dataset.get("source", {})
    license_info = dataset.get("license", {})
    artifacts = dataset.get("artifacts", {})
    return {
        "dataset_id": dataset.get("dataset_id"),
        "title": dataset.get("title"),
        "release_policy": dataset.get("release_policy"),
        "status": dataset.get("status"),
        "omics_domain": metadata.get("omics_domain"),
        "organism": metadata.get("organism"),
        "tissue": metadata.get("tissue"),
        "disease": metadata.get("disease"),
        "assay": metadata.get("assay"),
        "platform": metadata.get("platform"),
        "modalities": metadata.get("modalities"),
        "cell_count": metadata.get("cell_count"),
        "spot_count": metadata.get("spot_count"),
        "feature_count": metadata.get("feature_count"),
        "has_spatial_coordinates": metadata.get("has_spatial_coordinates"),
        "has_morphology_image": metadata.get("has_morphology_image"),
        "license": license_info.get("id"),
        "redistributable": license_info.get("redistributable"),
        "source_format": source.get("source_format"),
        "source_url": source.get("source_url"),
        "source_landing_page": source.get("source_landing_page"),
        "source_download_page": source.get("source_download_page"),
        "publication_doi": metadata.get("publication_doi"),
        "pmid": metadata.get("pmid"),
        "citation": metadata.get("citation"),
        "manifest": artifacts.get("manifest"),
        "release_manifest": artifacts.get("release_manifest"),
        "release_canonical_dir": artifacts.get("release_canonical_dir"),
        "source_sha256": artifacts.get("source_sha256"),
        "source_bytes": artifacts.get("source_bytes"),
    }


def _table_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "|".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    return str(value)


def _write_review_queue(root: Path, month: str, records: list[dict[str, Any]]) -> Path:
    review_items: list[dict[str, Any]] = []
    for record in records:
        if record.get("last_seen_month") != month:
            continue
        reasons = _review_reasons(record)
        if not reasons:
            continue
        review_items.append(
            {
                "dataset_id": record.get("dataset_id"),
                "title": record.get("title"),
                "status": record.get("status"),
                "release_policy": record.get("release_policy"),
                "reasons": reasons,
                "source": record.get("source", {}),
                "license": record.get("license", {}),
                "metadata": record.get("metadata", {}),
                "errors": record.get("errors", []),
            }
        )

    review_dir = root / "review" / month
    review_dir.mkdir(parents=True, exist_ok=True)
    json_path = review_dir / "queue.json"
    _write_json(
        json_path,
        {
            "datasetops_version": DATASETOPS_VERSION,
            "month": month,
            "created_at": _utc_now(),
            "items": review_items,
            "summary": {
                "item_count": len(review_items),
                "reason_counts": _reason_counts(review_items),
            },
        },
    )
    _write_text(review_dir / "queue.md", _review_report(month, review_items))
    return json_path


def _review_reasons(record: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    license_info = record.get("license", {})
    source = record.get("source", {})
    metadata = record.get("metadata", {})
    if record.get("status") == "manual_review_required":
        reasons.append("manual_review_required")
    if record.get("release_policy") == "blocked":
        reasons.append("blocked_release_policy")
    if not license_info.get("id") or str(license_info.get("id")).lower() == "unknown":
        reasons.append("missing_or_unknown_license")
    if license_info.get("redistributable") is None:
        reasons.append("unknown_redistribution_rights")
    if record.get("release_policy") == "materialize" and not _has_license_evidence(license_info, source, metadata):
        reasons.append("missing_materialization_license_evidence")
    if not source.get("local_path") and not source.get("source_url"):
        reasons.append("missing_source_location")
    for key in ("omics_domain", "organism", "tissue", "platform", "assay"):
        if not metadata.get(key):
            reasons.append(f"missing_metadata:{key}")
    if not metadata.get("modalities"):
        reasons.append("missing_metadata:modalities")
    if record.get("errors"):
        reasons.append("pipeline_errors")
    return reasons


def _reason_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        for reason in item.get("reasons", []):
            counts[str(reason)] = counts.get(str(reason), 0) + 1
    return dict(sorted(counts.items()))


def _review_report(month: str, items: list[dict[str, Any]]) -> str:
    lines = [
        f"# DatasetOps Review Queue {month}",
        "",
        f"- Items: `{len(items)}`",
        "",
    ]
    if not items:
        lines.append("No manual review items.")
        lines.append("")
        return "\n".join(lines)

    for item in items:
        lines.extend(
            [
                f"## {item.get('dataset_id')}",
                "",
                f"- Title: {item.get('title')}",
                f"- Status: `{item.get('status')}`",
                f"- Release policy: `{item.get('release_policy')}`",
                f"- Reasons: {', '.join(f'`{reason}`' for reason in item.get('reasons', []))}",
                "",
            ]
        )
    return "\n".join(lines)


def _write_dataset_cards(release_dir: Path, collection: dict[str, Any]) -> list[Path]:
    cards_dir = release_dir / "cards"
    cards_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for dataset in collection["datasets"]:
        path = cards_dir / f"{_safe_filename(str(dataset['dataset_id']))}.md"
        _write_text(path, _dataset_card(collection, dataset))
        paths.append(path)
    return paths


def _dataset_card(collection: dict[str, Any], dataset: dict[str, Any]) -> str:
    metadata = dataset.get("metadata", {})
    source = dataset.get("source", {})
    license_info = dataset.get("license", {})
    artifacts = dataset.get("artifacts", {})
    lines = [
        f"# {dataset.get('title') or dataset['dataset_id']}",
        "",
        f"- Dataset ID: `{dataset['dataset_id']}`",
        f"- Collection version: `{collection['collection_version']}`",
        f"- Release status: `{dataset.get('status')}`",
        f"- Release policy: `{dataset.get('release_policy')}`",
        f"- License: `{license_info.get('id', 'unknown')}`",
        f"- Redistributable: `{license_info.get('redistributable', 'unknown')}`",
        "",
        "## Source",
        "",
        f"- Source type: `{source.get('source_type', 'unknown')}`",
        f"- Source format: `{source.get('source_format', 'unknown')}`",
        f"- Source URL: {source.get('source_url') or 'not recorded'}",
        f"- Accession: {source.get('accession') or 'not recorded'}",
        "",
        "## Metadata",
        "",
    ]
    if metadata:
        for key in sorted(metadata):
            lines.append(f"- {key}: `{metadata[key]}`")
    else:
        lines.append("No curated metadata recorded.")
    lines.extend(["", "## Artifacts", ""])
    if artifacts:
        for key in sorted(artifacts):
            lines.append(f"- {key}: `{artifacts[key]}`")
    else:
        lines.append("No release artifacts recorded.")
    lines.extend(["", "## Errors", ""])
    errors = dataset.get("errors", [])
    if errors:
        for error in errors:
            lines.append(f"- `{error.get('stage')}`: {error.get('message')}")
    else:
        lines.append("No pipeline errors recorded.")
    lines.append("")
    return "\n".join(lines)


def _release_diff(root: Path, release_version: str, collection: dict[str, Any]) -> dict[str, Any]:
    previous = _previous_release(root, release_version)
    current_by_id = {str(dataset["dataset_id"]): dataset for dataset in collection["datasets"]}
    previous_by_id = {
        str(dataset["dataset_id"]): dataset
        for dataset in previous.get("datasets", [])
    } if previous else {}

    added = sorted(set(current_by_id) - set(previous_by_id))
    removed = sorted(set(previous_by_id) - set(current_by_id))
    changed: list[str] = []
    unchanged: list[str] = []
    for dataset_id in sorted(set(current_by_id) & set(previous_by_id)):
        if _dataset_release_fingerprint(current_by_id[dataset_id]) == _dataset_release_fingerprint(previous_by_id[dataset_id]):
            unchanged.append(dataset_id)
        else:
            changed.append(dataset_id)

    return {
        "collection_version": collection["collection_version"],
        "previous_collection_version": previous.get("collection_version") if previous else None,
        "created_at": _utc_now(),
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
            "unchanged": len(unchanged),
        },
    }


def _previous_release(root: Path, release_version: str) -> dict[str, Any] | None:
    releases_dir = root / "releases"
    if not releases_dir.exists():
        return None
    candidates = sorted(
        path
        for path in releases_dir.iterdir()
        if path.is_dir() and path.name < release_version and (path / "collection.json").exists()
    )
    if not candidates:
        return None
    return _read_json(candidates[-1] / "collection.json")


def _dataset_release_fingerprint(dataset: dict[str, Any]) -> dict[str, Any]:
    return {
        "release_policy": dataset.get("release_policy"),
        "status": dataset.get("status"),
        "source": dataset.get("source", {}),
        "license": dataset.get("license", {}),
        "metadata": dataset.get("metadata", {}),
        "manifest": dataset.get("artifacts", {}).get("manifest"),
        "source_sha256": dataset.get("artifacts", {}).get("source_sha256"),
    }


def _diff_report(diff: dict[str, Any]) -> str:
    lines = [
        f"# Release Diff {diff['collection_version']}",
        "",
        f"- Previous: `{diff.get('previous_collection_version') or 'none'}`",
        f"- Added: `{diff['summary']['added']}`",
        f"- Removed: `{diff['summary']['removed']}`",
        f"- Changed: `{diff['summary']['changed']}`",
        f"- Unchanged: `{diff['summary']['unchanged']}`",
        "",
    ]
    for section in ("added", "removed", "changed", "unchanged"):
        lines.extend([f"## {section.title()}", ""])
        values = diff.get(section, [])
        if values:
            lines.extend(f"- `{value}`" for value in values)
        else:
            lines.append("None.")
        lines.append("")
    return "\n".join(lines)


def _release_checksums(
    root: Path,
    datasets: list[dict[str, Any]],
    collection_path: Path,
    *,
    extra_paths: list[Path] | None = None,
) -> dict[str, Any]:
    entries_by_path: dict[str, dict[str, str]] = {}

    def add_file(path: Path, path_text: str | None = None) -> None:
        if not path.exists() or not path.is_file():
            return
        relative = path_text or str(path.relative_to(root))
        if relative in entries_by_path:
            return
        entries_by_path[relative] = {"path": relative, "sha256": _sha256_file(path)}

    add_file(collection_path)
    for dataset in datasets:
        for key in ("manifest", "qc", "raw_metadata", "release_manifest", "release_qc", "release_raw_metadata"):
            artifact = dataset.get("artifacts", {}).get(key)
            if not artifact:
                continue
            path = root / artifact
            add_file(path, str(artifact))
        for key in ("canonical_dir", "release_canonical_dir"):
            artifact = dataset.get("artifacts", {}).get(key)
            if not artifact:
                continue
            path = root / artifact
            if path.exists() and path.is_dir():
                for file_path in sorted(item for item in path.rglob("*") if item.is_file()):
                    add_file(file_path)
    for path in extra_paths or []:
        add_file(path)
    return {"algorithm": "sha256", "files": list(entries_by_path.values())}


def _write_release_bundle_manifest(root: Path, release_dir: Path) -> Path:
    checksums_path = release_dir / "checksums.json"
    checksums = _read_json(checksums_path)
    files_by_path: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for item in checksums.get("files", []):
        path_text = str(item.get("path") or "")
        sha256 = str(item.get("sha256") or "")
        if not path_text or not sha256:
            continue
        if path_text in files_by_path:
            continue
        file_path = root / path_text
        if not file_path.exists() or not file_path.is_file():
            continue
        size = file_path.stat().st_size
        total_bytes += size
        files_by_path[path_text] = {
            "path": path_text,
            "bytes": size,
            "sha256": sha256,
        }
    files = list(files_by_path.values())
    bundle = {
        "datasetops_version": DATASETOPS_VERSION,
        "release_version": release_dir.name,
        "created_at": _utc_now(),
        "root": str(release_dir.relative_to(root)),
        "checksums": str(checksums_path.relative_to(root)),
        "file_count": len(files),
        "total_bytes": total_bytes,
        "files": files,
    }
    path = release_dir / "bundle_manifest.json"
    _write_json(path, bundle)
    return path


def _audit_release_checksums(root: Path, release_dir: Path) -> list[str]:
    checksum_path = release_dir / "checksums.json"
    if not checksum_path.exists():
        return ["missing checksums.json"]
    try:
        checksums = _read_json(checksum_path)
    except Exception as exc:
        return [f"checksums.json is invalid JSON: {exc}"]
    if checksums.get("algorithm") != "sha256":
        return [f"unsupported checksum algorithm: {checksums.get('algorithm')}"]
    files = checksums.get("files", [])
    if not isinstance(files, list) or not files:
        return ["checksums.json has no files list"]
    errors: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            errors.append(f"checksums.files[{index}] is not an object")
            continue
        path_text = str(item.get("path") or "")
        expected = str(item.get("sha256") or "")
        if not path_text or not expected:
            errors.append(f"checksums.files[{index}] is missing path or sha256")
            continue
        if path_text in seen:
            errors.append(f"duplicate checksum path: {path_text}")
            continue
        seen.add(path_text)
        file_path = root / path_text
        if not file_path.exists() or not file_path.is_file():
            errors.append(f"checksum target missing: {path_text}")
            continue
        observed = _sha256_file(file_path)
        if observed.lower() != expected.lower():
            errors.append(f"checksum mismatch for {path_text}: expected {expected}, observed {observed}")
    return errors


def _audit_redistribution_evidence_manifest(release_dir: Path, datasets: list[dict[str, Any]]) -> list[str]:
    path = release_dir / "redistribution_evidence.jsonl"
    if not path.exists():
        return ["missing redistribution_evidence.jsonl"]
    rows: dict[str, dict[str, Any]] = {}
    try:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            dataset_id = str(row.get("dataset_id") or "")
            if not dataset_id:
                return [f"redistribution_evidence.jsonl line {line_number} has no dataset_id"]
            rows[dataset_id] = row
    except Exception as exc:
        return [f"redistribution_evidence.jsonl is invalid: {exc}"]

    errors: list[str] = []
    for dataset in datasets:
        dataset_id = str(dataset.get("dataset_id") or "")
        row = rows.get(dataset_id)
        if row is None:
            errors.append(f"dataset {dataset_id} missing redistribution evidence row")
            continue
        policy = str(dataset.get("release_policy") or "")
        if row.get("release_policy") != policy:
            errors.append(f"dataset {dataset_id} redistribution evidence release_policy mismatch")
        if policy == "materialize":
            if row.get("redistribution_status") != "redistributed_in_release":
                errors.append(f"materialized dataset {dataset_id} redistribution evidence is not redistributed_in_release")
            if not row.get("has_license_evidence"):
                errors.append(f"materialized dataset {dataset_id} redistribution evidence has no license evidence")
            if not row.get("packaged_source_sha256"):
                errors.append(f"materialized dataset {dataset_id} redistribution evidence missing packaged_source_sha256")
            if row.get("packaged_source_bytes") in (None, ""):
                errors.append(f"materialized dataset {dataset_id} redistribution evidence missing packaged_source_bytes")
        elif policy == "recipe_only" and row.get("redistribution_status") != "not_redistributed_recipe_only":
            errors.append(f"recipe-only dataset {dataset_id} redistribution evidence is not recipe-only")
    extra_ids = sorted(set(rows) - {str(dataset.get("dataset_id") or "") for dataset in datasets})
    for dataset_id in extra_ids:
        errors.append(f"redistribution evidence has unknown dataset_id: {dataset_id}")
    return errors


def _audit_data_access_manifest(release_dir: Path, datasets: list[dict[str, Any]]) -> list[str]:
    path = release_dir / "data_access_manifest.jsonl"
    if not path.exists():
        return ["missing data_access_manifest.jsonl"]
    rows: dict[str, dict[str, Any]] = {}
    try:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            dataset_id = str(row.get("dataset_id") or "")
            if not dataset_id:
                return [f"data_access_manifest.jsonl line {line_number} has no dataset_id"]
            rows[dataset_id] = row
    except Exception as exc:
        return [f"data_access_manifest.jsonl is invalid: {exc}"]

    errors: list[str] = []
    dataset_ids = {str(dataset.get("dataset_id") or "") for dataset in datasets}
    for dataset in datasets:
        dataset_id = str(dataset.get("dataset_id") or "")
        row = rows.get(dataset_id)
        if row is None:
            errors.append(f"dataset {dataset_id} missing data access row")
            continue
        policy = str(dataset.get("release_policy") or "")
        if row.get("release_policy") != policy:
            errors.append(f"dataset {dataset_id} data access release_policy mismatch")
        primary_access = row.get("primary_access")
        if not primary_access:
            errors.append(f"dataset {dataset_id} data access missing primary_access")
        if policy == "materialize":
            if row.get("access_mode") != "packaged_canonical":
                errors.append(f"materialized dataset {dataset_id} data access is not packaged_canonical")
            if not row.get("release_manifest"):
                errors.append(f"materialized dataset {dataset_id} data access missing release_manifest")
            if not row.get("release_canonical_dir"):
                errors.append(f"materialized dataset {dataset_id} data access missing release_canonical_dir")
        elif policy == "recipe_only":
            if row.get("access_mode") != "external_recipe":
                errors.append(f"recipe-only dataset {dataset_id} data access is not external_recipe")
            if not (row.get("source_url") or row.get("source_download_page") or row.get("source_landing_page")):
                errors.append(f"recipe-only dataset {dataset_id} data access missing external source")
    for dataset_id in sorted(set(rows) - dataset_ids):
        errors.append(f"data access manifest has unknown dataset_id: {dataset_id}")
    return errors


def _audit_layered_release_tables(release_dir: Path, collection: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    specs = [
        ("collections", "collection_id"),
        ("samples", "sample_id"),
        ("assets", "asset_id"),
    ]
    for name, id_field in specs:
        expected = collection.get(name, [])
        if not isinstance(expected, list):
            expected = []
        tsv_path = release_dir / f"{name}.tsv"
        jsonl_path = release_dir / f"{name}.jsonl"
        if not tsv_path.exists():
            errors.append(f"missing release artifact: {name}.tsv")
        if not jsonl_path.exists():
            errors.append(f"missing release artifact: {name}.jsonl")
            continue
        rows: list[dict[str, Any]] = []
        try:
            for line_number, line in enumerate(jsonl_path.read_text(encoding="utf-8").splitlines(), start=1):
                if not line.strip():
                    continue
                row = json.loads(line)
                if not isinstance(row, dict):
                    errors.append(f"{name}.jsonl line {line_number} is not an object")
                    continue
                if not row.get(id_field):
                    errors.append(f"{name}.jsonl line {line_number} has no {id_field}")
                rows.append(row)
        except Exception as exc:
            errors.append(f"{name}.jsonl is invalid: {exc}")
            continue
        if len(rows) != len(expected):
            errors.append(f"{name}.jsonl row count {len(rows)} does not match collection.{name} count {len(expected)}")
    return errors


def _audit_no_public_local_paths(collection: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for dataset in collection.get("datasets", []):
        if not isinstance(dataset, dict):
            continue
        source = dataset.get("source")
        if isinstance(source, dict) and source.get("local_path"):
            errors.append(f"dataset {dataset.get('dataset_id', 'unknown')} exposes local_path in public release")
    for asset in collection.get("assets", []):
        if isinstance(asset, dict) and asset.get("local_path"):
            errors.append(f"asset {asset.get('asset_id', 'unknown')} exposes local_path in public release")
    return errors


def _audit_no_artifact_local_paths(release_dir: Path) -> list[str]:
    artifacts_dir = release_dir / "artifacts"
    if not artifacts_dir.exists() or not artifacts_dir.is_dir():
        return []
    errors: list[str] = []
    for path in sorted(item for item in artifacts_dir.rglob("*.json") if item.is_file()):
        try:
            data = _read_json(path)
        except Exception:
            continue
        if _contains_key(data, "local_path"):
            errors.append(f"release artifact exposes local_path: {path.relative_to(release_dir)}")
    return errors


def _contains_key(value: Any, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_contains_key(item, key) for item in value.values())
    if isinstance(value, list):
        return any(_contains_key(item, key) for item in value)
    return False


def _audit_release_bundle_manifest(root: Path, release_dir: Path) -> list[str]:
    bundle_path = release_dir / "bundle_manifest.json"
    if not bundle_path.exists():
        return ["missing bundle_manifest.json"]
    try:
        bundle = _read_json(bundle_path)
    except Exception as exc:
        return [f"bundle_manifest.json is invalid JSON: {exc}"]
    files = bundle.get("files", [])
    if not isinstance(files, list) or not files:
        return ["bundle_manifest.json has no files list"]
    errors: list[str] = []
    total_bytes = 0
    seen: set[str] = set()
    for index, item in enumerate(files):
        if not isinstance(item, dict):
            errors.append(f"bundle_manifest.files[{index}] is not an object")
            continue
        path_text = str(item.get("path") or "")
        expected_sha = str(item.get("sha256") or "")
        expected_bytes = item.get("bytes")
        if not path_text or not expected_sha or expected_bytes in (None, ""):
            errors.append(f"bundle_manifest.files[{index}] is missing path, sha256, or bytes")
            continue
        if path_text in seen:
            errors.append(f"duplicate bundle manifest path: {path_text}")
            continue
        seen.add(path_text)
        file_path = root / path_text
        if not file_path.exists() or not file_path.is_file():
            errors.append(f"bundle manifest path does not exist: {path_text}")
            continue
        observed_bytes = file_path.stat().st_size
        total_bytes += observed_bytes
        if int(expected_bytes) != observed_bytes:
            errors.append(f"bundle manifest byte mismatch for {path_text}: {expected_bytes} != {observed_bytes}")
        observed_sha = _sha256_file(file_path)
        if observed_sha != expected_sha:
            errors.append(f"bundle manifest sha256 mismatch for {path_text}")
    if bundle.get("file_count") != len(files):
        errors.append(f"bundle_manifest file_count mismatch: {bundle.get('file_count')} != {len(files)}")
    if bundle.get("total_bytes") != total_bytes:
        errors.append(f"bundle_manifest total_bytes mismatch: {bundle.get('total_bytes')} != {total_bytes}")
    return errors


def _audit_materialized_payloads_in_bundle(
    root: Path,
    release_dir: Path,
    materialized: list[dict[str, Any]],
) -> list[str]:
    if not materialized:
        return []
    checksums_path = release_dir / "checksums.json"
    bundle_path = release_dir / "bundle_manifest.json"
    if not checksums_path.exists() or not bundle_path.exists():
        return []
    try:
        checksum_paths = {
            str(item.get("path") or "")
            for item in _read_json(checksums_path).get("files", [])
            if isinstance(item, dict)
        }
        bundle_paths = {
            str(item.get("path") or "")
            for item in _read_json(bundle_path).get("files", [])
            if isinstance(item, dict)
        }
    except Exception as exc:
        return [f"could not inspect materialized payload bundle membership: {exc}"]

    errors: list[str] = []
    for dataset in materialized:
        dataset_id = str(dataset.get("dataset_id") or "unknown")
        artifacts = dataset.get("artifacts") if isinstance(dataset.get("artifacts"), dict) else {}
        release_manifest = str(artifacts.get("release_manifest") or "")
        release_canonical_dir = str(artifacts.get("release_canonical_dir") or "")
        if release_manifest:
            if release_manifest not in checksum_paths:
                errors.append(f"materialized dataset {dataset_id} release_manifest missing from checksums.json")
            if release_manifest not in bundle_paths:
                errors.append(f"materialized dataset {dataset_id} release_manifest missing from bundle_manifest.json")
        if not release_canonical_dir:
            continue
        canonical_dir = root / release_canonical_dir
        if not canonical_dir.exists() or not canonical_dir.is_dir():
            continue
        canonical_files = sorted(path for path in canonical_dir.rglob("*") if path.is_file())
        payload_files = [path for path in canonical_files if path.name != "manifest.json"]
        if not payload_files:
            errors.append(f"materialized dataset {dataset_id} release_canonical_dir has no data payload files")
        for path in canonical_files:
            relative = str(path.relative_to(root))
            if relative not in checksum_paths:
                errors.append(f"materialized dataset {dataset_id} canonical file missing from checksums.json: {relative}")
            if relative not in bundle_paths:
                errors.append(
                    f"materialized dataset {dataset_id} canonical file missing from bundle_manifest.json: {relative}"
                )
    return errors


def _safe_filename(value: str) -> str:
    return "".join(char if char.isalnum() or char in ("-", "_", ".") else "_" for char in value)


def _example_source_catalog() -> dict[str, Any]:
    return {
        "sources": [
            {
                "dataset_id": "example_local_h5ad",
                "title": "Example local h5ad dataset",
                "source_type": "local",
                "source_provider": "example",
                "source_format": "h5ad",
                "local_path": "/absolute/path/to/dataset.h5ad",
                "license": "CC-BY-4.0",
                "redistributable": True,
                "omics_domain": "spatial_omics",
                "organism": "human",
                "tissue": "example_tissue",
                "platform": "example_platform",
                "assay": "spatial_transcriptomics",
                "modalities": ["transcriptomics", "morphology_image"],
                "citation": "Replace with source citation.",
            },
            {
                "dataset_id": "example_single_cell_multiome",
                "title": "Example single-cell multi-omics dataset",
                "source_type": "curated",
                "source_provider": "example",
                "source_format": "h5ad",
                "source_url": "https://example.org/single-cell-multiome.h5ad",
                "license": "unknown",
                "redistributable": False,
                "omics_domain": "single_cell_omics",
                "organism": "human",
                "tissue": "example_tissue",
                "platform": "10x Multiome",
                "assay": "single_cell_multiome",
                "modalities": ["transcriptomics", "chromatin_accessibility"],
                "citation": "Replace with source citation.",
            }
        ]
    }
