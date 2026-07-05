# Seed Manifests

Small real-source manifests for the first BioFrame public collection smoke
release.

Inputs:

```text
cellxgene_seed.tsv
geo_spatial_seed.tsv
curated_public_assets_template.tsv
curated_monthly_release_config.example.json
public_collection_2026_06.config.json
public_collection_source_strategy.v1.json
```

CELLxGENE Discover API export:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-export-cellxgene-discover-manifest \
  /private/tmp/cellxgene_discover_seed.tsv \
  --limit-collections 1 \
  --limit-datasets 10

PYTHONPATH=src python -m bioframe.cli datasets-watch-cellxgene \
  /private/tmp/cellxgene_discover_watch \
  --manifest /private/tmp/cellxgene_discover_seed.tsv
```

The export records real H5AD asset URLs and byte sizes from CELLxGENE Discover.
It intentionally leaves rows as recipe-only (`license=unknown`,
`redistributable=false`) until a curator supplies explicit redistribution
evidence.

The same export can run inside the monthly config:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-run-curated-assets-config \
  examples/seed_manifests/curated_monthly_release_config.example.json
```

In that mode, CELLxGENE Discover contributes recipe-only datasets while curated
public assets can contribute materialized data files in the same release.

Zenodo record export:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-export-zenodo-records-manifest \
  /private/tmp/zenodo_records.tsv \
  --record-id 15236812 \
  --include-file-pattern '\.h5ad$' \
  --max-asset-bytes 1000000000
```

This produces a curated asset manifest from Zenodo file metadata, including
download URL, byte size, checksum, DOI/citation evidence, and license id. The
example record is CC-BY-4.0 and contains a real h5ad file, but it is large; keep
download limits explicit before enabling materialization in a monthly run.

Zenodo search discovery:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-search-zenodo-records-manifest \
  /private/tmp/zenodo_search.tsv \
  --query 'h5ad single-cell' \
  --size 25 \
  --sort bestmatch \
  --include-file-pattern '\.h5ad$' \
  --max-asset-bytes 1000000000
```

This is the monthly-scale path: it discovers candidate h5ad files from Zenodo
search results and keeps only rows with redistributable licenses plus complete
file metadata by default. The search result also reports candidate file counts,
skipped file counts, and skip reasons for license, metadata, pattern, URL, and
download-budget filters.

Monthly configs can provide several `zenodo_search` jobs as a list, for example
separate searches for `h5ad single-cell`, `h5ad spatial transcriptomics`, and
`single-cell multiome h5ad`. Each job writes its own manifest and all manifests
are merged by the curated asset release runner.

Candidate triage:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-triage-curated-assets \
  --manifest /private/tmp/zenodo_search.tsv \
  --report /private/tmp/curated_asset_triage.json \
  --max-recommended-bytes 1000000000
```

The report ranks candidates and labels them `materialize`, `recipe_only`, or
`blocked` before large downloads are attempted.

When `triage.apply_policy=true` in a monthly config, the runner writes a
`curated_assets.policy.tsv` manifest. Only selected high/medium-tier top-N rows
remain materializable; the rest are preserved as recipe-only dataset records.

Sources:

```text
CELLxGENE collection:
https://cellxgene.cziscience.com/collections/af893e86-8e9f-41f1-a474-ef05359b1fb7

