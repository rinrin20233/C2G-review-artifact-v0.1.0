# DatasetOps Pipeline

DatasetOps turns a source catalog into a versioned BioFrame collection release.

The v0 pipeline is deliberately local-registry driven. It does not crawl the web
yet; it gives the project a reproducible release machine first. Network source
watchers can later write the same source catalog format.

The catalog scope includes both spatial (multi-)omics and single-cell
(multi-)omics datasets. Use:

```text
omics_domain: spatial_omics
omics_domain: single_cell_omics
omics_domain: bulk_omics
omics_domain: metadata
```

## Workspace Layout

```text
datasetops/
  candidates/
  registry/
    datasets.json
    source_catalog.example.json
  raw/
  canonical/
  qc/
  review/
  releases/
  logs/
```

## Source Catalog

The recommended curated registry is layered:

```text
collections.csv
  collection_id, title, provider, landing_page, license, access policy

datasets.csv
  dataset_id, collection_id, omics_domain, assay, platform, modalities, cohort-level metadata

samples.csv
  sample_id, dataset_id, donor_id, biospecimen_id, section_id, sample-level metadata

assets.csv
  asset_id, dataset_id, sample_id, asset_type, asset_format, source_url/local_path, checksum, file policy, license evidence
```

Build a layered catalog:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-build-layered-catalog layered_catalog.json \
  --collections examples/layered_collections_seed.csv \
  --datasets examples/layered_datasets_seed.csv \
  --samples examples/layered_samples_seed.csv \
  --assets examples/layered_assets_seed.csv
```

Validate it against the v0 contract:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-validate-layered-catalog layered_catalog.json
```

See [DatasetOps Layered Registry v0](datasetops_layered_registry_v0.md) for the
field contract.

Project it into the legacy source catalog used by the current monthly pipeline:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-layered-to-sources layered_catalog.json sources.json
```

Layered starter templates:

```text
examples/layered_collections_seed.csv
examples/layered_datasets_seed.csv
examples/layered_samples_seed.csv
examples/layered_assets_seed.csv
```

For curator-maintained public assets, a single TSV/CSV can be converted into
the same layered contract. The preferred monthly path is the preflight-gated
release command:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-enrich-curated-assets \
  curated_public_assets.raw.tsv \
  curated_public_assets.tsv

PYTHONPATH=src python -m bioframe.cli datasets-run-curated-assets-monthly-release datasetops \
  --month 2026-06 \
  --version 2026.06-curated \
  --manifest curated_public_assets.tsv \
  --min-materialized 1
```

This path is intended for monthly additions that already have explicit license
evidence, source URLs or local staging paths, checksums, byte sizes, and
sample-level metadata. The template in `examples/seed_manifests/` is a field
skeleton; it is expected to fail the audit until its placeholder values are
replaced with real evidence-backed metadata.
The enrichment step fills `checksum`, `checksum_algorithm`, and `bytes` for rows
with `local_path`; remote-only rows still need externally supplied integrity
metadata.

For remote rows with `source_url`, enrichment can first stage the file locally:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-enrich-curated-assets \
  curated_public_assets.remote.tsv \
  curated_public_assets.tsv \
  --download-sources \
  --download-dir datasetops/staging/2026-06/curated_assets \
  --max-download-bytes 5000000000
```

This writes `local_path`, `checksum`, `checksum_algorithm`, and `bytes` into
the enriched manifest. The size limit is intentionally explicit so monthly
runs do not accidentally pull unbounded assets.

For recurring monthly runs, store the same choices in a JSON config:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-run-curated-assets-config \
  examples/seed_manifests/curated_monthly_release_config.example.json
```

The config captures input manifests, enrichment output paths, staging download
directories, live source exports, release version, and audit thresholds in one
reproducible file.

The production-style public collection seed uses the same runner with live
Zenodo search, GEO series export, CELLxGENE Discover recipe records, and
optional offline HTAN exports:

```bash
bash scripts/run_public_collection_monthly.sh
```

The source strategy is versioned separately from the shell entry point:

```text
examples/seed_manifests/public_collection_source_strategy.v1.json
```

Override it for experiments or future source policies with:

```bash
SOURCE_STRATEGY_PATH=/path/to/source_strategy.json \
PUBLIC_COLLECTION_PREVIOUS_RELEASE_DIR=/path/to/last/datasetops/releases/2026.05-public-collection \
  bash scripts/run_public_collection_monthly.sh
```

Each run copies the strategy snapshot to `<work_dir>/source_strategy.json`, and
the publication review packet records its schema, source policy, and license
policy.
The runner also writes
`public_registry/<version>.release_delta.json` and `.md`. If
`PUBLIC_COLLECTION_PREVIOUS_RELEASE_DIR` is supplied, those files compare the
current release against that prior release. If no prior release is available,
the delta artifact is still written with `status=first_release`.
It also writes
`public_registry/public_collection_operations_dashboard.json` and
`public_registry/public_collection_portal_manifest.json` so monthly preview
pages can render candidate status and release notes before DOI publication.
`public_registry/public_collection_public_registry_verification.json` verifies
that these public preview artifacts and their referenced hashes are internally
consistent.

Its static example config is:

```text
examples/seed_manifests/public_collection_2026_06.config.json
```

This entry point applies triage policy before download, materializes only the
selected top-N redistributable H5AD assets within `MAX_DOWNLOAD_BYTES`, keeps
the remaining discovered datasets as recipe-only records, promotes the release,
and verifies the release bundle.

`cellxgene_discover` can be enabled in the same config to export a bounded live
CELLxGENE Discover API snapshot, run the CELLxGENE watcher, and merge its
layered catalog into the monthly release:

`htan_offline` can be enabled when a curator has downloaded HTAN portal/Synapse
metadata exports. It is offline-first and recipe-only by default:

```json
{
  "htan_offline": [
    {
      "enabled": true,
      "biospecimens": "/path/to/htan_biospecimens.tsv",
      "component_index": "/path/to/htan_components.json",
      "file_manifest": ["/path/to/htan_files.tsv"],
      "metadata_dir": ["/path/to/htan_downloaded_exports"],
      "atlas_id": "HTA3",
      "atlas_name": "HTAN BU",
      "watcher_output_dir": "/private/tmp/bioframe_run/htan_bu"
    }
  ]
}
```

Use `metadata_dir` when HTAN exports arrive as a folder of layered portal,
biospecimen, component, and file tables. Explicit paths such as `biospecimens`
or `component_index` still work and take precedence; directory discovery writes
`htan_metadata_discovery.json` for auditability.

```json
{
  "cellxgene_discover": {
    "enabled": true,
    "manifest_output": "/private/tmp/bioframe_run/cellxgene_discover.tsv",
    "watcher_output_dir": "/private/tmp/bioframe_run/cellxgene",
    "limit_collections": 1,
    "limit_datasets": 10,
    "license": "unknown",
    "redistributable": false
  }
}
```

These rows are recipe-only by default. Promote them to materialized public
assets only after a curator records explicit redistribution evidence.

`zenodo_records` can export files from DOI-backed Zenodo records into the same
curated asset manifest path:

```json
{
  "zenodo_records": {
    "enabled": true,
    "record_id": ["15236812"],
    "manifest_output": "/private/tmp/bioframe_run/zenodo_records.tsv",
    "include_file_pattern": ["\\.h5ad$"],
    "max_asset_bytes": 1000000000
  }
}
```

