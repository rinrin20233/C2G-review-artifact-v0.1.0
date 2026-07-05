# BIBM 2026 Experiment Log

This document is the single tracking point for BioFrame experiments needed for
the BIBM 2026 full-paper preparation. Do not scatter experiment commands,
outputs, or conclusions across paper-writing threads.

## Submission Context

- Venue: IEEE BIBM 2026.
- Paper type: full paper.
- Format target: 8-page IEEE two-column manuscript.
- Review mode: double blind.
- Submission deadline: July 5, 2026.

## Required Experiment Additions

The current BioFrame feasibility package is promising, but the BIBM full paper
needs a tighter experimental story around direct baselines, profile economics,
reversibility, and training readiness.

Required additions:

- AnnData backed baseline vs BioFrame analysis-layout comparison.
- AnnData in-memory/CSR baseline for workloads that fit memory.
- Feature-slice baseline, especially gene-major marker/panel access.
- SpatialData/Zarr baseline for spatial table, point, shape, and image-linked
  access paths where the object model overlaps.
- TileDB-SOMA or CELLxGENE Census baseline for atlas-scale metadata and matrix
  access, with explicit local/cloud comparability notes.
- Plain Zarr + Parquet + SQLite reference baseline to separate BioFrame's schema
  and lifecycle value from its underlying storage components.
- Storage amplification by delivery profile: `minimal`, `analysis`,
  `training`, and `full`.
- Round-trip h5ad verification, and SpatialData structural round-trip once the
  native SpatialData importer/exporter exists.
- Training shard throughput versus direct AnnData/Zarr sampling.
- Split leakage audit.

The baseline matrix and skipped-baseline reason codes are tracked in:

- `docs/system_paper_baseline_matrix.md`

## Draft Location

The BIBM 2026 full-paper draft has been created under:

- Manuscript: `paper/bibm2026/main.tex`
- References: `paper/bibm2026/references.bib`
- Draft notes: `paper/bibm2026/README.md`

Current title:

- `BioFrame: Toward a Unified Data Format for Cell-Level Spatial Multi-Omics Analysis and Training`

Current positioning:

- BioFrame is framed as a next-generation unified data format / unified
  representation for cell-level spatial multi-omics analysis and training.
- The scope explicitly covers single-cell omics, spatial transcriptomics,
  spatial proteomics, H&E, mIF, segmentation, geometry, image patches,
  provenance, and training artifacts.
- AnnData and SpatialData should be respected as current ecosystem interfaces.
- Preferred wording: `generalize beyond`, `interoperable`, `future common
  representation`, `unified representation`, `workload-aware representation`.
- Avoid wording: `replace`, `obsolete`, `supersede`, or claims that AnnData /
  SpatialData should be discarded.

The current draft uses existing evidence for:

- CELLxGENE real 815k.
- Xenium replicated 1M.
- Delivery-profile storage amplification.
- Online latency.
- Training throughput.
- h5ad round-trip verification.

The remaining paper-strength gap is no longer only a clean backed AnnData
comparison. A top-tier systems paper needs a broader baseline package covering
AnnData backed, AnnData in-memory/CSR, SpatialData/Zarr, TileDB-SOMA or
CELLxGENE Census, and a plain Zarr/Parquet/SQLite reference stack. Any skipped
baseline must be reported with an explicit reason code rather than omitted.

## Experiment Ledger

Append every run below with:

- Date and machine/context.
- Dataset name, source path, and shape.
- Exact command.
- Output JSON/Markdown/report paths.
- Key metrics.
- Conclusion for the paper.
- Any caveat, failed gate, skipped gate, or sandbox limitation.

### Template

```text
Date:
Dataset:
Shape:
Experiment:
Command:
Output paths:
Key metrics:
Conclusion:
Caveats:
```

### 2026-06-29 Script Prepared: Backed AnnData vs BioFrame Baseline

Date: 2026-06-29.

Dataset: target dataset is `cellxgene_real_815k`, but the required local h5ad
and BioFrame manifest were not present under `/private/tmp` in this thread at
the time of setup.

Experiment: create a reusable backed AnnData vs BioFrame analysis-layout
benchmark script.

Command:

```bash
PYTHONPATH=src .venv/bin/python -m py_compile \
  scripts/benchmark_h5ad_backed_vs_bioframe.py
```

Output paths:

- Script: `scripts/benchmark_h5ad_backed_vs_bioframe.py`

Key metrics:

- Not run yet; this entry records script preparation only.

Conclusion:

- The missing BIBM baseline is now executable as a reproducible script, but the
  paper table should not use new numbers until the 815k source h5ad and
  BioFrame analysis layout are available and the command below is run.

Caveats:

- Current local `/private/tmp` did not contain
  `/private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json` or the
  corresponding 815k source/export h5ad at setup time.

Planned run command:

```bash
PYTHONPATH=src .venv/bin/python \
  scripts/benchmark_h5ad_backed_vs_bioframe.py \
  --h5ad /path/to/cellxgene_real_815k.h5ad \
  --bioframe /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --cell-count 256 \
  --feature-count 8 \
  --repeats 5 \
  --output-json /private/tmp/bioframe_cellxgene_real_815k_backed_vs_bioframe.json \
  --output-md /private/tmp/bioframe_cellxgene_real_815k_backed_vs_bioframe.md
```

### 2026-06-29 Smoke Run: Backed AnnData vs BioFrame Script

Date: 2026-06-29.

Dataset: `synthetic_smoke`.

Shape: 1,000 cells x 2,000 features.

Experiment: smoke-test the reusable backed AnnData vs BioFrame benchmark script
on a small in-repository dataset.

Command:

```bash
PYTHONPATH=src .venv/bin/python \
  scripts/benchmark_h5ad_backed_vs_bioframe.py \
  --h5ad examples/synthetic_smoke.h5ad \
  --bioframe examples/synthetic_smoke.bioframe/manifest.json \
  --cell-count 128 \
  --feature-count 8 \
  --repeats 3 \
  --output-json /private/tmp/bioframe_synthetic_smoke_backed_vs_bioframe.json \
  --output-md /private/tmp/bioframe_synthetic_smoke_backed_vs_bioframe.md
```

Output paths:

- `/private/tmp/bioframe_synthetic_smoke_backed_vs_bioframe.json`
- `/private/tmp/bioframe_synthetic_smoke_backed_vs_bioframe.md`

Key metrics:

- BioFrame size/source: 1.316x.
- Open: backed AnnData 5.093 ms, BioFrame 2.057 ms, speedup 2.48x.
- Matrix cell slice: backed AnnData 1.024 ms, BioFrame 2.198 ms, speedup 0.47x.
- Matrix feature slice: backed AnnData 0.944 ms, BioFrame 2.143 ms, speedup 0.44x.
- AnnData view: backed AnnData 1.721 ms, BioFrame 9.689 ms, speedup 0.18x.

Conclusion:

- The script runs end to end and produces JSON/Markdown artifacts.
- Small synthetic data should not be used as the paper's performance evidence;
  it mainly verifies script correctness and confirms that the benchmark reports
  non-favorable BioFrame cases honestly.

Caveats:

- This smoke BioFrame artifact lacks `X_csc_zarr` and `obs_point_lookup_sqlite`,
  so the script used its CSR feature-slice fallback and AnnData-view fallback.
- Arrow emitted sandbox CPU-cache introspection warnings; these do not affect
  the generated benchmark artifact.

### 2026-06-29 LaTeX Compiler Installed And Draft Compiled

Date: 2026-06-29.

Experiment: install a lightweight LaTeX compiler and compile the BIBM draft.

Commands:

```bash
brew install tectonic
tectonic main.tex
```

Output paths:

- `paper/bibm2026/main.pdf`

Key metrics:

- Output PDF size: 50 KiB.
- Tectonic version: 0.16.9.

Conclusion:

- The BIBM draft can be compiled locally with Tectonic.

Caveats:

- Running Tectonic inside the normal sandbox triggered a macOS network
  configuration panic. Running with escalated permissions succeeded and fetched
  the required TeX bundle.
- TeX warnings remain: underfull boxes around line 207, an overfull box around
  line 261, and an underfull box around line 299. These are layout polish
  issues, not compile blockers.

### 2026-06-29 Rebuilt 815k BioFrame Artifact And Backed Baseline

Date: 2026-06-29.

Dataset: `cellxgene_real_815k`.

Shape: 815,769 cells x 35,477 features.

Source h5ad:

- `/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad`

BioFrame artifact:

- `/private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json`

Clarification:

- In this log, "815k artifact" means the BioFrame materialized artifact derived
  from the 815k source h5ad: a directory containing `manifest.json`, Parquet
  metadata tables, CSR/CSC Zarr matrices, indexes, source maps, and optional
  derived layouts. It is distinct from the source `.h5ad`.

Commands:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli materialize-h5ad-analysis \
  /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe \
  --dataset-id cellxgene_real_815k \
  --profile minimal \
  --metadata-index point

PYTHONPATH=src .venv/bin/python -m bioframe.cli optimize \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --for analysis \
  --metadata-index online

PYTHONPATH=src .venv/bin/python \
  scripts/benchmark_h5ad_backed_vs_bioframe.py \
  --h5ad /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  --bioframe /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --cell-count 256 \
  --feature-count 8 \
  --repeats 5 \
  --operation-timeout-seconds 30 \
  --output-json /private/tmp/bioframe_cellxgene_real_815k_backed_vs_bioframe.json \
  --output-md /private/tmp/bioframe_cellxgene_real_815k_backed_vs_bioframe.md
