"""Offline CELLxGENE Discover metadata watcher."""

from __future__ import annotations

import csv
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bioframe.datasetops import build_layered_catalog, validate_layered_catalog_file


CELLXGENE_URL = "https://cellxgene.cziscience.com/"
CELLXGENE_API_COLLECTIONS_URL = "https://api.cellxgene.cziscience.com/curation/v1/collections"
CELLXGENE_TERMS_URL = "https://cellxgene.cziscience.com/tos/"


@dataclass(frozen=True)
class CellxgeneWatchResult:
    output_dir: Path
    collections_path: Path
    datasets_path: Path
    samples_path: Path
    assets_path: Path
    layered_catalog_path: Path
    validation_report_path: Path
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
            "dataset_count": self.dataset_count,
            "sample_count": self.sample_count,
            "asset_count": self.asset_count,
        }


def watch_cellxgene_offline(output_dir: Path, *, manifest_paths: list[Path]) -> CellxgeneWatchResult:
    """Build a layered DatasetOps catalog from local CELLxGENE metadata manifests."""

    if not manifest_paths:
        raise ValueError("CELLxGENE watcher requires at least one --manifest")

    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, str]] = []
    for manifest_path in manifest_paths:
        for row in _read_table(manifest_path):
            rows.append({**row, "_source_manifest": str(manifest_path)})
    if not rows:
        raise ValueError("CELLxGENE manifest inputs did not contain any rows")

    collections = [_collection_record()]
    datasets = _dataset_records(rows)
    dataset_ids = {dataset["dataset_id"] for dataset in datasets}
    samples = _sample_records(rows, dataset_ids)
    assets = _asset_records(rows, dataset_ids)

    collections_path = output_dir / "collections.cellxgene.csv"
    datasets_path = output_dir / "datasets.cellxgene.csv"
    samples_path = output_dir / "samples.cellxgene.csv"
    assets_path = output_dir / "assets.cellxgene.csv"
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

    return CellxgeneWatchResult(
        output_dir=output_dir,
        collections_path=collections_path,
        datasets_path=datasets_path,
        samples_path=samples_path,
        assets_path=assets_path,
        layered_catalog_path=layered_catalog_path,
        validation_report_path=validation_report_path,
        dataset_count=len(datasets),
        sample_count=len(samples),
        asset_count=len(assets),
    )