Zenodo rows include file download URLs, byte sizes, checksums, DOI/citation
evidence, and license ids when exposed by the Zenodo API. If the license is in
the redistributable allowlist, the rows can pass curated asset preflight and be
downloaded/materialized by the monthly release runner. Keep size limits explicit:
many useful public h5ad records are hundreds of MB or larger.

Standalone Zenodo export:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-export-zenodo-records-manifest \
  /private/tmp/zenodo_records.tsv \
  --record-id 15236812 \
  --include-file-pattern '\.h5ad$' \
  --max-asset-bytes 1000000000

PYTHONPATH=src python -m bioframe.cli datasets-audit-curated-assets \
  --manifest /private/tmp/zenodo_records.tsv
```

For monthly candidate discovery, use `zenodo_search` instead of fixed record
ids:

```json
{
  "zenodo_search": [
    {
      "enabled": true,
      "query": "h5ad single-cell",
      "manifest_output": "/private/tmp/bioframe_run/zenodo_search_single_cell.tsv",
      "size": 25,
      "sort": "bestmatch",
      "include_file_pattern": ["\\.h5ad$"],
      "max_asset_bytes": 1000000000,
      "require_redistributable": true,
      "require_complete_asset_metadata": true
    },
    {
      "enabled": true,
      "query": "h5ad spatial transcriptomics",
      "manifest_output": "/private/tmp/bioframe_run/zenodo_search_spatial.tsv",
      "size": 25,
      "sort": "bestmatch",
      "include_file_pattern": ["\\.h5ad$"],
      "max_asset_bytes": 1000000000,
      "require_redistributable": true,
      "require_complete_asset_metadata": true
    }
  ]
}
```

For backward compatibility, `zenodo_search` may also be a single object. In
monthly production, prefer a list so each query strategy gets its own manifest
and run-report entry.

Standalone Zenodo search:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-search-zenodo-records-manifest \
  /private/tmp/zenodo_search.tsv \
  --query 'h5ad single-cell' \
  --size 25 \
  --sort bestmatch \
  --include-file-pattern '\.h5ad$' \
  --max-asset-bytes 1000000000
```

The search exporter keeps only rows with redistributable licenses and complete
asset metadata by default, which makes the output suitable for curated asset
preflight before deciding whether to download and materialize large files.
Its JSON result and monthly run summary also report `candidate_file_count`,
`skipped_file_count`, and `skipped_by_reason` counts such as
`filename_pattern_mismatch`, `asset_over_max_bytes`,
`non_redistributable_license`, `incomplete_asset_metadata`, and
`missing_download_url`. Use these counts to distinguish a small data body caused
by source scarcity from one caused by license, metadata, or download-budget
filters.
Recommended query families for the first public collection are:

```text
h5ad single-cell
h5ad spatial transcriptomics
visium h5ad
xenium h5ad
single-cell multiome h5ad
spatialdata zarr
```

Before downloading large files, generate a triage report from any curated asset
manifest:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-triage-curated-assets \
  --manifest /private/tmp/zenodo_search.tsv \
  --report /private/tmp/curated_asset_triage.json \
  --max-recommended-bytes 1000000000 \
  --top-n 100
```

Triage scores each row using asset location, checksum, byte size, license,
redistribution evidence, preferred formats (`h5ad`/`zarr`), spatial/multiome
priority, and size risk. It emits:

```text
recommendation: materialize | recipe_only | blocked
tier: high | medium | low | large_recipe | blocked
reasons / risks
score
```

Monthly config can write the same report:

```json
{
  "triage": {
    "enabled": true,
    "report": "/private/tmp/bioframe_run/curated_asset_triage.json",
    "max_recommended_bytes": 1000000000,
    "top_n": 100
  }
}
```

To let triage drive the release input, enable policy application:

```json
{
  "triage": {
    "enabled": true,
    "report": "/private/tmp/bioframe_run/curated_asset_triage.json",
    "apply_policy": true,
    "policy_output": "/private/tmp/bioframe_run/curated_assets.policy.tsv",
    "max_recommended_bytes": 1000000000,
    "materialize_top_n": 10,
    "materialize_tier": ["high", "medium"],
    "top_n": 100
  }
}
```

The policy manifest keeps selected high-priority rows materializable and demotes
the remaining rows to recipe-only with `release_policy_override=recipe_only`.
It preserves asset source URLs, checksums, byte sizes, and dataset-level source
links so the release keeps reproducible recipes without downloading every
eligible asset. This gives monthly runs a bounded download surface without
losing discovery metadata.

For debugging, run the two lower-level commands separately:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-audit-curated-assets \
  --manifest curated_public_assets.tsv \
  --report watcher_curated/preflight_audit.json

PYTHONPATH=src python -m bioframe.cli datasets-watch-curated-assets watcher_curated \
  --manifest curated_public_assets.tsv
```

The older single-table source catalog remains supported for quick seeds:

```json
{
  "sources": [
    {
      "dataset_id": "human_lung_visium_example",
      "title": "Human lung Visium example",
      "source_type": "local",
      "source_provider": "10x",
      "source_format": "h5ad",
      "local_path": "/absolute/path/to/source.h5ad",
      "source_url": "https://example.org/source",
      "license": "CC-BY-4.0",
      "redistributable": true,
      "license_url": "https://example.org/license",
      "terms_url": "https://example.org/terms",
      "omics_domain": "spatial_omics",
      "organism": "human",
      "tissue": "lung",
      "platform": "Visium",
      "assay": "spatial_transcriptomics",
      "modalities": ["transcriptomics", "image"],
      "citation": "Replace with source citation."
    }
  ]
}
```

Datasets with redistributable `h5ad` sources are materialized into BioFrame
canonical layouts. A materializable source can be either a local `local_path`
or a downloadable `source_url`. Datasets that cannot be redistributed are
included as `recipe_only` release entries.

The layered monthly flow materializes eligible assets after assembly:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-materialize-monthly datasetops \
  --month 2026-06 \
  --max-download-bytes 5000000000
```

This reads `datasetops/registry/2026-06/source_catalog.json`, runs source
discovery, license-aware triage, local/remote ingestion, checksum and byte-size
verification, h5ad conversion, manifest validation, and writes:

```text
datasetops/review/2026-06/materialization_report.json
datasetops/raw/<dataset_id>/
datasetops/canonical/<dataset_id>/
datasetops/qc/2026-06/<dataset_id>.json
```

Only records with `redistributable=true`, `source_format=h5ad`, and either a
valid `local_path` or `source_url` are materialized. If `checksum`,
`checksum_algorithm`, or `bytes` are present, ingestion verifies them before
conversion. Other records remain `recipe_only` unless they are missing required
source or license information.

For spatial h5ad sources, `obsm/spatial` is promoted as spatial point
coordinates. The QC file records `has_spatial_points`,
`spatial_point_artifact_count`, and `coordinate_view_source_map_count`; release
summaries include `spatial_materialized_count`.

Materialized records also need redistribution evidence. Evidence can come from
`license_url`, `terms_url`, `source_landing_page`, `source_download_page`,
`citation`, `publication_doi`, or `pmid`. Common aliases such as
`license_evidence_url`, `license_page`, and `redistribution_terms_url` are
normalized. If a materialized candidate has no evidence anchor, candidate
building downgrades the gate to `review_required` with
`missing_materialization_license_evidence`.

## Curated Watcher Inputs

Before live web watchers exist, curated JSON/CSV files can be normalized into a
single source catalog. This is useful for quick seeds, but the layered catalog
is preferred for real collection governance:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-build-catalog sources.json curated_10x.json curated_cellxgene.csv
```