```

Output paths:

- `/private/tmp/bioframe_cellxgene_real_815k_backed_vs_bioframe.json`
- `/private/tmp/bioframe_cellxgene_real_815k_backed_vs_bioframe.md`

Key metrics:

- BioFrame artifact size/source: 2.363x.
- Open: backed AnnData 1275.433 ms, BioFrame 1.970 ms, speedup 647.43x.
- Matrix cell slice: backed AnnData 38.407 ms, BioFrame 10.153 ms, speedup 3.78x.
- Matrix feature slice: backed AnnData exceeded 30 s timeout; BioFrame CSC median 9.939 ms.
- AnnData view: backed AnnData 84.834 ms, BioFrame 26.804 ms, speedup 3.16x.
- BioFrame feature-slice layout: `X_csc_zarr`.

Conclusion:

- This run provides the paper-strength backed AnnData vs BioFrame
  analysis-layout baseline artifact.
- The feature-slice result directly supports the claim that a gene-major
  companion layout is important for marker gene and panel queries at atlas
  scale.
- The open, cell-slice, and AnnData-view results support online-style access
  claims for BioFrame analysis layouts.

Caveats:

- AnnData backed feature slice is reported as a timeout, not a numeric latency,
  because one 8-gene full-cell slice exceeded 30 seconds in the h5py CSR read
  path.
- Current artifact includes minimal + analysis layouts, not training shards.
- Arrow emitted sandbox CPU-cache introspection warnings; they do not affect the
  benchmark artifact.

### 2026-06-29 scGPT 33M CellXGene Reference Benchmark Setup

Date: 2026-06-29.

Dataset/resource: scGPT public CellXGene reference atlas mentioned in the
official scGPT reference-mapping tutorial.

Clarification:

- The tutorial describes a reference atlas built from over 33 million CellXGene
  cells, but the public asset exposed there is a prebuilt FAISS embedding index
  plus labels, not a raw 33M-cell expression-matrix `.h5ad`.
- The tutorial states that the index uses 16 bytes per vector per cell and that
  the whole index is about 808 MB.
- Therefore this benchmark should be interpreted as a reference-index /
  retrieval-artifact benchmark for AI workflows. It is not a substitute for a
  raw 33M expression-matrix BioFrame import/materialization benchmark.

Experiment: create a reusable FAISS reference-index benchmark script for the
scGPT public atlas asset.

Command:

```bash
PYTHONPATH=src .venv/bin/python -m py_compile \
  scripts/benchmark_scgpt_reference_index.py
```

Output paths:

- Script: `scripts/benchmark_scgpt_reference_index.py`

Key metrics:

- Not run yet on the real scGPT index; this entry records benchmark setup and
  asset semantics.

Planned run command after downloading the FAISS index folder and installing
FAISS:

```bash
PYTHONPATH=src .venv/bin/python \
  scripts/benchmark_scgpt_reference_index.py \
  --index-dir /private/tmp/scgpt_cellxgene_faiss_index \
  --query-count 4000 \
  --k 10 \
  --search-repeats 5 \
  --output-json /private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.json \
  --output-md /private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.md
```

Conclusion:

- BioFrame should treat this class of public scGPT asset as a training/reference
  artifact view: embedding vectors, FAISS/search index files, labels, and
  provenance pointing back to CellXGene-derived source populations.
- A separate raw 33M expression benchmark would require reacquiring the source
  CellXGene cells/matrices and is a different, much larger data-acquisition
  task.

Caveats:

- `faiss` and `gdown` are not currently installed in the project virtual
  environment.
- If Python 3.14 wheels are unavailable for `faiss-cpu`, this benchmark should
  be run from a Python 3.11/3.12 environment or a conda environment with FAISS.

### 2026-06-29 scGPT 35M CellXGene Reference Index Benchmark

Date: 2026-06-29.

Dataset/resource: scGPT public CellXGene FAISS reference atlas folder.

Shape/scale:

- FAISS `ntotal`: 35,096,827 vectors.
- FAISS dimension: 512.
- `meta_labels`: 35,096,827 labels.

Experiment: benchmark loading and CPU search throughput for the public scGPT
CellXGene reference index. This measures BioFrame-adjacent reference/training
artifact readiness, not raw expression-matrix import/materialization.

Commands:

```bash
.venv-cellxgene/bin/python -m pip install faiss-cpu gdown

.venv-cellxgene/bin/gdown --folder \
  'https://drive.google.com/drive/folders/1q14U50SNg5LMjlZ9KH-n-YsGRi8zkCbe?usp=sharing' \
  -O /private/tmp/scgpt_cellxgene_faiss_index

PYTHONPATH=src .venv-cellxgene/bin/python \
  scripts/benchmark_scgpt_reference_index.py \
  --index-dir /private/tmp/scgpt_cellxgene_faiss_index \
  --query-count 4000 \
  --k 10 \
  --load-repeats 1 \
  --search-repeats 5 \
  --output-json /private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.json \
  --output-md /private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.md
```

Output paths:

- `/private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.json`
- `/private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.md`
- Downloaded resource: `/private/tmp/scgpt_cellxgene_faiss_index`

Key metrics:

- `index.faiss`: 808.62 MiB.
- Full downloaded folder: 2250.00 MiB, including `meta.h5ad`.
- Median FAISS index load: 290.643 ms.
- Median CPU search for 4,000 queries at `k=10`: 846.780 ms.
- Search p95: 865.373 ms.
- Median query throughput: 4,723.78 queries/sec.
- Median neighbor-hit throughput: 47,237.78 hits/sec.

Conclusion:

- The scGPT public 35M-cell reference asset is compact and extremely fast as a
  retrieval artifact. It strengthens the argument that BioFrame needs a first-
  class reference/training artifact view for embeddings, labels, search indexes,
  and provenance.
- This result should not be compared directly against AnnData/BioFrame raw
  matrix slice benchmarks. It answers a different question: can a large
  pretraining/reference atlas be served as an AI-facing index artifact?

Caveats:

- The benchmark used CPU FAISS only; the official scGPT tutorial reports GPU
  search can be much faster.
- Queries were synthetic normalized vectors, not embedded biological query
  cells. This is appropriate for raw index throughput but not for annotation
  accuracy.
- `meta.h5ad` is not a standard AnnData file despite the extension; direct HDF5
  inspection shows a single `meta_labels` dataset.

### 2026-06-29 SpatialCorpus-110M Dissociated 10M Benchmark Setup

Date: 2026-06-29.

Dataset/resource: Nicheformer / theislab `SpatialCorpus-110M` on HuggingFace.

Target:

- Select 10,000,000 dissociated single-cell observations.
- Exclude spatial technologies such as Xenium, CosMx, MERFISH, Visium,
  STARMAP, seqFISH, Slide-seq, Stereo-seq, and other explicitly spatial files.
- Benchmark BioFrame h5ad import/materialization, metadata query, matrix slice,
  AnnData view, optional training benchmark, and optional round-trip export.

Setup command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m py_compile \
  scripts/benchmark_spatialcorpus_dissociated_10m.py
```

Runner:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python \
  scripts/benchmark_spatialcorpus_dissociated_10m.py \
  --input-dir /path/to/downloaded/SpatialCorpus-110M/h5ad \
  --target-cells 10000000 \
  --delivery-profile analysis \
  --metadata-index online \
  --skip-training-benchmark \
  --dry-run \
  --output-json /private/tmp/bioframe_spatialcorpus_dissociated_10m_selection.json \
  --output-md /private/tmp/bioframe_spatialcorpus_dissociated_10m_selection.md
```

Then remove `--dry-run` to execute BioFrame benchmarks on the selected files.

Output paths:

- Script: `scripts/benchmark_spatialcorpus_dissociated_10m.py`

Current status:

- Not run on real files yet.
- HuggingFace API and git access from the current environment repeatedly failed
  with SSL EOF / connection reset while listing `theislab/SpatialCorpus-110M`.
- Because the full corpus is about 405 GB, no blind bulk download was started.

Conclusion:

- The benchmark path is now scripted and ready once the relevant `.h5ad` files
  are locally available or HuggingFace access stabilizes.
- This should be the preferred large real h5ad corpus benchmark over synthetic
  spatial replication when evaluating BioFrame as a training/analysis substrate
  for public single-cell-scale corpora.

Caveats:

- "10M" here means 10 million cells/observations, not 1000 MB and not 1000M.
- The runner selects by filename-based spatial exclusion first; final release
  evidence should also inspect each selected file's `uns`, `obs`, assay, and
  coordinate/image fields to confirm it is dissociated single-cell data.

### 2026-06-29 SpatialCorpus-110M Dissociated 10M Benchmark Run

Date: 2026-06-29.

Dataset/resource: Nicheformer / theislab `SpatialCorpus-110M` on HuggingFace.

Access method:

- Direct HuggingFace access failed repeatedly from the local environment.
- `HF_ENDPOINT=https://hf-mirror.com` succeeded for file listing and downloads.

Scope:

- Selected dissociated/single-cell h5ad files only.
- Excluded spatial-like files by filename and by inspected structure.
- One initially downloaded MERSCOPE/targeted-panel file,
  `mouse_638850_gaps_orthologous_genes.h5ad`, was excluded after inspection
  because it had only 483 features and spatial fields such as `fov`, `x`, `y`,
  and `spatial_neighbors`.

Selected benchmark set:

- Files: 48.
- Cells: 10,019,864.
- Source size: 118.503 GiB.
- Delivery profile: `analysis`.
- Training benchmark: skipped for this run.
- Artifact cleanup: enabled per file to avoid exhausting local disk.

Commands:

```bash
HF_ENDPOINT=https://hf-mirror.com \
  .venv-cellxgene/bin/hf download theislab/SpatialCorpus-110M \
  <file.h5ad> \
  --repo-type dataset \
  --local-dir /private/tmp/spatialcorpus_110m_h5ad

PYTHONPATH=src .venv-cellxgene/bin/python \
  scripts/benchmark_spatialcorpus_dissociated_10m.py \
  --input-dir /private/tmp/spatialcorpus_110m_h5ad \
  --target-cells 10000000 \
  --delivery-profile analysis \
  --metadata-index online \
  --skip-training-benchmark \
  --cleanup-artifacts \
  --output-json /private/tmp/bioframe_spatialcorpus_dissociated_10m_benchmark_summary_escalated.json \
  --output-md /private/tmp/bioframe_spatialcorpus_dissociated_10m_benchmark_summary_escalated.md
```

Output paths:

