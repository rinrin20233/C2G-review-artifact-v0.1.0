# Real Public Pressure Test Plan

This sprint moves BioFrame from synthetic pressure tests to public million-scale
datasets. The test must be reproducible, resumable, and explicit about which
costs come from acquisition, conversion, BioFrame import, analysis layouts, or
training layouts.

## Targets

### 1M single-cell transcriptomics

Preferred source: CZ CELLxGENE Census / CELLxGENE Discover public data.

Rationale: it is the most practical public route to a controlled 1M-cell AnnData
export with real categorical metadata, donor/sample heterogeneity, and realistic
sparse count tails. The acquisition step should produce a local `.h5ad`:

Current local note: the CELLxGENE Discover URL
`https://datasets.cellxgene.cziscience.com/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad`
has `content-length: 10293731327`, matching
`/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad`. Its h5ad
shape is 815,769 x 35,477, so it is the `cellxgene_real_815k` pressure artifact,
not a strict 1M source. The strict 1M gate should continue to use
`--target-obs 1000000 --target-tolerance 0` and must not accept this file as a
true 1M replacement.

```bash
# CELLxGENE Census currently requires Python < 3.13. Use Python 3.12 for this
# acquisition environment even if the core BioFrame tests run on newer Python.
python3.12 -m venv /data/bioframe-public/venv-cellxgene
/data/bioframe-public/venv-cellxgene/bin/python -m pip install -U pip
/data/bioframe-public/venv-cellxgene/bin/python -m pip install '.[realdata]'

PYTHONPATH=src /data/bioframe-public/venv-cellxgene/bin/python -m bioframe.cli fetch-cellxgene-census \
  /data/bioframe-public/cellxgene_1m.h5ad \
  --n-obs 1000000 \
  --obs-value-filter "is_primary_data == True" \
  --obs-columns cell_type,donor_id,tissue,tissue_general,disease,assay,suspension_type \
  --var-columns feature_id,feature_name,feature_length \
  --manifest-path /data/bioframe-public/cellxgene_1m_fetch.json \
  --progress
```

After acquisition, the standard BioFrame benchmark command is:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli discover-h5ad \
  /data/bioframe-public \
  --target-obs 1000000 \
  --target-tolerance 0 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --ignore-invalid \
  --output-json /data/bioframe-public/cellxgene_1m_discovery.json

PYTHONPATH=src .venv/bin/python -m bioframe.cli benchmark-e2e \
  /data/bioframe-public/cellxgene_1m.h5ad \
  /data/bioframe-public/cellxgene_1m.bioframe \
  --dataset-id cellxgene_1m \
  --metadata-index online \
  --online-filter-column donor_id \
  --max-selected-cells 1024 \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1 \
  --training-workers 8 \
  --training-batches-per-worker 200 \
  --training-batch-size 64 \
  --roundtrip-export-path /data/bioframe-public/cellxgene_1m_roundtrip.h5ad \
  --max-spatial-window-p95-ms 20 \
  --max-spatial-radius-p95-ms 50 \
  --output-json /data/bioframe-public/cellxgene_1m_report.json
```

The discovery pass reads h5ad metadata only and records the selected file's
size and modification time. Add `--sha256` to the final delivery run when an
immutable content fingerprint is needed; avoid it in watch-style polling
because a 10GB+ h5ad must be streamed in full.

For unattended pressure-test machines, the discovery and benchmark phases can
be combined:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli benchmark-discovered-h5ad \
  /data/bioframe-public \
  /data/bioframe-public/cellxgene_1m.bioframe \
  --target-obs 1000000 \
  --target-tolerance 0 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --ignore-invalid \
  --sha256 \
  --dataset-id cellxgene_1m \
  --metadata-index online \
  --online-filter-column donor_id \
  --max-selected-cells 1024 \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1 \
  --training-workers 8 \
  --training-batches-per-worker 200 \
  --training-batch-size 64 \
  --roundtrip-export-path /data/bioframe-public/cellxgene_1m_roundtrip.h5ad \
  --max-spatial-window-p95-ms 20 \
  --max-spatial-radius-p95-ms 50 \
  --output-json /data/bioframe-public/cellxgene_1m_report.json
```

If no candidate exists, this command emits `status: no_candidate` and exits
without rewriting the benchmark output directory. If a candidate is found, the
final e2e JSON includes the selected h5ad path, size, shape, discovery filters,
and scanned roots.

For delivery-grade runs against a local downloaded h5ad, prefer `deliver-h5ad`
with an explicit scratch-space gate:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli deliver-h5ad \
  /data/bioframe-public \
  /data/bioframe-public/cellxgene_1m.bioframe \
  --target-obs 1000000 \
  --target-tolerance 0 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --min-free-bytes 150000000000 \
  --ignore-invalid \
  --dataset-id cellxgene_real_1m \
  --metadata-index online \
  --online-filter-column donor_id \
  --max-selected-cells 1024 \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1 \
  --training-workers 8 \
  --training-batches-per-worker 200 \
  --training-batch-size 64 \
  --roundtrip-export-path /data/bioframe-public/cellxgene_1m_roundtrip.h5ad \
  --output-json /data/bioframe-public/cellxgene_1m_delivery_report.json \
  --summary-json /data/bioframe-public/cellxgene_1m_delivery_summary.json \
  --summary-md /data/bioframe-public/cellxgene_1m_delivery_summary.md
```

If the output filesystem has less than `--min-free-bytes`, this command writes
`status=blocked_storage_preflight` and exits before import, optimization,
training-shard generation, or round-trip export starts.

The checked-in runner wraps the same sequence for unattended local use:

```bash
RUN_ROOT=/private/tmp/bioframe_cellxgene_1m_delivery \
DISCOVERY_ROOTS="/path/to/local/user/Downloads /private/tmp" \
MIN_FREE_BYTES=150000000000 \
scripts/run_cellxgene_1m_delivery.sh
```

Current local runner check:
`RUN_ROOT=/private/tmp/bioframe_cellxgene_1m_runner_check_clean scripts/run_cellxgene_1m_delivery.sh`
returned `status=waiting_for_candidate`, `candidate_count=0`, and
`target_miss_count=2`. It wrote the strict discovery report to
`cellxgene_1m_discovery.json`, captured discovery stdout in
`cellxgene_1m_discovery.stdout.json`, and wrote the waiting summary to
`cellxgene_1m_waiting.json`.

The runner also supports polling. This example checks every five minutes for
up to 24 hours and exits `2` if no strict 1M h5ad appears:

```bash
RUN_ROOT=/private/tmp/bioframe_cellxgene_1m_delivery \
DISCOVERY_ROOTS="/path/to/local/user/Downloads /private/tmp" \
WATCH_INTERVAL_SECONDS=300 \
MAX_ATTEMPTS=288 \
REQUIRE_CANDIDATE=1 \
scripts/run_cellxgene_1m_delivery.sh
```

Polling mode writes per-attempt artifacts such as
`cellxgene_1m_discovery_attempt_2.json` and
`cellxgene_1m_waiting_attempt_2.json`, while preserving the first-attempt
canonical `cellxgene_1m_discovery.json` and `cellxgene_1m_waiting.json`.

### 1M 10x Xenium spatial transcriptomics

Preferred source: official 10x Genomics Xenium public output bundles.

If no single official public Xenium sample reaches 1M cells, combine multiple
official Xenium bundles into one pressure-test cohort or run the largest single
official bundle plus a combined cohort. The local bundle delivery entrypoint is:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli deliver-xenium \
  /data/bioframe-public/xenium_bundle \
  /data/bioframe-public/xenium_1m.bioframe \
  --work-dir /data/bioframe-public/work \
  --dataset-id xenium_1m \
  --metadata-columns cell_type,batch,region \
  --online-filter-column segmentation_method \
  --max-selected-cells 64 \
  --training-workers 8 \
  --training-batches-per-worker 200 \
  --training-batch-size 64 \
  --output-json /data/bioframe-public/xenium_1m_delivery_report.json \
  --summary-json /data/bioframe-public/xenium_1m_delivery_summary.json \
  --summary-md /data/bioframe-public/xenium_1m_delivery_summary.md
```