A starter template is available at:

```text
examples/curated_sources_seed.csv
```

A first real-source seed list is available at:

```text
examples/curated_sources_real_seed.csv
```

Offline source watchers can also emit the same layered registry format:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-htan out/htan_bu \
  --biospecimens /path/to/htan_biospecimens.tsv

PYTHONPATH=src python -m bioframe.cli datasets-watch-geo out/geo \
  --manifest /path/to/geo_manifest.tsv

PYTHONPATH=src python -m bioframe.cli datasets-watch-cellxgene out/cellxgene \
  --manifest /path/to/cellxgene_manifest.tsv
```

For GEO GSE accessions, the manifest can be generated directly from GEO SOFT
text before running the watcher:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-export-geo-series-manifest \
  out/geo_series.tsv \
  --accession GSE178361 \
  --accession GSE318562

PYTHONPATH=src python -m bioframe.cli datasets-watch-geo out/geo \
  --manifest out/geo_series.tsv
```

The generated rows preserve sample accessions, sample-level characteristics,
supplementary files, SRA links, and publication IDs. They default to
recipe-only governance because GEO does not provide one uniform redistribution
license across all series.

For monthly GEO discovery, query NCBI GEO first, write a GSE accession discovery
manifest, then pass the discovered accessions through the same SOFT exporter:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-search-geo-series-manifest \
  out/geo_search_spatial.tsv \
  --query "spatial transcriptomics Visium Xenium" \
  --limit 25

PYTHONPATH=src python -m bioframe.cli datasets-export-geo-series-manifest \
  out/geo_search_spatial_series.tsv \
  --accession-manifest out/geo_search_spatial.tsv
```

In the monthly config, `geo_search` can be a list of bounded discovery jobs.
Each job writes a search manifest of GSE accessions, exports a SOFT-derived
series manifest, and contributes a GEO layered catalog:

```json
{
  "geo_search": [
    {
      "enabled": true,
      "query": "single-cell RNA-seq h5ad",
      "limit": 10,
      "search_manifest_output": "/private/tmp/bioframe_run/geo_search_single_cell.tsv",
      "manifest_output": "/private/tmp/bioframe_run/geo_search_single_cell_series.tsv",
      "watcher_output_dir": "/private/tmp/bioframe_run/geo_search_single_cell"
    },
    {
      "enabled": true,
      "query": "spatial transcriptomics Visium Xenium",
      "limit": 10,
      "search_manifest_output": "/private/tmp/bioframe_run/geo_search_spatial.tsv",
      "manifest_output": "/private/tmp/bioframe_run/geo_search_spatial_series.tsv",
      "watcher_output_dir": "/private/tmp/bioframe_run/geo_search_spatial"
    }
  ]
}
```

For CELLxGENE Discover, the manifest can be generated directly from the public
API before running the watcher:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-export-cellxgene-discover-manifest \
  out/cellxgene_discover.tsv \
  --limit-collections 10 \
  --limit-datasets 100

PYTHONPATH=src python -m bioframe.cli datasets-watch-cellxgene out/cellxgene \
  --manifest out/cellxgene_discover.tsv
```

The generated rows include H5AD asset URLs and byte sizes, but default to
recipe-only policy (`license=unknown`, `redistributable=false`) because the
CELLxGENE API does not expose explicit dataset-level redistribution licenses.

`geo_series` can also be enabled directly in the monthly config:

```json
{
  "geo_series": {
    "enabled": true,
    "accession": ["GSE178361", "GSE318562"],
    "manifest_output": "/private/tmp/bioframe_run/geo_series.tsv",
    "watcher_output_dir": "/private/tmp/bioframe_run/geo"
  }
}
```

See [HTAN Offline Watcher](htan_watcher.md) and
[GEO Offline Watcher](geo_watcher.md) and
[CELLxGENE Offline Watcher](cellxgene_watcher.md) for source-specific manifest
contracts.

Merge multiple watcher outputs into a single monthly layered catalog:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-merge-layered-catalogs \
  datasetops/registry/monthly_layered_catalog.json \
  out/cellxgene/layered_catalog.json \
  out/geo/layered_catalog.json \
  out/htan/layered_catalog.json \
  --review-dir datasetops/review/2026-06/layered_merge
```

The merge step writes:

```text
monthly_layered_catalog.json
monthly_layered_catalog.json.validation.json
layered_merge/conflicts.json
layered_merge/warnings.json
layered_merge/merge_report.json
```

Duplicate records with identical content are de-duplicated and keep multi-source
provenance in `curation.source_catalogs`. Duplicate IDs with different content
are kept from the first input and reported in `conflicts.json`.

For monthly operation, use the assembly command. It runs the merge, validates the
merged layered catalog, projects it into a source catalog, and writes a review
gate report:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-assemble-monthly datasetops \
  --month 2026-06 \
  --layered-catalog out/cellxgene/layered_catalog.json \
  --layered-catalog out/geo/layered_catalog.json \
  --layered-catalog out/htan/layered_catalog.json
```

Output:

```text
datasetops/registry/2026-06/layered_catalog.json
datasetops/registry/2026-06/layered_catalog.json.validation.json
datasetops/registry/2026-06/source_catalog.json
datasetops/review/2026-06/assembly_report.json
datasetops/review/2026-06/layered_merge/conflicts.json
datasetops/review/2026-06/layered_merge/warnings.json
datasetops/review/2026-06/layered_merge/merge_report.json
```

Assembly gate statuses:

```text
blocked         validation errors or merge conflicts
review_required warnings such as unknown licenses, no samples, or no assets
ready           no blockers and no review warnings
```

Record review decisions as explicit overrides:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-resolve-review datasetops \
  --month 2026-06 \
  --allow-reason unknown_license \
  --reviewer curator-name \
  --notes "License reviewed for candidate packaging."
```

This writes `datasetops/review/2026-06/review_overrides.json` and updates
`assembly_report.json`. Overrides can allow review warnings such as
`unknown_license`; they do not override blockers such as validation errors or
merge conflicts.

Build a release candidate from the monthly assembly artifacts:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-build-release-candidate datasetops \
  --month 2026-06
```

If the assembly gate is `blocked`, the command writes a blocked
`candidate_report.json` and does not package a candidate. If the gate is
`review_required` or `ready`, it writes:

```text
datasetops/release_candidates/2026.06/candidate.json
datasetops/release_candidates/2026.06/candidate_notes.md
datasetops/release_candidates/2026.06/license_report.md
datasetops/release_candidates/2026.06/checksums.json
datasetops/release_candidates/2026.06/cards/
datasetops/release_candidates/2026.06/artifacts/
```

The candidate package copies the monthly layered catalog, source catalog,
validation report, assembly report, merge review files, and materialization
report into `artifacts/` when present. If `datasets-materialize-monthly` has
run, candidate dataset entries also include canonical manifests, QC summaries,
raw metadata, pipeline timestamps, and any conversion errors.

Promote a ready candidate into a formal release:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-promote-release-candidate datasetops \
  --version 2026.06