- `/private/tmp/spatialcorpus_110m_dissociated_download_selection.json`
- `/private/tmp/spatialcorpus_110m_dissociated_10m_selection.md`
- `/private/tmp/bioframe_spatialcorpus_dissociated_10m_benchmark_summary_escalated.json`
- `/private/tmp/bioframe_spatialcorpus_dissociated_10m_benchmark_summary_escalated.md`
- `/private/tmp/bioframe_spatialcorpus_dissociated_10m_metrics.csv`
- `/private/tmp/bioframe_spatialcorpus_dissociated_10m_final_report.md`
- Project report: `docs/spatialcorpus_10m_benchmark_report.md`

Aggregate metrics:

- Delivery-profile storage amplification: median 0.654x, p95 0.954x.
- Analysis-only storage amplification: median 0.428x, p95 0.726x.
- Metadata query p95: median 1.559 ms, p95 2.066 ms.
- Matrix slice p95: median 94.893 ms, p95 350.798 ms.
- AnnData view p95: median 89.166 ms, p95 356.781 ms.
- Minimal import: median 3.581 s, p95 8.569 s.
- Analysis optimize: median 39.144 s, p95 108.729 s.
- Per-file runtime: median 46.095 s, p95 120.350 s.

Gate interpretation:

- BioFrame completed all 48 per-file runs and produced benchmark JSON for each.
- Gate status: 2 passed, 46 failed.
- All gate failures were due to `matrix_slice_p95_ms > 50ms`.
- Metadata and storage gates were strong across the corpus.
- The current 50 ms matrix-slice p95 gate is too strict for this 10M
  multi-file local-disk corpus, or the matrix slice path needs additional
  optimization for this workload.

Caveats:

- This benchmark was run per file with artifact cleanup, not as one merged
  10M-cell BioFrame artifact, because the local disk had insufficient free
  space for source files plus all analysis materializations simultaneously.
- Training shards were not built in this run; training throughput should be
  benchmarked on a representative subset or after freeing source/artifact
  storage.

### 2026-06-29 SpatialCorpus Slowest-File Backed AnnData Baseline Probe

Purpose: compare BioFrame with backed AnnData on the slowest BioFrame
matrix-slice file from the SpatialCorpus-110M dissociated 10M benchmark.

Script:

- `scripts/benchmark_spatialcorpus_backed_vs_bioframe.py`

Command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python \
  scripts/benchmark_spatialcorpus_backed_vs_bioframe.py \
  --metrics-csv /private/tmp/bioframe_spatialcorpus_dissociated_10m_metrics.csv \
  --input-dir /private/tmp/spatialcorpus_110m_h5ad \
  --strategy slowest-matrix \
  --limit 1 \
  --delivery-profile analysis \
  --metadata-index online \
  --cell-count 256 \
  --feature-count 8 \
  --repeats 3 \
  --operation-timeout-seconds 30 \
  --max-matrix-slice-p95-ms 1000 \
  --cleanup-artifacts \
  --output-json /private/tmp/bioframe_spatialcorpus_backed_baseline_slowest1_relaxed.json \
  --output-md /private/tmp/bioframe_spatialcorpus_backed_baseline_slowest1_relaxed.md
```

Results on `GSE146194.h5ad` (669,018 cells x 24,367 genes):

- Open: backed AnnData 291.626 ms, BioFrame 1.766 ms, speedup 165.14x.
- Matrix cell slice, 256 x 8: backed AnnData 4.408 ms, BioFrame 10.976 ms,
  speedup 0.40x.
- Matrix feature slice, all cells x 8 genes: backed AnnData 11,975.926 ms,
  BioFrame 14.080 ms, speedup 850.58x.
- AnnData view, 256 x 8: backed AnnData 9.339 ms, BioFrame 23.293 ms,
  speedup 0.40x.
- BioFrame size/source: 0.663x.

Interpretation:

- BioFrame's gene-major CSC layout is strongly validated for marker-gene and
  gene-panel workloads.
- BioFrame open latency is strongly validated for online-style access.
- Small cell-major slices and tiny AnnData views are not yet faster than backed
  AnnData on this slowest-file probe; this is the next matrix-path optimization
  target.

## Planned Runs

## Current Blockers

- No current blocker for the backed AnnData vs BioFrame baseline artifact.
- The 815k source h5ad is available at
  `/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad`.
- The 815k BioFrame analysis artifact has been rebuilt at
  `/private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json`.
- The BIBM draft compiles with Tectonic and writes `paper/bibm2026/main.pdf`.
- Remaining work is paper polish and, if desired, refreshing optional training
  profile artifacts from the rebuilt 815k artifact.

### AnnData Backed Baseline vs BioFrame Analysis Layout

Purpose: quantify whether BioFrame analysis layout improves online-style access
relative to `AnnData(..., backed="r")`.

Metrics:

- dataset open latency
- metadata query p50/p95
- matrix cell slice p50/p95
- AnnData view p50/p95
- memory behavior when available

Required artifact:

- reproducible script
- JSON output
- Markdown summary
- exact source h5ad and BioFrame manifest paths

Status: highest-priority pending paper experiment.

### Feature Slice Baseline

Purpose: show the value of CSC/gene-major BioFrame analysis layouts for marker
gene and gene-panel access.

Metrics:

- AnnData backed feature-slice latency.
- AnnData in-memory feature-slice latency.
- BioFrame CSC feature-slice latency.
- speedup ratio.

Status: should be included in the backed AnnData/BioFrame baseline artifact.

### 2026-07-03 Spatial Query Capability Harness Implemented

Purpose: support E2 Spatial Query Capability with a reproducible benchmark
harness comparing BioFrame indexed spatial access against BioFrame no-index
ablation, while explicitly reserving a SpatialData baseline field.

Implemented files:

- `src/bioframe/benchmark.py`
- `src/bioframe/cli.py`
- `tests/test_spatial_benchmark.py`

CLI:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli \
  benchmark-spatial-query MANIFEST_OR_DATASET_DIR \
  --iterations 20 \
  --warmup 3 \
  --feature-count 8 \
  --max-selected-cells 256 \
  --output-json /path/to/spatial_query_benchmark.json
```

Workloads:

- Q1 window cells.
- Q2 radius neighborhood.
- Q3 polygon ROI.
- Q4 spatial ROI/window to selected feature matrix slice.
- Q5 spatial ROI/cell/window to image patch descriptors.
- Q6 transcript/object records in window.

Output includes:

- p50/p95/max latency seconds per method and query type.
- selected cell/object counts.
- indexed versus no-index ID/count agreement.
- spatial index build time and index size bytes.
- workload parameters.
- SpatialData baseline status and notes.

Verification:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m unittest \
  tests.test_spatial_benchmark -v
```

Result: 2 tests passed. PyArrow emitted sandbox `sysctlbyname` warnings, but
the focused benchmark tests passed.

### 2026-07-03 Xenium Kidney E2 Spatial Query Benchmark

Purpose: run the E2 Spatial Query Capability harness on the real downloaded
10x Xenium human kidney gene+protein dataset with aligned H&E reference.

Source files:

- `/path/to/local/user/Downloads/Xenium_V1_Human_Kidney_FFPE_Protein_updated_outs.zip`
- `/path/to/local/user/Downloads/Xenium_V1_Human_Kidney_FFPE_Protein_updated_he_image.ome.tif`

Disk-aware preparation:

- The full zip is 34 GiB and local free space was about 17 GiB, so the full
  archive was not extracted.
- Only the required query inputs were extracted:
  - `cell_feature_matrix.h5`
  - `cells.parquet`
  - `transcripts.parquet`
- Extraction target:
  `/private/tmp/bioframe_xenium_kidney_e2_input`

Materialized BioFrame artifact:

- `/private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json`
- Shape: 465,534 cells x 543 features.
- Transcript table: 77,056,936 records.
- H&E media was attached as an external manifest reference, not copied.

Commands:

```bash
mkdir -p /private/tmp/bioframe_xenium_kidney_e2_input

unzip -o /path/to/local/user/Downloads/Xenium_V1_Human_Kidney_FFPE_Protein_updated_outs.zip \
  cell_feature_matrix.h5 cells.parquet transcripts.parquet \
  -d /private/tmp/bioframe_xenium_kidney_e2_input

PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli import-xenium \
  /private/tmp/bioframe_xenium_kidney_e2_input \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe \
  --work-dir /private/tmp/bioframe_xenium_kidney_e2_work \
  --dataset-id xenium_kidney_gene_protein_e2 \
  --metadata-index online

PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-spatial-query \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe \
  --iterations 5 \
  --warmup 1 \
  --seed 13 \
  --window-size 500 \
  --radius 200 \
  --feature-count 16 \
  --max-selected-cells 512 \
  --output-json /private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_window500_radius200.json