def export_cellxgene_discover_api_manifest(
    output_path: Path,
    *,
    api_url: str = CELLXGENE_API_COLLECTIONS_URL,
    collection_ids: list[str] | None = None,
    limit_collections: int | None = None,
    limit_datasets: int | None = None,
    max_asset_bytes: int | None = None,
    redistributable: bool = False,
    license_id: str = "unknown",
) -> dict[str, Any]:
    """Fetch CELLxGENE Discover public metadata and write a watcher manifest.

    The Discover API exposes H5AD asset URLs and file sizes, but dataset-level
    redistribution rights are not represented in the API payload. The default is
    therefore recipe-only (`redistributable=false`) until a curator adds explicit
    license evidence.
    """

    data = _fetch_json(api_url)
    data = _expand_cellxgene_collection_details(
        data,
        api_url=api_url,
        collection_ids=collection_ids,
        limit_collections=limit_collections,
    )
    rows = cellxgene_discover_api_manifest_rows(
        data,
        collection_ids=collection_ids,
        limit_collections=limit_collections,
        limit_datasets=limit_datasets,
        max_asset_bytes=max_asset_bytes,
        redistributable=redistributable,
        license_id=license_id,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _write_table(output_path, rows)
    return {
        "status": "ok",
        "output_path": str(output_path),
        "collection_count": len({row["collection_id"] for row in rows}),
        "dataset_count": len({row["dataset_id"] for row in rows}),
        "asset_count": len(rows),
        "api_url": api_url,
    }


def cellxgene_discover_api_manifest_rows(
    data: Any,
    *,
    collection_ids: list[str] | None = None,
    limit_collections: int | None = None,
    limit_datasets: int | None = None,
    max_asset_bytes: int | None = None,
    redistributable: bool = False,
    license_id: str = "unknown",
) -> list[dict[str, Any]]:
    """Convert CELLxGENE Discover API JSON into the offline watcher TSV schema."""

    collections = data if isinstance(data, list) else [data]
    selected_ids = set(collection_ids or [])
    rows: list[dict[str, Any]] = []
    kept_collections = 0
    kept_datasets = 0
    for collection in collections:
        if not isinstance(collection, dict):
            continue
        collection_id = str(collection.get("collection_id") or "").strip()
        if selected_ids and collection_id not in selected_ids:
            continue
        kept_collections += 1
        if limit_collections is not None and kept_collections > limit_collections:
            break
        collection_url = str(collection.get("collection_url") or _collection_url(collection_id))
        collection_name = str(collection.get("name") or collection.get("title") or collection_id)
        collection_doi = str(collection.get("doi") or "")
        for dataset in collection.get("datasets") or []:
            if not isinstance(dataset, dict):
                continue
            dataset_id = str(dataset.get("dataset_id") or "").strip()
            if not dataset_id:
                continue
            assets = [
                asset for asset in (dataset.get("assets") or [])
                if isinstance(asset, dict)
                and str(asset.get("filetype") or "").lower() == "h5ad"
                and str(asset.get("url") or "").strip()
            ]
            if not assets:
                continue
            h5ad_assets = []
            for asset in assets:
                filesize = _int_or_none(asset.get("filesize"))
                if max_asset_bytes is not None and filesize is not None and filesize > max_asset_bytes:
                    continue
                h5ad_assets.append(asset)
            if not h5ad_assets:
                continue
            kept_datasets += 1
            if limit_datasets is not None and kept_datasets > limit_datasets:
                return rows
            for asset in h5ad_assets:
                url = str(asset.get("url") or "").strip()
                filesize = _int_or_none(asset.get("filesize"))
                dataset_version_id = str(dataset.get("dataset_version_id") or _filename(url) or dataset_id)
                rows.append(
                    {
                        "dataset_id": dataset_id,
                        "dataset_version_id": dataset_version_id,
                        "dataset_title": dataset.get("title") or dataset_id,
                        "collection_name": collection_name,
                        "collection_id": collection_id,
                        "collection_version_id": collection.get("collection_version_id") or "",
                        "organism": _labels(dataset.get("organism")),
                        "tissue": _labels(dataset.get("tissue")),
                        "disease": _labels(dataset.get("disease")),
                        "assay": _labels(dataset.get("assay")),
                        "cell_count": dataset.get("cell_count") or "",
                        "donor_count": _list_count(dataset.get("donor_id")),
                        "sample_id": _first_list_value(dataset.get("donor_id")) or dataset_id,
                        "sample_title": _first_list_value(dataset.get("donor_id")) or dataset_id,
                        "h5ad_url": url,
                        "bytes": filesize if filesize is not None else "",
                        "license": license_id,
                        "redistributable": redistributable,
                        "terms_url": CELLXGENE_TERMS_URL,
                        "citation": dataset.get("citation") or "",
                        "doi": collection_doi,
                        "dataset_url": collection_url,
                        "published_at": dataset.get("published_at") or collection.get("published_at") or "",
                        "last_updated": dataset.get("revised_at") or collection.get("revised_at") or "",
                    }
                )
    return rows


def _collection_record() -> dict[str, Any]:
    return {
        "collection_id": "cellxgene_discover",
        "title": "CZ CELLxGENE Discover",
        "source_type": "repository_manifest",
        "provider": "CZ CELLxGENE",
        "landing_page": CELLXGENE_URL,
        "download_page": CELLXGENE_URL,
        "description": "CELLxGENE Discover dataset metadata imported from local manifests.",
        "license": "mixed",
        "redistributable": False,
        "access_type": "open",
        "access_controlled": False,
        "terms_url": CELLXGENE_URL,
        "citation": "CZ CELLxGENE Discover",
        "notes": "Dataset-level licenses and redistribution status require per-dataset review.",
    }


def _fetch_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "bioframe-datasetops/0.1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def _expand_cellxgene_collection_details(
    data: Any,
    *,
    api_url: str,
    collection_ids: list[str] | None,
    limit_collections: int | None,
) -> Any:
    if not isinstance(data, list):
        return data
    selected_ids = set(collection_ids or [])
    base_url = api_url.rstrip("/")
    details: list[dict[str, Any]] = []
    for collection in data:
        if not isinstance(collection, dict):
            continue
        collection_id = str(collection.get("collection_id") or "").strip()
        if not collection_id or (selected_ids and collection_id not in selected_ids):
            continue
        if limit_collections is not None and len(details) >= limit_collections:
            break
        if _collection_has_asset_details(collection):
            details.append(collection)
            continue
        details.append(_fetch_json(f"{base_url}/{collection_id}"))
    return details