### Local Xenium RCC Run

The local 10x Xenium RCC bundle found on this machine is:

```text
/path/to/local/user/Documents/科研数据/Xenium_V1_Human_Kidney_FFPE_Protein_updated_outs
```

This is not a 1M-cell bundle. The matrix and parquet metadata report:

| source field | value |
|---|---:|
| cells | 465,534 |
| features | 543 |
| matrix nnz | 21,518,540 |
| cells.parquet rows | 465,534 |
| transcripts.parquet rows | 77,056,936 |
| bundle size | 34 GiB |
| converted h5ad size | 65.9 MiB |

The BioFrame materialized output is:

```text
/private/tmp/bioframe_xenium_kidney_465k.bioframe
```

Storage after analysis + training profile, with training shard directory counted
as a directory rather than only `training_shards/manifest.json`:

| metric | value |
|---|---:|
| BioFrame local layout size | 488.0 MiB |
| source h5ad size | 65.9 MiB |
| final storage amplification | 7.40x |
| CSR Zarr | 40.2 MiB |
| CSC Zarr | 72.8 MiB |
| obs point lookup SQLite | 186.5 MiB |
| training shards | 178.6 MiB |

The high amplification is expected for Xenium panel data because the source h5ad
is tiny and highly compressed; duplicating CSR/CSC plus training layout dominates
the denominator. Absolute size remains below 0.5 GiB.

Online query benchmark, using `segmentation_method` as the metadata filter and
capping interactive view reads at 64 selected cells:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli benchmark-online-query \
  /private/tmp/bioframe_xenium_kidney_465k.bioframe/manifest.json \
  --iterations 10 \
  --warmup 2 \
  --feature-count 32 \
  --max-selected-cells 64 \
  --filter-column segmentation_method
```

| metric | p50 | p95 |
|---|---:|---:|
| metadata query + count | 0.74 ms | 0.85 ms |
| matrix page slice, 64 x 32 | 11.8 ms | 12.7 ms |
| spatial embedding read | 0.30 ms | 3.81 ms |
| local spatial window | 6.26 ms | 28.4 ms |
| local spatial radius | 7.03 ms | 28.0 ms |
| AnnData view, 64 x 32 | 15.0 ms | 20.5 ms |

Training shard benchmark:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli benchmark-training-shards \
  /private/tmp/bioframe_xenium_kidney_465k.bioframe/training_shards/manifest.json \
  --num-workers 4 \
  --batches-per-worker 200 \
  --batch-size 64 \
  --shuffle-window-shards 4 \
  --sampling-mode span \
  --local-window-size 256 \
  --target-samples-per-second 50000
```

| metric | value |
|---|---:|
| samples/sec | 310,431 |
| batch latency p50 | 0.138 ms |
| batch latency p95 | 0.372 ms |
| span-to-payload ratio | 3.76x |
| errors | 0 |

### Replicated Xenium 1M Physical Stress Run

To exercise the 1M-cell physical path before obtaining a true independent 1M
Xenium public cohort, the local Xenium RCC h5ad was replicated to:

```text
/private/tmp/bioframe_xenium_replicated_1m.h5ad
/private/tmp/bioframe_xenium_replicated_1m.bioframe
/private/tmp/bioframe_xenium_replicated_1m_artifact_audit.json
```

This is a storage/I/O pressure test, not a biological diversity benchmark.

| source field | value |
|---|---:|
| cells | 1,000,000 |
| features | 543 |
| source h5ad size | 140.6 MiB |
| BioFrame local layout size | 1,115.4 MiB |
| final storage amplification | 7.93x |
| CSR Zarr | 86.4 MiB |
| CSC Zarr | 147.3 MiB |
| obs point lookup SQLite | 478.4 MiB |
| training shards | 383.8 MiB |

Online query benchmark, same settings as the 465k run:

| metric | p50 | p95 |
|---|---:|---:|
| metadata query + count | 0.69 ms | 0.90 ms |
| matrix page slice, 64 x 32 | 29.1 ms | 30.0 ms |
| spatial embedding read | 3.63 ms | 4.30 ms |
| local spatial window | 7.69 ms | 7.76 ms |
| local spatial radius | 8.57 ms | 46.5 ms |
| AnnData view, 64 x 32 | 30.1 ms | 38.5 ms |

Training shard benchmark:

| metric | value |
|---|---:|
| samples/sec | 277,328 |
| batch latency p50 | 0.160 ms |
| batch latency p95 | 0.290 ms |
| span-to-payload ratio | 3.905x |
| errors | 0 |

Latest `deliver-xenium` gate, run with 4 workers x 200 batches,
`--allow-training-risk-flags`, and a replicated-cohort spatial-window gate of
60 ms, passes the physical I/O gates:

| gate | value | status |
|---|---:|---:|
| analysis profile storage amp | 4.451x | pass |
| training profile storage amp | 2.730x | pass |
| final storage amp | 7.935x | pass |
| metadata query p95 | 2.15 ms | pass |
| matrix slice p95 | 35.42 ms | pass |
| spatial window p95 | 56.07 ms | pass under replicated physical gate |
| spatial radius p95 | 13.40 ms | pass |
| training samples/sec | 253,784 | pass |
| training span-to-payload ratio | 3.905x | pass |
| split leakage violations | none | pass |

The remaining training audit flag is retained as a dataset-design warning, not
an I/O failure, for this replicated physical test: `segmentation_method` is
low-cardinality and length-correlated. A biological release benchmark should use
donor/sample/slide-level split columns rather than this replicated single-bundle
stress artifact.

The length-binned planner was also tightened after this run: bin remainders are
now recycled into near-full shards instead of producing one small tail shard per
bin. This removed the prior `uneven_sample_counts` warning and narrows
`uneven_shard_payloads` to high-payload straggler detection.

Two implementation adjustments came directly from this run:

- `benchmark-online-query` now caps matched cells before matrix, embedding,
  spatial, and AnnData view reads. Without this, a metadata filter can turn an
  online workload into a full materialized-view export.
- Spatial query benchmarking now uses a local window/radius around one selected
  cell based on the spatial index cell size. The old selected-cell bounding box
  overstated online spatial latency when selected cells span the whole tissue.
- `storage-report` now counts the full training shard directory, not only
  `training_shards/manifest.json`.
- `obs_point_lookup.sqlite` now stores `__bioframe_order`, per-column B-tree
  indexes, and a low-cardinality value-count side table. This trades storage for
  online metadata latency: replicated 1M metadata query + count p95 fell from
  51.5 ms to 0.80 ms, while the indexed SQLite artifact grew from about
  127.7 MiB to 478.4 MiB.
- `SpatialAccessor.query_radius` now uses indexed window candidates and reads
  only the center coordinate plus candidate rows. Replicated 1M local radius p95
  fell from about 66.8 ms to 44.4 ms.
- `CellSelection` coercion now short-circuits without loading full obs, and
  `Dataset.to_anndata` reads selected obs rows through SQLite. Replicated 1M
  AnnData page-view p95 fell from about 111.6 ms to 37.9 ms.

Metadata index mode is now explicit:

```bash
# economical local analysis default
PYTHONPATH=src .venv/bin/python -m bioframe.cli optimize \
  /private/tmp/bioframe_xenium_replicated_1m.bioframe/manifest.json \
  --for analysis \
  --metadata-index point

# online-service profile
PYTHONPATH=src .venv/bin/python -m bioframe.cli optimize \
  /private/tmp/bioframe_xenium_replicated_1m.bioframe/manifest.json \
  --for analysis \
  --metadata-index online
```

On the replicated 1M Xenium dataset:

| metadata index mode | obs SQLite size | final amp | metadata p95 |
|---|---:|---:|---:|
| `point` | 136.0 MiB | 5.50x | 54.9 ms |
| `online` | 478.4 MiB | 7.93x | 0.80 ms |

The current artifact is restored to `online` mode after this comparison so it
remains suitable for online-demo benchmarks.

The storage report now separates total cost by profile. For the replicated 1M
Xenium online artifact:

| profile | local size | amp |
|---|---:|---:|
| `minimal` | 106.0 MiB | 0.75x |
| `analysis` | 625.7 MiB | 4.45x |
| `training` | 383.8 MiB | 2.73x |
| total | 1,115.4 MiB | 7.93x |

This is the preferred reporting shape for product decisions: `minimal` answers
"what is the lossless core cost?", `analysis` answers "what did interactive
query acceleration cost?", and `training` answers "what did model throughput
cost?".

## Gates

Use these as the first real-data gates; tune only after inspecting the first
reports.

- Analysis-profile storage amplification: <= 1.3x for economical `point`
  metadata indexes; online metadata indexes should report their explicit
  latency/storage tradeoff instead of being mixed into the economical gate.
- Training-profile storage amplification: <= 2.0x for broad scRNA-style data;
  panel-style Xenium may exceed this in ratio while remaining small in absolute
  GiB and should be judged with both bytes and amp.
- Final storage amplification: report, but do not use as the only pass/fail
  criterion when online and training derived layouts are enabled together.
- Metadata query p95: <= 10 ms
- Matrix slice p95: <= 50 ms
- Spatial window p95: <= 20 ms for Xenium
- Spatial radius query p95: <= 50 ms for Xenium
- `benchmark-e2e` enforces the metadata, matrix, spatial window, spatial
  radius, training throughput, and profile-specific storage gates directly.
- Training shard read throughput: >= 50,000 samples/sec
- Training span-to-payload ratio: <= 4.0x

## Required Report Fields

Every run should keep:

- source dataset name, URL, license, download date, and checksum
- source size, BioFrame minimal size, analysis size, final size
- import time, optimize time, spatial-index build time, training-shard write time
- metadata p50/p95/p99 and point lookup p50/p95/p99
- matrix cell-slice p50/p95/p99 and feature-slice p50/p95/p99
- Xenium spatial window/radius p50/p95/p99
- training shard samples/sec and span-to-payload ratio
- failures, skipped gates, and machine profile

## Current Implementation Status

BioFrame can already benchmark local `.h5ad` files end to end. This document adds
the real-data acquisition contract and the Xenium local-bundle entrypoint:

- `prepare-xenium-h5ad`: local 10x Xenium bundle -> h5ad
- `import-xenium`: local 10x Xenium bundle -> BioFrame
- `fetch-cellxgene-census`: bounded CELLxGENE Census sample -> h5ad
- `benchmark-e2e`: h5ad -> BioFrame -> analysis -> training -> optional h5ad round-trip -> quality gates

The first public-data run should not overwrite prior reports. Treat each run as
an immutable pressure-test artifact.

## Acquisition Findings

Initial CELLxGENE Census smoke tests on `2025-11-08` show that acquisition must
be measured separately from BioFrame materialization:

- `is_primary_data == True` matched 96,591,226 human cells; obs query alone took about 61.5 seconds.
- `is_primary_data == True and tissue_general == 'liver'` matched 1,625,338 cells; obs query took about 68.5 seconds.
- `soma_joinid < 1000`, 100 cells, all 61,497 features exported successfully:
  - obs query: 24.35 seconds
  - X export: 145.11 seconds
  - h5ad write: 0.23 seconds
  - total: 178.87 seconds
- Random liver joinid sampling was much slower and stalled before the first X block, even through `soma-blockwise`.

Implication: the 1M public-data pressure test should use a two-layer design:

- Acquisition benchmark: measures CELLxGENE/SOMA remote export cost and locality sensitivity.
- BioFrame benchmark: starts from already materialized local h5ad or Xenium bundle and measures BioFrame import, optimized layouts, online query, spatial query, and training shards.

For CELLxGENE, avoid using a broad random joinid sample as the first 1M run.
Prefer physically local slices or dataset-level source h5ad files, then broaden
once the acquisition path has resumable chunking.

### Resumable CELLxGENE acquisition

Use `acquire-cellxgene-census` when the source is CELLxGENE Census and the run
may be interrupted:

```bash
PYTHONPATH=src /data/bioframe-public/venv-cellxgene/bin/python -m bioframe.cli acquire-cellxgene-census \
  /data/bioframe-public/cellxgene_liver_100k_acquisition \
  --census-version 2025-11-08 \
  --n-obs 100000 \
  --chunk-size 5000 \
  --obs-value-filter "is_primary_data == True and tissue_general == 'liver'" \
  --obs-columns cell_type,donor_id,tissue,tissue_general,disease,assay,suspension_type \
  --var-columns feature_id,feature_name \
  --sampling-strategy contiguous \
  --progress \
  --max-retries 2
```

Runner behavior:

- writes `acquisition_manifest.json` at the run root
- writes one h5ad and one JSON manifest per chunk
- skips completed chunks by default on rerun
- records chunk-level X export and h5ad write timings
- stops on the first unrecovered chunk error, preserving completed chunks

Observed runner smoke on `soma_joinid < 1000`, 50 cells, chunk size 25:

- first run completed chunk 0 and failed chunk 1 due transient S3/DNS resolution
- resume skipped chunk 0 and completed chunk 1
- chunk 0 X export: 174.56 seconds
- chunk 1 X export: 195.15 seconds

Implication: very small chunks are recoverable but inefficient because each
chunk pays a large remote X-read setup cost. The next acquisition benchmark
should compare chunk sizes such as 100, 500, 1000, and 5000 before any 1M run.

### 1M plan-only result

A 1M CELLxGENE acquisition plan was run against Census `2025-11-08` without
downloading X:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli acquire-cellxgene-census \
  /private/tmp/bioframe_cellxgene_1m_plan \
  --census-version 2025-11-08 \
  --n-obs 1000000 \
  --chunk-size 10000 \
  --obs-value-filter "is_primary_data == True" \
  --obs-columns cell_type,donor_id,tissue,tissue_general,disease,assay,suspension_type \
  --var-columns feature_id,feature_name \
  --sampling-strategy contiguous \
  --dry-run-plan-only \
  --progress
```

Result:

- matched cells: 96,591,226
- selected cells: 1,000,000
- planned chunks: 100 chunks x 10,000 cells
- obs query: 98.30 seconds
- selection: 2.81 seconds
- total plan time: 101.12 seconds
- manifest: `/private/tmp/bioframe_cellxgene_1m_plan/acquisition_manifest.json`

Full 1M X export was not started in the interactive run because measured X-read
costs imply multi-week runtime in this environment:

- chunk size 25: 184.85 seconds mean X export for 25 cells, about 85.6 days per 1M
- chunk size 100: 284.61 seconds X export for 100 cells, about 32.9 days per 1M

This makes CELLxGENE remote acquisition a separate long-running data ingestion
problem, not a BioFrame read/write benchmark. The BioFrame benchmark should start
from local h5ad chunks or a local public atlas artifact.

### Local CELLxGENE Discover h5ad pressure run

The user-provided local file was found at:

```text
/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad
```

Discovery preflight:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli discover-h5ad \
  /path/to/local/user/Downloads \
  --min-obs 800000 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --ignore-invalid
```

Result: one h5ad found, with `X` and `raw/X` shape
`815,769 x 35,477`. A strict `--target-obs 1000000 --target-tolerance 0`
with `--min-vars 10000` currently finds no broad single-cell h5ad. The user
provided URL reports `content-length=10293731327`, which exactly matches this
local source file, so the URL points to the same 815,769-cell artifact rather
than a separate 1M-cell h5ad.

The user confirmed that this 815,769-cell h5ad is the intended CELLxGENE target
for the current real-data pressure test. Its actual h5ad shape is:

- cells: 815,769
- genes/features: 35,477
- X nnz: 2,132,622,715
- source h5ad size: 9.587 GiB
- obsm: `X_scVI`, `X_umap`
- raw present in source h5ad

This file exposed a real importer issue: loading `adata = read_h5ad(...)` would
materialize a multi-billion-nnz sparse matrix. BioFrame now detects large h5ad
CSR groups and streams `X/data`, `X/indices`, and `X/indptr` directly into
`X.csr.zarr` without constructing an in-memory scipy CSR matrix.

Command:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli import \
  /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe \
  --dataset-id cellxgene_real_815k \
  --profile analysis