```

Only candidates with `candidate_status=ready` can be promoted. The formal
release lands in:

```text
datasetops/releases/2026.06/collection.json
datasetops/releases/2026.06/changelog.md
datasetops/releases/2026.06/diff.json
datasetops/releases/2026.06/diff.md
datasetops/releases/2026.06/license_report.md
datasetops/releases/2026.06/checksums.json
datasetops/releases/2026.06/promotion_report.json
datasetops/releases/2026.06/cards/
datasetops/releases/2026.06/artifacts/
datasetops/releases/2026.06/data/
```

For materialized datasets, promotion copies canonical BioFrame data into
`releases/<version>/data/<dataset_id>/canonical/` and records
`release_canonical_dir` plus `release_manifest` in `collection.json`.

Accepted CSV/JSON aliases include:

```text
dataset_id: dataset_id, id, dataset, collection_id
title: title, name, dataset_title
source_type: source_type, source, repository
source_provider: source_provider, provider, portal
source_format: source_format, format, file_format
source_url: source_url, url, download_url, landing_url
license: license, license_id
redistributable: redistributable, can_redistribute
omics_domain: omics_domain, domain, dataset_domain
collection_name: collection_name, collection, atlas
study_name: study_name, study, project
access_type: access_type, access
access_controlled: access_controlled, controlled_access
organism: organism, species
organism_ontology_id: organism_ontology_id, species_ontology_id
tissue: tissue, organ
disease: disease, condition
cancer_type: cancer_type, tumor_type
tumor_site: tumor_site, primary_site
sample_type: sample_type, specimen_type
donor_count: donor_count, donors, case_count, cases
cell_count: cell_count, cells, n_cells
spot_count: spot_count, spots, n_spots
assay: assay, assay_type, technology
modalities: modalities, modality, data_modalities
has_spatial_coordinates: has_spatial_coordinates, spatial_coordinates
has_morphology_image: has_morphology_image, has_image, image
has_segmentation: has_segmentation, segmentation
has_cell_boundaries: has_cell_boundaries, cell_boundaries
has_annotations: has_annotations, annotations
publication_doi: publication_doi, doi
pmid: pmid, pubmed_id
release: release, release_version
last_updated: last_updated, updated_at
```

`modalities` can be a JSON list or a delimited string using `|`, `;`, or `,`.
If `omics_domain` is omitted, it is inferred from platform, assay, and
modalities.

The release package writes `license_report.md`, which includes the license ID,
redistributable flag, release policy, and evidence anchors used for each
dataset. This report is part of both release candidates and promoted releases.

## Monthly Run

```bash
PYTHONPATH=src python -m bioframe.cli datasets-init datasetops
PYTHONPATH=src python -m bioframe.cli datasets-build-layered-catalog layered_catalog.json --collections collections.csv --datasets datasets.csv --samples samples.csv --assets assets.csv
PYTHONPATH=src python -m bioframe.cli datasets-layered-to-sources layered_catalog.json sources.json
PYTHONPATH=src python -m bioframe.cli datasets-discover datasetops sources.json --month 2026-06
PYTHONPATH=src python -m bioframe.cli datasets-triage datasetops --month 2026-06
PYTHONPATH=src python -m bioframe.cli datasets-ingest datasetops --month 2026-06 --max-download-bytes 5000000000
PYTHONPATH=src python -m bioframe.cli datasets-convert datasetops --month 2026-06
PYTHONPATH=src python -m bioframe.cli datasets-validate datasetops --month 2026-06
PYTHONPATH=src python -m bioframe.cli datasets-review datasetops --month 2026-06
PYTHONPATH=src python -m bioframe.cli datasets-release datasetops --month 2026-06
PYTHONPATH=src python -m bioframe.cli datasets-diff datasetops --version 2026.06
```

For the layered monthly release flow, prefer the one-command orchestrator once
watchers have emitted layered catalogs:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-run-layered-monthly-release datasetops \
  --month 2026-06 \
  --version 2026.06 \
  --layered-catalog watcher_a/layered_catalog.json \
  --layered-catalog watcher_b/layered_catalog.json \
  --allow-review-reason unknown_license \
  --max-download-bytes 5000000000 \
  --min-materialized 1 \
  --require-recipe
```

This runs monthly assembly, optional review override, materialization, release
candidate construction, promotion, and publication audit. The run report lands
in `datasetops/logs/2026-06/monthly_release_run.json`; promoted release
artifacts land in `datasetops/releases/2026.06/`.

Config-driven curated asset runs also write a compact monthly operation summary
to both the run work directory and long-term logs:

```text
<work_dir>/monthly_run_summary.json
datasetops/logs/2026-06/monthly_run_summary.json
```

`monthly_run_summary.json` is the stable machine-readable audit surface for
monthly automation. It records the config path, source watcher/export counts,
triage counts, selected materialized assets, release path, and release summary
without copying the full candidate list.
`public_registry/<version>.monthly_handoff.json` and `.md` are written at the
end of the monthly runner. They collect the monthly run status, release counts,
source coverage, scope verification, materialized data-body summary, public
registry preview status, artifact hashes, missing artifacts, and the next
operator action. Use this as the single entry point for deciding whether the
candidate is ready for curator acceptance, publication preparation, or external
deposition.
`datasetops/releases/<version>/public_collection_scale_summary.json` and `.md`
summarize release size, domain coverage, materialized/recipe-only ratios,
payload file/byte counts, source coverage, and release-delta growth. The status
is intentionally conservative: seed releases remain `small_seed`, while
`large_scale` requires explicit dataset and source-count thresholds. Use this
artifact when writing release notes, papers, or project pages that make claims
about collection scale.
`public_registry/public_collection_release_history.json` and `.md` summarize
candidate and published releases into a single timeline with per-release counts,
payload bytes, scale class, DOI/URL fields when published, and release-delta
growth. This is the durable evidence that the public collection is evolving
month by month rather than being a one-off export. The public registry verifier
requires this file, checks that its timeline is internally consistent, and
confirms that dashboard, published registry, and portal releases are represented.

Publication audit can require actual release coverage for both target domains.
The production source strategy sets `min_single_cell_records=1` and
`min_spatial_records=1` so a release does not pass merely because the strategy
intended to cover both domains.

For manual debugging, the same flow can be run step by step:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-assemble-monthly datasetops --month 2026-06 --layered-catalog watcher_a/layered_catalog.json --layered-catalog watcher_b/layered_catalog.json
PYTHONPATH=src python -m bioframe.cli datasets-resolve-review datasetops --month 2026-06 --allow-reason unknown_license
PYTHONPATH=src python -m bioframe.cli datasets-materialize-monthly datasetops --month 2026-06 --max-download-bytes 5000000000
PYTHONPATH=src python -m bioframe.cli datasets-build-release-candidate datasetops --month 2026-06
PYTHONPATH=src python -m bioframe.cli datasets-promote-release-candidate datasetops --version 2026.06
PYTHONPATH=src python -m bioframe.cli datasets-audit-release datasetops --version 2026.06 --min-materialized 1 --min-single-cell-records 1 --min-spatial-records 1 --require-recipe
```

Or run the MVP end to end:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-run-monthly datasetops sources.json --month 2026-06
```

The release lands in:

```text
datasetops/releases/2026.06/
  README.md
  CITATION.cff
  collection.json
  release_summary.json
  materialization_plan.json
  materialization_plan.md
  reproducibility_recipe.json
  reproducibility_recipe.md
  collections.tsv
  collections.jsonl
  datasets.tsv
  datasets.jsonl
  samples.tsv
  samples.jsonl
  assets.tsv
  assets.jsonl
  data_access_manifest.tsv
  data_access_manifest.jsonl
  redistribution_evidence.tsv
  redistribution_evidence.jsonl
  public_collection_data_body_manifest.json
  public_collection_data_body_manifest.md
  bundle_manifest.json
  changelog.md
  checksums.json
  diff.json
  diff.md
  license_report.md
  cards/
    human_lung_visium_example.md
```