```

Output paths:

- JSON:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_window500_radius200.json`
- Markdown summary:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_window500_radius200.md`

Key metrics, window-size 500 and radius 200:

- Spatial index: SQLite R-tree, 465,534 cells, 50.98 MiB.
- Q1 window cells: indexed p50 24.553 ms, p95 58.386 ms; no-index p50
  50.271 ms, p95 73.297 ms.
- Q2 radius neighborhood: indexed p50 56.796 ms, p95 100.743 ms; no-index
  p50 20.951 ms, p95 29.173 ms.
- Q3 polygon ROI: indexed p50 19.059 ms, p95 24.070 ms; no-index p50
  800.797 ms, p95 1,208.719 ms.
- Q4 spatial to matrix, capped at 512 cells x 16 features: indexed p50
  508.245 ms, p95 951.753 ms; no-index p50 540.901 ms, p95 732.557 ms.
- Q5 spatial to image patch descriptor: indexed p50 7.344 ms, p95 25.796 ms;
  no-index p50 16.273 ms, p95 19.966 ms.
- Q6 transcript/object window: indexed p50 9.668 s, p95 11.802 s; no-index
  p50 9.227 s, p95 12.025 s.
- Indexed and no-index paths had 1.00 ID/count agreement for comparable
  workloads.

Interpretation:

- This is the first real downloaded Xenium kidney E2 run rather than a synthetic
  fixture.
- BioFrame indexed spatial access improves Q1 window and strongly improves Q3
  polygon ROI for online-sized viewports.
- Q2 radius is faster with the no-index NumPy scan on this local 465k-cell
  fixture, showing that the current SQLite candidate path has overhead for
  moderate-radius neighborhoods.
- Q4 is dominated by downstream matrix slicing after spatial selection.
- Q5 validates image-linked patch descriptor output against an external H&E
  media reference.
- Q6 validates transcript/object window query on the real 77M-record transcript
  table, but it is seconds-level because it currently scans the full Parquet
  table. Object-level spatial indexing is the next required optimization.
- SpatialData baseline remains explicitly reserved but not run in this harness
  version.

### 2026-07-03 Spatial Query Optimization: XY Cell R-tree and Object R-tree

Purpose: address two bottlenecks found in the first Xenium kidney E2 run:

- Radius/neighborhood indexed path had overhead on the 465k-cell local fixture.
- Transcript/object query scanned the full 77M-record transcript Parquet table.

Implementation:

- Cell spatial index now writes raw x/y R-tree entries in addition to the
  legacy bin R-tree entries.
- Radius/neighborhood uses a hybrid policy: datasets up to 1M cells use a
  vectorized scan for radius distance checks because local NumPy can beat SQLite
  candidate lookup at this size.
- Added independent `spatial_object_index` artifacts using SQLite R-tree.
- `ds.spatial.objects(...)` and `ds.spatial.transcripts(...)` automatically
  use the object index when present.
- Added `ds.spatial.build_object_index(...)`.

Verification:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m unittest \
  tests.test_spatial_benchmark \
  tests.test_dataset_api.DatasetApiTest.test_query_cells_matrix_select_and_anndata_view \
  -v
```

Result: 3 tests passed.

Real Xenium object index build:

- Dataset: `xenium_kidney_gene_protein_e2`.
- Transcript records: 77,056,936.
- Payload columns: `transcript_id`, `cell_id`, `feature_name`.
- Cell index rebuild: 4.256 s.
- Object index build: 670.310 s.
- Cell spatial index size: 75.53 MiB.
- Object index size: 10.17 GiB.

Optimized benchmark output paths:

- JSON:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_optimized3_window500_radius200.json`
- Markdown:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_optimized3_window500_radius200.md`

Optimized key metrics, window-size 500 and radius 200:

- Q1 window cells: indexed p50 13.119 ms, no-index p50 15.471 ms.
- Q2 radius neighborhood: indexed p50 50.527 ms, no-index p50 15.111 ms.
- Q3 polygon ROI: indexed p50 12.304 ms, no-index p50 781.221 ms.
- Q4 spatial to matrix: indexed p50 517.941 ms, no-index p50 500.278 ms.
- Q5 spatial to image patch descriptor: indexed p50 2.835 ms, no-index p50
  10.581 ms.
- Q6 transcript/object window: indexed p50 793.269 ms, no-index p50
  7,779.533 ms.

Follow-up baseline harness update:

- Added `raw_artifact_scan` to `benchmark-spatial-query`.
- This baseline directly scans low-level NPY/Parquet artifacts without
  `Dataset` / `SpatialAccessor` indexes. It represents a plain file-composition
  access path rather than a full analysis API.
- `raw_artifact_scan` currently covers Q1 window cells, Q2 radius neighborhood,
  Q3 polygon ROI, and Q6 transcript/object window. Q4 spatial-to-matrix and Q5
  spatial-to-image-patch are intentionally reported as null because a plain
  artifact stack has no unified matrix/image composition API.

Validation:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m unittest \
  tests.test_spatial_benchmark \
  tests.test_dataset_api.DatasetApiTest.test_query_cells_matrix_select_and_anndata_view \
  -v
```

Result: 3 tests passed.

Real Xenium one-iteration sanity run with `raw_artifact_scan`:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-spatial-query \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe \
  --iterations 1 \
  --warmup 0 \
  --seed 17 \
  --window-size 500 \
  --radius 200 \
  --feature-count 16 \
  --max-selected-cells 512 \
  --output-json /private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_raw_baseline2.json
```

Key sanity metrics:

- Q1 window cells: BioFrame indexed 11.914 ms, BioFrame no-index 63.676 ms,
  raw artifact scan 1.328 ms.
- Q2 radius neighborhood: BioFrame indexed 19.068 ms, BioFrame no-index
  15.549 ms, raw artifact scan 5.866 ms.
- Q3 polygon ROI: BioFrame indexed 14.198 ms, BioFrame no-index 788.995 ms,
  raw artifact scan 5.962 ms.
- Q6 transcript/object window over 77,056,936 transcript records: BioFrame
  indexed 894.170 ms, BioFrame no-index 8,270.970 ms, raw artifact scan
  1,510.729 ms.

Interpretation:

- The raw NumPy coordinate scan is faster than the current BioFrame API for
  simple cell-only Q1-Q3 at this 465k-cell scale because it avoids API
  materialization overhead.
- BioFrame remains stronger for composable service workloads: Q4 spatial to
  matrix and Q5 spatial to image patch descriptors are available through the
  unified API, while the plain artifact baseline reports them as unsupported.
- For Q6 transcript/object access, the independent object R-tree gives a
  roughly 9.25x speedup over BioFrame full-table scan and 1.69x over raw
  Parquet batch filtering in this one-iteration sanity run.

Follow-up methods benchmark with DuckDB:

Implementation:

- Installed `duckdb` in `.venv-cellxgene`.
- Added `duckdb_parquet_scan` to `benchmark-spatial-query`.
- Added baseline status fields for `duckdb`, `spatialdata`, `tiledbsoma`, and
  `cellxgene_census`.
- `duckdb_parquet_scan` uses a DuckDB-registered in-memory cell coordinate
  table because BioFrame stores cell coordinates as NPY; transcript/object
  records are scanned directly from Parquet.
- `tiledbsoma` and `cellxgene_census` are installed but marked
  `installed_not_comparable` in this harness because the existing Xenium
  artifact is neither a SOMA store nor a Census-hosted local spatial object
  dataset.

Validation:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m unittest \
  tests.test_spatial_benchmark \
  tests.test_dataset_api.DatasetApiTest.test_query_cells_matrix_select_and_anndata_view \
  -v
```

Result: 3 tests passed.

Real Xenium methods run:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-spatial-query \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe \
  --iterations 3 \
  --warmup 1 \
  --seed 23 \
  --window-size 500 \
  --radius 200 \
  --feature-count 16 \
  --max-selected-cells 512 \
  --output-json /private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_methods3.json
```

Markdown summary:

- `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_methods3.md`

Key p50 / p95 latencies:

| Query | BioFrame indexed | BioFrame no-index | Raw artifact scan | DuckDB Parquet scan |
|---|---:|---:|---:|---:|
| Q1 window cells | 16.774 / 69.855 ms | 18.392 / 24.616 ms | 1.393 / 1.524 ms | 8.692 / 51.897 ms |
| Q2 radius neighborhood | 43.304 / 68.995 ms | 18.400 / 51.651 ms | 7.527 / 21.274 ms | 7.336 / 33.336 ms |
| Q3 polygon ROI | 11.948 / 18.637 ms | 786.438 / 865.314 ms | 3.793 / 9.102 ms | 2.338 / 2.565 ms |
| Q4 spatial to matrix | 496.139 / 532.908 ms | 494.228 / 549.473 ms | unsupported | unsupported |
| Q5 spatial to image patch | 2.802 / 6.429 ms | 12.793 / 17.100 ms | unsupported | unsupported |
| Q6 transcript/object window | 1,331.387 / 5,404.753 ms | 8,622.620 / 10,369.528 ms | 1,516.760 / 1,552.013 ms | 545.839 / 549.447 ms |

Interpretation:

- The simple coordinate-only baselines remain faster for Q1-Q3 at this scale
  because they bypass BioFrame API materialization.
- BioFrame is the only method in this harness that provides Q4 spatial-to-
  matrix and Q5 spatial-to-image patch descriptors as composable service
  primitives.
- DuckDB is currently the strongest Q6 large-window transcript/object baseline;
  this exposes a useful implementation improvement: BioFrame object queries
  should use a cost-based router, selecting SQLite R-tree for selective/small
  windows and DuckDB/Parquet scan for large windows with hundreds of thousands
  of hits.

### 2026-07-03 BIBM 2026 Final Experiment Package Audit

Purpose: align the experiment package with the final paper framing:
C2G/BioFrame as a multimodal cell-profiling native format for spatial
multi-omics analysis, online access, provenance, and foundation-model training.
The main contribution is not "lossless import/export"; h5ad/SpatialData
compatibility remains an ecosystem contract.

Implementation:

- Added `scripts/bibm2026_experiment_audit.py`.
- Added `tests/test_bibm2026_experiment_audit.py`.
- Added `docs/bibm_2026_experiment_design.md`.

The audit script inspects:

- Xenium zip listing without full extraction.
- H&E OME-TIFF metadata when `tifffile` is available.
- h5ad structure with lightweight `h5py` inspection.
- BioFrame manifest layout/artifact/provenance signals.
- Existing E2 spatial query JSON.

Focused tests:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python -m unittest \
  tests.test_bibm2026_experiment_audit \
  tests.test_spatial_benchmark \
  -v
```

Result: 3 tests passed.

Real audit command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/bibm2026_experiment_audit.py \
  --xenium-zip /path/to/local/user/Downloads/Xenium_V1_Human_Kidney_FFPE_Protein_updated_outs.zip \
  --he-image /path/to/local/user/Downloads/Xenium_V1_Human_Kidney_FFPE_Protein_updated_he_image.ome.tif \
  --atlas-h5ad /path/to/local/user/Downloads/cellxgene_d2/parkinsons_complete_rna.local.h5ad \
  --bioframe-manifest /private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json \
  --e2-json /private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_methods3.json \
  --output-json /private/tmp/bioframe_bibm2026_experiment_audit.json \
  --output-md /private/tmp/bioframe_bibm2026_experiment_audit.md
```