def _collection_has_asset_details(collection: dict[str, Any]) -> bool:
    for dataset in collection.get("datasets") or []:
        if isinstance(dataset, dict) and dataset.get("assets"):
            return True
    return False


def _collection_url(collection_id: str) -> str:
    if not collection_id:
        return CELLXGENE_URL
    return urllib.parse.urljoin(CELLXGENE_URL, f"collections/{collection_id}")


def _dataset_records(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    by_dataset: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        dataset_key = _dataset_key(row)
        if dataset_key:
            by_dataset.setdefault(dataset_key, []).append(row)

    datasets: list[dict[str, Any]] = []
    for dataset_key in sorted(by_dataset):
        group = by_dataset[dataset_key]
        title = _first_value(group, "dataset_title", "Dataset Title", "title", "Title") or dataset_key
        collection_name = _first_value(group, "collection_name", "Collection Name", "collection_title")
        assay = _first_value(group, "assay", "Assay", "assay_ontology_term", "assay_ontology_term_label") or "single-cell transcriptomics"
        modalities = _infer_modalities(group, assay)
        cell_count = _first_int(group, "cell_count", "Cell Count", "n_cells", "cell_count_total")
        donor_count = _first_int(group, "donor_count", "Donor Count", "n_donors")
        sample_count = _first_int(group, "sample_count", "Sample Count", "n_samples")
        datasets.append(
            {
                "dataset_id": _safe_id(dataset_key),
                "collection_id": "cellxgene_discover",
                "title": title,
                "study_name": collection_name or title,
                "accession": _first_value(group, "dataset_id", "dataset_uuid", "Dataset ID", "Dataset UUID") or dataset_key,
                "omics_domain": "single_cell_omics",
                "data_level": _first_value(group, "data_level", "Data Level") or "processed",
                "source_format": "cellxgene_manifest",
                "source_url": _dataset_url(group, dataset_key),
                "download_page": _dataset_url(group, dataset_key),
                "license": _first_value(group, "license", "License", "license_id") or "unknown",
                "redistributable": _bool_value(_first_value(group, "redistributable", "Redistributable", "can_redistribute")),
                "access_type": "open",
                "access_controlled": False,
                "organism": _first_value(group, "organism", "Organism", "species", "Species"),
                "organism_ontology_id": _first_value(group, "organism_ontology_id", "Organism Ontology ID"),
                "tissue": _first_value(group, "tissue", "Tissue", "tissue_general", "Tissue General"),
                "tissue_ontology_id": _first_value(group, "tissue_ontology_id", "Tissue Ontology ID"),
                "disease": _first_value(group, "disease", "Disease"),
                "disease_ontology_id": _first_value(group, "disease_ontology_id", "Disease Ontology ID"),
                "sample_type": _first_value(group, "sample_type", "Sample Type"),
                "development_stage": _first_value(group, "development_stage", "Development Stage"),
                "platform": _first_value(group, "platform", "Platform", "library_platform"),
                "technology": assay,
                "assay": assay,
                "modalities": modalities,
                "has_spatial_coordinates": False,
                "has_morphology_image": False,
                "has_annotations": True,
                "reference_genome": _first_value(group, "reference_genome", "Reference Genome", "genome"),
                "matrix_unit": _first_value(group, "matrix_unit", "Matrix Unit") or "counts",
                "donor_count": donor_count,
                "sample_count": sample_count,
                "cell_count": cell_count,
                "feature_count": _first_int(group, "feature_count", "Feature Count", "n_genes", "n_features"),
                "citation": _first_value(group, "citation", "Citation", "publication", "Publication"),
                "publication_doi": _first_value(group, "doi", "DOI", "publication_doi"),
                "pmid": _first_value(group, "pmid", "PMID", "pubmed_id"),
                "release": _first_value(group, "release", "Release", "dataset_version", "Dataset Version"),
                "last_updated": _first_value(group, "last_updated", "Last Updated", "updated_at"),
                "notes": _join_notes(
                    {
                        "collection_name": collection_name,
                        "collection_id": _first_value(group, "collection_id", "collection_uuid", "Collection ID"),
                        "source_manifest": _first_value(group, "_source_manifest"),
                    }
                ),
                "priority": "high",
            }
        )
    return datasets


def _sample_records(rows: list[dict[str, str]], dataset_ids: set[str]) -> list[dict[str, Any]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        dataset_key = _dataset_key(row)
        sample_id = _sample_key(row)
        if not dataset_key or not sample_id:
            continue
        dataset_id = _safe_id(dataset_key)
        if dataset_id not in dataset_ids:
            continue
        key = (dataset_id, sample_id)
        records.setdefault(
            key,
            {
                "sample_id": sample_id,
                "dataset_id": dataset_id,
                "donor_id": _row_value(row, "donor_id", "Donor ID", "subject_id"),
                "biospecimen_id": _row_value(row, "biospecimen_id", "Biospecimen ID", "sample_id"),
                "organism": _row_value(row, "organism", "Organism", "species"),
                "tissue": _row_value(row, "tissue", "Tissue", "tissue_general"),
                "disease": _row_value(row, "disease", "Disease"),
                "sample_type": _row_value(row, "sample_type", "Sample Type", "cell_type", "Cell Type"),
                "development_stage": _row_value(row, "development_stage", "Development Stage"),
                "notes": _join_notes(
                    {
                        "sample_title": _row_value(row, "sample_title", "Sample Title"),
                        "cell_count": _row_value(row, "sample_cell_count", "Sample Cell Count", "cell_count"),
                        "source_manifest": _row_value(row, "_source_manifest"),
                    }
                ),
            },
        )
    return list(records.values())


def _asset_records(rows: list[dict[str, str]], dataset_ids: set[str]) -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        dataset_key = _dataset_key(row)
        if not dataset_key:
            continue
        dataset_id = _safe_id(dataset_key)
        if dataset_id not in dataset_ids:
            continue
        for index, url in enumerate(_asset_urls(row), start=1):
            asset_id = _safe_id(_row_value(row, "asset_id", "Asset ID", "file_id") or _filename(url) or f"{dataset_key}_{index}")
            key = (dataset_id, asset_id)
            if key in seen:
                continue
            seen.add(key)
            assets.append(
                {
                    "asset_id": asset_id,
                    "dataset_id": dataset_id,
                    "sample_id": _sample_key(row),
                    "asset_type": _infer_asset_type(url),
                    "asset_format": _infer_asset_format(row, url),
                    "source_url": url,
                    "source_download_page": _dataset_url([row], dataset_key),
                    "checksum": _row_value(row, "checksum", "Checksum", "sha256", "md5"),
                    "checksum_algorithm": _checksum_algorithm(row),
                    "bytes": _row_int(row, "bytes", "size", "Size", "file_size"),
                    "access_type": "open",
                    "access_controlled": False,
                    "license": _row_value(row, "license", "License", "license_id") or "unknown",
                    "redistributable": _bool_value(_row_value(row, "redistributable", "Redistributable", "can_redistribute")),
                    "is_primary": True,
                    "notes": _join_notes(
                        {
                            "source_manifest": _row_value(row, "_source_manifest"),
                            "raw_asset": url,
                        }
                    ),
                }
            )
    return assets


def _read_table(path: Path) -> list[dict[str, str]]:
    delimiter = "\t" if path.suffix.lower() in {".tsv", ".tab"} else ","
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle, delimiter=delimiter)]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    _write_table(path, rows, delimiter=",")


