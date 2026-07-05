# BioFrame End-to-End Evaluation Console

This document defines the product-level benchmark for comparing BioFrame with
existing AnnData/SpatialData workflows in online analysis, advanced analysis,
and AI-training-adjacent data access.

## Goal

Prove whether BioFrame is a better transparent acceleration layer and unified
analysis/training substrate than directly mounting AnnData or SpatialData for
large single-cell and spatial omics workflows.

The evaluation is not limited to raw matrix slicing. It covers the full user
journey: ingest, materialization, interactive online analysis, advanced
analysis result registration, report generation, visualization, reversible
export, and delivery verification.

## Scenarios

### 1. Single AnnData 100K

Input: one AnnData single-cell sample with about 100,000 cells.

Required report modules:
- clustering
- cell type annotation
- marker gene visualization
- pathway visualization
- cell communication results

Comparison routes:
- baseline: read and analyze the original `.h5ad` with the existing
  AnnData/Scanpy-style workflow
- BioFrame: import `.h5ad`, materialize BioFrame layouts, then run analysis and
  report queries against BioFrame

### 2. Cohort AnnData 10 x 100K

Input: ten AnnData samples, two biological groups, about 100,000 cells per
sample.

Required report modules:
- group comparison
- integration view
- clustering
- cell type annotation
- marker gene visualization
- pathway visualization
- cell communication results

### 3. Single SpatialData 100K

Input: one SpatialData spatial sample with about 100,000 cells.

Required outputs:
- single-cell report: cell type annotation, marker visualization, pathway
  visualization, cell communication
- spatial report: niche annotation, marker visualization, pathway visualization,
  spatial communication
- online image, coordinate, and analysis-overlay views

### 4. Cohort SpatialData 10 x 100K

Input: ten SpatialData samples, two biological groups, about 100,000 cells per
sample.

Required outputs:
- integrated single-cell report
- integrated spatial report
- group-level niche comparison
- group-level communication comparison
- multiple image views with cell-level and spatial-level overlays

## Quantitative Metrics

Every scenario must produce one machine-readable benchmark JSON and one human
report. The minimum metric set is:

- Import and materialization time
- Final storage size and storage amplification by profile
- Open latency
- Metadata query p50/p95
- Matrix cell slice p50/p95
- Matrix feature slice p50/p95
- Spatial window/radius query p50/p95 when spatial coordinates exist
- Peak RSS memory
- Report generation wall time
- Online view first-render latency
- Online overlay update latency
- AnnData view creation latency
- Round-trip export time and equality result
- Training shard write time and samples/sec when the training profile is enabled

## Acceptance Gates

BioFrame should pass the scenario when:

- It can ingest the source data and create a valid manifest.
- Analysis and spatial layouts can be opened without loading the whole dataset
  into memory.
- Structured analysis outputs are registered as artifacts instead of being
  buried only in untyped `uns` payloads.
- Online metadata and feature queries are faster or more memory-efficient than
  the backed AnnData/SpatialData route.
- Small in-memory operations where AnnData is faster are explicitly reported
  rather than hidden.
- Reports contain all required modules, even when a module is marked as
  externally computed and then registered into BioFrame.
- h5ad/SpatialData-compatible export is available or the limitation is recorded
  as a failing gate.

## Current Web Console

The current static console is implemented in:

- `site/index.html`
- `site/app.js`
- `site/styles.css`
- `src/bioframe/webapp.py`

It provides the product shell for the four scenarios:

- scenario selection
- BioFrame versus baseline route toggle
- local upload entry for h5ad and spatial bundles
- metric comparison cards
- UMAP/spatial/image-overlay/report preview tabs
- report output and provenance placeholders
- acceptance checklist

Start the local console with:

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.webapp --port 8899
```

Then open:

```text
http://127.0.0.1:8899
```

The local server exposes:

- `GET /api/health`
- `GET /api/datasets`
- `POST /api/upload`
- `POST /api/eval-run`
- `GET /api/jobs`
- `GET /api/jobs/<job_id>`
- `GET /artifacts/jobs/<job_id>/report.html`

Uploads are stored under `.bioframe_web/uploads`. Dataset records are stored
under `.bioframe_web/datasets`. Evaluation jobs and report shells are stored
under `.bioframe_web/jobs`.

The web UI includes an online results area:

- job history
- in-page HTML report preview
- complete job JSON, metrics, artifact records, and provenance placeholders
- links to open report artifacts in a new browser tab

The next engineering step is to replace the lightweight report shell with real
pipeline adapters that run:

```bash
bioframe eval-run --scenario <scenario_id> --route bioframe
bioframe eval-run --scenario <scenario_id> --route baseline
```

and stream benchmark JSON plus report artifacts back into the web console.