The public release index lands beside versioned releases:

```text
datasetops/releases/index.json
datasetops/releases/latest.json
```

Each version directory includes `README.md` as a human-readable landing page
with summary counts, key files, dataset highlights, usage notes, and citation
guidance. `collections.tsv/jsonl`, `datasets.tsv/jsonl`, `samples.tsv/jsonl`,
and `assets.tsv/jsonl` expose the layered collection/dataset/sample/asset
catalog for quick filtering in spreadsheets, pandas, R, or streaming tools.
The asset table carries dataset release policy and release-local canonical
paths so users can tell which source assets were redistributed in the package.
Local staging paths are redacted from public release metadata; they can be used
inside monthly runs to materialize data, but public recipes should rely on
external source URLs/pages, checksums, byte sizes, and release-local canonical
paths.
`reproducibility_recipe.json` and `reproducibility_recipe.md` record the release
recipe, provenance artifact inventory, rerun commands, and redacted source
inputs needed to audit or reproduce the monthly build.
`release_summary.json` provides compact counts by provider, license, domain,
release policy, access type, and materialized source bytes for websites,
dashboards, and public release indexes.
`data_access_manifest.tsv` and `data_access_manifest.jsonl` provide the primary
access entry point for each dataset: packaged canonical manifests for
materialized datasets and external source/download/landing URLs for recipe-only
datasets.
`redistribution_evidence.tsv` and `redistribution_evidence.jsonl` provide the
release policy, redistribution status, license evidence, source checksum/byte
metadata, and packaged source checksum/byte metadata used to audit which data
files are redistributed in the release.
`public_collection_data_body_manifest.json` and
`public_collection_data_body_manifest.md` enumerate the actual materialized
data body for the release: one record per redistributed dataset, the
release-local canonical manifest/dir, payload file paths, byte sizes,
SHA-256 values, source pages, packaged source checksum/byte evidence, and
license evidence. This is the publication-facing answer to which datasets are
metadata/recipe-only versus which datasets are legally redistributed inside the
BioFrame release.
`bundle_manifest.json` records package file paths, byte sizes, and SHA-256
values for mirroring releases to object storage or archival platforms.
For materialized datasets, release audit verifies that the release-local
canonical manifest and payload files are present in both `checksums.json` and
`bundle_manifest.json`; a dataset is not treated as safely published merely
because `collection.json` says `release_policy=materialize`.
`CITATION.cff` provides standard citation metadata for repository and archive
platforms.

Verify a mirrored or downloaded release bundle with:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-verify-release-bundle datasetops --version 2026.06
```

This writes `bundle_verification.json` in the release directory.

`index.json` lists all promoted releases and their audit status, including the
four release tables, data access/evidence manifests, bundle manifest, release
summary, and materialization plan paths. `latest.json` points to the most recent
release whose publication audit is `ok`. Rebuild it manually with:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-update-release-index datasetops
```

Manual review queues land in:

```text
datasetops/review/2026-06/
  queue.json
  queue.md
```

## Current Scope

Implemented:

- Layered collection/dataset/sample/asset registry inputs and projection to the current monthly source catalog.
- Curated JSON/CSV watcher inputs for spatial (multi-)omics and single-cell (multi-)omics source catalogs.
- Single-table curated public asset watcher for evidence-backed materializable h5ad/spatial h5ad additions.
- Local-path curated manifest enrichment for checksum and byte-size fields.
- Preflight-gated curated asset monthly release command.
- Local source catalog ingestion.
- Candidate generation.
- License-aware triage into `materialize`, `recipe_only`, or blocked states.
- Local and remote source acquisition with SHA-256 checksum and byte-size checks.
- License evidence propagation and materialized-candidate review gates.
- h5ad conversion through the existing BioFrame materializer.
- Manifest validation and lightweight QC summaries, including spatial point
  detection for `obsm/spatial`.
- Manual review queues for missing license, redistribution, source, metadata, and pipeline-error checks.
- Per-dataset dataset cards for each release.
- Per-release `README.md` landing page for public consumption.
- Per-release `CITATION.cff` citation metadata.
- Per-release `release_summary.json` for websites, dashboards, and public indexes.
- Per-release `reproducibility_recipe.json` and `reproducibility_recipe.md`
  for release-level recipe/provenance lock files.
- Per-release `collections.tsv/jsonl`, `datasets.tsv/jsonl`, `samples.tsv/jsonl`,
  and `assets.tsv/jsonl` layered public tables.
- Per-release `bundle_manifest.json` for package-level mirroring and integrity checks.
- Release bundle verification command for mirrored/downloaded package checks.
- Release-local canonical data packaging for materialized datasets.
- Machine-readable release audit gates for materialized data, license evidence,
  checksums, recipe-only records, and spatial materialized records.
- Public `releases/index.json` and `releases/latest.json` for discoverable
  versioned collection consumption.
- Release diffs against the previous collection version.
- Versioned monthly release manifests, changelogs, checksums, and license reports.

Seed smoke releases:

```bash
bash scripts/run_seed_collection.sh
bash scripts/run_materialized_seed_collection.sh
bash scripts/run_public_collection_smoke_config.sh
SPATIAL_H5AD=/path/to/spatial.h5ad bash scripts/run_spatial_h5ad_seed_collection.sh
```

The materialized seed script adds the real Scanpy bundled
`10x_pbmc68k_reduced.h5ad` example and should produce a release with one
`materialize` dataset plus recipe-only CELLxGENE/GEO records.

The config-driven public collection smoke is the closest current path to the
monthly production workflow. It writes a JSON config and source strategy, adds
one legal materialized Scanpy h5ad asset, exports live CELLxGENE Discover
recipe records, applies triage, writes `materialization_plan.json`, runs the
monthly release, verifies `bundle_manifest.json`, and writes the curator review
packet plus lifecycle audit:

```bash
bash scripts/run_public_collection_smoke_config.sh \
  /tmp/bioframe_public_collection_smoke \
  2026-06 \
  2026.06-public-smoke
```

Expected smoke summary:

```text
materialized_count: 1
recipe_only_count: >= 1
materialization plan: present
publication review packet: ready_for_curator_review
bundle verification: ok
```

`materialization_plan.json` is intentionally more than a selected-asset list.
For each planned materialization it records whether the source is already
`local_ready`, needs a download, or has a missing local source, and its summary
counts local-ready, download-required, and local-missing materializations. Local
filesystem paths are not published in the plan; only audit-safe source state is
included.

## Monthly Automation

The repository includes a conservative GitHub Actions entry point for recurring
public collection builds:

```text
.github/workflows/monthly-public-collection.yml
```

It runs on the first day of each month and can also be started manually with
`workflow_dispatch`. The workflow installs BioFrame with interop dependencies,
runs `scripts/run_public_collection_monthly.sh`, verifies the release bundle,
prints compact summaries, and uploads the public release directory plus
sanitized run JSON as a workflow artifact. It intentionally does not upload
`run/*.tsv` source-intermediate tables, which can contain local staging paths
or curator-only acquisition details.

Default automation limits are intentionally bounded:

```text
MATERIALIZE_TOP_N=1
MAX_DOWNLOAD_BYTES=100000000
CELLXGENE_LIMIT_COLLECTIONS=1
CELLXGENE_LIMIT_DATASETS=5
```