GEO series:
https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE178361
https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE318562
https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE335275
```

Monthly production configs can also enable `geo_search` jobs. These query NCBI
GEO for bounded single-cell, spatial, or multiome GSE candidates, write a
search TSV of discovered accessions, then feed those accessions through the
same GEO SOFT exporter and watcher used by fixed `geo_series` seeds.

Run:

```bash
bash scripts/run_seed_collection.sh
```

By default the script writes to `/private/tmp/bioframe_seed_collection`.

Materialized seed:

```bash
bash scripts/run_materialized_seed_collection.sh
```

This adds one evidence-backed materialized single-cell dataset:

```text
scanpy_10x_pbmc68k_reduced
```

The script uses the real `10x_pbmc68k_reduced.h5ad` bundled with an installed
Scanpy package, computes its checksum and byte size, and records the public
Scanpy/GitHub source URL plus BSD-3-Clause license evidence. Set
`SCANPY_PBMC68K_H5AD=/path/to/10x_pbmc68k_reduced.h5ad` if the file is not in
the default local virtual environment.

By default the materialized script writes to
`/private/tmp/bioframe_materialized_seed_collection` and should produce a
release summary with:

```text
materialize: 1
recipe_only: 6
```

Config-driven public collection smoke:

```bash
bash scripts/run_public_collection_smoke_config.sh
```

This path is closer to the monthly production runner: it writes a JSON config,
records its source strategy, uses the Scanpy PBMC68k h5ad as a legal
materialized curated asset, exports live CELLxGENE Discover recipe records,
applies triage, writes the release materialization plan, runs
`datasets-run-curated-assets-config`, verifies the release bundle, and writes
the curator review packet plus lifecycle audit. By default it writes to
`/tmp/bioframe_public_collection_smoke`.

Production-style monthly public collection seed:

```bash
bash scripts/run_public_collection_monthly.sh
```

This is the current monthly runner entry point. It writes a config combining:

```text
Zenodo search: redistributable h5ad candidates with checksum and byte metadata
GEO series: sample-level and asset-level recipe metadata from GSE family SOFT
CELLxGENE Discover: bounded recipe-only H5AD metadata
HTAN offline: optional curator-supplied portal/Synapse metadata exports,
including `metadata_dir` folder discovery for layered HTAN downloads
```

The source strategy lives in `public_collection_source_strategy.v1.json`; the
runner copies the exact strategy used for a run to `<work_dir>/source_strategy.json`.
Set `SOURCE_STRATEGY_PATH=/path/to/source_strategy.json` to test future source
policies without editing the shell script. Enable `htan_offline` only when local
HTAN metadata exports are available. Use `metadata_dir` when the export is a
folder of biospecimen/component/file tables; the watcher writes
`htan_metadata_discovery.json` so reviewers can see what was classified. These
records remain recipe-only unless a curator records explicit redistribution
evidence.

The runner applies triage policy, materializes only the selected top-N legal
Zenodo assets within `MAX_DOWNLOAD_BYTES`, keeps the remaining records as
recipe-only entries, promotes the release, and verifies the bundle. By default
it uses the current UTC month, writes to
`/tmp/bioframe_public_collection_<YYYY_MM>`, and creates
`<YYYY.MM>-public-collection`; set
`MATERIALIZE_TOP_N`, `MAX_DOWNLOAD_BYTES`, `CELLXGENE_LIMIT_COLLECTIONS`, or
`CELLXGENE_LIMIT_DATASETS` to scale the run.
The runtime `MAX_DOWNLOAD_BYTES` value also caps triage recommendations, so
oversized legal H5AD assets are recorded as recipe-only rather than selected
and then failing during download.
The default source strategy also requires at least one single-cell omics record
and one spatial omics record in the audited release.

After a config-driven monthly run, inspect:

```text
<work_dir>/monthly_run_summary.json
<work_dir>/materialization_plan.json
<work_dir>/source_strategy.json
<work_dir>/monthly_release_config_run.json
datasetops/logs/<month>/monthly_run_summary.json
datasetops/releases/<version>/publication_review_packet.md
datasetops/releases/<version>/publication_acceptance_checklist.json
datasetops/releases/<version>/publication_lifecycle_audit.json
datasetops/releases/<version>/publication_readiness.json
datasetops/releases/<version>/release_summary.json
datasetops/releases/<version>/materialization_plan.json
datasetops/releases/<version>/materialization_plan.md
datasetops/releases/<version>/reproducibility_recipe.json
datasetops/releases/<version>/reproducibility_recipe.md
datasetops/releases/<version>/collections.tsv
datasetops/releases/<version>/datasets.tsv
datasetops/releases/<version>/samples.tsv
datasetops/releases/<version>/assets.tsv
datasetops/releases/<version>/data_access_manifest.tsv
datasetops/releases/<version>/redistribution_evidence.tsv
datasetops/releases/<version>/public_collection_data_body_manifest.json
datasetops/releases/<version>/public_collection_data_body_manifest.md
datasetops/releases/<version>/public_collection_scale_summary.json
datasetops/releases/<version>/public_collection_scale_summary.md
archive_out/<version>.deposition_instructions.json
archive_out/<version>.deposition_instructions.md
public_registry/<version>.release_delta.json
public_registry/<version>.release_delta.md
public_registry/<version>.monthly_handoff.json
public_registry/<version>.monthly_handoff.md
public_registry/public_collection_release_history.json
public_registry/public_collection_release_history.md
public_registry/public_collection_operations_dashboard.json
public_registry/public_collection_operations_dashboard.md
public_registry/public_collection_portal_manifest.json
public_registry/public_collection_portal_manifest.md
public_registry/public_collection_public_registry_verification.json
```

The monthly run summary describes how the run was produced. The publication
review packet is the curator-facing cover sheet for deciding whether to mirror
or announce a candidate. The release summary describes the contents of the
published collection. The layered tables expose collection, dataset, sample,
and asset records for analysis. The reproducibility recipe records provenance
artifacts, rerun commands, and redacted source inputs. The materialization plan
records which assets were selected for download/materialization, which remained
recipe-only, and why. The data access manifest
lists the packaged canonical entry point for materialized datasets and the
external recipe/source entry point for recipe-only datasets. The redistribution evidence manifest records the
license/source/checksum evidence behind each materialized or recipe-only release
decision.
The scale summary reports release size, domain coverage, materialized/recipe-only
ratios, data-body payload counts, source coverage, Zenodo discovery/filter
diagnostics, and release-delta growth. It keeps seed releases distinct from
large-scale releases until configured scale thresholds are actually met.
The deposition instructions files are generated next to the prepared tarball;
they record the archive path, SHA-256, materialized data-body summary, and the
commands for dry-run upload, production upload, manual DOI/URL recording, and
final publication completion.
The monthly handoff files collect the run/release/public-registry gate statuses,
data-body summary, artifact hashes, missing artifacts, and next operator action
in one place for curator review.
The release history files combine candidate and published releases into one
growth timeline for month-over-month monitoring and public project pages.
The monthly release delta is written automatically. When
`PUBLIC_COLLECTION_PREVIOUS_RELEASE_DIR` points at the last published release,
it compares dataset, asset, count, and governance changes; otherwise it records
`first_release` so downstream release-note jobs still have a stable artifact.
The source coverage report groups release records by watcher/source manifest
and provider, making it clear which content came from CELLxGENE, GEO, HTAN, or
Zenodo-style materialization candidates.
The scope verification report checks the collection content goal directly:
single-cell and spatial omics records must both be represented, at least one
dataset must be materialized by default, and materialized datasets need packaged
access plus redistribution evidence.
The monthly runner also writes the operations dashboard and portal manifest for
the candidate release, so public preview pages can render the release queue and
release notes before DOI publication. The dashboard uses
`published_pending_handoff` when a DOI/archive URL exists but the final complete
driver has not yet refreshed registry and handoff evidence. The release state
audit reports stale states such as a release waiting too long for DOI upload or
handoff finalization. The public registry verification report checks that the
portal manifest, dashboard, release history, release notes, and referenced
hashes are internally consistent.

After curator review, record the decision:

```bash
python scripts/audit_public_collection_lifecycle.py \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection

python scripts/record_public_collection_acceptance.py \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --reviewer curator-name \
  --notes "Completed license review and source spot checks." \
  --completed-manual-item curator_license_review \
  --completed-manual-item source_spot_check

python scripts/approve_public_collection_release.py \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --reviewer curator-name \
  --notes "Reviewed data access and redistribution evidence."

python scripts/prepare_public_collection_publication.py \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --output-dir /private/tmp/bioframe_public_collection_2026_06/archive \
  --creator "Anonymous Authors"
```

The preparation driver writes the archive, archive verification, public archive
boundary verification, deposition metadata, archived lifecycle audit,
acceptance evidence, publication readiness, Zenodo dry-run report, and
`<version>.publication_prepare_report.json`.
Registry refresh and the operations dashboard surface the deposition metadata,
public archive verification status, archive byte/hash summary, and data body
payload counts for each deposition-ready release.

The lower-level commands are:

```bash
python scripts/package_approved_public_collection.py \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --output-dir /private/tmp/bioframe_public_collection_2026_06/archive

python scripts/verify_publication_archive.py \
  /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_manifest.json

python scripts/write_archive_deposition_metadata.py \
  /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_manifest.json \
  --output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json

python scripts/audit_public_collection_lifecycle.py \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --archive-manifest /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_manifest.json \
  --output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_lifecycle_audit.json

python scripts/upload_public_collection_zenodo.py \
  /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json \
  --output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.zenodo_upload_report.json