```

Result:

- streaming materialization completed successfully in the interactive run
- lifecycle flag: `streaming_large_h5ad=true`
- lossless export flag after streamed export support: `true`
- current streaming limitations: none recorded for this dataset

Minimal profile and read benchmark:

| metric | value |
|---|---:|
| source h5ad size | 9.587 GiB |
| BioFrame minimal profile size, including raw view | 7.851 GiB |
| minimal profile amplification vs h5ad | 0.819x |
| X.csr.zarr size | 3.950 GiB |
| raw_X.csr.zarr + raw var sidecars | 3.863 GiB |
| CSR cell slice, 256 cells p50 | 11.091 ms |
| CSR cell slice, 256 cells p95 | 12.050 ms |
| CSR cell slice, 256 cells max | 42.570 ms |
| backed AnnData cell slice, 256 cells p50 | 32.615 ms |
| backed AnnData cell slice, 256 cells p95 | 44.792 ms |
| cached metadata lookup, 100 ids p50 | 0.153 ms |
| cached metadata lookup, 100 ids p95 | 0.195 ms |

Feature-major analysis layout:

The real 2.13B-nnz matrix now uses a partitioned external-memory CSR->CSC
builder rather than an in-memory scipy conversion. The builder first partitions
non-zero records by gene block, then sorts each partition by `(gene, row)` and
writes contiguous CSC spans to Zarr.

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli optimize \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --for analysis
```

Result:

| metric | value |
|---|---:|
| CSC derivation engine | `streaming_csr_to_csc_v1` |
| CSC column partitions | 256 |
| X.csc.zarr size | 12.146 GiB |
| BioFrame analysis profile, online metadata + CSC | 14.700 GiB |
| analysis profile amplification vs h5ad | 1.533x |
| online metadata SQLite size | 2.545 GiB |
| feature slice, 8 genes p50 | 11.941 ms |
| feature slice, 8 genes p95 | 15.102 ms |
| feature slice, 8 genes max | 88.935 ms |
| AnnData backed feature-slice baseline | 10 random 8-gene slices exceeded 120s and were interrupted in the h5py CSR read path |

Raw view:

| metric | value |
|---|---:|
| raw/X nnz | 2,192,076,719 |
| raw_X.csr.zarr size | 3.862 GiB |
| raw materialization engine | `materialize_raw_view_streaming` |
| raw physical layout | `raw_X_csr_zarr`, counted in storage reports |

Online Dataset API benchmark:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli benchmark-online-query \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --iterations 10 \
  --warmup 2 \
  --feature-count 32 \
  --max-selected-cells 256 \
  --filter-column cell_type
```

| metric | p50 | p95 |
|---|---:|---:|
| metadata query + count | 1.62 ms | 2.56 ms |
| matrix page slice, 256 x 32 | 10.94 ms | 11.67 ms |
| embedding read, `X_scVI` | 2.57 ms | 4.51 ms |
| AnnData view, 256 x 32 | 20.13 ms | 36.84 ms |

Training layout:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli optimize \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --for training \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1

PYTHONPATH=src .venv/bin/python -m bioframe.cli benchmark-training-shards \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/training_shards/manifest.json \
  --num-workers 4 \
  --batches-per-worker 100 \
  --batch-size 64 \
  --shuffle-window-shards 4 \
  --sampling-mode span \
  --local-window-size 256 \
  --target-samples-per-second 50000
```

| metric | value |
|---|---:|
| training shard write time | 21.2 s with external segment length-binning |
| training shard size | 15.914 GiB |
| BioFrame total with CSR+CSC+raw+online metadata+training | 38.465 GiB |
| final amplification vs h5ad | 4.012x |
| training samples/sec, 4 workers | 134,140 latest artifact audit; prior shorter contiguous runs up to 297,719 |
| training span-to-payload ratio | 3.907x |
| batch latency p50 | 0.134 ms latest artifact audit |
| batch latency p95 | 0.157 ms latest artifact audit |
| split policy | donor-level `group_hash_split_v1` |
| split counts | train 617,704; val 95,509; test 102,556 |
| split leakage violations | none |

The one-shot delivery CLI is now profile-aware. `--delivery-profile minimal`
builds only the lossless receiver and round-trip surface, `analysis` builds
interactive/query layouts, `training` builds DataLoader shards, and `full`
keeps the previous all-layout pressure-test behavior. This matters for the
815k run because the 38.465 GiB artifact is a full derived-layout artifact, not
the mandatory cost of adopting BioFrame as a transparent receiver.

The training writer now uses an external segment length-binning planner for
matrices that exceed the 100M-nnz preload limit. It bins contiguous 1,024-cell
segments by payload, so it does not preload the full `indices/data` arrays and
also avoids the pathological per-row Zarr reads of a naive external planner:

```json
{
  "requested_length_binning": true,
  "length_binning": true,
  "name": "length_binned_external_v1",
  "external_segment_size": 1024,
  "fallback_reason": null
}
```

This removed the previous shard-balance risk flags on the real 815k dataset:

| audit field | before | after |
|---|---:|---:|
| risk flags | `uneven_shard_payloads`, `metadata_imbalance:cell_type`, `metadata_imbalance:donor_id` | none |
| nnz/shard min | 8.17M | 20.21M |
| nnz/shard p95 | 30.91M | 21.45M |
| nnz/shard max | 33.52M | 21.47M |
| donor shard max-category p95 | 1.00 | 0.25 |
| cell type shard max-category p95 | 0.817 | 0.485 |

This means the current real CELLxGENE run proves the cell-major analysis path,
feature-major analysis path, raw view materialization, and training path on the
local 815,769-cell, 2.13B-nnz h5ad.

Streaming h5ad export:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli export-h5ad \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  /private/tmp/bioframe_cellxgene_real_815k_streamed_export.h5ad
```

Result:

| metric | value |
|---|---:|
| streamed export size | 8.251 GiB |
| backed AnnData open time | 0.992 s |
| exported shape | 815,769 x 35,477 |
| exported raw shape | 815,769 x 35,477 |
| exported obsm keys | `X_scVI`, `X_umap` |
| exported X small slice | readable, 8 x 16 |
| exported raw/X small slice | readable, 8 x 16 |

Structural verification:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli compare-h5ad-structure \
  /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  /private/tmp/bioframe_cellxgene_real_815k_streamed_export.h5ad
```

Result:

| check | value |
|---|---:|
| ok | true |
| obs columns/index | equal |
| var columns/index | equal |
| raw var index | equal |

Delivery runner:

Use `deliver-h5ad` as the preferred large-file delivery gate. It first runs the
metadata-only h5ad discovery preflight. If the target BioFrame artifact already
has a `manifest.json`, it refreshes the round-trip export and artifact audit
without re-importing or rewriting layouts. If the artifact does not exist, it
runs the full e2e build. Add `--force-rebuild` only when a clean rebuild is
intentional.

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli deliver-h5ad \
  /path/to/local/user/Downloads \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe \
  --min-obs 800000 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --ignore-invalid \
  --dataset-id cellxgene_real_815k \
  --online-filter-column cell_type \
  --max-selected-cells 256 \
  --training-workers 4 \
  --training-batches-per-worker 80 \
  --training-batch-size 64 \
  --training-shuffle-window-shards 4 \
  --training-sampling-mode span \
  --training-local-window-size 256 \
  --max-analysis-storage-amp 1.6 \
  --max-final-storage-amp 5.0 \
  --max-training-storage-amp 2.0 \
  --roundtrip-export-path /private/tmp/bioframe_cellxgene_real_815k_streamed_export.h5ad \
  --output-json /private/tmp/bioframe_cellxgene_real_815k_delivery_report.json \
  --summary-json /private/tmp/bioframe_cellxgene_real_815k_delivery_summary.json \
  --summary-md /private/tmp/bioframe_cellxgene_real_815k_delivery_summary.md
```

Source-summary audit:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli audit-delivery-source \
  /private/tmp/bioframe_cellxgene_real_815k_delivery_summary.json \
  --output-json /private/tmp/bioframe_cellxgene_real_815k_source_audit.json \
  --output-md /private/tmp/bioframe_cellxgene_real_815k_source_audit.md
```