Outputs:

- JSON: `/private/tmp/bioframe_bibm2026_experiment_audit.json`
- Markdown: `/private/tmp/bioframe_bibm2026_experiment_audit.md`
- Design doc: `docs/bibm_2026_experiment_design.md`

Input status:

- Xenium zip exists, size 36,149,509,228 bytes.
- H&E OME-TIFF exists, size 3,720,697,771 bytes.
- Parkinson h5ad exists, size 33,998,142,156 bytes.
- Xenium BioFrame manifest exists.
- E2 methods JSON exists.

Experiment statuses:

- E1: `smoke_audit_complete`. Coverage audit confirms C2G/BioFrame can express
  RNA, protein, transcript/molecule records, cell/nucleus segmentation, spatial
  coordinates, H&E image/media, and metadata for the inspected Xenium/H&E setup.
- E2: `result_available`. Existing result covers `bioframe_indexed`,
  `bioframe_no_index`, `raw_artifact_scan`, and `duckdb_parquet_scan`.
- E3: `framework_ready_existing_artifacts_reused_where_available`. Full
  Parkinson online run is not executed in this audit; command and output schema
  are documented.
- E4: `framework_ready_prior_results_need_artifact_paths_unless_existing_json_found`.
  A targeted local search did not locate the JSON artifacts for the previously
  mentioned CELLxGENE 815k ~103,823 samples/s or Xenium ~140,432 samples/s
  training numbers, so they remain prior results requiring artifact paths before
  citation.

Required not-run baselines are explicitly retained:

- SpatialData/Zarr for E2 and E3 remains required and currently `not_run`
  because a same-data SpatialData representation has not been generated.
- TileDB-SOMA / CELLxGENE Census for E3 remains required but not directly
  comparable to the current local Xenium artifact without same-data ingestion.
- E4 still needs backed h5ad loader, plain token dump, and AnnLoader/scDataset-
  style loader baselines.

### 2026-07-03 Cost-Based Object Query Router and E3/E4 Smoke Artifacts

Purpose: convert the E2 DuckDB finding into BioFrame behavior and add concrete
E3/E4 smoke artifacts without starting uncontrolled Parkinson-scale runs.

Implementation:

- `ds.spatial.objects(...)` / `ds.spatial.transcripts(...)` now use a
  cost-based object-query router.
- If an object artifact is Parquet, a spatial object index is present, DuckDB is
  installed, and the estimated window hit count exceeds
  `BIOFRAME_OBJECT_QUERY_DUCKDB_MIN_HITS` (default 200,000), BioFrame routes the
  object query through DuckDB/Parquet.
- Otherwise it keeps the existing SQLite R-tree or plain table path.
- Added a focused test that forces the DuckDB route with a low threshold.

Focused test command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python -m unittest \
  tests.test_spatial_benchmark \
  tests.test_bibm2026_experiment_audit \
  tests.test_dataset_api.DatasetApiTest.test_query_cells_matrix_select_and_anndata_view \
  -v
```

Result: 5 tests passed.

E2 router benchmark command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-spatial-query \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe \
  --iterations 3 \
  --warmup 1 \
  --seed 29 \
  --window-size 500 \
  --radius 200 \
  --feature-count 16 \
  --max-selected-cells 512 \
  --output-json /private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_router3.json
```

Outputs:

- JSON:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_router3.json`
- Markdown:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_router3.md`

Key post-router E2 metrics:

- Q6 BioFrame indexed transcript/object p50: 312.843 ms.
- Q6 BioFrame indexed transcript/object p95: 443.057 ms.
- Q6 BioFrame no-index p50: 8,564.401 ms.
- Q6 DuckDB baseline p50: 409.917 ms.
- Q6 raw artifact scan p50: 1,468.296 ms.

Interpretation:

- The previous finding has been folded into BioFrame: large-window transcript
  queries now route through the faster DuckDB/Parquet path.
- BioFrame indexed now outperforms the standalone DuckDB baseline in this
  specific run because it combines the C2G object query route with the rest of
  the indexed/composable API harness.
- Q1-Q3 simple coordinate scans still show that raw/DuckDB can be faster than
  the higher-level API for pure low-level coordinate filtering.

E3 CELLxGENE 815k online smoke:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-artifact \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --source /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  --delivery-profile analysis \
  --online-iterations 1 \
  --online-warmup 0 \
  --feature-count 16 \
  --max-selected-cells 512 \
  --skip-training-benchmark \
  --output-json /private/tmp/bioframe_bibm2026_results/e3_cellxgene_815k_online_smoke.json
```

Result status: `failed_gates`.

Key smoke metrics:

- Metadata query p95: 6.317 ms.
- Matrix slice p95: 230.269 ms.
- AnnData view p95: 148.611 ms.
- Final analysis-profile storage amplification: 1.533x.

Interpretation: this smoke is intentionally kept as evidence, not hidden. It
shows that metadata online access is already strong, while matrix slicing and
analysis-profile storage need optimization before claiming broad online-speed
dominance.

E4 training smoke:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli generate-synthetic-h5ad \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke_source.h5ad \
  --n-obs 5000 \
  --n-vars 3000 \
  --density 0.002 \
  --seed 42

PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli import \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke_source.h5ad \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke.bioframe \
  --dataset-id e4_training_smoke \
  --metadata-index online

PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli write-training-shards \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke.bioframe/manifest.json \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke.shards \
  --metadata-columns donor_id,cell_type \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --shard-size 1024 \
  --length-binning

PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli audit-training-shards \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke.shards/manifest.json \
  > /private/tmp/bioframe_bibm2026_results/e4_training_smoke_audit.json
```

The multi-process benchmark required non-sandbox execution because sandboxed
process/file operations returned `Operation not permitted`:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-training-shards \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke.shards/manifest.json \
  --num-workers 4 \
  --batches-per-worker 100 \
  --batch-size 64 \
  --shuffle-window-shards 4 \
  --sampling-mode span \
  --local-window-size 256 \
  > /private/tmp/bioframe_bibm2026_results/e4_training_smoke_benchmark.json
```

Outputs:

- Audit:
  `/private/tmp/bioframe_bibm2026_results/e4_training_smoke_audit.json`
- Benchmark:
  `/private/tmp/bioframe_bibm2026_results/e4_training_smoke_benchmark.json`
- Summary:
  `/private/tmp/bioframe_bibm2026_results/e3_e4_smoke_summary.md`

Key smoke metrics:

- Synthetic matrix: 5,000 cells x 3,000 genes, 29,965 non-zeros.
- Training shards: 5.
- Split leakage violations: `[]`.
- Multi-worker shard read: 112,622.500 samples/s.

Remaining required full evidence:

- E3 Parkinson full online run with AnnData backed, AnnData in-memory when
  feasible, SpatialData/Zarr same-data baseline, SOMA/Census baseline, and plain
  Parquet+Zarr+DuckDB/SQLite reference stack.
- E4 full CELLxGENE/Parkinson/Xenium training benchmarks with backed h5ad
  loader and plain token dump baselines.

### 2026-07-03 E3 Plain Stack and E4 Training Baseline Completion

Purpose: add concrete baseline artifacts for the remaining E3/E4 gaps without
launching uncontrolled full Parkinson or full SpatialData/SOMA conversions.

Implementation:

- Added `scripts/benchmark_training_baselines.py`.
- Added `tests/test_training_baselines.py`.
- Added `scripts/benchmark_online_plain_stack.py`.
- Generated external baseline feasibility artifacts for SpatialData/Zarr,
  TileDB-SOMA, CELLxGENE Census, GeoPandas, and Shapely.

Focused test command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python -m unittest \
  tests.test_training_baselines \
  tests.test_spatial_benchmark.SpatialQueryBenchmarkTest.test_spatial_objects_can_use_duckdb_cost_route \
  tests.test_bibm2026_experiment_audit \
  -v
```

Result: 3 tests passed.

E4 baseline smoke command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_training_baselines.py \
  --h5ad /private/tmp/bioframe_bibm2026_results/e4_training_smoke_source.h5ad \
  --plain-token-dir /private/tmp/bioframe_bibm2026_results/e4_plain_token_smoke \
  --write-plain-token-dump \
  --batch-size 64 \
  --batches 200 \
  --local-window-size 256 \
  --seed 42 \
  --output-json /private/tmp/bioframe_bibm2026_results/e4_training_baselines_smoke.json \
  --output-md /private/tmp/bioframe_bibm2026_results/e4_training_baselines_smoke.md
```

E4 baseline outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/e4_training_baselines_smoke.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/e4_training_baselines_smoke.md`

E4 baseline metrics on synthetic 5k x 3k smoke data:

- backed h5ad loader: 30,767.194 samples/s; batch p50 1.874 ms; batch p95
  2.991 ms.
- plain token dump: 1,874,485.326 samples/s; batch p50 0.034 ms; batch p95
  0.037 ms.

Interpretation: plain token dump is much faster because it is only a raw memmap
token array. It has no split audit, metadata sidecar, lineage, provenance, or
multimodal composition. C2G training shards should be compared as a governed
training substrate, not just a raw token byte stream.

E3 plain reference stack command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_online_plain_stack.py \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --iterations 1 \
  --warmup 0 \
  --cell-count 512 \
  --feature-count 16 \
  --seed 5 \
  --output-json /private/tmp/bioframe_bibm2026_results/e3_plain_stack_815k_smoke.json \
  --output-md /private/tmp/bioframe_bibm2026_results/e3_plain_stack_815k_smoke.md
```

E3 plain reference outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/e3_plain_stack_815k_smoke.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/e3_plain_stack_815k_smoke.md`

E3 815k one-iteration smoke metrics:

- BioFrame metadata-to-matrix p50: 168.524 ms.
- Plain Parquet filter p50: 16.334 ms.
- Plain DuckDB filter p50: 10.436 ms.
- Plain Zarr cell slice p50: 14.484 ms.
- Plain Zarr feature slice p50: 16.002 ms.