ZENODO_ACCESS_TOKEN=<production-token> \
python scripts/upload_public_collection_zenodo.py \
  /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json \
  --production \
  --execute \
  --publish \
  --publication-record-output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_record.json \
  --publication-index /private/tmp/bioframe_public_collection_2026_06/archive/publication_index.json \
  --output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.zenodo_upload_report.json

python scripts/record_public_collection_deposition.py \
  /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json \
  --platform zenodo \
  --landing-url https://zenodo.org/records/<record-id> \
  --doi 10.5281/zenodo.<record-id> \
  --archive-url https://zenodo.org/records/<record-id>/files/2026.06-public-collection.tar.gz \
  --accession <record-id> \
  --output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_record.json \
  --index /private/tmp/bioframe_public_collection_2026_06/archive/publication_index.json

python scripts/build_public_collection_release_delta.py \
  /private/tmp/bioframe_public_collection_2026_05/datasetops/releases/2026.05-public-collection \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --output-json /private/tmp/bioframe_public_collection_2026_06/public_registry/2026.06-public-collection.release_delta.json \
  --output-md /private/tmp/bioframe_public_collection_2026_06/public_registry/2026.06-public-collection.release_delta.md

python scripts/complete_public_collection_publication.py \
  --release-dir /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --archive-dir /private/tmp/bioframe_public_collection_2026_06/archive \
  --public-registry-dir /private/tmp/bioframe_public_collection_2026_06/public_registry \
  --handoff-dir /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection \
  --publication-record /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_record.json \
  --archive-manifest /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_manifest.json \
  --deposition-metadata /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json \
  --archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.public_archive_verification.json \
  --release-delta /private/tmp/bioframe_public_collection_2026_06/public_registry/2026.06-public-collection.release_delta.json \
  --output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_complete_report.json
```

The complete command is the preferred post-publication path: it reruns
publication readiness with DOI/URL evidence, refreshes the public registry,
builds the handoff archive, verifies it, and writes release completion evidence.
The lower-level commands below are useful when debugging one artifact at a time:

```bash
python scripts/verify_public_collection_publication.py \
  /private/tmp/bioframe_public_collection_2026_06/datasetops/releases/2026.06-public-collection \
  --archive-manifest /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_manifest.json \
  --deposition-metadata /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json \
  --publication-record /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_record.json \
  --output /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_readiness.json

python scripts/finalize_public_collection_handoff.py \
  --release-version 2026.06-public-collection \
  --archive-manifest /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_manifest.json \
  --publication-readiness /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_readiness.json \
  --publication-record /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_record.json \
  --deposition-metadata /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json \
  --archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.public_archive_verification.json \
  --public-registry-dir /private/tmp/bioframe_public_collection_2026_06/public_registry \
  --handoff-dir /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection \
  --require-published \
  --output /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.handoff_finalize_report.json

python scripts/build_public_collection_handoff_bundle.py \
  --release-version 2026.06-public-collection \
  --archive-manifest /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_manifest.json \
  --publication-readiness /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_readiness.json \
  --publication-record /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_record.json \
  --deposition-metadata /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.deposition_metadata.json \
  --archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.public_archive_verification.json \
  --public-registry-dir /private/tmp/bioframe_public_collection_2026_06/public_registry \
  --output-dir /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection

python scripts/verify_public_collection_handoff_bundle.py \
  /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection/public_collection_handoff_manifest.json \
  --output /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection/public_collection_handoff_verification.json

python scripts/archive_public_collection_handoff_bundle.py \
  /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection \
  /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.handoff.tar.gz \
  --output /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.handoff_archive.json

python scripts/verify_public_collection_handoff_archive.py \
  /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.handoff_archive.json \
  --output /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.handoff_archive_verification.json

python scripts/verify_public_collection_release_completion.py \
  --release-version 2026.06-public-collection \
  --publication-readiness /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_readiness.json \
  --archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_archive_verification.json \
  --public-archive-verification /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.public_archive_verification.json \
  --public-registry-verification /private/tmp/bioframe_public_collection_2026_06/public_registry/public_collection_public_registry_verification.json \
  --handoff-verification /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection/public_collection_handoff_verification.json \
  --handoff-archive-verification /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.handoff_archive_verification.json \
  --publication-record /private/tmp/bioframe_public_collection_2026_06/archive/2026.06-public-collection.publication_record.json \
  --require-published \
  --output /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.release_completion.json \
  --output-md /private/tmp/bioframe_public_collection_2026_06/public_handoff/2026.06-public-collection.release_completion.md
