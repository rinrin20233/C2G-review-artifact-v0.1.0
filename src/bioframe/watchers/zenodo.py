"""Zenodo record exporter for curated public asset manifests."""

from __future__ import annotations

import csv
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


ZENODO_API_RECORD_URL = "https://zenodo.org/api/records/{record_id}"
ZENODO_API_SEARCH_URL = "https://zenodo.org/api/records"
ZENODO_RECORD_URL = "https://zenodo.org/records/{record_id}"


def export_zenodo_records_manifest(
    output_path: Path,
    *,
    record_ids: list[str],
    api_url_template: str = ZENODO_API_RECORD_URL,
    include_file_patterns: list[str] | None = None,
    max_asset_bytes: int | None = None,
) -> dict[str, Any]:
    """Fetch Zenodo records and write a curated public assets manifest."""

    if not record_ids:
        raise ValueError("Zenodo export requires at least one record id")
    rows: list[dict[str, Any]] = []
    for record_id in record_ids:
        record = _fetch_json(api_url_template.format(record_id=record_id))
        rows.extend(
            zenodo_record_manifest_rows(
                record,
                include_file_patterns=include_file_patterns,
                max_asset_bytes=max_asset_bytes,
            )
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _write_table(output_path, rows)
    return {
        "status": "ok",
        "output_path": str(output_path),
        "record_count": len(record_ids),
        "dataset_count": len({row["dataset_id"] for row in rows}),
        "asset_count": len(rows),
    }


def export_zenodo_search_manifest(
    output_path: Path,
    *,
    query: str,
    search_url: str = ZENODO_API_SEARCH_URL,
    size: int = 25,
    sort: str = "mostrecent",
    include_file_patterns: list[str] | None = None,
    max_asset_bytes: int | None = None,
    require_redistributable: bool = True,
    require_complete_asset_metadata: bool = True,
) -> dict[str, Any]:
    """Search Zenodo and write matching files as a curated asset manifest."""

    if not query.strip():
        raise ValueError("Zenodo search requires a non-empty query")
    if size <= 0:
        raise ValueError("Zenodo search size must be positive")

    search = _fetch_json(_search_url(search_url, query=query, size=size, sort=sort))
    hits = search.get("hits", {}).get("hits", [])
    rows: list[dict[str, Any]] = []
    matched_record_ids: set[str] = set()
    skipped_by_reason: dict[str, int] = {}
    candidate_file_count = 0
    for record in hits:
        if not isinstance(record, dict):
            _increment(skipped_by_reason, "invalid_record")
            continue
        audit = _record_filter_audit(
            record,
            include_file_patterns=include_file_patterns,
            max_asset_bytes=max_asset_bytes,
        )
        candidate_file_count += audit["candidate_file_count"]
        for reason, count in audit["skipped_by_reason"].items():
            _increment(skipped_by_reason, reason, count)
        record_rows = zenodo_record_manifest_rows(
            record,
            include_file_patterns=include_file_patterns,
            max_asset_bytes=max_asset_bytes,
        )
        for row in record_rows:
            if require_redistributable and not row.get("redistributable"):
                _increment(skipped_by_reason, "non_redistributable_license")
                continue
            if require_complete_asset_metadata and not _row_has_complete_asset_metadata(row):
                _increment(skipped_by_reason, "incomplete_asset_metadata")
                continue
            rows.append(row)
            matched_record_ids.add(str(record.get("id") or row.get("dataset_id") or ""))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _write_table(output_path, rows)
    return {
        "status": "ok",
        "output_path": str(output_path),
        "query": query,
        "hit_count": len(hits),
        "candidate_file_count": candidate_file_count,
        "skipped_file_count": sum(skipped_by_reason.values()),
        "skipped_by_reason": dict(sorted(skipped_by_reason.items())),
        "record_count": len(matched_record_ids),
        "dataset_count": len({row["dataset_id"] for row in rows}),
        "asset_count": len(rows),
    }


def zenodo_record_manifest_rows(
    record: dict[str, Any],
    *,
    include_file_patterns: list[str] | None = None,
    max_asset_bytes: int | None = None,
) -> list[dict[str, Any]]:
    """Convert one Zenodo API record into curated public asset manifest rows."""

    metadata = record.get("metadata") or {}
    record_id = str(record.get("id") or metadata.get("prereserve_doi", {}).get("recid") or "")
    if not record_id:
        raise ValueError("Zenodo record is missing id")
    doi = str(metadata.get("doi") or record.get("doi") or "")
    title = str(metadata.get("title") or f"Zenodo record {record_id}")
    license_info = metadata.get("license") or {}
    license_id = _license_id(license_info)
    license_url = _license_url(license_info)
    redistributable = _is_redistributable_license(license_id)
    landing_page = str(record.get("links", {}).get("html") or ZENODO_RECORD_URL.format(record_id=record_id))
    creators = metadata.get("creators") or []
    citation = _citation(creators, title, doi, landing_page)
    collection_id = f"zenodo_{_safe_id(record_id)}"
    dataset_id = f"zenodo_{_safe_id(record_id)}"
    patterns = [re.compile(pattern) for pattern in include_file_patterns or []]

    rows: list[dict[str, Any]] = []
    for file_index, file_record in enumerate(record.get("files") or [], start=1):
        if not isinstance(file_record, dict):
            continue
        filename = str(file_record.get("key") or file_record.get("filename") or f"file_{file_index}")
        if patterns and not any(pattern.search(filename) for pattern in patterns):
            continue
        size = _int_or_none(file_record.get("size") or file_record.get("filesize"))
        if max_asset_bytes is not None and size is not None and size > max_asset_bytes:
            continue
        checksum_algorithm, checksum = _checksum(file_record.get("checksum"))
        source_url = _file_download_url(file_record)
        if not source_url:
            continue
        rows.append(
            {
                "collection_id": collection_id,
                "collection_title": f"Zenodo record {record_id}",
                "provider": "Zenodo",
                "landing_page": landing_page,
                "download_page": landing_page,
                "dataset_id": dataset_id,
                "title": title,
                "omics_domain": _infer_omics_domain(title, metadata),
                "sample_id": f"{dataset_id}_sample",
                "organism": _metadata_value(metadata, "organism", "species") or "not_reported",
                "tissue": _metadata_value(metadata, "tissue", "organ") or "not_reported",
                "disease": _metadata_value(metadata, "disease") or "",
                "sample_type": _metadata_value(metadata, "sample_type") or "",
                "platform": _metadata_value(metadata, "platform") or "",
                "assay": _metadata_value(metadata, "assay", "technology") or _infer_assay(filename, title),
                "modalities": _infer_modalities(filename, title, metadata),
                "citation": citation,
                "publication_doi": doi,
                "asset_id": f"{dataset_id}_{_safe_id(filename)}",
                "asset_type": _infer_asset_type(filename),
                "asset_format": _infer_asset_format(filename),
                "asset_source_url": source_url,
                "source_download_page": landing_page,
                "checksum": checksum,
                "checksum_algorithm": checksum_algorithm,
                "bytes": size if size is not None else "",
                "license": license_id or "unknown",
                "redistributable": redistributable,
                "license_url": license_url,
                "terms_url": landing_page,
                "is_primary": True,
                "notes": f"Zenodo record {record_id}; source filename={filename}",
            }
        )
    return rows


def _fetch_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "bioframe-datasetops/0.1"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def _search_url(search_url: str, *, query: str, size: int, sort: str) -> str:
    params = {"q": query, "size": str(size), "sort": sort}
    separator = "&" if "?" in search_url else "?"
    return search_url + separator + urllib.parse.urlencode(params)


def _row_has_complete_asset_metadata(row: dict[str, Any]) -> bool:
    return bool(
        row.get("asset_source_url")
        and row.get("checksum")
        and row.get("checksum_algorithm")
        and row.get("bytes") not in (None, "")
    )


def _record_filter_audit(
    record: dict[str, Any],
    *,
    include_file_patterns: list[str] | None,
    max_asset_bytes: int | None,
) -> dict[str, Any]:
    patterns = [re.compile(pattern) for pattern in include_file_patterns or []]
    skipped_by_reason: dict[str, int] = {}
    candidate_count = 0
    for file_record in record.get("files") or []:
        if not isinstance(file_record, dict):
            _increment(skipped_by_reason, "invalid_file_record")
            continue
        candidate_count += 1
        filename = str(file_record.get("key") or file_record.get("filename") or "")
        if patterns and not any(pattern.search(filename) for pattern in patterns):
            _increment(skipped_by_reason, "filename_pattern_mismatch")
            continue
        size = _int_or_none(file_record.get("size") or file_record.get("filesize"))
        if max_asset_bytes is not None and size is not None and size > max_asset_bytes:
            _increment(skipped_by_reason, "asset_over_max_bytes")
            continue
        if not _file_download_url(file_record):
            _increment(skipped_by_reason, "missing_download_url")
    return {
        "candidate_file_count": candidate_count,
        "skipped_by_reason": skipped_by_reason,
    }


def _increment(target: dict[str, int], key: str, amount: int = 1) -> None:
    target[key] = int(target.get(key) or 0) + amount


def _write_table(path: Path, rows: list[dict[str, Any]]) -> None:
    delimiter = "\t" if path.suffix.lower() in {".tsv", ".tab"} else ","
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
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter=delimiter)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def _file_download_url(file_record: dict[str, Any]) -> str | None:
    links = file_record.get("links") or {}
    return links.get("self") or links.get("download") or links.get("content")


