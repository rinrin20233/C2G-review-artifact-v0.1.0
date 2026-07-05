#!/usr/bin/env python
"""Prepare a bounded BioFrame Atlas Foundry monthly config."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--month", default="2026-06")
    parser.add_argument("--version", default="2026.06-baf-bounded")
    parser.add_argument("--cellxgene-limit-collections", type=int, default=6)
    parser.add_argument("--cellxgene-limit-datasets", type=int, default=80)
    parser.add_argument("--geo-search-limit", type=int, default=8)
    parser.add_argument("--zenodo-size", type=int, default=20)
    parser.add_argument("--materialize-top-n", type=int, default=2)
    parser.add_argument("--max-download-bytes", type=int, default=25_000_000)
    args = parser.parse_args()

    root = args.root.resolve()
    run_dir = root / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    scanpy_h5ad = _find_scanpy_h5ad()
    synthetic_spatial = _find_synthetic_spatial_h5ad()
    raw_manifest = run_dir / "curated_public_assets.raw.tsv"
    htan_dir = run_dir / "htan_offline_exports"
    htan_dir.mkdir(parents=True, exist_ok=True)
    htan_biospecimens = htan_dir / "HTAN_Biospecimens.tsv"

    _write_curated_manifest(raw_manifest, scanpy_h5ad=scanpy_h5ad, synthetic_spatial=synthetic_spatial)
    _write_htan_biospecimens(htan_biospecimens)
    source_strategy = _source_strategy()
    (run_dir / "source_strategy.json").write_text(json.dumps(source_strategy, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    config = _config(
        root=root,
        month=args.month,
        version=args.version,
        raw_manifest=raw_manifest,
        htan_dir=htan_dir,
        cellxgene_limit_collections=args.cellxgene_limit_collections,
        cellxgene_limit_datasets=args.cellxgene_limit_datasets,
        geo_search_limit=args.geo_search_limit,
        zenodo_size=args.zenodo_size,
        materialize_top_n=args.materialize_top_n,
        max_download_bytes=args.max_download_bytes,
    )
    config_path = root / "config.json"
    config_path.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "config": str(config_path),
                "source_strategy": str(run_dir / "source_strategy.json"),
                "curated_manifest": str(raw_manifest),
                "htan_metadata_dir": str(htan_dir),
                "scanpy_h5ad": str(scanpy_h5ad),
                "synthetic_spatial_h5ad": str(synthetic_spatial),
            },
            indent=2,
            sort_keys=True,
        )
    )


def _config(
    *,
    root: Path,
    month: str,
    version: str,
    raw_manifest: Path,
    htan_dir: Path,
    cellxgene_limit_collections: int,
    cellxgene_limit_datasets: int,
    geo_search_limit: int,
    zenodo_size: int,
    materialize_top_n: int,
    max_download_bytes: int,
) -> dict[str, Any]:
    run_dir = root / "run"
    return {
        "root": str(root / "datasetops"),
        "month": month,
        "version": version,
        "work_dir": str(run_dir),
        "cellxgene_discover": {
            "enabled": True,
            "manifest_output": str(run_dir / "cellxgene_discover.tsv"),
            "watcher_output_dir": str(run_dir / "cellxgene"),
            "limit_collections": cellxgene_limit_collections,
            "limit_datasets": cellxgene_limit_datasets,
            "license": "unknown",
            "redistributable": False,
        },
        "geo_series": {
            "enabled": True,
            "accession": ["GSE178361", "GSE318562", "GSE335275"],
            "manifest_output": str(run_dir / "geo_series.tsv"),
            "watcher_output_dir": str(run_dir / "geo"),
        },
        "geo_search": [
            _geo_search_job(run_dir, "single_cell", "single-cell RNA-seq h5ad", geo_search_limit),
            _geo_search_job(run_dir, "spatial", "spatial transcriptomics Visium Xenium", geo_search_limit),
            _geo_search_job(run_dir, "multiome", "single-cell multiome scATAC RNA", geo_search_limit),
        ],
        "htan_offline": [
            {
                "id": "human_tumor_atlas_metadata_only",
                "enabled": True,
                "metadata_dir": [str(htan_dir)],
                "atlas_id": "HTAN",
                "atlas_name": "Human Tumor Atlas Network",
                "watcher_output_dir": str(run_dir / "htan_human_tumor_atlas"),
            }
        ],
        "zenodo_search": [
            _zenodo_job(run_dir, "single_cell", "h5ad single-cell atlas", zenodo_size),
            _zenodo_job(run_dir, "spatial", "h5ad spatial transcriptomics", zenodo_size),
            _zenodo_job(run_dir, "multiome", "single-cell multiome h5ad", zenodo_size),
        ],
        "enrichment": {
            "input": str(raw_manifest),
            "output": str(run_dir / "curated_public_assets.tsv"),
            "overwrite": False,
            "download_sources": False,
            "max_download_bytes": max_download_bytes,
        },
        "triage": {
            "enabled": True,
            "report": str(run_dir / "curated_asset_triage.json"),
            "max_recommended_bytes": max_download_bytes,
            "apply_policy": True,
            "policy_output": str(run_dir / "curated_public_assets.policy.tsv"),
            "materialize_top_n": materialize_top_n,
            "materialize_tier": ["high", "medium"],
            "top_n": 200,
        },
        "release": {
            "min_materialized": 1,
            "min_spatial_materialized": 1,
            "min_single_cell_records": 1,
            "min_spatial_records": 1,
            "require_recipe": True,
            "allow_review_reason": ["unknown_license"],
            "reviewer": "baf-bounded-monthly",
            "notes": "BAF bounded monthly release with CELLxGENE, GEO, Zenodo, curated assets, and HTAN offline metadata-only records.",
            "max_download_bytes": max_download_bytes,
        },
    }


def _geo_search_job(run_dir: Path, job_id: str, query: str, limit: int) -> dict[str, Any]:
    return {
        "enabled": True,
        "query": query,
        "limit": limit,
        "search_manifest_output": str(run_dir / f"geo_search_{job_id}.tsv"),
        "manifest_output": str(run_dir / f"geo_search_{job_id}_series.tsv"),
        "watcher_output_dir": str(run_dir / f"geo_search_{job_id}"),
    }


def _zenodo_job(run_dir: Path, job_id: str, query: str, size: int) -> dict[str, Any]:
    return {
        "enabled": True,
        "query": query,
        "size": size,
        "sort": "bestmatch",
        "manifest_output": str(run_dir / f"zenodo_search_{job_id}.tsv"),
        "include_file_pattern": ["\\.h5ad$"],
        "max_asset_bytes": 1_000_000_000,
        "require_redistributable": True,
        "require_complete_asset_metadata": True,
    }


def _source_strategy() -> dict[str, Any]:
    return {
        "schema_version": "bioframe.public_collection_source_strategy.v1",
        "name": "BioFrame Atlas Foundry bounded monthly source strategy",
        "description": "Bounded real multi-source monthly release evaluation.",
        "source_policy": {
            "include_domains": ["single_cell_omics", "spatial_omics"],
            "recipe_only_sources": ["cellxgene_discover", "geo_series", "geo_search", "htan_offline"],
            "materialization_candidate_sources": ["curated_assets", "zenodo_search"],
        },
        "license_policy": {
            "require_redistributable_for_materialization": True,
            "require_complete_asset_metadata": True,
            "allow_review_reason": ["unknown_license"],
        },
    }


def _write_curated_manifest(path: Path, *, scanpy_h5ad: Path, synthetic_spatial: Path) -> None:
    fields = [
        "collection_id",
        "collection_title",
        "provider",
        "landing_page",
        "download_page",
        "dataset_id",
        "title",
        "omics_domain",
        "sample_id",
        "organism",
        "tissue",
        "disease",
        "sample_type",
        "platform",
        "assay",
        "modalities",
        "cell_count",
        "feature_count",
        "citation",
        "publication_doi",
        "asset_id",
        "asset_type",
        "asset_format",
        "local_path",
        "asset_source_url",
        "source_download_page",
        "checksum",
        "checksum_algorithm",
        "bytes",
        "license",
        "redistributable",
        "license_url",
        "terms_url",
        "is_primary",
        "notes",
    ]
    rows = [
        {
            "collection_id": "scanpy_examples",
            "collection_title": "Scanpy packaged example datasets",
            "provider": "scverse Scanpy",
            "landing_page": "https://scanpy.readthedocs.io/",
            "download_page": "https://github.com/scverse/scanpy",
            "dataset_id": "scanpy_10x_pbmc68k_reduced",
            "title": "Scanpy bundled 10x PBMC68k reduced h5ad",
            "omics_domain": "single_cell_omics",
            "sample_id": "scanpy_pbmc68k_donor_a",
            "organism": "human",
            "tissue": "peripheral blood",
            "disease": "normal",
            "sample_type": "single cells",
            "platform": "10x Genomics",
            "assay": "single_cell_rna_seq",
            "modalities": "transcriptomics",
            "cell_count": "700",
            "feature_count": "765",
            "citation": "10x PBMC68k reduced example distributed with Scanpy; original PBMC 68k dataset from 10x Genomics.",
            "publication_doi": "10.1186/s13059-017-1382-0",
            "asset_id": "scanpy_10x_pbmc68k_reduced_h5ad",
            "asset_type": "h5ad",
            "asset_format": "h5ad",
            "local_path": str(scanpy_h5ad),
            "asset_source_url": "https://raw.githubusercontent.com/scverse/scanpy/main/src/scanpy/datasets/10x_pbmc68k_reduced.h5ad",
            "source_download_page": "https://github.com/scverse/scanpy/tree/main/src/scanpy/datasets",
            "checksum": _sha256(scanpy_h5ad),
            "checksum_algorithm": "sha256",
            "bytes": str(scanpy_h5ad.stat().st_size),
            "license": "BSD-3-Clause",
            "redistributable": "true",
            "license_url": "https://github.com/scverse/scanpy/blob/main/LICENSE",
            "terms_url": "https://github.com/scverse/scanpy",
            "is_primary": "true",
            "notes": "BAF bounded curated materialized single-cell seed.",
        },
        {
            "collection_id": "bioframe_synthetic_spatial",
            "collection_title": "BioFrame synthetic spatial fixtures",
            "provider": "BioFrame Project",
            "landing_page": "https://github.com/bioframe-project/bioframe",
            "download_page": "https://github.com/bioframe-project/bioframe",
            "dataset_id": "bioframe_synthetic_spatial_seed",
            "title": "BioFrame synthetic spatial h5ad seed",
            "omics_domain": "spatial_omics",
            "sample_id": "bioframe_synthetic_spatial_sample",
            "organism": "synthetic construct",
            "tissue": "synthetic tissue grid",
            "disease": "",
            "sample_type": "spots",
            "platform": "synthetic spatial h5ad",
            "assay": "spatial_transcriptomics",
            "modalities": "transcriptomics;spatial_coordinates",
            "cell_count": "",
            "feature_count": "",
            "citation": "BioFrame synthetic spatial fixture generated for release pipeline validation.",
            "publication_doi": "",
            "asset_id": "bioframe_synthetic_spatial_seed_h5ad",
            "asset_type": "h5ad",
            "asset_format": "h5ad",
            "local_path": str(synthetic_spatial),
            "asset_source_url": "https://github.com/bioframe-project/bioframe",
            "source_download_page": "https://github.com/bioframe-project/bioframe",
            "checksum": _sha256(synthetic_spatial),
            "checksum_algorithm": "sha256",
            "bytes": str(synthetic_spatial.stat().st_size),
            "license": "CC0-1.0",
            "redistributable": "true",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "terms_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "is_primary": "true",
            "notes": "BAF bounded curated materialized spatial seed.",
        },
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _write_htan_biospecimens(path: Path) -> None:
    fields = [
        "HTAN Biospecimen ID",
        "Atlas ID",
        "Atlas Name",
        "Participant ID",
        "Biospecimen Type",
        "Analyte Type",
        "Preservation Method",
        "Tumor Tissue Type",
    ]
    rows = [
        {
            "HTAN Biospecimen ID": "HTAN_BAF_0001",
            "Atlas ID": "HTAN",
            "Atlas Name": "Human Tumor Atlas Network",
            "Participant ID": "HTAN_BAF_PARTICIPANT_0001",
            "Biospecimen Type": "Tissue",
            "Analyte Type": "RNA",
            "Preservation Method": "FFPE",
            "Tumor Tissue Type": "Primary",
        }
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _find_scanpy_h5ad() -> Path:
    candidates = [
        Path(".venv-cellxgene/lib/python3.12/site-packages/scanpy/datasets/10x_pbmc68k_reduced.h5ad"),
        Path(".venv/lib/python3.12/site-packages/scanpy/datasets/10x_pbmc68k_reduced.h5ad"),
        Path(".venv/lib/python3.11/site-packages/scanpy/datasets/10x_pbmc68k_reduced.h5ad"),
        Path("public_collection_releases/2026.06-seed-public/datasetops/raw/scanpy_10x_pbmc68k_recipe_only/source/10x_pbmc68k_reduced.h5ad"),
    ]
    return _first_existing(candidates, "Scanpy PBMC68k h5ad")


def _find_synthetic_spatial_h5ad() -> Path:
    candidates = [
        Path("public_collection_releases/2026.06-seed-public/run/bioframe_synthetic_spatial_seed.h5ad"),
        Path("public_collection_releases/2026.06-seed-public/datasetops/raw/bioframe_synthetic_spatial_seed/source/bioframe_synthetic_spatial_seed.h5ad"),
    ]
    return _first_existing(candidates, "BioFrame synthetic spatial h5ad")


def _first_existing(candidates: list[Path], label: str) -> Path:
    for candidate in candidates:
        candidate = candidate.resolve()
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"{label} not found in expected locations")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    main()