```

Keep this final archived lifecycle audit outside the release directory so the
already-packaged release tree stays identical to the verified archive.
The publication record should be written only after the external archive page
and DOI/URL are live.
The release delta command is optional for the first public release, but should
run for every later monthly update so public release notes can explain dataset,
asset, count, and governance changes without manual spreadsheet comparison.
The portal manifest is the public website/API handoff: it combines published
release records, candidate publication status, release-note deltas, and hashes
of the public registry inputs without changing the verified release archive.
The refresh driver is the preferred post-publication command because it rebuilds
the public registry, operations dashboard, portal manifest, and refresh report
together from the same inputs. It also writes
`public_collection_public_registry_verification.json` so the public website/API
handoff has a machine-checkable integrity report.
The handoff bundle is the final small evidence package for public websites,
mirrors, and supplementary materials. It references the large archive tarball by
path/SHA-256 instead of copying it and carries the release-history status and
entry count. The handoff verification command is the receiver-side integrity
check for this final package. The handoff archive is a
deterministic portable tarball for download, and its verifier checks every
member hash. The release completion verifier is the final announcement gate:
run it without `--require-published` for a pre-publication candidate, and with
`--require-published` only after the DOI or external archive URL is live. The
finalize command writes the handoff archive verification and release completion
reports together so public websites and mirrors consume a single handoff set.
The final handoff manifest also carries the DOI/landing/archive URLs, release
counts, data body summary, archive reference, and verification statuses for
website or supplementary-material integration.

Spatial h5ad seed:

```bash
SPATIAL_H5AD=/path/to/spatial.h5ad \
SPATIAL_DATASET_ID=my_spatial_dataset \
SPATIAL_TITLE="My spatial h5ad dataset" \
SPATIAL_LICENSE=CC-BY-4.0 \
SPATIAL_LICENSE_URL=https://creativecommons.org/licenses/by/4.0/ \
bash scripts/run_spatial_h5ad_seed_collection.sh
```

This path is for a real spatial h5ad supplied by a curator or monthly
acquisition job. The script refuses files that do not contain `obsm/spatial`.
Successful releases should report:

```text
materialize: 1
spatial_materialized_count: 1
```

Additional metadata can be supplied with environment variables such as
`SPATIAL_SOURCE_URL`, `SPATIAL_LANDING_PAGE`, `SPATIAL_DOWNLOAD_PAGE`,
`SPATIAL_CITATION`, `SPATIAL_PUBLICATION_DOI`, `SPATIAL_ORGANISM`,
`SPATIAL_TISSUE`, `SPATIAL_DISEASE`, `SPATIAL_PLATFORM`, and `SPATIAL_ASSAY`.

Curated public assets:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-curated-assets \
  /private/tmp/bioframe_curated_assets_watcher \
  --manifest examples/seed_manifests/curated_public_assets_template.tsv
```

Use this template for monthly evidence-backed additions where a curator has
already verified license, redistribution status, source URL or local staging
path, checksum, byte size, and sample metadata.

Before using a filled manifest in a monthly release, run the preflight or use
the one-command curated release path:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-enrich-curated-assets \
  curated_public_assets.raw.tsv \
  curated_public_assets.tsv

PYTHONPATH=src python -m bioframe.cli datasets-enrich-curated-assets \
  curated_public_assets.remote.tsv \
  curated_public_assets.tsv \
  --download-sources \
  --download-dir /private/tmp/bioframe_curated_downloads \
  --max-download-bytes 5000000000

PYTHONPATH=src python -m bioframe.cli datasets-audit-curated-assets \
  --manifest curated_public_assets.tsv \
  --report /private/tmp/bioframe_curated_assets_preflight.json

PYTHONPATH=src python -m bioframe.cli datasets-run-curated-assets-monthly-release \
  /private/tmp/bioframe_curated_datasetops \
  --month 2026-06 \
  --version 2026.06-curated \
  --manifest curated_public_assets.tsv \
  --min-materialized 1

PYTHONPATH=src python -m bioframe.cli datasets-run-curated-assets-config \
  examples/seed_manifests/curated_monthly_release_config.example.json
```

The checked-in template intentionally contains placeholder values and missing
checksum fields; it should fail this preflight until replaced with real
metadata.