def _checksum(value: Any) -> tuple[str | None, str | None]:
    text = str(value or "").strip()
    if not text:
        return None, None
    if ":" in text:
        algorithm, digest = text.split(":", 1)
        return algorithm.lower(), digest
    if re.fullmatch(r"[0-9a-fA-F]{64}", text):
        return "sha256", text
    if re.fullmatch(r"[0-9a-fA-F]{32}", text):
        return "md5", text
    return None, text


def _license_id(license_info: Any) -> str | None:
    if isinstance(license_info, dict):
        return str(license_info.get("id") or license_info.get("title") or "").strip() or None
    return str(license_info or "").strip() or None


def _license_url(license_info: Any) -> str:
    if isinstance(license_info, dict):
        links = license_info.get("links") or {}
        return str(links.get("self") or license_info.get("url") or "")
    return ""


def _is_redistributable_license(license_id: str | None) -> bool:
    normalized = str(license_id or "").lower().replace("_", "-")
    return normalized in {
        "cc0-1.0",
        "cc-by-4.0",
        "cc-by-3.0",
        "cc-by-sa-4.0",
        "mit",
        "bsd-3-clause",
        "bsd-2-clause",
        "apache-2.0",
        "public-domain",
    }


def _metadata_value(metadata: dict[str, Any], *keys: str) -> str | None:
    custom = metadata.get("custom") or {}
    for key in keys:
        for source in (metadata, custom):
            value = source.get(key)
            if value not in (None, ""):
                if isinstance(value, list):
                    return "; ".join(str(item) for item in value if str(item).strip())
                return str(value)
    return None