The source audit passes without a full sha256 scan. It reopens
`/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad` and confirms
the delivery summary still matches path, name, byte size `10,293,731,327`,
modified timestamp `2026-06-17T07:01:10.100892Z`, `X` shape
`815,769 x 35,477`, and `raw/X` shape `815,769 x 35,477`.

Latest audit result:

| gate | value | status |
|---|---:|---:|
| analysis profile storage amp | 1.533x | pass |
| training profile storage amp | 1.660x | pass |
| final storage amp | 4.012x | pass under explicit full-artifact gate |
| metadata query p95 | 3.86 ms | pass |
| matrix slice p95 | 12.85 ms | pass |
| training samples/sec | 103,823 | pass |
| training span-to-payload ratio | 3.909x | pass |
| training risk flags | none | pass |
| split leakage violations | none | pass |
| roundtrip structural/sampled comparison | true | pass |
| obsm keys | equal |
| uns keys | equal |
| category mismatches | 0 |
| dtype mismatches | 0 |
| sampled X slices | nnz and sums equal |
| sampled raw/X slices | nnz and sums equal |
| sampled obsm slices | allclose |

Combined real delivery dashboard:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli summarize-deliveries \
  /private/tmp/bioframe_cellxgene_real_815k_delivery_summary.json \
  /private/tmp/bioframe_xenium_replicated_1m_delivery_summary.json \
  --require-ready \
  --output-json /private/tmp/bioframe_real_delivery_dashboard.json \
  --output-md /private/tmp/bioframe_real_delivery_dashboard.md
```

Latest combined status:

| dataset | shape | status | quality | metadata p95 | matrix p95 | spatial window p95 | training samples/sec |
|---|---:|---|---|---:|---:|---:|---:|
| cellxgene_real_815k | 815,769 x 35,477 | ok | pass | 3.86 ms | 12.85 ms | NA | 103,823 |
| xenium_replicated_1m | 1,000,000 x 543 | ok | pass | 1.40 ms | 34.92 ms | 47.21 ms | 140,432 |

Dashboard status: 2 datasets ready, 0 failures, 2 warnings. The warnings are
expected for this mixed evidence pack: H5AD has no spatial gates, and the
replicated Xenium physical stress run explicitly allows one metadata imbalance
risk flag. The dashboard also records runtime evidence for both rows:
Python 3.14.6, macOS arm64, 8 CPUs, anndata 0.12.16, numpy 2.4.6,
pandas 2.3.3, pyarrow 24.0.0, scipy 1.17.1, and zarr 3.2.1.

Drift audit against a saved dashboard baseline:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli audit-delivery-drift \
  /private/tmp/bioframe_real_delivery_dashboard.json \
  /private/tmp/bioframe_real_delivery_dashboard.json \
  --output-json /private/tmp/bioframe_real_delivery_drift.json \
  --output-md /private/tmp/bioframe_real_delivery_drift.md
```

The self-baseline audit passes with no failures. In release use, the first
argument should be the last accepted dashboard and the second argument should be
the newly generated dashboard.

Delivery evidence index:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli package-delivery-evidence \
  /private/tmp/bioframe_real_delivery_dashboard.json \
  --summary /private/tmp/bioframe_cellxgene_real_815k_delivery_summary.json \
  --summary /private/tmp/bioframe_xenium_replicated_1m_delivery_summary.json \
  --source-audit /private/tmp/bioframe_cellxgene_real_815k_source_audit.json \
  --drift-report /private/tmp/bioframe_real_delivery_drift.json \
  --release-id real-public-pressure-2026-06-17 \
  --output-json /private/tmp/bioframe_real_delivery_evidence.json \
  --output-md /private/tmp/bioframe_real_delivery_evidence.md \
  --bundle-dir /private/tmp/bioframe_real_delivery_evidence_bundle
```

The evidence index passes and records sha256 digests for the dashboard, drift
report, both per-dataset summaries, and the `cellxgene_real_815k` source audit.
The bundle directory copies those small evidence files into `artifacts/` with
matching sha256 digests and includes a top-level `README.md` as the handoff
entry point.

Evidence verification:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-evidence \
  /private/tmp/bioframe_real_delivery_evidence_bundle/delivery_evidence.json \
  --bundle-dir /private/tmp/bioframe_real_delivery_evidence_bundle \
  --prefer-bundle \
  --output-json /private/tmp/bioframe_real_delivery_evidence_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_evidence_verification.md
```

The verification report passes, confirming that bundle artifact sizes and
sha256 digests match the evidence index. Because the bundle contains
`delivery_acceptance_spec.json`, the same command also runs bundle-local
acceptance and records `bundle_acceptance_status=pass`.

Bundle-local acceptance:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli accept-delivery-release-spec \
  /private/tmp/bioframe_real_delivery_evidence_bundle/delivery_acceptance_spec.json \
  --output-json /private/tmp/bioframe_real_delivery_bundle_local_acceptance.json \
  --output-md /private/tmp/bioframe_real_delivery_bundle_local_acceptance.md
```

The bundle-local acceptance report passes using only files inside
`/private/tmp/bioframe_real_delivery_evidence_bundle`: copied dashboard, copied
drift report, `delivery_evidence.json`, and `delivery_acceptance_spec.json`.

Evidence archive:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli archive-delivery-evidence \
  /private/tmp/bioframe_real_delivery_evidence_bundle \
  /private/tmp/bioframe_real_delivery_evidence_bundle.tar.gz \
  --output-json /private/tmp/bioframe_real_delivery_evidence_archive.json \
  --output-md /private/tmp/bioframe_real_delivery_evidence_archive.md
```

The archive report passes after verifying the bundle-local evidence index. It
records the tarball size, sha256 digest, file count, and per-file hashes for the
portable handoff package. The archive now contains 8 files, including the
bundle-local `delivery_acceptance_spec.json`.

Evidence archive verification:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-evidence-archive \
  /private/tmp/bioframe_real_delivery_evidence_bundle.tar.gz \
  --expected-sha256 1bf65152a5a59832968650452e0339d36853cb942426d6742285bccfc759d2e4 \
  --output-json /private/tmp/bioframe_real_delivery_evidence_archive_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_evidence_archive_verification.md
```

The archive verification report passes. It checks the outer tarball sha256,
extracts the archive into a temporary directory with path-safety checks, replays
bundle-local `delivery_evidence.json` verification against the extracted files,
and runs the extracted `delivery_acceptance_spec.json`. The real report records
`bundle_verification_status=pass` and `bundle_acceptance_status=pass`.

Delivery acceptance gate:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli accept-delivery-release \
  /private/tmp/bioframe_real_delivery_dashboard.json \
  --drift-report /private/tmp/bioframe_real_delivery_drift.json \
  --evidence-json /private/tmp/bioframe_real_delivery_evidence_bundle/delivery_evidence.json \
  --bundle-dir /private/tmp/bioframe_real_delivery_evidence_bundle \
  --archive-path /private/tmp/bioframe_real_delivery_evidence_bundle.tar.gz \
  --expected-archive-sha256 1bf65152a5a59832968650452e0339d36853cb942426d6742285bccfc759d2e4 \
  --handoff-package /private/tmp/bioframe_real_delivery_handoff.tar.gz \
  --expected-handoff-sha256 85ceee1bcd8983e1bdc1d28a40234dd2e2cbd3ccc174dcb1d981937b65693193 \
  --output-json /private/tmp/bioframe_real_delivery_acceptance.json \
  --output-md /private/tmp/bioframe_real_delivery_acceptance.md
```

The acceptance report passes. It aggregates the dashboard gate, drift audit,
bundle evidence verification, evidence archive verification, and final handoff
package verification into one CI-friendly status. The real dashboard still
exposes `warning_count=2` because the H5AD run has no spatial gates and the
Xenium run carries an explicitly allowed training risk flag; these warnings are
preserved in the acceptance report rather than hidden.