`MAX_DOWNLOAD_BYTES` is applied before materialization selection as well as
during download. Assets above the runtime budget remain recipe-only in the
materialization plan instead of failing later in the download step.

Review these artifacts before mirroring or announcing a public release:

```text
<work_dir>/source_strategy.json
datasetops/releases/<version>/publication_review_packet.md
datasetops/releases/<version>/publication_review_packet.json
datasetops/releases/<version>/publication_lifecycle_audit.json
datasetops/logs/<month>/monthly_run_summary.json
datasetops/logs/<month>/monthly_release_run.json
datasetops/releases/<version>/audit_report.json
datasetops/releases/<version>/release_summary.json
datasetops/releases/<version>/reproducibility_recipe.json
datasetops/releases/<version>/reproducibility_recipe.md
datasetops/releases/<version>/collections.tsv
datasetops/releases/<version>/datasets.tsv
datasetops/releases/<version>/samples.tsv
datasetops/releases/<version>/assets.tsv
datasetops/releases/<version>/data_access_manifest.tsv
datasetops/releases/<version>/redistribution_evidence.tsv
datasetops/releases/<version>/materialization_plan.json
datasetops/releases/<version>/bundle_verification.json
```

The publication review packet is a curator-facing cover sheet. It summarizes
the required gates, release counts, selected materialized assets, source
watcher counts, materialization plan summary, audit requirements, domain
coverage counts, and artifact paths. It independently checks single-cell and
spatial coverage against the audit requirements and requires a materialization
plan before reporting `ready_for_curator_review`. The packet is generated after
bundle verification and is intended for review; the materialization plan itself
is included in release checksums and the bundle manifest.

The monthly runner also writes an acceptance checklist:

```bash
python scripts/write_public_collection_acceptance_checklist.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --source-strategy /path/to/run/source_strategy.json
```

This checklist is the curator pre-approval gate. It turns the review packet,
audit report, bundle verification, release counts, materialization plan,
redistribution evidence, and data access manifest into explicit automated
checks, while keeping license/source spot checks as required manual items. A
release should not be approved for mirroring unless this checklist is
`ready_for_curator_acceptance` and the manual items have been completed.

After the manual items are complete, record curator acceptance:

```bash
python scripts/record_public_collection_acceptance.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --reviewer curator-name \
  --notes "Completed license review and source spot checks." \
  --completed-manual-item curator_license_review \
  --completed-manual-item source_spot_check
```

This writes `publication_acceptance_decision.json` and `.md`. It requires the
acceptance checklist to be `ready_for_curator_acceptance` and refuses acceptance
unless all currently required manual items are listed as completed.

Check lifecycle state at any point:

```bash
python scripts/audit_public_collection_lifecycle.py \
  /path/to/datasetops/releases/2026.06-public-collection
```

The monthly runner writes the same report to
`datasetops/releases/<version>/publication_lifecycle_audit.json`.

It also writes a publication readiness summary:

```bash
python scripts/verify_public_collection_publication.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --output /path/to/datasetops/releases/2026.06-public-collection/publication_readiness.json
```

This report is the single status ladder for the public release path:
`not_ready -> ready_for_review -> approved -> archived_verified ->
ready_for_deposition -> published`. The monthly builder normally stops at
`ready_for_review`; later curator steps can rerun the verifier with
`--archive-manifest`, `--deposition-metadata`, and `--publication-record`.

After curator acceptance, record the mirroring/publication approval:

```bash
python scripts/approve_public_collection_release.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --reviewer curator-name \
  --notes "Reviewed redistribution evidence, data access manifest, and source licenses."
```

This writes:

```text
publication_approval.json
publication_approval.md
```

Approval requires `publication_review_packet.json` to be
`ready_for_curator_review` and `publication_acceptance_decision.json` to be
`accepted`; it records SHA-256 hashes for the core release artifacts and the
acceptance decision. Treat `publication_approval.json` as the handoff record for
mirroring or archive deposition.

The recommended post-review path is the publication preparation driver:

```bash
python scripts/prepare_public_collection_publication.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --output-dir /path/to/archive_out \
  --reviewer curator-name \
  --notes "Reviewed redistribution evidence, data access manifest, and source licenses." \
  --creator "Anonymous Authors"
```

This single command records approval when reviewer notes are provided, packages
the release archive, verifies the archive, ensures the acceptance checklist and
acceptance decision are present, writes deposition metadata, writes the archived
lifecycle audit outside the release tree, verifies the public archive boundary,
writes publication readiness, and performs a Zenodo dry-run upload plan. It produces
`<version>.publication_prepare_report.json` as the curator handoff summary.

The equivalent lower-level steps are:

Package an approved release for archive deposition:

```bash
python scripts/package_approved_public_collection.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --output-dir /path/to/archive_out
```

This writes `<version>.tar.gz` plus
`<version>.publication_archive_manifest.json`. Packaging requires
`publication_approval.json` with `decision=approved_for_mirroring`; the archive
manifest records the approval hash, tarball hash, file count, byte count, and
per-file hashes.

Verify the archive before upload or after download:

```bash
python scripts/verify_publication_archive.py \
  /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json

python scripts/verify_public_collection_public_archive.py \
  /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json \
  --output /path/to/archive_out/2026.06-public-collection.public_archive_verification.json
```

The first verifier checks tarball integrity against the manifest. The second
opens the tarball as a public consumer would and checks required public members,
materialized/recipe-only counts, `data/` presence for materialized releases,
and absence of raw `local_path` keys or columns.

Write archive deposition metadata for a curator-managed upload target such as
Zenodo, OSF, or object storage:

```bash
python scripts/write_archive_deposition_metadata.py \
  /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json \
  --output /path/to/archive_out/2026.06-public-collection.deposition_metadata.json
```

The deposition metadata requires an approved archive manifest, verifies the
approval and archive hashes, and records a Zenodo-style `metadata` payload. It
does not assign one global dataset license; mixed upstream licenses stay
tracked at dataset/asset level in `data_access_manifest.tsv` and
`redistribution_evidence.tsv`.

After packaging, include the archive manifest in the lifecycle audit:

```bash
python scripts/audit_public_collection_lifecycle.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --archive-manifest /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json \
  --output /path/to/archive_out/2026.06-public-collection.publication_lifecycle_audit.json
```

Write this final archived lifecycle audit outside the release directory. Once
the archive is packaged and verified, changing files inside the release
directory would make the live tree differ from the archived tree.

Before uploading to Zenodo, dry-run the exact archive and metadata payload:

```bash
python scripts/upload_public_collection_zenodo.py \
  /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --output /path/to/archive_out/2026.06-public-collection.zenodo_upload_report.json
```

The upload helper defaults to Zenodo Sandbox and does not perform network I/O
unless `--execute` is present. To create a sandbox draft:

```bash
ZENODO_ACCESS_TOKEN=<sandbox-token> \
python scripts/upload_public_collection_zenodo.py \
  /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --execute \
  --output /path/to/archive_out/2026.06-public-collection.zenodo_upload_report.json
```

For the real public record, use a production Zenodo token and add `--production`.
Only add `--publish` when the curator wants the deposition published
immediately. If `--publish` is used, the helper can also write the publication
record and publication index:

```bash
ZENODO_ACCESS_TOKEN=<production-token> \
python scripts/upload_public_collection_zenodo.py \
  /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --production \
  --execute \
  --publish \
  --publication-record-output /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --publication-index /path/to/archive_out/publication_index.json \
  --output /path/to/archive_out/2026.06-public-collection.zenodo_upload_report.json
```