def _citation(creators: list[Any], title: str, doi: str, landing_page: str) -> str:
    creator_text = ""
    if creators:
        first = creators[0]
        if isinstance(first, dict):
            creator_text = str(first.get("name") or first.get("familyname") or "")
        else:
            creator_text = str(first)
    target = f"https://doi.org/{doi}" if doi else landing_page
    return "; ".join(part for part in (creator_text, title, target) if part)


def _infer_omics_domain(title: str, metadata: dict[str, Any]) -> str:
    text = _search_text(title, metadata)
    if any(term in text for term in ("spatial", "visium", "xenium", "merfish", "cosmx")):
        return "spatial_omics"
    return "single_cell_omics"


def _infer_assay(filename: str, title: str) -> str:
    text = f"{filename} {title}".lower()
    if "visium" in text:
        return "visium_spatial_transcriptomics"
    if "xenium" in text:
        return "xenium_spatial_transcriptomics"
    if "spatial" in text:
        return "spatial_transcriptomics"
    if "multiome" in text:
        return "single_cell_multiome"
    return "single_cell_rna_seq"


def _infer_modalities(filename: str, title: str, metadata: dict[str, Any]) -> str:
    text = _search_text(f"{filename} {title}", metadata)
    values = ["transcriptomics"]
    if any(term in text for term in ("spatial", "visium", "xenium", "merfish", "cosmx")):
        values.append("spatial_coordinates")
    if any(term in text for term in ("atac", "multiome", "chromatin")):
        values.append("chromatin_accessibility")
    return "|".join(dict.fromkeys(values))


def _infer_asset_type(filename: str) -> str:
    suffix = _infer_asset_format(filename)
    if suffix == "h5ad":
        return "h5ad"
    if suffix in {"zarr", "zip"}:
        return "archive"
    return "file"


def _infer_asset_format(filename: str) -> str:
    if "." not in filename:
        return "unknown"
    return filename.rsplit(".", 1)[-1].lower()


def _search_text(title: str, metadata: dict[str, Any]) -> str:
    parts = [title, str(metadata.get("description") or "")]
    for keyword in metadata.get("keywords") or []:
        parts.append(str(keyword))
    return " ".join(parts).lower()


def _safe_id(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "_" for char in value.strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "zenodo"


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(str(value).replace(",", ""))
    except ValueError:
        return None


def _csv_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value