def _write_table(path: Path, rows: list[dict[str, Any]], *, delimiter: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    if delimiter is None:
        delimiter = "\t" if path.suffix.lower() in {".tsv", ".tab"} else ","
    fieldnames: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter=delimiter)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _dataset_key(row: dict[str, str]) -> str | None:
    return _row_value(row, "dataset_id", "dataset_uuid", "Dataset ID", "Dataset UUID", "id", "soma_dataset_id")


def _sample_key(row: dict[str, str]) -> str | None:
    return _row_value(row, "sample_id", "Sample ID", "sample_uuid", "biosample_id", "donor_id")


def _asset_urls(row: dict[str, str]) -> list[str]:
    urls: list[str] = []
    for key, value in row.items():
        normalized = key.lower()
        if normalized in {
            "dataset_url",
            "url",
            "download_page",
            "source_download_page",
            "terms_url",
            "license_url",
            "landing_page",
            "collection_url",
        }:
            continue
        if any(term in normalized for term in ("h5ad", "url", "download", "asset", "file", "s3", "uri")):
            cleaned = _clean(value)
            if cleaned:
                urls.extend(_split_multi(cleaned))
    return [url for url in urls if url.startswith(("http://", "https://", "s3://", "gs://"))]


def _dataset_url(group: list[dict[str, str]], dataset_key: str) -> str:
    value = _first_value(group, "dataset_url", "Dataset URL", "url", "URL", "download_page")
    if value:
        return value
    return CELLXGENE_URL.rstrip("/") + f"/datasets/{dataset_key}"