After the curator-managed upload finishes, register the external publication
evidence:

```bash
python scripts/record_public_collection_deposition.py \
  /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --platform zenodo \
  --landing-url https://zenodo.org/records/<record-id> \
  --doi 10.5281/zenodo.<record-id> \
  --archive-url https://zenodo.org/records/<record-id>/files/2026.06-public-collection.tar.gz \
  --accession <record-id> \
  --output /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --index /path/to/archive_out/publication_index.json
```

The publication record verifies that deposition metadata is
`ready_for_deposition`, rechecks the local archive hash, normalizes the DOI,
and writes a compact publication index for downstream websites, mirrors, or
release notes. This is the machine-readable handoff from "ready to upload" to
"publicly citable".

After a publication record exists, complete the published registry and handoff
artifacts in one step:

```bash
python scripts/complete_public_collection_publication.py \
  --release-dir /path/to/datasetops/releases/2026.06-public-collection \
  --archive-dir /path/to/archive_out \
  --public-registry-dir /path/to/public_registry \
  --handoff-dir /path/to/public_handoff/2026.06-public-collection \
  --publication-record /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --archive-manifest /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json \
  --deposition-metadata /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --archive-verification /path/to/archive_out/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /path/to/archive_out/2026.06-public-collection.public_archive_verification.json \
  --release-delta /path/to/public_registry/2026.06-public-collection.release_delta.json \
  --output /path/to/archive_out/2026.06-public-collection.publication_complete_report.json
```

The complete driver reruns publication readiness with DOI/URL evidence, refreshes
the public registry and portal manifest, rebuilds the handoff package, and runs
the release completion verifier with `--require-published`. The expected final
status is `published`.

The lower-level commands are useful for debugging or rebuilding one artifact at
a time. Rerun the readiness verifier with all evidence paths:

```bash
python scripts/verify_public_collection_publication.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --archive-manifest /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json \
  --deposition-metadata /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --publication-record /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --output /path/to/archive_out/2026.06-public-collection.publication_readiness.json
```

Refresh the public website/API entrypoints:

```bash
python scripts/refresh_public_collection_public_registry.py \
  --publication-record /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --release-dir /path/to/datasetops/releases/2026.06-public-collection \
  --archive-dir /path/to/archive_out \
  --release-delta /path/to/public_registry/2026.06-public-collection.release_delta.json \
  --output-dir /path/to/public_registry
```

The refresh driver writes `public_collection_registry.json`,
`public_collection_operations_dashboard.json`,
`public_collection_portal_manifest.json`, Markdown companions, and
`public_collection_registry_refresh_report.json`. It also runs
`verify_public_collection_public_registry.py` and writes
`public_collection_public_registry_verification.json`. Use it after
curator-managed Zenodo/OSF/Hugging Face/S3 publication or when rebuilding a
public website from archived publication records.

Build the final handoff bundle for websites, mirrors, and supplementary
materials:

```bash
python scripts/finalize_public_collection_handoff.py \
  --release-version 2026.06-public-collection \
  --archive-manifest /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json \
  --publication-readiness /path/to/archive_out/2026.06-public-collection.publication_readiness.json \
  --publication-record /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --deposition-metadata /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --archive-verification /path/to/archive_out/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /path/to/archive_out/2026.06-public-collection.public_archive_verification.json \
  --public-registry-dir /path/to/public_registry \
  --handoff-dir /path/to/public_handoff/2026.06-public-collection \
  --require-published \
  --output /path/to/public_handoff/2026.06-public-collection.handoff_finalize_report.json
```

The finalize driver builds the handoff directory, verifies it, archives it,
verifies the archive, and writes the release completion report in one step.
The handoff manifest includes the publication DOI/landing/archive URLs, release
counts, data body summary, archive reference, and verification statuses so a
website, mirror, or supplement can expose the public collection without parsing
the full release archive.
Use the lower-level commands only when debugging or backfilling an individual
artifact:

```bash
python scripts/build_public_collection_handoff_bundle.py \
  --release-version 2026.06-public-collection \
  --archive-manifest /path/to/archive_out/2026.06-public-collection.publication_archive_manifest.json \
  --publication-readiness /path/to/archive_out/2026.06-public-collection.publication_readiness.json \
  --publication-record /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --deposition-metadata /path/to/archive_out/2026.06-public-collection.deposition_metadata.json \
  --archive-verification /path/to/archive_out/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /path/to/archive_out/2026.06-public-collection.public_archive_verification.json \
  --public-registry-dir /path/to/public_registry \
  --output-dir /path/to/public_handoff/2026.06-public-collection

python scripts/verify_public_collection_handoff_bundle.py \
  /path/to/public_handoff/2026.06-public-collection/public_collection_handoff_manifest.json \
  --output /path/to/public_handoff/2026.06-public-collection/public_collection_handoff_verification.json

python scripts/archive_public_collection_handoff_bundle.py \
  /path/to/public_handoff/2026.06-public-collection \
  /path/to/public_handoff/2026.06-public-collection.handoff.tar.gz \
  --output /path/to/public_handoff/2026.06-public-collection.handoff_archive.json

python scripts/verify_public_collection_handoff_archive.py \
  /path/to/public_handoff/2026.06-public-collection.handoff_archive.json \
  --output /path/to/public_handoff/2026.06-public-collection.handoff_archive_verification.json

python scripts/verify_public_collection_release_completion.py \
  --release-version 2026.06-public-collection \
  --publication-readiness /path/to/archive_out/2026.06-public-collection.publication_readiness.json \
  --archive-verification /path/to/archive_out/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /path/to/archive_out/2026.06-public-collection.public_archive_verification.json \
  --public-registry-verification /path/to/public_registry/public_collection_public_registry_verification.json \
  --handoff-verification /path/to/public_handoff/2026.06-public-collection/public_collection_handoff_verification.json \
  --handoff-archive-verification /path/to/public_handoff/2026.06-public-collection.handoff_archive_verification.json \
  --publication-record /path/to/archive_out/2026.06-public-collection.publication_record.json \
  --require-published \
  --output /path/to/public_handoff/2026.06-public-collection.release_completion.json \
  --output-md /path/to/public_handoff/2026.06-public-collection.release_completion.md
```

The handoff bundle copies small public evidence files and the public registry
directory, records their SHA-256 hashes, and references the large archive tarball
without duplicating it. The verification command confirms that no copied
handoff file changed after packaging and exits non-zero on mismatch. Its summary
also exposes the release-history status and entry count so receivers can verify
the monthly evolution record alongside the current release. The handoff
archive command produces a deterministic portable tarball for receiver download;
its verifier checks the archive SHA-256 and every member hash. The release
completion verifier is the top-level announcement gate: without
`--require-published` it can certify a verified candidate as
`ready_for_publication`; with `--require-published` it also requires a live
publication record with DOI or archive URL before returning `published`. The
finalize driver is the preferred command because it records these handoff and
completion artifacts together.

The lower-level commands are useful for debugging or backfills. Build or refresh
the public discovery registry from all published records:

```bash
python scripts/build_public_collection_registry.py \
  /path/to/archive_out/*.publication_record.json \
  --output-json /path/to/public_registry/public_collection_registry.json \
  --output-md /path/to/public_registry/public_collection_registry.md
```

The registry accepts only `status=published` records. It records release
versions, DOI/landing URLs, archive SHA-256 values, release counts, and the
latest published release. Use it as the stable public entry point for websites,
README files, mirrors, or lightweight API clients.

