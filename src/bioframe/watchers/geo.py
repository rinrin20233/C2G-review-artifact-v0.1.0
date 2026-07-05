"""Offline GEO metadata watcher."""

from __future__ import annotations

import csv
import gzip
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bioframe.datasetops import build_layered_catalog, validate_layered_catalog_file


GEO_URL = "https://www.ncbi.nlm.nih.gov/geo/"
GEO_TEXT_URL_TEMPLATE = "https://ftp.ncbi.nlm.nih.gov/geo/series/{series_bucket}/{accession}/soft/{accession}_family.soft.gz"
NCBI_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
NCBI_ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
GEO_MANIFEST_FIELDS = [
    "series_accession",
    "series_title",
    "summary",
    "sample_accession",
    "sample_title",
    "organism",
    "tissue",
    "disease",
    "sample_type",
    "characteristics",
    "supplementary_file",
    "sra_run",
    "platform",
    "pmid",
    "doi",
]
GEO_SEARCH_FIELDS = [
    "query",
    "rank",
    "series_accession",
    "uid",
    "title",
    "summary",
    "entry_type",
    "sample_count",
    "taxon",
    "gds_type",
    "ftp_link",
    "geo_url",
]


@dataclass(frozen=True)
class GEOWatchResult:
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


def watch_geo_offline(output_dir: Path, *, manifest_paths: list[Path]) -> GEOWatchResult:
    """Build a layered DatasetOps catalog from local GEO manifest exports."""

    if not manifest_paths:
        raise ValueError("GEO watcher requires at least one --manifest")

    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, str]] = []
    for manifest_path in manifest_paths:
        for row in _read_table(manifest_path):
            rows.append({**row, "_source_manifest": str(manifest_path)})
    if not rows:
        raise ValueError("GEO manifest inputs did not contain any rows")

    collections = [_collection_record()]
    datasets = _dataset_records(rows)
    dataset_ids = {dataset["dataset_id"] for dataset in datasets}
    samples = _sample_records(rows, dataset_ids)
    assets = _asset_records(rows, dataset_ids)

    collections_path = output_dir / "collections.geo.csv"
    datasets_path = output_dir / "datasets.geo.csv"
    samples_path = output_dir / "samples.geo.csv"
    assets_path = output_dir / "assets.geo.csv"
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

    return GEOWatchResult(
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


def export_geo_series_manifest(
    output_path: Path,
    *,
    accessions: list[str],
    geo_text_url_template: str = GEO_TEXT_URL_TEMPLATE,
) -> dict[str, Any]:
    """Fetch GEO SOFT text for GSE accessions and write a watcher manifest."""

    if not accessions:
        raise ValueError("GEO export requires at least one accession")
    rows: list[dict[str, Any]] = []
    for accession in accessions:
        normalized = accession.strip().upper()
        if not normalized:
            continue
        text_url = geo_text_url_template.format(
            accession=urllib.parse.quote(normalized),
            series_bucket=_geo_series_bucket(normalized),
        )
        text = _fetch_text(text_url)
        rows.extend(geo_soft_manifest_rows(text, accession=normalized))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _write_table(output_path, rows, GEO_MANIFEST_FIELDS)
    return {
        "status": "ok",
        "output_path": str(output_path),
        "series_count": len({row.get("series_accession") for row in rows if row.get("series_accession")}),
        "sample_count": len({row.get("sample_accession") for row in rows if row.get("sample_accession")}),
        "asset_count": sum(1 for row in rows if row.get("supplementary_file") or row.get("sra_run")),
        "row_count": len(rows),
    }


def search_geo_series_accessions(
    *,
    query: str,
    limit: int = 25,
    esearch_url: str = NCBI_ESEARCH_URL,
    esummary_url: str = NCBI_ESUMMARY_URL,
    email: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Search GEO DataSets with NCBI E-utilities and return unique GSE records."""

    if not query.strip():
        raise ValueError("GEO search query must not be empty")
    if limit <= 0:
        raise ValueError("GEO search limit must be positive")
    params = {
        "db": "gds",
        "term": query,
        "retmode": "json",
        "retmax": str(limit),
        "sort": "relevance",
    }
    if email:
        params["email"] = email
    if api_key:
        params["api_key"] = api_key
    search = _fetch_json(_url_with_query(esearch_url, params))
    ids = _geo_search_ids(search)
    summaries: dict[str, Any] = {}
    if ids:
        summary_params = {
            "db": "gds",
            "id": ",".join(ids),
            "retmode": "json",
        }
        if email:
            summary_params["email"] = email
        if api_key:
            summary_params["api_key"] = api_key
        summaries = _fetch_json(_url_with_query(esummary_url, summary_params))
    rows = _geo_summary_rows(summaries, ids=ids, query=query)
    if not rows:
        rows = _geo_search_rows_from_text(search, query=query)
    rows = _dedupe_geo_search_rows(rows, limit=limit)
    return {
        "status": "ok",
        "query": query,
        "limit": limit,
        "uid_count": len(ids),
        "series_count": len(rows),
        "accessions": [row["series_accession"] for row in rows],
        "records": rows,
    }


def export_geo_search_manifest(
    output_path: Path,
    *,
    query: str,
    limit: int = 25,
    esearch_url: str = NCBI_ESEARCH_URL,
    esummary_url: str = NCBI_ESUMMARY_URL,
    email: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Write a GEO query-discovery manifest of GSE accessions for monthly runs."""

    result = search_geo_series_accessions(
        query=query,
        limit=limit,
        esearch_url=esearch_url,
        esummary_url=esummary_url,
        email=email,
        api_key=api_key,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _write_table(output_path, result["records"], GEO_SEARCH_FIELDS)
    return {
        "status": result["status"],
        "output_path": str(output_path),
        "query": query,
        "limit": limit,
        "uid_count": result["uid_count"],
        "series_count": result["series_count"],
        "accessions": result["accessions"],
    }


def geo_soft_manifest_rows(text: str, *, accession: str | None = None) -> list[dict[str, Any]]:
    """Convert GEO SOFT family text into the offline GEO watcher manifest."""

    series: dict[str, Any] = {"series_accession": accession}
    samples: list[dict[str, Any]] = []
    current_sample: dict[str, Any] | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("^SAMPLE"):
            current_sample = {"characteristics": [], "supplementary_file": [], "relation": []}
            samples.append(current_sample)
            value = _soft_value(line)
            if value:
                current_sample["sample_accession"] = value
            continue
        if line.startswith("^SERIES"):
            value = _soft_value(line)
            if value:
                series["series_accession"] = value
            current_sample = None
            continue
        if not line.startswith("!"):
            continue

        key, value = _soft_key_value(line)
        if not key or not value:
            continue
        normalized_key = key.lower()
        target = current_sample if normalized_key.startswith("sample_") and current_sample is not None else series

        if normalized_key == "series_geo_accession":
            series["series_accession"] = value
        elif normalized_key == "series_title":
            series["series_title"] = value
        elif normalized_key == "series_summary":
            _append_text(series, "summary", value)
        elif normalized_key == "series_pubmed_id":
            series["pmid"] = value
        elif normalized_key == "series_overall_design":
            _append_text(series, "summary", value)
        elif normalized_key == "series_relation" and "doi" in value.lower():
            series["doi"] = _last_url_or_token(value)
        elif normalized_key == "sample_geo_accession" and current_sample is not None:
            current_sample["sample_accession"] = value
        elif normalized_key == "sample_title" and current_sample is not None:
            current_sample["sample_title"] = value
        elif normalized_key == "sample_organism_ch1" and current_sample is not None:
            current_sample["organism"] = value
        elif normalized_key == "sample_source_name_ch1" and current_sample is not None:
            current_sample["source_name"] = value
        elif normalized_key == "sample_characteristics_ch1" and current_sample is not None:
            current_sample.setdefault("characteristics", []).append(value)
        elif normalized_key.startswith("sample_supplementary_file") and current_sample is not None:
            if value.upper() != "NONE":
                current_sample.setdefault("supplementary_file", []).append(value)
        elif normalized_key == "sample_relation" and current_sample is not None:
            current_sample.setdefault("relation", []).append(value)
        elif normalized_key in {"sample_platform_id", "sample_platform"} and current_sample is not None:
            current_sample["platform"] = value
        elif normalized_key in {"series_platform_id", "series_platform"}:
            series["platform"] = value
        else:
            target.setdefault(key, value)

    if not samples:
        return [
            {
                "series_accession": series.get("series_accession") or accession or "",
                "series_title": series.get("series_title") or series.get("series_accession") or accession or "",
                "summary": series.get("summary", ""),
                "pmid": series.get("pmid", ""),
                "doi": series.get("doi", ""),
            }
        ]

    rows: list[dict[str, Any]] = []
    for sample in samples:
        characteristics = [str(value) for value in sample.get("characteristics", []) if _clean(str(value))]
        characteristic_map = _characteristics_map(characteristics)
        sra_runs = _sra_accessions(sample.get("relation", []))
        rows.append(
            {
                "series_accession": series.get("series_accession") or accession or "",
                "series_title": series.get("series_title") or series.get("series_accession") or accession or "",
                "summary": series.get("summary", ""),
                "sample_accession": sample.get("sample_accession", ""),
                "sample_title": sample.get("sample_title", ""),
                "organism": sample.get("organism", ""),
                "tissue": characteristic_map.get("tissue")
                or characteristic_map.get("organ")
                or sample.get("source_name", ""),
                "disease": characteristic_map.get("disease") or characteristic_map.get("condition") or "",
                "sample_type": characteristic_map.get("cell type") or characteristic_map.get("sample type") or "",
                "characteristics": " | ".join(characteristics),
                "supplementary_file": " | ".join(sample.get("supplementary_file", [])),
                "sra_run": " | ".join(sra_runs),
                "platform": sample.get("platform") or series.get("platform", ""),
                "pmid": series.get("pmid", ""),
                "doi": series.get("doi", ""),
            }
        )
    return rows


def _collection_record() -> dict[str, Any]:
    return {
        "collection_id": "geo",
        "title": "NCBI Gene Expression Omnibus",
        "source_type": "repository_manifest",
        "provider": "NCBI GEO",
        "landing_page": GEO_URL,
        "download_page": GEO_URL,
        "description": "GEO series/sample/file metadata imported from local manifests.",
        "license": "unknown",
        "redistributable": False,
        "access_type": "mixed",
        "access_controlled": False,
        "terms_url": "https://www.ncbi.nlm.nih.gov/home/about/policies/",
        "citation": "NCBI Gene Expression Omnibus",
        "notes": "GEO records require per-series license, consent, and redistribution review.",
    }


def _dataset_records(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    by_gse: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        accession = _series_accession(row)
        if accession:
            by_gse.setdefault(accession, []).append(row)
    datasets: list[dict[str, Any]] = []
    for accession in sorted(by_gse):
        group = by_gse[accession]
        title = _first_value(group, "series_title", "Series Title", "title", "Title") or accession
        summary = _first_value(group, "summary", "Summary", "description", "Description")
        assay_hint = _first_value(group, "assay", "Assay", "technology", "Technology", "platform", "Platform")
        modality_hint = _first_value(group, "modalities", "modality", "Modality", "data_type", "Data Type")
        haystack = " ".join(value for value in (title, summary, assay_hint, modality_hint) if value)
        domain, assay, modalities = _infer_omics_metadata(haystack, assay_hint, modality_hint)
        datasets.append(
            {
                "dataset_id": _safe_id(accession),
                "collection_id": "geo",
                "title": title,
                "study_name": accession,
                "accession": accession,
                "omics_domain": domain,
                "data_level": _first_value(group, "data_level", "Data Level") or "unknown",
                "source_format": "geo_manifest",
                "source_url": _geo_series_url(accession),
                "download_page": _geo_series_url(accession),
                "license": "unknown",
                "redistributable": False,
                "access_type": "open",
                "access_controlled": False,
                "organism": _first_value(group, "organism", "Organism", "species", "Species"),
                "tissue": _first_value(group, "tissue", "Tissue", "source_name", "Source Name"),
                "disease": _first_value(group, "disease", "Disease", "condition", "Condition"),
                "platform": _first_value(group, "platform", "Platform", "platform_accession", "GPL"),
                "technology": assay_hint,
                "assay": assay,
                "modalities": modalities,
                "has_spatial_coordinates": domain == "spatial_omics",
                "has_morphology_image": _contains_any(haystack, ("image", "imaging", "histology", "he", "h&e")),
                "has_annotations": True,
                "sample_count": len({_sample_accession(row) for row in group if _sample_accession(row)}),
                "citation": _first_value(group, "citation", "Citation", "publication", "Publication"),
                "publication_doi": _first_value(group, "doi", "DOI", "publication_doi"),
                "pmid": _first_value(group, "pmid", "PMID", "pubmed_id"),
                "notes": _join_notes(
                    {
                        "summary": summary,
                        "bioproject": _first_value(group, "bioproject", "BioProject"),
                        "sra_study": _first_value(group, "sra_study", "SRA Study"),
                    }
                ),
                "priority": "medium",
            }
        )
    return datasets


def _sample_records(rows: list[dict[str, str]], dataset_ids: set[str]) -> list[dict[str, Any]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        series = _series_accession(row)
        sample = _sample_accession(row)
        if not series or not sample:
            continue
        dataset_id = _safe_id(series)
        if dataset_id not in dataset_ids:
            continue
        key = (dataset_id, sample)
        records.setdefault(
            key,
            {
                "sample_id": sample,
                "dataset_id": dataset_id,
                "donor_id": _row_value(row, "donor_id", "Donor ID", "subject_id", "Subject ID"),
                "biospecimen_id": _row_value(row, "biospecimen_id", "Biospecimen ID", "specimen_id"),
                "organism": _row_value(row, "organism", "Organism", "species", "Species"),
                "disease": _row_value(row, "disease", "Disease", "condition", "Condition"),
                "tissue": _row_value(row, "tissue", "Tissue", "source_name", "Source Name"),
                "sample_type": _row_value(row, "sample_type", "Sample Type", "cell_type", "Cell Type"),
                "preservation": _row_value(row, "preservation", "Preservation", "library_strategy"),
                "notes": _join_notes(
                    {
                        "sample_title": _row_value(row, "sample_title", "Sample Title", "title", "Title"),
                        "characteristics": _row_value(row, "characteristics", "Characteristics"),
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
        series = _series_accession(row)
        if not series:
            continue
        dataset_id = _safe_id(series)
        if dataset_id not in dataset_ids:
            continue
        urls = _asset_urls(row)
        if not urls and _row_value(row, "sra_run", "SRA Run", "run_accession", "Run"):
            urls = [_row_value(row, "sra_run", "SRA Run", "run_accession", "Run") or ""]
        for index, url in enumerate(urls, start=1):
            asset_id = _safe_id(_accession_or_filename(url) or f"{series}_{index}")
            key = (dataset_id, asset_id)
            if key in seen:
                continue
            seen.add(key)
            sample = _sample_accession(row)
            assets.append(
                {
                    "asset_id": asset_id,
                    "dataset_id": dataset_id,
                    "sample_id": sample,
                    "asset_type": _infer_asset_type(url),
                    "asset_format": _infer_asset_format(row, url),
                    "source_url": _asset_source_url(url),
                    "source_download_page": _geo_series_url(series),
                    "checksum": _row_value(row, "md5", "MD5", "checksum", "Checksum"),
                    "checksum_algorithm": "md5" if _row_value(row, "md5", "MD5") else None,
                    "bytes": _row_int(row, "size", "Size", "bytes", "File Size"),
                    "access_type": "open",
                    "access_controlled": False,
                    "license": "unknown",
                    "redistributable": False,
                    "is_primary": True,
                    "notes": _join_notes(
                        {
                            "sample_accession": sample,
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


def _write_table(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    delimiter = "\t" if path.suffix.lower() in {".tsv", ".tab"} else ","
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter=delimiter, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "bioframe-datasetops/0.1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = response.read()
        encoding = str(response.headers.get("Content-Encoding") or "").lower()
        if url.endswith(".gz") or "gzip" in encoding:
            payload = gzip.decompress(payload)
        return payload.decode("utf-8", errors="replace")


def _fetch_json(url: str) -> dict[str, Any]:
    text = _fetch_text(url)
    data = json.loads(text)
    return data if isinstance(data, dict) else {}


def _url_with_query(base_url: str, params: dict[str, str]) -> str:
    separator = "&" if "?" in base_url else "?"
    return base_url + separator + urllib.parse.urlencode(params)


def _geo_search_ids(payload: dict[str, Any]) -> list[str]:
    result = payload.get("esearchresult", {})
    ids = result.get("idlist", []) if isinstance(result, dict) else []
    return [str(uid) for uid in ids if str(uid).strip()]


def _geo_summary_rows(payload: dict[str, Any], *, ids: list[str], query: str) -> list[dict[str, Any]]:
    result = payload.get("result", {})
    if not isinstance(result, dict):
        return []
    rows: list[dict[str, Any]] = []
    for rank, uid in enumerate(ids, start=1):
        record = result.get(str(uid))
        if not isinstance(record, dict):
            continue
        accession = _geo_record_accession(record)
        if not accession:
            continue
        rows.append(
            {
                "query": query,
                "rank": rank,
                "series_accession": accession,
                "uid": uid,
                "title": record.get("title") or "",
                "summary": record.get("summary") or record.get("description") or "",
                "entry_type": record.get("entrytype") or record.get("entry_type") or "",
                "sample_count": record.get("n_samples") or record.get("samples") or record.get("sample_count") or "",
                "taxon": record.get("taxon") or "",
                "gds_type": record.get("gdstype") or record.get("gds_type") or "",
                "ftp_link": record.get("ftplink") or record.get("ftp_link") or "",
                "geo_url": _geo_series_url(accession),
            }
        )
    return rows


def _geo_search_rows_from_text(payload: dict[str, Any], *, query: str) -> list[dict[str, Any]]:
    text = json.dumps(payload)
    rows: list[dict[str, Any]] = []
    for rank, accession in enumerate(_extract_gse_accessions(text), start=1):
        rows.append(
            {
                "query": query,
                "rank": rank,
                "series_accession": accession,
                "uid": "",
                "title": "",
                "summary": "",
                "entry_type": "",
                "sample_count": "",
                "taxon": "",
                "gds_type": "",
                "ftp_link": "",
                "geo_url": _geo_series_url(accession),
            }
        )
    return rows


def _geo_record_accession(record: dict[str, Any]) -> str | None:
    candidates = [
        record.get("accession"),
        record.get("Accession"),
        record.get("gse"),
        record.get("gse_accession"),
        record.get("geo_accession"),
    ]
    for value in candidates:
        accession = _first_gse_accession(str(value or ""))
        if accession:
            return accession
    haystack = " ".join(str(record.get(key) or "") for key in ("title", "summary", "description", "ftplink"))
    return _first_gse_accession(haystack)


def _first_gse_accession(text: str) -> str | None:
    accessions = _extract_gse_accessions(text)
    return accessions[0] if accessions else None


def _extract_gse_accessions(text: str) -> list[str]:
    seen: set[str] = set()
    accessions: list[str] = []
    for match in re.findall(r"\bGSE[0-9]+\b", text, flags=re.IGNORECASE):
        accession = match.upper()
        if accession not in seen:
            seen.add(accession)
            accessions.append(accession)
    return accessions


def _dedupe_geo_search_rows(rows: list[dict[str, Any]], *, limit: int) -> list[dict[str, Any]]:
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for row in rows:
        accession = _first_gse_accession(str(row.get("series_accession") or ""))
        if not accession or accession in seen:
            continue
        seen.add(accession)
        normalized = {field: row.get(field, "") for field in GEO_SEARCH_FIELDS}
        normalized["series_accession"] = accession
        normalized["geo_url"] = normalized.get("geo_url") or _geo_series_url(accession)
        normalized["rank"] = len(deduped) + 1
        deduped.append(normalized)
        if len(deduped) >= limit:
            break
    return deduped


def _geo_series_bucket(accession: str) -> str:
    match = re.fullmatch(r"(GSE)([0-9]+)", accession.upper())
    if not match:
        raise ValueError(f"unsupported GEO series accession: {accession}")
    prefix, digits = match.groups()
    if len(digits) <= 3:
        bucket = "nnn"
    else:
        bucket = f"{digits[:-3]}nnn"
    return f"{prefix}{bucket}"


def _soft_key_value(line: str) -> tuple[str | None, str | None]:
    if not line.startswith("!") or " = " not in line:
        return None, None
    key, value = line[1:].split(" = ", 1)
    return key.strip(), value.strip()


def _soft_value(line: str) -> str | None:
    if " = " not in line:
        return None
    return _clean(line.split(" = ", 1)[1])


def _append_text(target: dict[str, Any], key: str, value: str) -> None:
    existing = str(target.get(key) or "").strip()
    target[key] = f"{existing} {value}".strip() if existing else value


def _characteristics_map(values: list[str]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for value in values:
        if ":" not in value:
            continue
        key, item = value.split(":", 1)
        normalized_key = key.strip().lower()
        if normalized_key and item.strip() and normalized_key not in mapped:
            mapped[normalized_key] = item.strip()
    return mapped


def _sra_accessions(values: Any) -> list[str]:
    text = " | ".join(str(value) for value in values or [])
    seen: set[str] = set()
    accessions: list[str] = []
    for match in re.findall(r"\b[SED]RR[0-9]+\b|\bSRX[0-9]+\b|\bSRP[0-9]+\b", text, flags=re.IGNORECASE):
        normalized = match.upper()
        if normalized not in seen:
            seen.add(normalized)
            accessions.append(normalized)
    return accessions


def _last_url_or_token(value: str) -> str:
    matches = re.findall(r"https?://\S+|\S+$", value)
    return matches[-1].rstrip(";,.") if matches else value


def _series_accession(row: dict[str, str]) -> str | None:
    return _row_value(row, "series_accession", "Series Accession", "GSE", "gse", "geo_series", "accession")


def _sample_accession(row: dict[str, str]) -> str | None:
    return _row_value(row, "sample_accession", "Sample Accession", "GSM", "gsm", "geo_sample")


def _asset_urls(row: dict[str, str]) -> list[str]:
    urls: list[str] = []
    for key, value in row.items():
        normalized = key.lower()
        if any(term in normalized for term in ("supplementary", "file", "ftp", "url", "download")):
            cleaned = _clean(value)
            if cleaned:
                urls.extend(_split_multi(cleaned))
    return [url for url in urls if url and url.lower() not in {"none", "na"}]


def _infer_omics_metadata(
    haystack: str,
    assay_hint: str | None,
    modality_hint: str | None,
) -> tuple[str, str, str]:
    text = haystack.lower()
    if _contains_any(text, ("visium", "xenium", "merfish", "cosmx", "spatial", "slide-seq", "stereo-seq")):
        return "spatial_omics", assay_hint or "spatial transcriptomics", modality_hint or "transcriptomics|spatial_coordinates"
    if _contains_any(text, ("single cell", "single-cell", "scrna", "snrna", "scatac", "multiome")):
        if _contains_any(text, ("atac", "multiome")):
            return "single_cell_omics", assay_hint or "single-cell multiome", modality_hint or "transcriptomics|chromatin_accessibility"
        return "single_cell_omics", assay_hint or "scRNA-seq", modality_hint or "transcriptomics"
    if _contains_any(text, ("bulk", "rna-seq", "rnaseq", "dna-seq", "dnaseq")):
        return "bulk_omics", assay_hint or "bulk sequencing", modality_hint or "transcriptomics"
    return "metadata", assay_hint or "GEO metadata", modality_hint or "metadata"


def _infer_asset_type(url: str) -> str:
    if re.match(r"^[SED]RR[0-9]+$", url, flags=re.IGNORECASE):
        return "sra_run"
    if url.startswith(("http://", "https://", "ftp://")):
        return "file"
    return "accession"


def _infer_asset_format(row: dict[str, str], url: str) -> str:
    value = _row_value(row, "file_format", "File Format", "format", "Format")
    if value:
        return value
    if re.match(r"^[SED]RR[0-9]+$", url, flags=re.IGNORECASE):
        return "sra"
    filename = _accession_or_filename(url)
    if filename and "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return "unknown"


def _asset_source_url(url: str) -> str:
    if re.match(r"^[SED]RR[0-9]+$", url, flags=re.IGNORECASE):
        return f"https://www.ncbi.nlm.nih.gov/sra/{url}"
    return url


def _geo_series_url(accession: str) -> str:
    return f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={accession}"


def _accession_or_filename(value: str) -> str | None:
    cleaned = value.rstrip("/")
    if re.match(r"^[A-Z]+[0-9]+$", cleaned, flags=re.IGNORECASE):
        return cleaned
    if "/" in cleaned:
        return cleaned.rsplit("/", 1)[-1]
    return cleaned or None


def _first_value(rows: list[dict[str, str]], *keys: str) -> str | None:
    for row in rows:
        value = _row_value(row, *keys)
        if value:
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


def _split_multi(value: str) -> list[str]:
    parts = re.split(r"[|;,]\s*", value)
    return [part.strip() for part in parts if part.strip()]


def _contains_any(value: str, terms: tuple[str, ...]) -> bool:
    lowered = value.lower()
    return any(term in lowered for term in terms)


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
    return cleaned.strip("_") or "geo"


def _csv_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value
