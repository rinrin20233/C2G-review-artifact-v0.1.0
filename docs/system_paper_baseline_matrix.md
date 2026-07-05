# System Paper Baseline Matrix

Date: 2026-07-03

## Purpose

The current BioFrame evidence package proves feasibility, but it is not yet a
top-tier systems-paper evaluation. Existing runs cover:

- CELLxGENE real 815k.
- Xenium replicated 1M pressure artifact.
- SpatialCorpus-110M dissociated 10M selection across 48 h5ad files.
- Backed AnnData access probes.
- Storage amplification, h5ad round-trip, online-query, and training-shard
  evidence.

The main experimental weakness is baseline breadth. A reviewer can reasonably
ask why BioFrame is only compared against backed AnnData, rather than against
the storage and analysis paths scientists actually use or infrastructure teams
would consider:

- AnnData backed.
- AnnData in-memory CSR.
- SpatialData / Zarr.
- TileDB-SOMA or CELLxGENE Census.
- Plain Zarr + Parquet + SQLite compositions.
- OME-Zarr image stacks for image-linked spatial access.

This document defines the baseline matrix needed before making strong
conference-level claims.

## Principle

BioFrame should not claim that every access path is faster than every existing
tool. The correct claim is narrower and more defensible:

BioFrame provides a reversible logical representation plus workload-aware
physical layouts. For each workload, it should be compared to the closest
native access path, and cases where BioFrame is slower or incomparable must be
reported explicitly.

## Baseline Matrix

| Workload | BioFrame path | Required baselines | Why this baseline matters | Status |
|---|---|---|---|---|
| Open dataset / manifest | `bioframe.open()` | AnnData backed open; SpatialData read; TileDB-SOMA/Census open | Tests interactive startup and service cold-start | AnnData backed done; others pending |
| Metadata equality filter | Parquet + SQLite online index | AnnData backed obs scan; AnnData in-memory pandas; Census/SOMA obs query; plain Parquet/DuckDB | BioFrame claims online metadata is a core strength | AnnData partial; Parquet/DuckDB pending |
| Cell-major matrix slice | CSR Zarr row slice | AnnData backed; AnnData in-memory CSR; plain CSR Zarr/TensorStore | Tests DataLoader and cell-batch access | AnnData backed done; in-memory/plain Zarr pending |
| Feature-major matrix slice | CSC Zarr feature slice | AnnData backed CSR; AnnData in-memory CSR/CSC when available; Census/SOMA var slice | Tests marker genes and pathway panels | AnnData backed done; others pending |
| AnnData-like view | BioFrame `to_anndata` | AnnData backed `.to_memory()` slice; AnnData in-memory slicing | Tests ecological compatibility with Scanpy workflows | AnnData backed done; in-memory pending |
| Spatial window/radius query | BioFrame spatial index | SpatialData point/shape query; plain Zarr/Parquet coordinate scan; SQLite R-tree baseline | Tests spatial online access | BioFrame-only evidence exists; baselines pending |
| Neighborhood / graph query | BioFrame spatial neighborhood | Squidpy/Scanpy spatial neighbors; SpatialData-derived table query | Tests spatial analysis primitives | Newly implemented API; baselines pending |
| Geometry polygon query | BioFrame polygon contains | SpatialData shapes query; shapely/geopandas when available; plain Python polygon scan | Tests region-of-interest analysis | BioFrame API implemented; baselines pending |
| Image-linked patch metadata | BioFrame media refs + bounds | SpatialData image element + transform access; OME-Zarr metadata lookup | Tests image-overlay and patch-serving readiness | API shell implemented; public evidence pending |
| Transcript/object query | BioFrame object table window query | SpatialData points query; Xenium transcript table scan; Parquet/DuckDB scan | Tests molecule/object-level spatial access | API implemented; public evidence pending |
| Storage amplification | delivery profiles | source h5ad; SpatialData Zarr; SOMA collection; plain Zarr/Parquet layouts | Tests adoption cost | BioFrame profiles done; competing stores pending |
| Round-trip | BioFrame export h5ad / future SpatialData export | h5ad equality; SpatialData structural equality | Tests non-isolation and reversibility | h5ad done; SpatialData pending |
| Training throughput | BioFrame shards | AnnData backed random slice; AnnData in-memory; plain CSR/Zarr; PyTorch Dataset over h5ad | Tests AI pretraining substrate claim | BioFrame shard evidence exists; broader baselines pending |
| Split leakage | BioFrame training audit | manual split audit scripts; scGPT/Geneformer data-prep splits when available | Tests biological validity for training | BioFrame audit exists; external baseline mostly qualitative |