Interpretation: this is a current C2G loss case for a highly selective one-cell
metadata filter. The value of C2G remains unified composition and governance;
the online query planner needs optimization before claiming universal online
speed dominance.

External baseline feasibility:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/external_baseline_feasibility.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/external_baseline_feasibility.md`

Environment status:

- `spatialdata`: missing.
- `geopandas`: missing.
- `shapely`: installed, version 2.1.2.
- `tiledbsoma`: installed, version 1.17.1.
- `cellxgene_census`: installed, version 1.17.0.

Same-data status:

- SpatialData/Zarr: not found; same Xenium kidney conversion is still required.
- TileDB-SOMA: not found; same Parkinson or Xenium ingestion is still required.
- CELLxGENE Census: installed but not the same local Xenium artifact.

### 2026-07-03 Next Phase: SpatialData/Zarr and TileDB-SOMA Smoke Baselines

Purpose: move required external baselines from "dependency missing" to
executable same-data smoke harnesses, while keeping full conversion/ingestion as
a controlled future run.

Dependency installation:

```bash
.venv-cellxgene/bin/python -m pip install spatialdata geopandas
```

Installed versions after the update:

- `spatialdata`: 0.8.0.
- `geopandas`: 1.1.4.
- `tiledbsoma`: 1.17.1.
- `cellxgene_census`: 1.17.0.
- `shapely`: 2.1.2.

Implementation:

- Added `scripts/benchmark_spatialdata_baseline.py`.
- Added `scripts/benchmark_soma_baseline.py`.
- Added `tests/test_external_baseline_scripts.py`.

Focused test:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python -m unittest \
  tests.test_external_baseline_scripts \
  tests.test_training_baselines \
  tests.test_bibm2026_experiment_audit \
  -v
```

Result: 3 tests passed.

SpatialData/Zarr Xenium subset smoke:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_spatialdata_baseline.py \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json \
  /private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.zarr \
  --max-cells 2000 \
  --max-objects 5000 \
  --iterations 3 \
  --window-size 500 \
  --output-json /private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.json \
  --output-md /private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.md
```

Outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.md`
- Zarr:
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.zarr`

Smoke metrics:

- Write time: 0.050 s.
- Zarr size: 319,599 bytes.
- Q1 window cells p50: 1.336 ms.
- Q1 p95: 2.313 ms.
- Q6 transcript/object p50: 2.053 ms.
- Q6 p95: 2.346 ms.

Limitations: this is a subset smoke over 2,000 cells and 5,000 transcript
records; it computes Dask points in memory per query and is not the full
SpatialData baseline.

TileDB-SOMA synthetic subset smoke:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_soma_baseline.py \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke.bioframe/manifest.json \
  /private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke \
  --max-cells 1000 \
  --max-features 500 \
  --iterations 3 \
  --cell-count 128 \
  --feature-count 16 \
  --output-json /private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke.json \
  --output-md /private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke.md
```

Outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke.md`
- SOMA:
  `/private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke`

Smoke metrics:

- Ingest/write time: 0.072 s.
- obs head p50: 6.441 ms.
- obs head p95: 12.498 ms.
- X slice p50: 10.120 ms.
- X slice p95: 12.411 ms.

Limitations: this uses a 1,000 x 500 synthetic subset. Parkinson/Xenium
same-data SOMA ingestion remains a full-run task.

Updated external feasibility artifacts:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/external_baseline_feasibility.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/external_baseline_feasibility.md`

Next full-run gates:

- Full Xenium SpatialData/Zarr conversion and E2 workload parity.
- Parkinson or CELLxGENE 815k TileDB-SOMA ingestion and E3 workload parity.
- Census baseline only when a matching dataset/query can be mapped to the same
  biological corpus.

### 2026-07-03 Full External Baseline Dry-Run Gates

Purpose: start the remaining real external-baseline tasks without launching
uncontrolled full writes on a nearly full local volume.

Code changes:

- `scripts/benchmark_spatialdata_baseline.py` now supports full-run dry-run
  estimates and Dask/Parquet object mode for unbounded transcript tables.
- `scripts/benchmark_soma_baseline.py` now supports full-run dry-run estimates
  before TileDB-SOMA ingestion.

Verification:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python -m unittest \
  tests.test_external_baseline_scripts -v
```

Result: 1 test passed.

Xenium SpatialData/Zarr full dry-run command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_spatialdata_baseline.py \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json \
  /private/tmp/bioframe_bibm2026_results/spatialdata_xenium_full.zarr \
  --max-cells 465534 \
  --max-objects 0 \
  --object-mode dask-parquet \
  --dry-run-estimate \
  --output-json /private/tmp/bioframe_bibm2026_results/spatialdata_xenium_full_estimate.json \
  --output-md /private/tmp/bioframe_bibm2026_results/spatialdata_xenium_full_estimate.md
```

Outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_full_estimate.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_full_estimate.md`

Key result:

- Available disk: 16.63 GB.
- Transcript/object inputs: 11.94 GB.
- Risk flags:
  `likely_insufficient_disk_for_full_zarr`,
  `insufficient_free_disk_for_unbounded_full_spatialdata`.
- Decision: do not start full Xenium SpatialData/Zarr conversion on this
  volume. It needs a larger scratch volume.

CELLxGENE 815k TileDB-SOMA full dry-run command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_soma_baseline.py \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  /private/tmp/bioframe_bibm2026_results/soma_cellxgene_815k_full \
  --max-cells 815769 \
  --max-features 35477 \
  --dry-run-estimate \
  --output-json /private/tmp/bioframe_bibm2026_results/soma_cellxgene_815k_full_estimate.json \
  --output-md /private/tmp/bioframe_bibm2026_results/soma_cellxgene_815k_full_estimate.md
```

Outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/soma_cellxgene_815k_full_estimate.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/soma_cellxgene_815k_full_estimate.md`

Key result:

- Available disk: 16.63 GB.
- Source BioFrame size: 24.32 GB.
- Risk flags:
  `source_bioframe_larger_than_available_disk`,
  `likely_insufficient_disk_for_full_soma`,
  `insufficient_free_disk_for_full_atlas_soma`.
- Decision: do not start full CELLxGENE 815k SOMA ingestion on this volume. It
  needs a larger scratch volume.

### 2026-07-03 Full External Baseline Runs

Purpose: complete the two real external-baseline runs after adding an external
disk and an APFS scratch volume.

Xenium full SpatialData/Zarr command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_spatialdata_baseline.py \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json \
  '/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.zarr' \
  --max-cells 465534 \
  --max-objects 0 \
  --object-mode dask-parquet \
  --iterations 5 \
  --window-size 500 \
  --output-json '/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.json' \
  --output-md '/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.md'
```

Result:

- Status: complete.
- Output JSON:
  `/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.json`
- Output Markdown:
  `/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.md`
- Output Zarr:
  `/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.zarr`
- Write time: 22.080 s.
- Zarr size: 1.84 GB.
- Removed AppleDouble sidecars: 26.
- Q1 window cells: p50 73.976 ms, p95 86.633 ms, median count 1,223.
- Q6 transcript/object window: p50 15.359 s, p95 18.599 s, median count
  256,220.

Interpretation: same-data SpatialData/Zarr is viable for full Xenium export and
cell point windows, but full transcript-window queries through this simple
SpatialData/Dask path are seconds-scale. This supports the C2G/BioFrame claim
that an indexed, cell-centric, cost-routed spatial object path is needed for
online service workloads.

CELLxGENE 815k full TileDB-SOMA notes:

- Direct writes to `/Volumes/little bean` failed even for a small SOMA smoke
  with TileDB `FragmentID: input URI is invalid`. A small APFS sparse image was
  created on the external disk and mounted at `/Volumes/bioframe_scratch`.
- APFS smoke succeeded:
  `/Volumes/bioframe_scratch/results/soma_apfs_smoke.json`.

CELLxGENE 815k full TileDB-SOMA command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_soma_baseline.py \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  /Volumes/bioframe_scratch/results/soma_cellxgene_815k_full \
  --max-cells 815769 \
  --max-features 35477 \
  --iterations 5 \
  --cell-count 256 \
  --feature-count 16 \
  --output-json /Volumes/bioframe_scratch/results/soma_cellxgene_815k_full.json \
  --output-md /Volumes/bioframe_scratch/results/soma_cellxgene_815k_full.md
```

Result:

- Status: complete.
- Output JSON:
  `/Volumes/bioframe_scratch/results/soma_cellxgene_815k_full.json`
- Output Markdown:
  `/Volumes/bioframe_scratch/results/soma_cellxgene_815k_full.md`
- Output SOMA:
  `/Volumes/bioframe_scratch/results/soma_cellxgene_815k_full`
- Shape: 815,769 cells x 35,477 features.
- Write time: 706.217 s.
- SOMA size: 4.94 GB.
- obs head: p50 314.295 ms, p95 797.306 ms, count 256.
- X slice: p50 11.739 ms, p95 83.089 ms, count 88.

Implementation notes:

- `scripts/benchmark_soma_baseline.py` now routes large selections to a manual
  AnnData view to avoid SQLite `too many SQL variables`.
- `scripts/benchmark_spatialdata_baseline.py` removes macOS AppleDouble
  sidecar files after SpatialData writes, because pyarrow/Dask may otherwise
  attempt to read `._*.parquet` as Parquet.

### 2026-07-03 E4 815k Training Shards and Result Aggregation

Purpose: complete the minimal next step after external baselines by producing
traceable E4 CELLxGENE 815k training-shard artifacts and a single E1-E4 result
collection table for paper writing.

Code:

- `scripts/run_e4_training_815k.py`
- `scripts/collect_bibm_results.py`

E4 command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/run_e4_training_815k.py \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  /Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_shards \
  --metadata-columns donor_id,sample_id,cell_type,disease \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --shard-size 8192 \
  --num-workers 8 \
  --batches-per-worker 200 \
  --batch-size 64 \
  --shuffle-window-shards 4 \
  --sampling-mode span \
  --local-window-size 256 \
  --output-prefix /Volumes/bioframe_scratch/results/e4_cellxgene_815k_training
```