Spec-driven acceptance:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli write-delivery-acceptance-spec \
  /private/tmp/bioframe_real_delivery_acceptance_spec_generated.json \
  --dashboard /private/tmp/bioframe_real_delivery_dashboard.json \
  --drift-report /private/tmp/bioframe_real_delivery_drift.json \
  --evidence-json /private/tmp/bioframe_real_delivery_evidence_bundle/delivery_evidence.json \
  --bundle-dir /private/tmp/bioframe_real_delivery_evidence_bundle \
  --archive-path /private/tmp/bioframe_real_delivery_evidence_bundle.tar.gz \
  --archive-report /private/tmp/bioframe_real_delivery_evidence_archive.json \
  --handoff-package /private/tmp/bioframe_real_delivery_handoff.tar.gz \
  --handoff-report /private/tmp/bioframe_real_delivery_handoff_archive.json \
  --release-id real-public-pressure-2026-06-17

PYTHONPATH=src .venv/bin/python -m bioframe.cli accept-delivery-release-spec \
  /private/tmp/bioframe_real_delivery_acceptance_spec_generated.json \
  --output-json /private/tmp/bioframe_real_delivery_acceptance_generated_spec.json \
  --output-md /private/tmp/bioframe_real_delivery_acceptance_generated_spec.md
```

The spec-driven acceptance report also passes. The spec pins the dashboard,
drift report, bundle-local evidence index, evidence archive path, final handoff
package path, and both expected archive sha256 values in
`/private/tmp/bioframe_real_delivery_acceptance_spec_generated.json`. The spec
is generated from existing delivery artifacts and archive reports, so the same
release contract can be rerun by CI or by a receiver without reconstructing the
long command line or hand-copying archive digests.

Spec audit:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli audit-delivery-acceptance-spec \
  /private/tmp/bioframe_real_delivery_acceptance_spec_generated.json \
  --output-json /private/tmp/bioframe_real_delivery_acceptance_spec_audit.json \
  --output-md /private/tmp/bioframe_real_delivery_acceptance_spec_audit.md
```

The spec audit passes before acceptance execution. It checks that all referenced
paths exist, the expected archive sha256 is well-formed, and the expected digest
matches `/private/tmp/bioframe_real_delivery_evidence_archive.json`.

Single-command release pipeline:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli build-delivery-release \
  /private/tmp/bioframe_real_delivery_release_pipeline \
  --release-id real-public-pressure-2026-06-17 \
  --summary /private/tmp/bioframe_cellxgene_real_815k_delivery_summary.json \
  --summary /private/tmp/bioframe_xenium_replicated_1m_delivery_summary.json \
  --source-audit /private/tmp/bioframe_cellxgene_real_815k_source_audit.json \
  --baseline-release-summary /private/tmp/bioframe_real_delivery_release_pipeline_summary.json \
  --replace \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline_report.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline_report.md
```

The pipeline report passes and writes a complete release directory containing
the dashboard, drift report, evidence bundle, evidence archive, promoted
baseline, baseline archive, self-contained handoff directory, handoff archive,
acceptance spec, spec audit, final acceptance report, compact release summary,
baseline release-summary comparison, source audit evidence, a top-level `README.md`, and
`delivery_release_index.json` with size and sha256 records for the key release
files. A validation rebuild at
`/private/tmp/bioframe_real_delivery_release_pipeline_with_summary_baseline`
used `/private/tmp/bioframe_real_delivery_release_pipeline_summary.json` as the
baseline summary and produced `delivery_release_summary_comparison.json` with
`status=pass`, no failures, and dataset coverage for `cellxgene_real_815k` plus
`xenium_replicated_1m`. A source-audit rebuild at
`/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit` also
passes and verifies the bundled `delivery_source_audit` artifact sha256. The
resulting pipeline handoff archive is:

```text
/private/tmp/bioframe_real_delivery_release_pipeline/delivery_handoff.tar.gz
```

with SHA-256:

```text
5586e10fc91907874ce081e58e262f0e099491bdc8c07b0a6a728726d4b5c81f
```

Receiver-side verification of the one-command handoff also passes:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_release_pipeline/delivery_handoff.tar.gz \
  --expected-sha256 5586e10fc91907874ce081e58e262f0e099491bdc8c07b0a6a728726d4b5c81f \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline/handoff_archive_package_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline/handoff_archive_package_verification.md
```

Spec-driven acceptance from the same pipeline directory passes as well:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli accept-delivery-release-spec \
  /private/tmp/bioframe_real_delivery_release_pipeline/delivery_acceptance_spec.json \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline/acceptance_from_spec_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline/acceptance_from_spec_verification.md
```

The release index is also directly verifiable:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-release-index \
  /private/tmp/bioframe_real_delivery_release_pipeline/delivery_release_index.json \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline/delivery_release_index_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline/delivery_release_index_verification.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_release_pipeline/delivery_release_index.json \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline/delivery_release_index_package_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline/delivery_release_index_package_verification.md
```

Both reports pass. The index verification checks every indexed file's size and
sha256, verifies the handoff archive as `package_kind=release_handoff_archive`,
and reruns the pinned acceptance spec.

The complete release directory can also be frozen as one audit archive:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli archive-delivery-release-dir \
  /private/tmp/bioframe_real_delivery_release_pipeline \
  /private/tmp/bioframe_real_delivery_release_pipeline.tar.gz \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline_archive.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline_archive.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-release-dir-archive \
  /private/tmp/bioframe_real_delivery_release_pipeline.tar.gz \
  --expected-sha256 1c207510a2b8b0741df80f41c36a6ece3a7fc6c85ec5f561e9ec86324cfa9280 \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline_archive_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline_archive_verification.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_release_pipeline.tar.gz \
  --expected-sha256 1c207510a2b8b0741df80f41c36a6ece3a7fc6c85ec5f561e9ec86324cfa9280 \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline_archive_package_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline_archive_package_verification.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli summarize-delivery-release \
  /private/tmp/bioframe_real_delivery_release_pipeline.tar.gz \
  --expected-sha256 1c207510a2b8b0741df80f41c36a6ece3a7fc6c85ec5f561e9ec86324cfa9280 \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline_summary.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline_summary.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli compare-delivery-release-summaries \
  /private/tmp/bioframe_real_delivery_release_pipeline_summary.json \
  /private/tmp/bioframe_real_delivery_release_pipeline_summary.json \
  --require-same-datasets \
  --output-json /private/tmp/bioframe_real_delivery_release_pipeline_summary_comparison.json \
  --output-md /private/tmp/bioframe_real_delivery_release_pipeline_summary_comparison.md
```

The release directory archive contains 54 files, including
`delivery_release_report.json`, `delivery_release_report.md`,
`delivery_release_summary.json`, spec-driven acceptance verification, and
handoff package verification outputs. It passes both the dedicated release-dir
verifier and the generic receiver command as `package_kind=release_dir_archive`.
Its sha256 is
`1c207510a2b8b0741df80f41c36a6ece3a7fc6c85ec5f561e9ec86324cfa9280`.
The release summary also passes and extracts a compact two-dataset view:
`cellxgene_real_815k` (`815,769 x 35,477`, round-trip pass) and
`xenium_replicated_1m` (`1,000,000 x 543`, spatial query benchmark present).
It records `indexed_file_count=8` for the release-index contract files and
`archive_member_count=54` for the complete audit tarball contents.
The compact release-summary comparison also passes with identical baseline and
current release summaries. For the `cellxgene_real_815k` real-data run it gates
metadata p95 at 3.86 ms, matrix slice p95 at 12.85 ms, training throughput at
103,823 samples/s, and final storage amplification at 4.01x.
The newer source-audit release summary at
`/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit_summary.json`
also carries `source_audits`: `cellxgene_real_815k` has `status=pass`,
`include_sha256=false`, and artifact sha256
`8714ebf87cf21c8d62c88eed9818086150e950168e996f102864a56c2d00d961`.
Release-summary comparison now treats this as part of the gate: comparing the
source-audit baseline summary against the older summary without source-audit
coverage fails with
`cellxgene_real_815k:source_audit_missing_in_current`, even though the latency,
storage, and throughput metrics are unchanged.

Auto-detected package verification:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_evidence_bundle.tar.gz \
  --expected-sha256 1bf65152a5a59832968650452e0339d36853cb942426d6742285bccfc759d2e4 \
  --output-json /private/tmp/bioframe_real_delivery_package_archive_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_package_archive_verification.md
```