## Minimum Defensible Experiment Set

For a strong paper, the minimal next package should include five baseline
families.

1. AnnData backed and AnnData in-memory/CSR.

   Required because AnnData is the default single-cell analysis object. Backed
   AnnData is the current low-memory baseline; in-memory CSR is the fair speed
   baseline for workloads that fit memory.

2. SpatialData/Zarr.

   Required because BioFrame targets spatial multi-omics. If native SpatialData
   import/export is incomplete, report this as a limitation and compare the
   parts BioFrame currently supports: tables, points, coordinates, image
   references, and spatial query primitives.

3. TileDB-SOMA or CELLxGENE Census.

   Required because this is the strongest atlas-scale infrastructure baseline.
   Direct comparison should focus on shared workloads: obs query, var query,
   matrix slices, and AnnData export. If network/cloud variability prevents
   fair latency comparison, report throughput/cost conditions and treat Census
   as a cloud-service baseline rather than a local-file baseline.

4. Plain composable storage stack.

   Required because a reviewer may argue that BioFrame is just Zarr + Parquet +
   SQLite with a manifest. Build a simple reference implementation:

   - CSR Zarr for X.
   - optional CSC Zarr for feature slices.
   - Parquet obs/var.
   - SQLite point lookup and value-count indexes.

   Then compare BioFrame against this "obvious engineering baseline" to show
   what the schema, provenance, reversible source map, training shards, and
   API add beyond raw components.

5. OME-Zarr / image metadata path.

   Required only for claims about H&E/mIF/DAPI image-linked spatial analysis.
   If the current submission cannot run full image-stack experiments, the paper
   should downgrade image claims to schema/API readiness and explicitly state
   that image-pixel throughput is future work.

## Incomparability Rules

Not every baseline is fair for every workload. When a baseline is skipped, the
paper must say why using one of these categories:

- `unsupported_workload`: the tool does not expose the same object or query.
- `different_deployment_model`: local file versus cloud service.
- `dependency_unavailable`: package cannot be installed in the benchmark
  environment.
- `data_model_mismatch`: object can be represented only after lossy conversion.
- `cost_or_quota_limited`: cloud/network cost prevents repeated trials.
- `not_yet_implemented_in_bioframe`: BioFrame lacks the matching importer or
  exporter, so the claim must be narrowed.

Skipped baselines should not disappear from tables. They should appear as
`N/A` with the reason code.

## Paper Claim Adjustment

Until the baseline matrix above is executed, the paper should avoid claims like:

- "BioFrame outperforms existing formats."
- "BioFrame is faster than SpatialData/TileDB-SOMA/Census."
- "BioFrame is a complete replacement for current stores."

Safer current claims:

- "BioFrame is feasible as a reversible, workload-aware substrate."
- "BioFrame improves selected access paths over backed AnnData, especially
  feature-major marker access and cold open latency."
- "BioFrame exposes a unified schema and API surface for analysis, online
  serving, and training, while preserving h5ad interoperability."
- "Current evidence identifies small cell-major slices and full SpatialData
  object-graph round-trip as remaining work."

## Next Implementation Steps

1. Add AnnData in-memory/CSR to `scripts/benchmark_h5ad_backed_vs_bioframe.py`.
2. Add a plain Zarr/Parquet/SQLite reference baseline script using the same
   selected cell/feature workloads.
3. Add a SpatialData baseline smoke test on a small public or synthetic
   SpatialData Zarr object, even if the first version only covers table/points.
4. Add a TileDB-SOMA/CELLxGENE Census benchmark plan with explicit local/cloud
   comparability notes before running any expensive network experiments.
5. Update paper tables so every unsupported baseline is visible with a reason
   code, not silently omitted.