def _infer_modalities(group: list[dict[str, str]], assay: str) -> str:
    value = _first_value(group, "modalities", "modality", "Modality")
    if value:
        return value
    text = " ".join(
        value
        for value in (
            assay,
            _first_value(group, "dataset_title", "Dataset Title", "title", "Title"),
            _first_value(group, "summary", "Summary", "description"),
        )
        if value
    ).lower()
    if any(term in text for term in ("atac", "multiome", "chromatin")):
        return "transcriptomics|chromatin_accessibility"
    return "transcriptomics"


def _infer_asset_type(url: str) -> str:
    if url.startswith(("s3://", "gs://")):
        return "cloud_object"
    return "h5ad" if url.lower().endswith(".h5ad") else "file"


def _infer_asset_format(row: dict[str, str], url: str) -> str:
    value = _row_value(row, "asset_format", "File Format", "format")
    if value:
        return value
    name = _filename(url)
    if name and "." in name:
        return name.rsplit(".", 1)[-1].lower()
    return "h5ad" if "h5ad" in url.lower() else "unknown"


def _checksum_algorithm(row: dict[str, str]) -> str | None:
    if _row_value(row, "sha256"):
        return "sha256"
    if _row_value(row, "md5"):
        return "md5"
    checksum = _row_value(row, "checksum", "Checksum")
    if not checksum:
        return None
    if re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
        return "sha256"
    if re.fullmatch(r"[0-9a-fA-F]{32}", checksum):
        return "md5"
    return None


def _filename(value: str) -> str | None:
    cleaned = value.rstrip("/")
    if "/" in cleaned:
        return cleaned.rsplit("/", 1)[-1]
    return cleaned or None


def _labels(value: Any) -> str:
    if isinstance(value, list):
        labels: list[str] = []
        for item in value:
            if isinstance(item, dict):
                label = _clean(item.get("label"))
            else:
                label = _clean(str(item))
            if label and label not in labels:
                labels.append(label)
        return "; ".join(labels)
    if isinstance(value, dict):
        return _clean(value.get("label")) or ""
    return _clean(str(value)) or ""


def _list_count(value: Any) -> int | str:
    if isinstance(value, list):
        return len([item for item in value if _clean(str(item))])
    return ""


def _first_list_value(value: Any) -> str | None:
    if isinstance(value, list):
        for item in value:
            cleaned = _clean(str(item))
            if cleaned:
                return cleaned
    return None


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(str(value).replace(",", ""))
    except ValueError:
        return None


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


def _split_multi(value: str) -> list[str]:
    parts = re.split(r"[|;,]\s*", value)
    return [part.strip() for part in parts if part.strip()]


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"unknown", "not reported", "not specified", "not applicable", "na", "n/a"}:
        return None
    return text


def _join_notes(values: dict[str, str | None]) -> str:
    parts = [f"{key}={value}" for key, value in values.items() if _clean(value)]
    return "; ".join(parts)


def _safe_id(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "_" for char in value.strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "cellxgene"


def _csv_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value