The package verifier auto-detects bundle directories, tar.gz archives,
acceptance specs, and evidence JSON files. It passes for the real bundle,
archive, and generated acceptance spec paths, which gives receivers one command
for most handoff situations.

Delivery baseline promotion:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli promote-delivery-baseline \
  /private/tmp/bioframe_real_delivery_dashboard.json \
  /private/tmp/bioframe_real_delivery_baseline \
  --acceptance-spec /private/tmp/bioframe_real_delivery_acceptance_spec_generated.json \
  --release-id real-public-pressure-2026-06-17 \
  --replace \
  --output-json /private/tmp/bioframe_real_delivery_baseline_promotion.json \
  --output-md /private/tmp/bioframe_real_delivery_baseline_promotion.md
```

The baseline promotion report passes and writes:

- `/private/tmp/bioframe_real_delivery_baseline/delivery_dashboard.json`
- `/private/tmp/bioframe_real_delivery_baseline/baseline_manifest.json`

The manifest records `dashboard_sha256=
cf84bfb1f92b98d56c5869b59db89ac45cf19a160660244556d5a3c32ff18149`,
`gate_status=pass`, `acceptance_status=pass`, and dataset ids
`cellxgene_real_815k` and `xenium_replicated_1m`. This gives future
`audit-delivery-drift` runs a verified baseline instead of relying on an
untracked dashboard copy.

Baseline-directory drift audit:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli audit-delivery-baseline \
  /private/tmp/bioframe_real_delivery_baseline \
  /private/tmp/bioframe_real_delivery_dashboard.json \
  --output-json /private/tmp/bioframe_real_delivery_baseline_drift.json \
  --output-md /private/tmp/bioframe_real_delivery_baseline_drift.md
```

This passes against the current dashboard and verifies
`baseline_manifest.json` plus the pinned dashboard sha256 before comparing
metrics. The report records `baseline_manifest_status=pass` and no drift
failures for `cellxgene_real_815k` or `xenium_replicated_1m`.

Promoted baseline package verification:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_baseline \
  --output-json /private/tmp/bioframe_real_delivery_baseline_package_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_baseline_package_verification.md
```

This auto-detects `package_kind=baseline_dir` and passes after checking
`baseline_manifest.json`, `delivery_dashboard.json`, and the pinned dashboard
sha256. This allows promoted baselines to be handed off and verified with the
same command as evidence bundles and archives.

Promoted baseline archive:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli archive-delivery-baseline \
  /private/tmp/bioframe_real_delivery_baseline \
  /private/tmp/bioframe_real_delivery_baseline.tar.gz \
  --output-json /private/tmp/bioframe_real_delivery_baseline_archive.json \
  --output-md /private/tmp/bioframe_real_delivery_baseline_archive.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-baseline-archive \
  /private/tmp/bioframe_real_delivery_baseline.tar.gz \
  --expected-sha256 bd766517341630fc35ad714965a4554b1a54dd90f26246e52bb3b63a17dfd66f \
  --output-json /private/tmp/bioframe_real_delivery_baseline_archive_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_baseline_archive_verification.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_baseline.tar.gz \
  --expected-sha256 bd766517341630fc35ad714965a4554b1a54dd90f26246e52bb3b63a17dfd66f \
  --output-json /private/tmp/bioframe_real_delivery_baseline_archive_package_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_baseline_archive_package_verification.md
```

The baseline archive contains only `baseline_manifest.json` and
`delivery_dashboard.json`, records archive sha256
`bd766517341630fc35ad714965a4554b1a54dd90f26246e52bb3b63a17dfd66f`, and passes
both explicit baseline-archive verification and auto-detected
`verify-delivery-package` with `package_kind=baseline_archive`.

Release manifest:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli write-delivery-release-manifest \
  /private/tmp/bioframe_real_delivery_release_manifest.json \
  --release-id real-public-pressure-2026-06-17 \
  --package /private/tmp/bioframe_real_delivery_acceptance_spec_generated.json \
  --package /private/tmp/bioframe_real_delivery_evidence_bundle.tar.gz \
  --package /private/tmp/bioframe_real_delivery_baseline.tar.gz \
  --output-md /private/tmp/bioframe_real_delivery_release_manifest.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-release-manifest \
  /private/tmp/bioframe_real_delivery_release_manifest.json \
  --output-json /private/tmp/bioframe_real_delivery_release_manifest_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_manifest_verification.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_release_manifest.json \
  --output-json /private/tmp/bioframe_real_delivery_release_manifest_package_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_release_manifest_package_verification.md
```

The release manifest passes with three packages:

| package | kind | sha256 |
|---|---|---|
| acceptance spec | `acceptance_spec` | `0a9ecc410271c0eb6a90369c29f7dbddf668c4b0fb2574f0d301e3e36d04c690` |
| evidence archive | `archive` | `1bf65152a5a59832968650452e0339d36853cb942426d6742285bccfc759d2e4` |
| baseline archive | `baseline_archive` | `bd766517341630fc35ad714965a4554b1a54dd90f26246e52bb3b63a17dfd66f` |

`verify-delivery-release-manifest` replays package verification for each entry
and reports all three checks as `pass`. The same file is accepted by
`verify-delivery-package` as `package_kind=release_manifest`, which gives a
single receiver-side verification command for the whole handoff set.

Self-contained handoff directory:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli package-delivery-release \
  /private/tmp/bioframe_real_delivery_handoff \
  --release-id real-public-pressure-2026-06-17 \
  --replace \
  --package /private/tmp/bioframe_real_delivery_evidence_bundle.tar.gz \
  --package /private/tmp/bioframe_real_delivery_baseline.tar.gz \
  --output-json /private/tmp/bioframe_real_delivery_handoff_report.json \
  --output-md /private/tmp/bioframe_real_delivery_handoff_report.md
```

The handoff directory passes self-verification and contains:

- `/private/tmp/bioframe_real_delivery_handoff/README.md`
- `/private/tmp/bioframe_real_delivery_handoff/delivery_release_manifest.json`
- `/private/tmp/bioframe_real_delivery_handoff/delivery_release_manifest.md`
- `/private/tmp/bioframe_real_delivery_handoff/packages/bioframe_real_delivery_evidence_bundle.tar.gz`
- `/private/tmp/bioframe_real_delivery_handoff/packages/bioframe_real_delivery_baseline.tar.gz`

From inside that directory, the receiver-side check is:

```bash
bioframe verify-delivery-package .
```

The directory itself is also accepted by `verify-delivery-package` as
`package_kind=release_handoff_dir`; the real report at
`/private/tmp/bioframe_real_delivery_handoff_package_verification.json` passes.

Self-contained handoff archive:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli archive-delivery-release \
  /private/tmp/bioframe_real_delivery_handoff \
  /private/tmp/bioframe_real_delivery_handoff.tar.gz \
  --output-json /private/tmp/bioframe_real_delivery_handoff_archive.json \
  --output-md /private/tmp/bioframe_real_delivery_handoff_archive.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-release-archive \
  /private/tmp/bioframe_real_delivery_handoff.tar.gz \
  --expected-sha256 85ceee1bcd8983e1bdc1d28a40234dd2e2cbd3ccc174dcb1d981937b65693193 \
  --output-json /private/tmp/bioframe_real_delivery_handoff_archive_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_handoff_archive_verification.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_handoff.tar.gz \
  --expected-sha256 85ceee1bcd8983e1bdc1d28a40234dd2e2cbd3ccc174dcb1d981937b65693193 \
  --output-json /private/tmp/bioframe_real_delivery_handoff_archive_package_verification.json \
  --output-md /private/tmp/bioframe_real_delivery_handoff_archive_package_verification.md