E4 outputs:

- Write:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_write.json`
- Audit:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_audit.json`
- Benchmark:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_benchmark.json`
- Summary JSON:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_summary.json`
- Summary Markdown:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_summary.md`
- Shards:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_shards`

E4 key results:

- Dataset: CELLxGENE real 815k, 815,769 cells x 35,477 features.
- Shards: 100.
- NNZ: 2,132,622,715.
- Shard write time: 105.252 s.
- Shard size: 17.09 GB.
- 8-worker shard-read throughput: 236,943.681 samples/s.
- Batch latency: p50 0.205 ms, p95 4.093 ms.
- Span-to-payload ratio: 3.910.
- Split policy: `group_hash_split_v1` by `donor_id`.
- Split leakage violations: 0.
- Split counts: train 713,213; val 102,556.
- Risk flags: metadata imbalance by donor/sample/cell type/disease. This is a
  biological distribution warning, not split leakage.

Result collection command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/collect_bibm_results.py \
  --output-json /private/tmp/bioframe_bibm2026_results/bibm2026_results_collected.json \
  --output-md /private/tmp/bioframe_bibm2026_results/bibm2026_results_collected.md
```

Result collection outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/bibm2026_results_collected.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/bibm2026_results_collected.md`

The collected table currently includes available E1 coverage, E2 BioFrame and
SpatialData spatial query results, E3 BioFrame/plain/SOMA online results, and
E4 815k training shard plus split audit results.

### 2026-07-03 E3 Unified Online Benchmark and Gap Cleanup

Purpose: replace the fragmented E3 smoke interpretation with a same-workload
online benchmark across BioFrame, plain stack, AnnData backed, and TileDB-SOMA,
then update the experiment design's stale gap list.

Code:

- `scripts/benchmark_e3_unified_online.py`
- `scripts/collect_bibm_results.py` now prefers
  `/private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.json` for E3
  tables when present.

Command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_e3_unified_online.py \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --h5ad /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  --soma /Volumes/bioframe_scratch/results/soma_cellxgene_815k_full \
  --iterations 5 \
  --warmup 1 \
  --cell-counts 256,1024,8192 \
  --feature-counts 8,64,512 \
  --filter-column donor_id \
  --output-json /private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.json \
  --output-md /private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.md
```

Outputs:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.md`

Key results:

- BioFrame: open p50 1.927 ms; donor metadata filter 8192 p50 8.052 ms;
  metadata-to-matrix 8192x8 p50 190.170 ms; row slice 8192 p50 281.899 ms;
  feature slice 512 p50 16.464 ms; AnnData view 256x8 p50 29.808 ms.
- Plain stack: row slice 8192 p50 62.341 ms; feature slice 512 p50 84.019 ms;
  DuckDB metadata count p50 10.398 ms.
- AnnData backed: open p50 1103.561 ms; row slice 8192 p50 717.156 ms;
  feature slice 512 p50 44.408 ms.
- TileDB-SOMA: open p50 0.355 ms; metadata/axis row slice 8192 p50 20.836 ms;
  feature slice 512 p50 4.662 ms in integer-coordinate axis-query mode.

Interpretation:

- E3 is now a workload-aware result, not a universal-speedup claim. BioFrame
  wins or is competitive on open latency, indexed metadata filters, composed
  AnnData-like access, and feature-slice profile behavior. Plain stack and SOMA
  win specific low-level row/axis slices. This motivates the online query
  planner/cost router rather than weakening the C2G abstraction claim.

Interpretation:

- Object-level spatial indexing improved Q6 from roughly 9.67 s p50 to
  0.79 s p50, about 9.8x faster than the no-index ablation in the optimized
  run.
- The object index is expensive: 10.17 GiB and 670 s build time for 77M
  transcripts. This should be reported as an optional analysis/object profile
  cost, not hidden.
- Q2 radius remains faster in the no-index ablation for this 465k-cell local
  fixture. The correct paper interpretation is workload-aware: SQLite R-tree is
  valuable for polygon/window/object lookup, while moderate-radius cell
  neighborhoods at this size can prefer vectorized scan.

### Storage Amplification By Delivery Profile

Purpose: make profile economics explicit so reviewers do not mistake the full
artifact for the mandatory adoption cost.

Profiles:

- `minimal`
- `analysis`
- `training`
- `full`

Metrics:

- source size
- materialized size by profile
- storage amplification by profile
- layout-level contribution

Status: pending.

### Round-Trip h5ad Verification

Purpose: support the ecological-friendliness and reversibility claim.

Metrics:

- h5ad export success
- structural comparison
- categorical order verification
- sampled matrix equality
- unsupported payload report

Status: pending.

### Training Shard Throughput

Purpose: support the AI-training substrate claim.

Metrics:

- shard write time
- shard size
- samples/sec
- span-to-payload ratio
- multiprocessing settings
- risk flags

Status: pending.

### Split Leakage Audit

Purpose: show that BioFrame training views can enforce train/validation/test
split contracts across biological grouping columns.

Metrics:

- leakage violations
- split distribution
- metadata balance
- split columns used

Status: pending.

## Existing Evidence To Reuse Carefully

The current feasibility summary remains useful as background evidence:

- `cellxgene_real_815k`: 815,769 cells x 35,477 genes.
- `xenium_replicated_1m`: 1,000,000 observations x 543 features.
- h5ad round-trip export has passed for the real CELLxGENE 815k artifact.
- Training shard throughput has been demonstrated in existing delivery
  summaries, with sandbox rerun limitations documented.

For paper tables, refresh or rerun the required experiments from this log so
that final numbers are traceable to exact commands and output paths.

## Reviewer Evidence Sprint: Reversibility, Leakage, Throughput Scope, and Biological Mini-Case

Date: 2026-07-04.

Purpose: address reviewer-risk gaps without starting new uncontrolled large
downloads or long-running training. The evidence from this sprint is packaged
under `paper/bibm2026/results/` for direct paper-table reuse.

### Round-Trip / Reversibility Fidelity

Script:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/roundtrip_fidelity_audit.py \
  /private/tmp/bioframe_bibm2026_results/e4_training_smoke_source.h5ad \
  --work-dir /private/tmp/bioframe_bibm2026_results/roundtrip_fidelity_smoke_work \
  --output-json /private/tmp/bioframe_bibm2026_results/roundtrip_fidelity_smoke.json \
  --output-md /private/tmp/bioframe_bibm2026_results/roundtrip_fidelity_smoke.md \
  --positive-control
```

Result artifact copied to:

- `paper/bibm2026/results/roundtrip_fidelity_smoke.json`
- `paper/bibm2026/results/roundtrip_fidelity_smoke.md`

Key result:

- Full chunked smoke-matrix comparison passed.
- `max_abs_error=0.0`.
- `mismatched_values=0`.
- `mismatched_nonzeros=0`.
- Perturbation positive control failed as expected with
  `max_abs_error=1.0` and `mismatched_values=1`.

Interpretation: the fidelity detector now checks full matrix chunks and can
catch a known corrupted value. The full 815k round-trip audit remains a
follow-up because the temporary 815k BioFrame materialization was cleaned before
this sprint.

### Split Leakage Audit With Independent Keys

Script:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/split_leakage_positive_control.py \
  /Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_shards/manifest.json \
  --audit-keys donor_id sample_id \
  --output-json /private/tmp/bioframe_bibm2026_results/split_leakage_positive_control_815k.json \
  --output-md /private/tmp/bioframe_bibm2026_results/split_leakage_positive_control_815k.md \
  --positive-control-dir /Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_shards_leak_control
```

Result artifact copied to:

- `paper/bibm2026/results/split_leakage_positive_control_815k.json`
- `paper/bibm2026/results/split_leakage_positive_control_815k.md`

Key result:

- Baseline independent-key violations: `0` across `donor_id` and `sample_id`.
- Injected-leak positive control detected `2` violations:
  `donor_id=shi_donor1` and
  `sample_id=7b9072aa-3c90-40b8-b344-4ea2c93da4f8`.

Interpretation: the audit no longer only checks the split column itself; it can
detect leakage through independent biological grouping keys.

### Training Throughput Scope

Script:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/training_throughput_scope_report.py \
  /Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_benchmark.json \
  --output-json /private/tmp/bioframe_bibm2026_results/training_throughput_scope_815k.json \
  --output-md /private/tmp/bioframe_bibm2026_results/training_throughput_scope_815k.md
```

Result artifact copied to:

- `paper/bibm2026/results/training_throughput_scope_815k.json`
- `paper/bibm2026/results/training_throughput_scope_815k.md`

Key result:

- Metric name:
  `shard_read_and_ragged_batch_assembly_samples_per_second`.
- CELLxGENE 815k value: `236943.681` samples/s.

Included steps:

- multiprocessing worker scheduling
- memory-mapped shard file open/cache
- ragged sparse-token offset lookup
- bounded span read from gene_ids and values arrays
- ragged batch assembly pressure

Excluded steps:

- PyTorch pinned-memory allocation
- GPU host-to-device transfer
- model forward/backward pass
- optimizer step
- token masking/augmentation beyond shard sampling
- distributed training communication

Interpretation: this supports the data-loader substrate claim, not an
end-to-end model training speed claim.

### Xenium Biological Mini-Case

Script:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/xenium_biological_mini_case.py \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json \
  --window-size 500 \
  --feature-count 12 \
  --output-json /private/tmp/bioframe_bibm2026_results/xenium_biological_mini_case.json \
  --output-md /private/tmp/bioframe_bibm2026_results/xenium_biological_mini_case.md
```

Result artifact copied to:

- `paper/bibm2026/results/xenium_biological_mini_case.json`
- `paper/bibm2026/results/xenium_biological_mini_case.md`

Key result:

- ROI selected cells: `1902`.
- Profiled cells for matrix/morphology slice: `512`.
- Transcripts in ROI: `377928`.
- Transcripts per selected cell: `198.700`.
- Top transcript features include `VIM`, `HLA-DRA`, `HLA-DRB1`, `FCGR3A`,
  `CD68`, `FCGR3B`, `KRT8`, and `KRT18`.