For monthly release notes, compare the previous and current release directories:

```bash
python scripts/build_public_collection_release_delta.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  /path/to/datasetops/releases/2026.07-public-collection \
  --output-json /path/to/public_registry/2026.07-public-collection.release_delta.json \
  --output-md /path/to/public_registry/2026.07-public-collection.release_delta.md
```

The delta report reads `release_summary.json`, `datasets.jsonl`, `assets.jsonl`,
and `samples.jsonl` when present. It reports count changes, added/removed
datasets and assets, and public governance changes such as license,
redistribution, access policy, release policy, and status transitions. Use the
Markdown file for release notes and the JSON file for website/API updates.
`scripts/run_public_collection_monthly.sh` writes the same artifact
automatically under `public_registry/`; run the explicit command only when
backfilling deltas or comparing arbitrary releases.

For monthly operations, build a publication dashboard across candidate releases
and archive preparation directories:

```bash
python scripts/build_public_collection_operations_dashboard.py \
  --release-dir /path/to/datasetops/releases/2026.06-public-collection \
  --release-dir /path/to/datasetops/releases/2026.07-public-collection \
  --archive-dir /path/to/archive_out \
  --output-json /path/to/public_registry/public_collection_operations_dashboard.json \
  --output-md /path/to/public_registry/public_collection_operations_dashboard.md
```

Verify the release scope and composition before curator review:

```bash
python scripts/build_public_collection_source_coverage.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --source-strategy /path/to/run/source_strategy.json \
  --monthly-summary /path/to/datasetops/logs/2026-06/monthly_run_summary.json \
  --output /path/to/datasetops/releases/2026.06-public-collection/public_collection_source_coverage.json \
  --output-md /path/to/datasetops/releases/2026.06-public-collection/public_collection_source_coverage.md

python scripts/verify_public_collection_scope.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --require-recipe-only \
  --output /path/to/datasetops/releases/2026.06-public-collection/public_collection_scope_verification.json \
  --output-md /path/to/datasetops/releases/2026.06-public-collection/public_collection_scope_verification.md

python scripts/build_public_collection_data_body_manifest.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --output /path/to/datasetops/releases/2026.06-public-collection/public_collection_data_body_manifest.json \
  --output-md /path/to/datasetops/releases/2026.06-public-collection/public_collection_data_body_manifest.md

python scripts/build_public_collection_scale_summary.py \
  /path/to/datasetops/releases/2026.06-public-collection \
  --source-coverage /path/to/datasetops/releases/2026.06-public-collection/public_collection_source_coverage.json \
  --scope-verification /path/to/datasetops/releases/2026.06-public-collection/public_collection_scope_verification.json \
  --data-body-manifest /path/to/datasetops/releases/2026.06-public-collection/public_collection_data_body_manifest.json \
  --release-delta /path/to/public_registry/2026.06-public-collection.release_delta.json \
  --output /path/to/datasetops/releases/2026.06-public-collection/public_collection_scale_summary.json \
  --output-md /path/to/datasetops/releases/2026.06-public-collection/public_collection_scale_summary.md
```

The source coverage report answers where the content came from: it groups
release datasets and assets by watcher/source manifest and provider, showing
which sources contributed single-cell, spatial, materialized, or recipe-only
records. It also promotes monthly discovery diagnostics such as Zenodo candidate
file counts and skip reasons into release-local evidence, so reviewers can tell
whether data-body growth is limited by source scarcity, license filters,
metadata completeness, file-pattern filters, or download budgets. The scope
report is the curator-facing content gate for the public
collection goal: it verifies that single-cell and spatial omics records are both
present, that at least one legally redistributable dataset is materialized by
the release, and that recipe-only records remain reproducible. The data body
manifest is the publication-facing data payload inventory: it verifies packaged
canonical access paths, bundle membership, payload SHA-256 values, and
redistribution evidence for every materialized dataset before curator review.
The scale summary is the publication-facing scale/growth evidence: it records
release size, domain coverage, materialized/recipe-only ratios, payload
file/byte counts, source coverage, discovery/filter diagnostics, and
release-delta growth. The monthly runner writes these reports automatically
before the review packet, and the review packet repeats the discovery diagnostics
for curator triage.
During publication preparation, the public archive verifier also parses
`public_collection_data_body_manifest.json` from the tarball and checks that the
listed materialized payload files are actually present in the archive. This
keeps the DOI/archive package aligned with the release-local data body manifest.
It also requires `public_collection_scale_summary.json` so public scale claims
travel with the archive rather than living only in operations logs.
`prepare_public_collection_publication.py` also writes
`<version>.deposition_instructions.json` and
`<version>.deposition_instructions.md` next to the tarball. These instructions
name the exact archive path and SHA-256, summarize the materialized data body,
and render the dry-run upload, production upload, manual publication-record,
and complete-publication commands. Treat this file as the operator handoff for
the external DOI/archive step.

The dashboard records each release's current publication state, from
`ready_for_review` through `ready_for_deposition`,
`published_pending_handoff`, and `published`, plus the next operator action.
For deposition-ready releases it also surfaces deposition metadata, public
archive verification status, archive byte/hash summary, and data body payload
counts so operators can see what will be externally uploaded without opening
the tarball.
`published_pending_handoff` means an external DOI/archive URL record exists but
`complete_public_collection_publication.py` has not yet refreshed the public
registry and finalized the handoff package. Use the dashboard to track the
monthly publication queue without opening each per-release JSON by hand.

Audit the dashboard for stale operational states:

```bash
python scripts/audit_public_collection_release_states.py \
  /path/to/public_registry/public_collection_operations_dashboard.json \
  --output /path/to/public_registry/public_collection_release_state_audit.json \
  --output-md /path/to/public_registry/public_collection_release_state_audit.md
```

The audit reports releases that have stayed too long in states such as
`ready_for_deposition` or `published_pending_handoff`. The registry refresh
driver writes this audit automatically so CI or a scheduled monthly monitor can
surface stuck releases without parsing every release artifact.

Build a website/API manifest by combining the public registry, operations
dashboard, and release-note deltas:

```bash
python scripts/build_public_collection_portal_manifest.py \
  --registry /path/to/public_registry/public_collection_registry.json \
  --dashboard /path/to/public_registry/public_collection_operations_dashboard.json \
  --release-delta /path/to/public_registry/2026.07-public-collection.release_delta.json \
  --output-json /path/to/public_registry/public_collection_portal_manifest.json \
  --output-md /path/to/public_registry/public_collection_portal_manifest.md
```

The portal manifest is the stable handoff for static websites, README badges,
lightweight APIs, and downstream mirrors. It keeps published releases, candidate
publication states, release-note deltas, DOI/landing URLs, archive checksums,
and source artifact hashes in one place without modifying any verified release
archive.

The scheduled workflow does not push release files back to the repository and
does not publish to external archives. Treat it as the monthly production
candidate builder; archive publication should remain a deliberate curator step
until the source allowlist and license policy are mature.

The spatial h5ad script is for curator-supplied real spatial h5ad files. It
refuses files without `obsm/spatial` and should produce
`spatial_materialized_count: 1` when the supplied file has valid spatial
coordinates and license evidence.

Next:

- Source watchers for 10x, CELLxGENE, HuBMAP, GEO, Zenodo, and SpatialData.
- SpatialData and vendor-output converters.
- Rollback metadata and signed release attestations.
