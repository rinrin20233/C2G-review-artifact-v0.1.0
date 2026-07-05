"""Offline HTAN metadata watcher."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bioframe.datasetops import (
    DatasetOpsResult,
    build_layered_catalog,
    validate_layered_catalog_file,
)


HTAN_PORTAL_URL = "https://data.humantumoratlas.org/"
SYNAPSE_URL_PREFIX = "https://www.synapse.org/Synapse:"


@dataclass(frozen=True)
class HTANWatchResult:
    output_dir: Path
    collections_path: Path
    datasets_path: Path
    samples_path: Path
    assets_path: Path
    component_index_path: Path | None
    metadata_discovery_path: Path | None
    layered_catalog_path: Path
    validation_report_path: Path
    sample_count: int
    dataset_count: int
    component_count: int
    file_asset_count: int

    def to_dict(self) -> dict[str, Any]:
        data = {
            "status": "ok",
            "output_dir": str(self.output_dir),
            "collections_path": str(self.collections_path),
            "datasets_path": str(self.datasets_path),
            "samples_path": str(self.samples_path),
            "assets_path": str(self.assets_path),
            "layered_catalog_path": str(self.layered_catalog_path),
            "validation_report_path": str(self.validation_report_path),
            "sample_count": self.sample_count,
            "dataset_count": self.dataset_count,
            "component_count": self.component_count,
            "file_asset_count": self.file_asset_count,
        }
        if self.component_index_path is not None:
            data["component_index_path"] = str(self.component_index_path)
        if self.metadata_discovery_path is not None:
            data["metadata_discovery_path"] = str(self.metadata_discovery_path)
        return data


def watch_htan_offline(
    output_dir: Path,
    *,
    biospecimens_path: Path | None = None,
    portal_bundle_path: Path | None = None,
    component_index_path: Path | None = None,
    file_manifest_paths: list[Path] | None = None,
    metadata_dirs: list[Path] | None = None,
    atlas_id: str | None = None,
    atlas_name: str | None = None,
) -> HTANWatchResult:
    """Build a layered DatasetOps catalog from local HTAN metadata exports."""

    if (
        biospecimens_path is None
        and portal_bundle_path is None
        and component_index_path is None
        and not file_manifest_paths
        and not metadata_dirs
    ):
        raise ValueError(
            "HTAN watcher requires --biospecimens, --portal-bundle, --component-index, --file-manifest, or --metadata-dir"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    discovered = discover_htan_metadata_exports(metadata_dirs or [])
    biospecimens_path = biospecimens_path or discovered.get("biospecimens")
    component_index_path = component_index_path or discovered.get("component_index")
    portal_bundle_path = portal_bundle_path or discovered.get("portal_bundle")
    file_manifest_paths = list(file_manifest_paths or []) + list(discovered.get("file_manifests", []))
    rows = _read_table(biospecimens_path) if biospecimens_path is not None else []
    atlas_components = _read_component_index(component_index_path, portal_bundle_path)
    inferred_atlas_id = atlas_id or _first_nonempty(rows, "Atlas ID") or _first_atlas_id(atlas_components) or "htan"
    inferred_atlas_name = atlas_name or _first_nonempty(rows, "Atlas Name") or inferred_atlas_id
    biospecimen_dataset_id = _safe_id(f"htan_{inferred_atlas_id}_biospecimens")
    components = _components_for_atlas(atlas_components, inferred_atlas_id)

    collections = [_collection_record(inferred_atlas_id, inferred_atlas_name)]
    datasets = []
    samples = []
    assets = []
    component_dataset_by_synapse_id: dict[str, dict[str, Any]] = {}
    if biospecimens_path is not None:
        datasets.append(_dataset_record(biospecimen_dataset_id, inferred_atlas_id, inferred_atlas_name, rows))
        samples = [_sample_record(row, biospecimen_dataset_id) for row in rows]
        assets.append(
            _metadata_asset_record(
                dataset_id=biospecimen_dataset_id,
                biospecimens_path=biospecimens_path,
                sample_count=len(samples),
            )
        )
    for component in components:
        component_dataset = _component_dataset_record(
            atlas_id=inferred_atlas_id,
            atlas_name=inferred_atlas_name,
            component=component,
        )
        datasets.append(component_dataset)
        synapse_id = _component_synapse_id(component)
        if synapse_id:
            component_dataset_by_synapse_id[synapse_id] = component_dataset
        assets.append(_component_asset_record(component_dataset["dataset_id"], component))
    sample_keys = {sample["sample_id"] for sample in samples if sample.get("sample_id")}
    file_assets = _file_assets_from_manifests(
        file_manifest_paths or [],
        atlas_id=inferred_atlas_id,
        atlas_name=inferred_atlas_name,
        datasets=datasets,
        component_dataset_by_synapse_id=component_dataset_by_synapse_id,
        sample_keys=sample_keys,
    )
    assets.extend(file_assets)

    collections_path = output_dir / "collections.htan.csv"
    datasets_path = output_dir / "datasets.htan.csv"
    samples_path = output_dir / "samples.htan.csv"
    assets_path = output_dir / "assets.htan.csv"
    written_component_index_path = output_dir / "htan_components.json" if components else None
    metadata_discovery_path = output_dir / "htan_metadata_discovery.json" if metadata_dirs else None
    layered_catalog_path = output_dir / "layered_catalog.json"
    if metadata_discovery_path is not None:
        metadata_discovery_path.write_text(
            json.dumps(_metadata_discovery_report(discovered), indent=2, sort_keys=True),
            encoding="utf-8",
        )
    if written_component_index_path is not None:
        written_component_index_path.write_text(
            json.dumps(
                {
                    "source": str(component_index_path or portal_bundle_path),
                    "atlas_id": inferred_atlas_id,
                    "components": components,
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
    _write_csv(collections_path, collections)
    _write_csv(datasets_path, datasets)
    _write_csv(samples_path, samples)
    _write_csv(assets_path, assets)

    build_layered_catalog(
        collections_path=collections_path,
        datasets_path=datasets_path,
        samples_path=samples_path if samples else None,
        assets_path=assets_path,
        output=layered_catalog_path,
    )
    validation = validate_layered_catalog_file(layered_catalog_path)
    validation_report_path = output_dir / "validation.json"
    validation_data = json.loads(validation.path.read_text(encoding="utf-8"))
    validation_report_path.write_text(
        json.dumps(validation_data, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    return HTANWatchResult(
        output_dir=output_dir,
        collections_path=collections_path,
        datasets_path=datasets_path,
        samples_path=samples_path,
        assets_path=assets_path,
        component_index_path=written_component_index_path,
        metadata_discovery_path=metadata_discovery_path,
        layered_catalog_path=layered_catalog_path,
        validation_report_path=validation_report_path,
        sample_count=len(samples),
        dataset_count=len(datasets),
        component_count=len(components),
        file_asset_count=len(file_assets),
    )


def discover_htan_metadata_exports(metadata_dirs: list[Path]) -> dict[str, Any]:
    """Classify local HTAN/Synapse metadata export files from one or more directories."""

    discovered: dict[str, Any] = {
        "metadata_dirs": [path.resolve() for path in metadata_dirs],
        "biospecimens": None,
        "component_index": None,
        "portal_bundle": None,
        "file_manifests": [],
        "ignored": [],
    }
    for metadata_dir in metadata_dirs:
        root = metadata_dir.resolve()
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"HTAN metadata directory not found: {metadata_dir}")
        for path in sorted(item for item in root.rglob("*") if item.is_file()):
            kind = _classify_metadata_export(path)
            if kind == "biospecimens" and discovered["biospecimens"] is None:
                discovered["biospecimens"] = path
            elif kind == "component_index" and discovered["component_index"] is None:
                discovered["component_index"] = path
            elif kind == "portal_bundle" and discovered["portal_bundle"] is None:
                discovered["portal_bundle"] = path
            elif kind == "file_manifest":
                discovered["file_manifests"].append(path)
            else:
                discovered["ignored"].append({"path": path, "reason": kind or "unrecognized"})
    return discovered


def _metadata_discovery_report(discovered: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "bioframe.htan_metadata_discovery.v1",
        "metadata_dirs": [str(path) for path in discovered.get("metadata_dirs", [])],
        "biospecimens": str(discovered["biospecimens"]) if discovered.get("biospecimens") else None,
        "component_index": str(discovered["component_index"]) if discovered.get("component_index") else None,
        "portal_bundle": str(discovered["portal_bundle"]) if discovered.get("portal_bundle") else None,
        "file_manifests": [str(path) for path in discovered.get("file_manifests", [])],
        "ignored": [
            {"path": str(item.get("path")), "reason": item.get("reason")}
            for item in discovered.get("ignored", [])
        ],
        "summary": {
            "file_manifest_count": len(discovered.get("file_manifests", [])),
            "ignored_count": len(discovered.get("ignored", [])),
        },
    }


def _classify_metadata_export(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in {".tsv", ".tab", ".csv"}:
        headers = _table_headers(path)
        if _has_any(headers, "HTAN Biospecimen ID", "HTAN Parent ID", "Participant ID") and _has_any(
            headers,
            "Biospecimen Type",
            "Analyte Type",
            "Tumor Tissue Type",
            "Preservation Method",
        ):
            return "biospecimens"
        if _has_any(headers, "Synapse ID", "synapseId", "Entity ID", "entityId") and _has_any(
            headers,
            "File Name",
            "filename",
            "name",
            "parentId",
            "Parent Synapse ID",
        ):
            return "file_manifest"
        return "table_unrecognized"
    if suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return "json_unreadable"
        if _looks_like_component_index(data):
            return "component_index"
        return "json_unrecognized"
    if suffix in {".js", ".html", ".txt"}:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return "text_unreadable"
        if "JSON.parse" in text and "synapseId" in text and "component" in text:
            return "portal_bundle"
        return "text_unrecognized"
    return "unsupported_extension"


def _table_headers(path: Path) -> set[str]:
    delimiter = "\t" if path.suffix.lower() in {".tsv", ".tab"} else ","
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        try:
            return {str(value).strip() for value in next(reader)}
        except StopIteration:
            return set()


def _has_any(headers: set[str], *candidates: str) -> bool:
    lowered = {header.lower() for header in headers}
    return any(candidate.lower() in lowered for candidate in candidates)


def _looks_like_component_index(data: Any) -> bool:
    if isinstance(data, dict) and "components" in data:
        return isinstance(data.get("components"), list) and any(_looks_like_component(row) for row in data["components"])
    if isinstance(data, dict):
        return any(isinstance(value, list) and any(_looks_like_component(row) for row in value) for value in data.values())
    return False


def _looks_like_component(row: Any) -> bool:
    return isinstance(row, dict) and bool(row.get("component")) and bool(row.get("synapseId") or row.get("synapse_id"))


def _read_table(path: Path) -> list[dict[str, str]]:
    delimiter = "\t" if path.suffix.lower() in {".tsv", ".tab"} else ","
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle, delimiter=delimiter)]


def _collection_record(atlas_id: str, atlas_name: str) -> dict[str, Any]:
    return {
        "collection_id": _safe_id(f"htan_{atlas_id}"),
        "title": atlas_name,
        "source_type": "portal_export",
        "provider": "Human Tumor Atlas Network",
        "landing_page": HTAN_PORTAL_URL,
        "download_page": HTAN_PORTAL_URL,
        "description": f"HTAN offline metadata export for {atlas_name}.",
        "license": "unknown",
        "redistributable": False,
        "access_type": "mixed",
        "access_controlled": True,
        "terms_url": "https://humantumoratlas.org/",
        "controlled_access_repository": "dbGaP/Synapse controlled access possible",
        "citation": "Human Tumor Atlas Network Data Portal",
        "notes": "Generated from local HTAN metadata export; file-level assets require a separate files export.",
    }


def _dataset_record(
    dataset_id: str,
    atlas_id: str,
    atlas_name: str,
    rows: list[dict[str, str]],
) -> dict[str, Any]:
    analytes = sorted(_nonempty_values(rows, "Analyte Type"))
    biospecimen_types = sorted(_nonempty_values(rows, "Biospecimen Type"))
    preservation = sorted(_nonempty_values(rows, "Preservation Method"))
    tumor_types = sorted(_nonempty_values(rows, "Tumor Tissue Type"))
    return {
        "dataset_id": dataset_id,
        "collection_id": _safe_id(f"htan_{atlas_id}"),
        "title": f"{atlas_name} biospecimen metadata",
        "study_name": atlas_name,
        "omics_domain": "single_cell_omics",
        "data_level": "metadata",
        "source_format": "tsv",
        "license": "unknown",
        "redistributable": False,
        "access_type": "mixed",
        "access_controlled": True,
        "organism": "human",
        "sample_type": " | ".join(biospecimen_types[:8]),
        "preservation": " | ".join(preservation[:8]),
        "platform": "HTAN",
        "technology": "HTAN metadata export",
        "assay": "biospecimen_metadata",
        "modalities": "metadata",
        "has_annotations": True,
        "donor_count": len(_nonempty_values(rows, "Participant ID")),
        "sample_count": len(rows),
        "biospecimen_count": len(_nonempty_values(rows, "HTAN Biospecimen ID")),
        "citation": "Human Tumor Atlas Network Data Portal",
        "notes": (
            "Dataset inferred from HTAN biospecimen export. "
            f"Analyte types: {'; '.join(analytes[:8]) or 'not recorded'}. "
            f"Tumor tissue types: {'; '.join(tumor_types[:8]) or 'not recorded'}."
        ),
        "priority": "high",
    }


def _sample_record(row: dict[str, str], dataset_id: str) -> dict[str, Any]:
    notes = _join_notes(
        {
            "htan_parent_id": row.get("HTAN Parent ID"),
            "timepoint_label": row.get("Timepoint Label"),
            "adjacent_biospecimen_ids": row.get("Adjacent Biospecimen IDs"),
            "source_htan_biospecimen_id": row.get("Source HTAN Biospecimen ID"),
            "site_data_source": row.get("Site Data Source"),
            "analyte_type": row.get("Analyte Type"),
            "histologic_morphology_code": row.get("Histologic Morphology Code"),
            "topography_code": row.get("Topography Code"),
            "additional_topography": row.get("Additional Topography"),
            "synapse_id": row.get("Synapse ID"),
            "level": row.get("Level"),
        }
    )
    return {
        "sample_id": _value(row, "HTAN Biospecimen ID"),
        "dataset_id": dataset_id,
        "donor_id": _value(row, "Participant ID"),
        "biospecimen_id": _value(row, "HTAN Biospecimen ID"),
        "organism": "human",
        "disease": "cancer",
        "cancer_type": _value(row, "Histologic Morphology Code"),
        "tumor_site": _value(row, "Topography Code") or _value(row, "Additional Topography"),
        "sample_type": _value(row, "Biospecimen Type"),
        "preservation": _value(row, "Preservation Method"),
        "spatial_region": _value(row, "Specimen Laterality"),
        "notes": notes,
    }


def _metadata_asset_record(
    *,
    dataset_id: str,
    biospecimens_path: Path,
    sample_count: int,
) -> dict[str, Any]:
    return {
        "asset_id": "htan_biospecimens_metadata",
        "dataset_id": dataset_id,
        "asset_type": "metadata_table",
        "asset_format": "tsv" if biospecimens_path.suffix.lower() in {".tsv", ".tab"} else "csv",
        "local_path": str(biospecimens_path),
        "access_type": "open",
        "access_controlled": False,
        "license": "unknown",
        "redistributable": False,
        "is_primary": True,
        "notes": f"Local HTAN biospecimen metadata export containing {sample_count} rows.",
    }


def _component_dataset_record(
    *,
    atlas_id: str,
    atlas_name: str,
    component: dict[str, Any],
) -> dict[str, Any]:
    component_name = str(component.get("component") or "component")
    synapse_id = str(component.get("synapseId") or component.get("synapse_id") or "")
    dataset_id = _safe_id(f"htan_{atlas_id}_{component_name}_{synapse_id}")
    domain, assay, modalities = _infer_component_metadata(component_name)
    return {
        "dataset_id": dataset_id,
        "collection_id": _safe_id(f"htan_{atlas_id}"),
        "title": f"{atlas_name} {component_name} component",
        "study_name": atlas_name,
        "accession": synapse_id,
        "omics_domain": domain,
        "data_level": _infer_component_level(component_name),
        "source_format": "synapse",
        "source_url": f"{SYNAPSE_URL_PREFIX}{synapse_id}" if synapse_id else None,
        "download_page": f"{SYNAPSE_URL_PREFIX}{synapse_id}" if synapse_id else HTAN_PORTAL_URL,
        "license": "unknown",
        "redistributable": False,
        "access_type": "mixed",
        "access_controlled": True,
        "organism": "human",
        "disease": "cancer",
        "platform": "HTAN",
        "technology": component_name,
        "assay": assay,
        "modalities": modalities,
        "has_spatial_coordinates": domain == "spatial_omics",
        "has_morphology_image": _component_has_image(component_name),
        "has_annotations": domain == "metadata",
        "citation": "Human Tumor Atlas Network Data Portal",
        "notes": (
            "Dataset inferred from HTAN portal component index. "
            f"Synapse entity: {synapse_id or 'not recorded'}; "
            f"portal numItems: {component.get('numItems', 'not recorded')}."
        ),
        "priority": "high" if domain in {"spatial_omics", "single_cell_omics"} else "medium",
    }


def _component_asset_record(dataset_id: str, component: dict[str, Any]) -> dict[str, Any]:
    component_name = str(component.get("component") or "component")
    synapse_id = _component_synapse_id(component)
    return {
        "asset_id": _safe_id(synapse_id or component_name),
        "dataset_id": dataset_id,
        "asset_type": "synapse_component",
        "asset_format": "synapse_entity",
        "source_url": f"{SYNAPSE_URL_PREFIX}{synapse_id}" if synapse_id else HTAN_PORTAL_URL,
        "source_download_page": HTAN_PORTAL_URL,
        "access_type": "mixed",
        "access_controlled": True,
        "license": "unknown",
        "redistributable": False,
        "is_primary": True,
        "notes": (
            f"HTAN portal component {component_name}; "
            f"portal numItems={component.get('numItems', 'not recorded')}. "
            "Expand through Synapse table/folder APIs in a network environment that can access Synapse."
        ),
    }


def _file_assets_from_manifests(
    manifest_paths: list[Path],
    *,
    atlas_id: str,
    atlas_name: str,
    datasets: list[dict[str, Any]],
    component_dataset_by_synapse_id: dict[str, dict[str, Any]],
    sample_keys: set[str],
) -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
    dataset_by_id = {dataset["dataset_id"]: dataset for dataset in datasets}
    for manifest_path in manifest_paths:
        rows = _read_table(manifest_path)
        for index, row in enumerate(rows, start=1):
            dataset = _dataset_for_file_row(
                row,
                atlas_id=atlas_id,
                atlas_name=atlas_name,
                component_dataset_by_synapse_id=component_dataset_by_synapse_id,
                dataset_by_id=dataset_by_id,
                datasets=datasets,
            )
            assets.append(
                _file_asset_record(
                    row,
                    dataset_id=dataset["dataset_id"],
                    manifest_path=manifest_path,
                    row_index=index,
                    sample_keys=sample_keys,
                )
            )
    return assets


def _dataset_for_file_row(
    row: dict[str, str],
    *,
    atlas_id: str,
    atlas_name: str,
    component_dataset_by_synapse_id: dict[str, dict[str, Any]],
    dataset_by_id: dict[str, dict[str, Any]],
    datasets: list[dict[str, Any]],
) -> dict[str, Any]:
    parent_synapse_id = _row_value(
        row,
        "parentId",
        "parent_id",
        "Parent ID",
        "Parent Synapse ID",
        "Component Synapse ID",
        "Component Synapse Id",
        "component_synapse_id",
        "Table Synapse ID",
    )
    if parent_synapse_id and parent_synapse_id in component_dataset_by_synapse_id:
        return component_dataset_by_synapse_id[parent_synapse_id]

    component_name = _row_value(
        row,
        "Component",
        "component",
        "Data Type",
        "dataType",
        "Assay",
        "assay",
        "File Format",
        "fileFormat",
    ) or "file_manifest"
    file_synapse_id = _row_synapse_id(row) or _safe_id(_row_value(row, "File Name", "name", "filename") or "file")
    dataset_id = _safe_id(f"htan_{atlas_id}_{component_name}_{file_synapse_id}_files")
    if dataset_id not in dataset_by_id:
        domain, assay, modalities = _infer_component_metadata(component_name)
        dataset = {
            "dataset_id": dataset_id,
            "collection_id": _safe_id(f"htan_{atlas_id}"),
            "title": f"{atlas_name} {component_name} files",
            "study_name": atlas_name,
            "accession": parent_synapse_id or file_synapse_id,
            "omics_domain": domain,
            "data_level": _infer_component_level(component_name),
            "source_format": "synapse_file_manifest",
            "source_url": f"{SYNAPSE_URL_PREFIX}{parent_synapse_id}" if parent_synapse_id else HTAN_PORTAL_URL,
            "download_page": HTAN_PORTAL_URL,
            "license": "unknown",
            "redistributable": False,
            "access_type": "mixed",
            "access_controlled": True,
            "organism": "human",
            "disease": "cancer",
            "platform": "HTAN",
            "technology": component_name,
            "assay": assay,
            "modalities": modalities,
            "has_spatial_coordinates": domain == "spatial_omics",
            "has_morphology_image": _component_has_image(component_name),
            "has_annotations": True,
            "citation": "Human Tumor Atlas Network Data Portal",
            "notes": "Dataset inferred from a local HTAN/Synapse file manifest export.",
            "priority": "high" if domain in {"spatial_omics", "single_cell_omics"} else "medium",
        }
        datasets.append(dataset)
        dataset_by_id[dataset_id] = dataset
    return dataset_by_id[dataset_id]


def _file_asset_record(
    row: dict[str, str],
    *,
    dataset_id: str,
    manifest_path: Path,
    row_index: int,
    sample_keys: set[str],
) -> dict[str, Any]:
    synapse_id = _row_synapse_id(row)
    filename = _row_value(row, "File Name", "fileName", "filename", "name", "Name")
    asset_id = _safe_id(synapse_id or filename or f"{manifest_path.stem}_{row_index}")
    checksum = _row_value(row, "md5", "MD5", "checksum", "Checksum", "etag", "ETag")
    biospecimen_id = _row_value(
        row,
        "HTAN Biospecimen ID",
        "Biospecimen ID",
        "biospecimenId",
        "biospecimen_id",
        "sample_id",
        "Sample ID",
    )
    matched_biospecimen_id = biospecimen_id if biospecimen_id in sample_keys else None
    notes = _join_notes(
        {
            "file_name": filename,
            "source_manifest": str(manifest_path),
            "manifest_row": str(row_index),
            "htan_biospecimen_id": biospecimen_id,
            "matched_biospecimen_id": matched_biospecimen_id,
            "parent_synapse_id": _row_value(row, "parentId", "parent_id", "Parent ID", "Parent Synapse ID"),
            "component": _row_value(row, "Component", "component", "Data Type", "dataType", "Assay", "assay"),
            "htan_data_file_id": _row_value(row, "HTAN Data File ID", "Data File ID", "data_file_id"),
            "htan_parent_id": _row_value(row, "HTAN Parent ID", "Parent Biospecimen ID"),
        }
    )
    return {
        "asset_id": asset_id,
        "dataset_id": dataset_id,
        "asset_type": "file",
        "asset_format": _infer_file_format(row, filename),
        "source_url": f"{SYNAPSE_URL_PREFIX}{synapse_id}" if synapse_id else HTAN_PORTAL_URL,
        "source_download_page": HTAN_PORTAL_URL,
        "checksum": checksum,
        "checksum_algorithm": _infer_checksum_algorithm(checksum),
        "bytes": _row_int(row, "Size", "size", "contentSize", "File Size", "file_size", "bytes"),
        "access_type": _infer_file_access_type(row),
        "access_controlled": _infer_file_access_controlled(row),
        "license": "unknown",
        "redistributable": False,
        "is_primary": True,
        "notes": notes,
    }


def _read_component_index(
    component_index_path: Path | None,
    portal_bundle_path: Path | None,
) -> dict[str, list[dict[str, Any]]]:
    if component_index_path is not None:
        data = json.loads(component_index_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "components" in data and "atlas_id" in data:
            return {str(data["atlas_id"]): _ensure_component_list(data["components"])}
        if isinstance(data, dict):
            return {str(key): _ensure_component_list(value) for key, value in data.items()}
        raise ValueError(f"HTAN component index must be a JSON object: {component_index_path}")
    if portal_bundle_path is not None:
        return _parse_portal_bundle(portal_bundle_path)
    return {}


def _parse_portal_bundle(path: Path) -> dict[str, list[dict[str, Any]]]:
    text = path.read_text(encoding="utf-8")
    match = re.search(r"JSON\.parse\('(.+?)'\)", text)
    if not match:
        raise ValueError(f"could not find HTAN atlas component JSON in {path}")
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        data = json.loads(bytes(match.group(1), "utf-8").decode("unicode_escape"))
    if not isinstance(data, dict):
        raise ValueError(f"HTAN atlas component JSON in {path} must be an object")
    return {str(key): _ensure_component_list(value) for key, value in data.items()}


def _ensure_component_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("HTAN atlas component entries must be lists")
    components: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("HTAN atlas component rows must be objects")
        if item.get("component") and (item.get("synapseId") or item.get("synapse_id")):
            components.append(item)
    return components


def _first_atlas_id(atlas_components: dict[str, list[dict[str, Any]]]) -> str | None:
    return next(iter(atlas_components), None)


def _components_for_atlas(
    atlas_components: dict[str, list[dict[str, Any]]],
    atlas_id: str,
) -> list[dict[str, Any]]:
    if not atlas_components:
        return []
    if atlas_id in atlas_components:
        return atlas_components[atlas_id]
    normalized = atlas_id.lower()
    for key, value in atlas_components.items():
        if key.lower() == normalized:
            return value
    raise ValueError(f"atlas_id {atlas_id!r} was not found in HTAN component index")


def _infer_component_metadata(component_name: str) -> tuple[str, str, str]:
    normalized = component_name.lower()
    if any(term in normalized for term in ("imaging", "visium", "xenium", "merfish", "codex", "cycif", "mibi", "imc")):
        if "imaging" in normalized:
            return "spatial_omics", "imaging", "morphology_image"
        return "spatial_omics", component_name, "transcriptomics|morphology_image|spatial_coordinates"
    if any(term in normalized for term in ("scrna", "scdna", "scatac", "singlecell", "single-cell")):
        if "scdna" in normalized:
            return "single_cell_omics", "scDNA-seq", "genomics"
        if "scatac" in normalized:
            return "single_cell_omics", "scATAC-seq", "chromatin_accessibility"
        return "single_cell_omics", "scRNA-seq", "transcriptomics"
    if "bulkdna" in normalized:
        return "bulk_omics", "BulkDNA-seq", "genomics"
    if "bulkrna" in normalized or "bulk" in normalized:
        return "bulk_omics", "BulkRNA-seq", "transcriptomics"
    return "metadata", component_name, "metadata"


def _infer_component_level(component_name: str) -> str:
    match = re.search(r"level\s*([0-9]+)", component_name, flags=re.IGNORECASE)
    if match:
        return f"Level {match.group(1)}"
    match = re.search(r"level([0-9]+)", component_name, flags=re.IGNORECASE)
    if match:
        return f"Level {match.group(1)}"
    return "metadata" if _infer_component_metadata(component_name)[0] == "metadata" else "unknown"


def _component_has_image(component_name: str) -> bool:
    normalized = component_name.lower()
    return any(term in normalized for term in ("imaging", "visium", "xenium", "merfish", "codex", "cycif", "mibi", "imc"))


def _component_synapse_id(component: dict[str, Any]) -> str:
    return str(component.get("synapseId") or component.get("synapse_id") or "")


def _row_synapse_id(row: dict[str, str]) -> str | None:
    return _row_value(
        row,
        "Synapse ID",
        "Synapse Id",
        "synapseId",
        "synapse_id",
        "id",
        "Id",
        "Entity ID",
        "entityId",
    )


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


def _infer_file_format(row: dict[str, str], filename: str | None) -> str:
    value = _row_value(row, "File Format", "fileFormat", "format", "Format", "dataFileFormat")
    if value:
        return value
    if filename and "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return "unknown"


def _infer_checksum_algorithm(checksum: str | None) -> str | None:
    if not checksum:
        return None
    if re.fullmatch(r"[0-9a-fA-F]{32}", checksum):
        return "md5"
    if re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
        return "sha256"
    return None


def _infer_file_access_type(row: dict[str, str]) -> str:
    value = _row_value(row, "Access", "access", "accessType", "Access Type", "consortium")
    if not value:
        return "mixed"
    normalized = value.lower()
    if "controlled" in normalized or "dbgap" in normalized:
        return "controlled"
    if "open" in normalized or "public" in normalized:
        return "open"
    return "mixed"


def _infer_file_access_controlled(row: dict[str, str]) -> bool:
    access_type = _infer_file_access_type(row)
    if access_type == "controlled":
        return True
    value = _row_value(row, "access_controlled", "controlled_access", "Controlled Access", "isControlled")
    if not value:
        return access_type == "mixed"
    return value.lower() in {"1", "true", "yes", "y", "controlled"}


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


def _csv_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value


def _first_nonempty(rows: list[dict[str, str]], key: str) -> str | None:
    for row in rows:
        value = _clean(row.get(key))
        if value:
            return value
    return None


def _nonempty_values(rows: list[dict[str, str]], key: str) -> set[str]:
    values: set[str] = set()
    for row in rows:
        value = _clean(row.get(key))
        if value:
            values.add(value)
    return values


def _value(row: dict[str, str], key: str) -> str | None:
    return _clean(row.get(key))


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"unknown", "not reported", "not specified", "not applicable"}:
        return None
    return text


def _join_notes(values: dict[str, str | None]) -> str:
    parts = [f"{key}={value}" for key, value in values.items() if _clean(value)]
    return "; ".join(parts)


def _safe_id(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "_" for char in value.strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "htan"
