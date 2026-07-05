# SpatialCorpus-110M Dissociated 10M Benchmark Report

Date: 2026-06-29

## Purpose

This benchmark tests whether BioFrame can ingest and serve a 10 million-cell
single-cell/dissociated corpus selected from Nicheformer's
`theislab/SpatialCorpus-110M` h5ad release.

The goal is not to chase a larger headline number. The goal is to evaluate
BioFrame as a practical data substrate for AI training and advanced analysis:

- h5ad-compatible input
- BioFrame analysis materialization
- low-latency metadata query
- matrix and AnnData-view slicing
- storage economics
- reproducible evidence for the BIBM 2026 paper and product delivery package

Training shards were intentionally skipped in this run to keep the test focused
on analysis-layout behavior under a 10M-cell public corpus.

## Access Method

Direct HuggingFace access from the local environment repeatedly failed with SSL
EOF / connection reset errors. The working route was:

```bash
HF_ENDPOINT=https://hf-mirror.com
```

The file inventory was saved outside the repo:

- `/private/tmp/spatialcorpus_110m_hf_mirror_files.tsv`
- `/private/tmp/spatialcorpus_110m_dissociated_candidates.tsv`

## Dataset Scope

Selected benchmark set:

- Dataset source: `theislab/SpatialCorpus-110M`
- Local source directory: `/private/tmp/spatialcorpus_110m_h5ad`
- Files benchmarked: 48
- Cells: 10,019,864
- Source size: 118.503 GiB
- Delivery profile: `analysis`
- Metadata index: `online`
- Training benchmark: skipped
- Artifact cleanup: enabled after each per-file run

Selection rule:

- keep h5ad files that look like dissociated/single-cell data
- exclude obvious spatial files by filename and inspected structure
- exclude targeted spatial-panel files with coordinate fields, FOV fields, or
  `uns['spatial']` / `spatial_neighbors`

One initially downloaded file,
`mouse_638850_gaps_orthologous_genes.h5ad`, was inspected and excluded because
it had only 483 features and spatial fields such as `fov`, `x`, `y`, and
`spatial_neighbors`.

## Commands

Download route:

```bash
HF_ENDPOINT=https://hf-mirror.com \
  .venv-cellxgene/bin/hf download theislab/SpatialCorpus-110M \
  <file.h5ad> \
  --repo-type dataset \
  --local-dir /private/tmp/spatialcorpus_110m_h5ad
```

Benchmark route:

```bash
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

The benchmark needed an escalated run because the sandbox blocked PyArrow's
low-level CPU/cache probe with `Operation not permitted`.

## Output Artifacts

- Summary JSON:
  `/private/tmp/bioframe_spatialcorpus_dissociated_10m_benchmark_summary_escalated.json`
- Summary Markdown:
  `/private/tmp/bioframe_spatialcorpus_dissociated_10m_benchmark_summary_escalated.md`
- Per-file metrics CSV:
  `/private/tmp/bioframe_spatialcorpus_dissociated_10m_metrics.csv`
- Final temporary report:
  `/private/tmp/bioframe_spatialcorpus_dissociated_10m_final_report.md`
- Reproducible benchmark driver:
  `scripts/benchmark_spatialcorpus_dissociated_10m.py`
- Backed AnnData vs BioFrame wrapper:
  `scripts/benchmark_spatialcorpus_backed_vs_bioframe.py`

## Aggregate Results

| metric | median | p95 | min | max |
|---|---:|---:|---:|---:|
| delivery storage amplification | 0.654x | 0.954x | 0.514x | 1.118x |
| analysis-only storage amplification | 0.428x | 0.726x | 0.290x | 0.894x |
| metadata query p95 | 1.559 ms | 2.066 ms | 1.322 ms | 2.567 ms |
| matrix slice p95 | 94.893 ms | 350.798 ms | 32.119 ms | 588.203 ms |
| AnnData view p95 | 89.166 ms | 356.781 ms | 33.955 ms | 575.256 ms |
| minimal import | 3.581 s | 8.569 s | 2.783 s | 21.501 s |
| analysis optimize | 39.144 s | 108.729 s | 29.263 s | 269.654 s |
| per-file runtime | 46.095 s | 120.350 s | 35.702 s | 306.296 s |

Gate status:

- BioFrame completed all 48 per-file runs.
- 2 files passed all current gates.
- 46 files failed the current matrix-slice gate.
- All gate failures were caused by `matrix_slice_p95_ms > 50 ms`.

This is a quality-gate failure, not an ingestion or correctness failure.

## Bottleneck Detail

The slowest matrix-slice p95 files were:

| file | cells | genes | matrix p95 |
|---|---:|---:|---:|
| `GSE146194.h5ad` | 669,018 | 24,367 | 588.203 ms |
| `GSE159354.h5ad` | 184,019 | 33,736 | 452.611 ms |
| `GSE200218.h5ad` | 191,032 | 34,426 | 350.798 ms |
| `GSE162807_mouse.h5ad` | 239,635 | 18,996 | 309.226 ms |
| `GSE132355.h5ad` | 341,322 | 20,267 | 299.588 ms |

The metadata path remained stable even on the slowest files. The worst metadata
p95 observed was 2.567 ms.

## Interpretation

BioFrame is feasible on this 10M-cell public single-cell corpus for:

- h5ad ingestion
- analysis materialization
- storage-efficient analysis layout
- low-latency metadata filtering/query
- AnnData-compatible view construction
- reproducible per-file benchmark execution

The current evidence does not yet prove that the analysis matrix-slice path is
fast enough for the strict 50 ms p95 gate across this heterogeneous 10M corpus.
The observed median matrix p95 was 94.893 ms, with a p95 of 350.798 ms across
files. Therefore the next engineering target is matrix slicing, not metadata,
schema, storage amplification, or h5ad access.

## Backed AnnData Baseline Probe

After the 10M BioFrame run, a one-file backed AnnData vs BioFrame baseline was
run on the slowest BioFrame matrix-slice file from the 10M benchmark:

- File: `GSE146194.h5ad`
- Shape: 669,018 cells x 24,367 genes
- Source size: 13.110 GiB
- BioFrame size/source: 0.663x
- BioFrame artifact cleanup: enabled
- Output JSON:
  `/private/tmp/bioframe_spatialcorpus_backed_baseline_slowest1_relaxed.json`
- Output Markdown:
  `/private/tmp/bioframe_spatialcorpus_backed_baseline_slowest1_relaxed.md`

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

Results:

| operation | backed AnnData median | BioFrame median | speedup backed/BioFrame |
|---|---:|---:|---:|
| open | 291.626 ms | 1.766 ms | 165.14x |
| matrix cell slice, 256 x 8 | 4.408 ms | 10.976 ms | 0.40x |
| matrix feature slice, all cells x 8 genes | 11,975.926 ms | 14.080 ms | 850.58x |
| AnnData view, 256 x 8 | 9.339 ms | 23.293 ms | 0.40x |

Interpretation:

- BioFrame's CSC/gene-major companion layout provides decisive acceleration for
  marker-gene and gene-panel access on this difficult real file.
- BioFrame open latency is far lower than backed AnnData open latency.
- For very small cell-major slices and tiny AnnData views, backed AnnData is
  faster on this file. This identifies a real optimization target in BioFrame's
  cell-major row-slice path and AnnData-view wrapper overhead.
- The earlier 50 ms p95 failure should not be interpreted as BioFrame being
  uniformly slower than AnnData. It is workload-dependent: feature-major access
  is dramatically faster, while very small cell-major slices need optimization.

## Caveats

This was not one monolithic 10M-cell BioFrame artifact. The benchmark ran per
file and cleaned up artifacts after each run because local disk could not hold
the source h5ad files plus all analysis materializations simultaneously.

Training shards were not built in this run. Training throughput should be
benchmarked on a representative subset, or after freeing enough disk to build
the intended training profile.

The selected corpus is filename- and structure-filtered as dissociated
single-cell. It is not a manually curated biological atlas split. For training
claims, split leakage and donor/study-level partitioning still need a dedicated
audit.

## Minimum Next Actions

1. Run an AnnData backed baseline on the same selected files, using the same
   matrix-slice workload. This will determine whether 94.893 ms median p95 is
   already faster than the ecosystem baseline or still needs improvement.
2. Add a matrix-slice diagnostic mode that records row nnz distribution, selected
   row spans, compressed chunk count, and cache hit/miss behavior for the slowest
   files.
3. Run training-shard throughput on a representative subset after freeing disk
   or using a smaller selected target, then compare with the backed AnnData and
   BioFrame analysis-layout baselines.
4. Keep the 50 ms p95 gate as an aspirational product gate, but report this
   public-corpus result honestly as a current bottleneck rather than hiding it.