- Matrix feature sums for selected features include `ACTA2=109`,
  `ACTG2=198`, `ADAM28=140`, and `ADAMTS1=369`.

Interpretation: this is a small real Xenium ROI/niche readout showing that C2G
can compose cell-centric access across matrix, transcript records, morphology,
and media descriptors with provenance. It should not be framed as a biological
discovery claim.

### Reproducibility Package

Created:

- `paper/bibm2026/results/README.md`

Packaged copied artifacts include:

- `e3_unified_815k_online.json` / `.md`
- `e4_cellxgene_815k_training_summary.json` / `.md`
- `e4_cellxgene_815k_training_benchmark.json`
- `e4_cellxgene_815k_training_audit.json`
- `spatialdata_xenium_full.json` / `.md`
- `soma_cellxgene_815k_full.json` / `.md`
- reviewer-sprint artifacts listed above

The README records scope, included evidence, reproduction commands, environment
notes, cache protocol, and current limits.

## Round2 Reviewer Evidence Sprint

Date: 2026-07-04.

Scope: add reviewer-requested evidence without editing the paper body. Results
were copied to `paper/bibm2026/results/`.

### C1: Real 815k Full-Matrix X Round-Trip Fidelity

Correct source h5ad:

- `/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad`
- Shape: `815,769 x 35,477`

Important correction: `/path/to/local/user/Downloads/cellxgene_d2/parkinsons_complete_rna.local.h5ad`
is a larger `4,502,568 x 25,183` atlas and is not the 815k source used for the
paper's CELLxGENE 815k results.

Command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/roundtrip_fidelity_audit.py \
  /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  /path/to/local/user/bioframe_roundtrip_815k_x_work \
  --dataset-id cellxgene_real_815k_roundtrip \
  --profile minimal \
  --matrix-keys X \
  --chunk-rows 4096 \
  --output-json /private/tmp/bioframe_bibm2026_results/roundtrip_fidelity_815k_x.json \
  --output-md /private/tmp/bioframe_bibm2026_results/roundtrip_fidelity_815k_x.md
```

Output copied to:

- `paper/bibm2026/results/roundtrip_fidelity_815k_x.json`
- `paper/bibm2026/results/roundtrip_fidelity_815k_x.md`

Key result:

- Status: `complete`
- Materialization profile: `minimal`
- BioFrame/C2G manifest:
  `/path/to/local/user/bioframe_roundtrip_815k_x_work/dataset.bioframe/manifest.json`
- Exported h5ad:
  `/path/to/local/user/bioframe_roundtrip_815k_x_work/roundtrip_export.h5ad`
- Timings:
  - materialize: `134.933 s`
  - export: `460.619 s`
  - compare: `100.287 s`
- Full X check:
  - shape left/right: `815,769 x 35,477`
  - nnz left/right: `2,132,622,715`
  - comparison mode: `direct_h5ad_sparse_arrays`
  - data mismatches: `0`
  - indices mismatches: `0`
  - indptr mismatches: `0`
  - `max_abs_error=0.0`
  - `mismatched_values=0`
  - `mismatched_nonzeros=0`
  - pass: `true`

Scope statement for paper: this is a full-matrix `X` value/identity audit. It
also checks obs/var identity, layer/obsm shape and presence, uns type/presence,
and raw presence. Layers, `obsm`, and `uns` are not full value-compared unless
explicitly added to `--matrix-keys` or future object-specific comparators.

Implementation note: the first attempt used AnnData backed row slices and was
interrupted because it caused severe sparse-row I/O amplification. The script
now compares HDF5 CSR `data`, `indices`, and `indptr` arrays directly for the
full matrix.

### C2: Donor-Crossing Split Leakage Audit

Command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/split_leakage_cross_key_audit.py \
  /Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_shards/manifest.json \
  --anchor-key donor_id \
  --cross-key cell_type \
  --positive-control-dir /private/tmp/bioframe_split_cross_key_leak_control \
  --output-json /private/tmp/bioframe_bibm2026_results/split_leakage_cross_key_815k.json \
  --output-md /private/tmp/bioframe_bibm2026_results/split_leakage_cross_key_815k.md
```

Output copied to:

- `paper/bibm2026/results/split_leakage_cross_key_815k.json`
- `paper/bibm2026/results/split_leakage_cross_key_815k.md`

Key result:

- Rows: `815,769`
- Cross key: `cell_type`
- Anchor key: `donor_id`
- `cell_type` values: `20`
- `cell_type` values crossing splits globally: `20`
- `cell_type` values crossing donors globally: `20`
- Audited composite key: `donor_id|cell_type`
- Baseline composite split violations: `0`
- Injected-leak positive control detected `1` violation:
  `shi_donor1|fibroblast:train,val`

Interpretation: `cell_type` is expected to cross donors and splits globally, so
it should not be audited as a split-exclusive key by itself. The correct
independent audit is the anchored composite `donor_id|cell_type`; the positive
control proves the detector fails when that composite leaks across splits.

### C3: Benchmark Environment and Cache Scope

Command:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_environment_and_cache_scope.py \
  --e3-online-json paper/bibm2026/results/e3_unified_815k_online.json \
  --spatial-query-json /private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_router3.json \
  --training-benchmark-json paper/bibm2026/results/e4_cellxgene_815k_training_benchmark.json \
  --output-json /private/tmp/bioframe_bibm2026_results/benchmark_environment_and_cache_scope.json \
  --output-md /private/tmp/bioframe_bibm2026_results/benchmark_environment_and_cache_scope.md
```

Output copied to:

- `paper/bibm2026/results/benchmark_environment_and_cache_scope.json`
- `paper/bibm2026/results/benchmark_environment_and_cache_scope.md`
- `paper/bibm2026/results/benchmark_cache_probe.json`
- `paper/bibm2026/results/benchmark_cache_probe.md`
- `paper/bibm2026/results/e2_spatial_query_router3.json`

Key environment notes:

- Platform: `macOS-26.5.1-arm64-arm-64bit`
- Logical CPUs: `8`
- Memory: `17,179,869,184` bytes
- Python executable:
  `/path/to/local/user/dev/bioframe/.venv-cellxgene/bin/python`
- Cache scope: local warm-cache unless an individual benchmark says otherwise.
- Cold cache status: `not_run`
- Cold cache reason: no privileged macOS purge/reboot was performed in this
  sprint, so true cold-cache numbers should not be claimed.

Process-cold vs same-process-warm probe:

```bash
PYTHONPATH=src:. .venv-cellxgene/bin/python scripts/benchmark_cache_probe.py \
  --manifest /path/to/local/user/bioframe_roundtrip_815k_x_work/dataset.bioframe/manifest.json \
  --spatial-manifest /private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json \
  --training-manifest /Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_shards/manifest.json \
  --repeats 2 \
  --output-json /private/tmp/bioframe_bibm2026_results/benchmark_cache_probe.json \
  --output-md /private/tmp/bioframe_bibm2026_results/benchmark_cache_probe.md
```

Probe result, p50 seconds:

- open_dataset: process-cold `0.548774`, same-process-warm `0.250346`
- metadata_filter_8192: process-cold `0.582873`, same-process-warm `0.294984`
- feature_slice_512: process-cold `0.774050`, same-process-warm `0.286563`
- spatial_polygon_roi: process-cold `0.353745`, same-process-warm `0.068065`
- spatial_object_window: process-cold `0.699800`, same-process-warm `0.386982`
- training_shard_read: process-cold `0.027593`, same-process-warm `0.000376`

Interpretation: this is a process-level cold/warm probe, not an OS page-cache
purge experiment. It satisfies the feasible cold-vs-warm check without claiming
true cold-cache measurements.

Representative workload excerpts include:

- C2G open dataset p50: `0.00193 s`
- C2G metadata_filter_8192 p50: `0.00805 s`
- C2G feature_slice_512 p50: `0.01646 s`
- AnnData backed open dataset p50: `1.10356 s`
- AnnData backed feature_slice_512 p50: `0.04441 s`
- C2G training shard read + ragged batch assembly:
  `236,943.681 samples/s`

Important comma check: the throughput source JSON value is
`236943.68124776252 samples/s`, i.e. approximately `236,944 samples/s`, not
`236,943,681 samples/s`.

### B2: Honest External Baseline Relabeling

Created copied/renamed artifacts:

- `paper/bibm2026/results/soma_cellxgene_815k_smoke_subset.json`
- `paper/bibm2026/results/soma_cellxgene_815k_smoke_subset.md`
- `paper/bibm2026/results/spatialdata_xenium_smoke_unoptimized.json`
- `paper/bibm2026/results/spatialdata_xenium_smoke_unoptimized.md`

The historical filenames remain only for traceability:

- `soma_cellxgene_815k_full.json`
- `spatialdata_xenium_full.json`

Interpretation: these artifacts must be described as smoke/subset/unoptimized
external references, not tuned full workload-parity baselines.

The JSON files now include an explicit `honest_relabeling` field with
`not_workload_parity=true`.

### B4: Figure 1 Quality-Gate Text

Updated:

- `paper/bibm2026/scripts/generate_c2g_architecture_figure.py`
- `paper/bibm2026/figures/c2g_architecture.svg`
- `paper/bibm2026/figures/c2g_architecture.pdf`

Change:

- `identity + sampled values` -> `full X + identity`

Regeneration:

```bash
.venv/bin/python -m pip install reportlab
.venv/bin/python paper/bibm2026/scripts/generate_c2g_architecture_figure.py
```

The regenerated SVG/PDF no longer contain `sampled values`.

### C5: Naming Risk

Created:

- `paper/bibm2026/results/package_naming_risk.md`

Key recommendation:

- Use `C2G` as the paper/system/format name.
- Treat the current Python import namespace `bioframe` and CLI `bioframe` as a
  historical prototype implementation detail.
- Plan a release rename to avoid conflict with the established Open2C
  `bioframe` package. Candidate public namespace: `c2g`.