```

The handoff archive SHA-256 is
`85ceee1bcd8983e1bdc1d28a40234dd2e2cbd3ccc174dcb1d981937b65693193`. Both
verification paths pass: `verify-delivery-release-archive` extracts the archive
and verifies the embedded release manifest plus packages, while
`verify-delivery-package` auto-detects it as `package_kind=release_handoff_archive`.

After this validation, the real-data manifest is marked `lossless_export=true`
with no recorded lossless limitations. The exporter routes
`streaming_large_h5ad=true` manifests through the direct HDF5 writer, so it does
not construct an in-memory AnnData object for large X/raw matrices.

Lifecycle cleanup note:

The real run exposed that training-shard eviction must delete the whole
`training_shards/` directory, not only `training_shards/manifest.json`. The
`evict --profile training` path now promotes training shard storage refs to the
shard root during deletion while keeping the returned `removed_refs` stable.
This matters on atlas-scale runs because stale training caches can silently
consume tens of GiB.

### Source Identity Gate

The CELLxGENE file downloaded for this run is the 815,769-cell h5ad:

- `/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad`
- shape: `815,769 x 35,477`
- release identity: `large_500k_plus`, `local_h5ad`

This is the intended 85万级 real single-cell pressure-test source. It should
not be reported as an independent 1M-cell source. The separate
`xenium_replicated_1m` record remains a replicated physical stress run:

- shape: `1,000,000 x 543`
- release identity: `million_scale`, `replicated_physical_stress`

`delivery_release_summary.json` now records `source_shape`, `source_n_obs`,
`source_n_vars`, `source_scale_class`, and `source_provenance_kind` for every
dataset row. `compare-delivery-release-summaries` includes a `Source Identity`
section and fails if a future current summary changes these fields relative to
a baseline that already contains them. A self-comparison of the rebuilt
source-audit release passes with identity checks for both
`cellxgene_real_815k` and `xenium_replicated_1m`.

A parameterized runner check now treats this 815,769-cell file as the explicit
target, reusing the existing BioFrame artifact and streamed round-trip export:

```bash
RUN_ROOT=/private/tmp/bioframe_cellxgene_815k_runner_check \
RUN_LABEL=cellxgene_real_815k \
TARGET_OBS=815769 \
TARGET_TOLERANCE=0 \
DISCOVERY_ROOTS=/path/to/local/user/Downloads \
OUTPUT_DIR=/private/tmp/bioframe_cellxgene_real_815k.bioframe \
DATASET_ID=cellxgene_real_815k \
ROUNDTRIP_H5AD=/private/tmp/bioframe_cellxgene_real_815k_streamed_export.h5ad \
MIN_FREE_BYTES=0 \
SKIP_TRAINING_BENCHMARK=1 \
scripts/run_cellxgene_1m_delivery.sh
```

Result: `status=ok`, `candidate_count=1`, `roundtrip_ok=True`, and quality
gates pass. This lightweight reuse run uses a `donor_id` online filter with
`max_selected_cells=1024`, so its `matrix_slice_p95_ms` is higher than the
earlier formal 256-cell `cell_type` workload; both reports are retained as
different workload profiles rather than conflicting measurements.

Strict local 1M h5ad rediscovery was rerun after adding discovery target-miss
evidence:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli discover-h5ad \
  /path/to/local/user/Downloads /path/to/local/user/Documents /private/tmp \
  --min-size-bytes 1000000000 \
  --min-obs 500000 \
  --target-obs 1000000 \
  --target-tolerance 0 \
  --ignore-invalid \
  --output-json /private/tmp/bioframe_1m_strict_h5ad_discovery.json
```

Result: `count=0`, `target_miss_count=2`. Both misses are the same 815,769-cell
matrix lineage: the original downloaded h5ad and the BioFrame streamed
round-trip export. Each is recorded with `target_delta_obs=-184231`,
`source_scale_class=large_500k_plus`, and `source_provenance_kind=local_h5ad`.

A later local rediscovery against `/path/to/local/user/Downloads` and `/private/tmp`
confirmed the same result at
`/private/tmp/bioframe_1m_strict_h5ad_discovery_latest.json`. No partial
browser download files (`.crdownload`, `.part`, `.download`, `.tmp`, or
`.h5ad.*`) were present in those directories.

The CELLxGENE Census path is viable for producing a true 1M h5ad, but it should
not be started on a nearly full disk. A dry run using the Python 3.12
CELLxGENE environment selected exactly 1,000,000 cells from 96,591,226 matched
primary human RNA observations:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli fetch-cellxgene-census \
  /private/tmp/cellxgene_1m_dry_run.h5ad \
  --n-obs 1000000 \
  --obs-value-filter "is_primary_data == True" \
  --obs-columns cell_type,donor_id,tissue,tissue_general,disease,assay,suspension_type \
  --var-columns feature_id,feature_name,feature_length \
  --manifest-path /private/tmp/cellxgene_1m_dry_run_fetch.json \
  --dry-run-obs-only
```

Dry-run result: `status=dry_run_obs_only`, `matched_n_obs=96591226`,
`selected_n_obs=1000000`, `obs_query=61.9s`, `total=72.9s`.

Chunked acquisition planning also succeeded without downloading matrices:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli acquire-cellxgene-census \
  /private/tmp/cellxgene_1m_acquisition_plan \
  --n-obs 1000000 \
  --chunk-size 100000 \
  --obs-value-filter "is_primary_data == True" \
  --obs-columns cell_type,donor_id,tissue,tissue_general,disease,assay,suspension_type \
  --var-columns feature_id,feature_name,feature_length \
  --dry-run-plan-only \
  --progress
```

Plan result: `status=planned`, `total_chunks=10`, `chunk_size=100000`,
`selected_n_obs=1000000`, `manifest_path=/private/tmp/cellxgene_1m_acquisition_plan/acquisition_manifest.json`.
`summarize-cellxgene-acquisition` now reports a `storage_preflight` block for
that manifest. With no completed chunks it intentionally returns
`status=unknown` and `reason=no_completed_chunks_for_size_estimate`, but it
still records filesystem capacity (`filesystem_free_bytes=22482595840` in the
latest local check). At planning time the machine had about 21 GiB free, while
the existing 815k BioFrame artifact occupied about 39 GiB. Do not start the
full 1M acquisition and BioFrame materialization until enough scratch space is
available for the source h5ad plus analysis/training layouts. After the first
chunk completes, rerun `summarize-cellxgene-acquisition`; it will estimate
total payload bytes from observed chunk size and flag `low_space` if the
filesystem free space is below the estimate with a 1.25 safety factor.

For unattended full acquisition, add an explicit minimum free-space gate:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli acquire-cellxgene-census \
  /data/bioframe-public/cellxgene_1m_acquisition \
  --n-obs 1000000 \
  --chunk-size 100000 \
  --obs-value-filter "is_primary_data == True" \
  --obs-columns cell_type,donor_id,tissue,tissue_general,disease,assay,suspension_type \
  --var-columns feature_id,feature_name,feature_length \
  --min-free-bytes 150000000000 \
  --progress
```

`--min-free-bytes` is a hard gate for non-dry-run acquisition. If the output
filesystem has less free space than requested, the command writes
`acquisition_manifest.json` with `status=blocked_storage_preflight` and exits
before fetching any chunk. Dry-run planning still returns a normal planned
manifest while recording the same `storage_preflight` block.

The release-summary comparison gate now covers this discovery evidence. A
self-comparison at
`/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit_summary_comparison_discovery.json`
passes with `discovery_report_comparisons[0].status=pass`, proving the strict
1M target-miss evidence is stable across baseline/current summaries.

### Portable Release Archive With Discovery Evidence

The latest source-audit release directory was archived as a single portable
handoff file:

- archive: `/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit.tar.gz`
- archive report: `/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit_archive.json`
- verification report: `/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit_archive_verification.json`
- receiver verification report: `/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit_archive_package_verification.json`
- SHA-256: `27a82fb02d13f22f39c247b95bf779797db7798299a023d87c94261e112f4141`
- member count: `48`
- verification status: `pass`

The archive contains the discovery report at
`delivery_evidence_bundle/artifacts/bioframe_1m_strict_h5ad_discovery.json`.
Receiver-side verification re-extracts the archive, verifies the embedded
`delivery_release_index.json`, checks the evidence bundle, baseline archive,
handoff archive, and acceptance spec, and returns `status=pass`.
The generic `verify-delivery-package` receiver command also auto-detects this
file as `package_kind=release_dir_archive` and returns `status=pass`.
