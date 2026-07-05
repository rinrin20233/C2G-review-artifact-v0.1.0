# BIBM 2026 Experiment Design

BioFrame/C2G is positioned as a multimodal cell-profiling native format for
single-cell and spatial multi-omics analysis, online access, provenance, and
foundation-model training. The experiments below should not frame import/export
losslessness as the primary contribution; interoperability is a necessary
ecosystem contract.

## E1. Multimodal Cell-Profiling Coverage

Purpose: show that C2G/BioFrame can represent multimodal cell profiles natively,
not merely wrap AnnData.

Primary data:

- Xenium kidney gene+protein output:
  `/path/to/local/user/Downloads/Xenium_V1_Human_Kidney_FFPE_Protein_updated_outs.zip`
- Aligned H&E:
  `/path/to/local/user/Downloads/Xenium_V1_Human_Kidney_FFPE_Protein_updated_he_image.ome.tif`
- Atlas auxiliary h5ad:
  `/path/to/local/user/Downloads/cellxgene_d2/parkinsons_complete_rna.local.h5ad`

Methods:

- C2G/BioFrame manifest and materialized profiles.
- AnnData/h5ad lightweight backed inspection.
- SpatialData/Zarr required baseline: not run until a same-data SpatialData
  representation is generated.
- Native 10x Xenium output via zip listing and metadata inspection.

Metrics:

- `modality_coverage`: RNA, protein, transcript/molecule records,
  cell/nucleus segmentation, spatial coordinates, morphology/H&E image,
  metadata.
- `object_coverage`: cell, feature/gene/protein target, assay, matrix,
  transcript/molecule, boundaries, coordinate system, image/media,
  sample/donor/batch, analysis artifact, training shard/sample.
- `relationship_coverage`: sample/donor membership, coordinates, boundaries,
  nucleus-to-cell, transcript-to-cell, transcript-to-coordinate-system,
  assay cell-by-feature measurement, image registration, cell selection to image
  patch, training sample lineage.
- `provenance_coverage`: source artifact id/path/format, transforms, loss
  policy, coordinate transform, derived layout provenance, training lineage.
- Ecosystem compatibility as a subitem: h5ad import/export, obs/var identity,
  raw/X preservation, sampled matrix checks, obsm/uns preservation.

Current artifact:

- JSON: `/private/tmp/bioframe_bibm2026_experiment_audit.json`
- Markdown: `/private/tmp/bioframe_bibm2026_experiment_audit.md`

Smoke command:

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

## E2. Spatial Query Capability

Purpose: show cell-centric, composable spatial query over cells, transcripts,
geometries, matrices, and registered media.

Primary data:

- Materialized Xenium kidney BioFrame:
  `/private/tmp/bioframe_xenium_kidney_e2.bioframe/manifest.json`

Methods:

- C2G indexed: `bioframe_indexed`.
- C2G no-index ablation: `bioframe_no_index`.
- SpatialData/Zarr required baseline: currently `not_run` because a same-data
  SpatialData representation has not been generated.
- 10x native/plain table scan: represented by `raw_artifact_scan`.
- DuckDB/Parquet: `duckdb_parquet_scan`.
- GeoPandas/Shapely STRtree: optional future baseline if dependencies and
  same-data geometry conversion are available.

Workloads:

- Q1 window cells.
- Q2 radius neighborhood.
- Q3 polygon ROI.
- Q4 spatial to matrix.
- Q5 spatial to image patch descriptors.
- Q6 transcript/object-in-region.

Metrics:

- p50/p95/max latency.
- selected cell count and transcript/object count.
- ID/count agreement.
- coordinate transform correctness status.
- composed latency for spatial-to-matrix and spatial-to-image.
- index build time and size.
- timeout rate and peak memory where feasible.

Current result:

- JSON:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_methods3.json`
- Markdown:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_methods3.md`
- After cost-based object-query routing:
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_router3.json`
  and
  `/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_router3.md`

Interpretation:

- DuckDB/Parquet is faster for large-window transcript/object scans in the
  current result.
- C2G should adopt a cost-based object-query router: small/selective windows can
  use R-tree, while large windows can use DuckDB/Parquet scan.
- C2G's current unique evidence is composability: spatial-to-matrix and
  spatial-to-image patch descriptors are available from one cell-centric API.
- The cost-based object-query router has now been implemented for large
  transcript/object windows: when a Parquet object table has an object index and
  estimated hits exceed `BIOFRAME_OBJECT_QUERY_DUCKDB_MIN_HITS` (default
  200,000), BioFrame routes to DuckDB/Parquet instead of SQLite R-tree.

Full-run command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-spatial-query \
  /private/tmp/bioframe_xenium_kidney_e2.bioframe \
  --iterations 20 \
  --warmup 3 \
  --seed 23 \
  --window-size 500 \
  --radius 200 \
  --feature-count 16 \
  --max-selected-cells 512 \
  --output-json results/e2_xenium_spatial_query.json
```

## E3. Online Access Performance

Purpose: answer why users should use C2G for online and advanced analysis
serving.

Primary data:

- Parkinson atlas:
  `/path/to/local/user/Downloads/cellxgene_d2/parkinsons_complete_rna.local.h5ad`
- Existing CELLxGENE 815k BioFrame:
  `/private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json`
- SpatialCorpus 10M: use existing summary artifacts if present; otherwise run
  only as a controlled full-run.
- Xenium: used for spatial-to-matrix online paths.

Required methods:

- C2G analysis profile.
- AnnData backed.
- AnnData in-memory/CSR where memory allows.
- SpatialData/Zarr required for spatial/multimodal object access and
  image-linked paths.
- TileDB-SOMA / CELLxGENE Census required atlas-scale storage/query baseline.
- Plain reference stack: Parquet metadata + Zarr matrix + SQLite/DuckDB index,
  no C2G logical/profile layer.

Workloads:

- open dataset.
- metadata filters over disease/donor/region/cell type.
- row slice: 256, 1024, 8192 cells.
- feature slice: 8, 64, 512 genes.
- AnnData-like view.
- metadata to matrix.
- spatial to matrix.
- repeated warm online query.

Metrics:

- open latency.
- p50/p95/p99 latency and QPS.
- timeout rate.
- peak memory.
- storage amplification.
- materialization time.
- speedup against each baseline.
- cases where C2G loses.

Controlled smoke command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-artifact \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe \
  --source /path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad \
  --delivery-profile analysis \
  --online-iterations 3 \
  --online-warmup 1 \
  --skip-training-benchmark \
  --output-json results/e3_cellxgene_815k_online_smoke.json
```

Current smoke artifact:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/e3_cellxgene_815k_online_smoke.json`
- Unified online benchmark JSON:
  `/private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.json`
- Unified online benchmark Markdown:
  `/private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.md`
- Plain reference stack JSON:
  `/private/tmp/bioframe_bibm2026_results/e3_plain_stack_815k_smoke.json`
- Plain reference stack Markdown:
  `/private/tmp/bioframe_bibm2026_results/e3_plain_stack_815k_smoke.md`
- Status: `failed_gates`.
- Interpretation: the smoke run is useful because it shows both strengths and
  current losses. Metadata query p95 is about 6.32 ms, but matrix slice p95 is
  about 230.27 ms and final analysis storage amplification is about 1.53x for
  this 815k profile.
- Plain stack 815k smoke currently shows lower-level paths can beat the
  composed BioFrame path for a highly selective one-cell metadata filter:
  BioFrame metadata-to-matrix p50 about 168.52 ms, plain Parquet filter about
  16.33 ms, DuckDB filter about 10.44 ms, plain Zarr cell slice about 14.48 ms,
  and plain Zarr feature slice about 16.00 ms. This should be reported as a
  current C2G loss case and used to optimize the online query planner.
- Unified 815k E3 benchmark now aligns BioFrame, plain stack, AnnData backed,
  and TileDB-SOMA under the same iterations, warmup, cell-counts, and
  feature-counts. Key values: BioFrame open p50 1.927 ms, metadata filter 8192
  p50 8.052 ms, metadata-to-matrix 8192x8 p50 190.170 ms, row slice 8192 p50
  281.899 ms, feature slice 512 p50 16.464 ms; AnnData backed open p50
  1103.561 ms and row slice 8192 p50 717.156 ms; plain stack row slice 8192
  p50 62.341 ms and feature slice 512 p50 84.019 ms; SOMA row slice 8192 p50
  20.836 ms in integer-coordinate axis-query mode.

Parkinson full-run command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-discovered-h5ad \
  /path/to/local/user/Downloads/cellxgene_d2 \
  /private/tmp/bioframe_parkinson_e3 \
  --filename-contains parkinsons_complete_rna \
  --delivery-profile analysis \
  --online-iterations 20 \
  --online-warmup 3 \
  --output-json results/e3_parkinson_online.json
```

## E4. Foundation-Model Training Readiness

Purpose: show that C2G can produce auditable, reproducible, high-throughput
training inputs.

Primary data:

- Parkinson atlas.
- CELLxGENE 815k.
- Xenium kidney.
- Optional SpatialCorpus.

Methods:

- C2G training shards.
- backed h5ad loader.
- plain token dump.
- AnnLoader / AnnData experimental loader / annbatch / scDataset-style loader
  when dependencies are available.

Workloads:

- sparse-token shard generation.
- multi-worker shard read.
- random cell sampling.
- span/local-window sampling.
- donor/sample split generation.
- spatial neighborhood sampling.
- multimodal batch construction.

Metrics:

- samples/s.
- batch p50/p95.
- shard generation time.
- storage amplification.
- split leakage violations.
- reproducibility under seed/policy.
- provenance completeness from training sample to source cells/features,
  preprocessing, and split policy.

Prior results:

- CELLxGENE 815k around 103,823 samples/s and split leakage 0 must be cited
  only after locating the JSON artifact.
- Xenium pressure artifact around 140,432 samples/s and split leakage 0 must be
  cited only after locating the JSON artifact.

Smoke command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli write-training-shards \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  /private/tmp/bioframe_cellxgene_real_815k.training_smoke \
  --metadata-columns donor_id,cell_type \
  --split-columns donor_id \
  --val-fraction 0.1

PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-training-shards \
  /private/tmp/bioframe_cellxgene_real_815k.training_smoke/manifest.json \
  --num-workers 4 \
  --batches-per-worker 100 \
  --batch-size 64
```

Current smoke artifacts:

- Source h5ad:
  `/private/tmp/bioframe_bibm2026_results/e4_training_smoke_source.h5ad`
- BioFrame:
  `/private/tmp/bioframe_bibm2026_results/e4_training_smoke.bioframe/manifest.json`
- Shards:
  `/private/tmp/bioframe_bibm2026_results/e4_training_smoke.shards/manifest.json`
- Audit:
  `/private/tmp/bioframe_bibm2026_results/e4_training_smoke_audit.json`
- Benchmark:
  `/private/tmp/bioframe_bibm2026_results/e4_training_smoke_benchmark.json`
- Summary:
  `/private/tmp/bioframe_bibm2026_results/e3_e4_smoke_summary.md`
- Backed h5ad / plain token baseline JSON:
  `/private/tmp/bioframe_bibm2026_results/e4_training_baselines_smoke.json`
- Backed h5ad / plain token baseline Markdown:
  `/private/tmp/bioframe_bibm2026_results/e4_training_baselines_smoke.md`
- CELLxGENE 815k full training shard summary JSON:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_summary.json`
- CELLxGENE 815k full training shard summary Markdown:
  `/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_summary.md`
- Collected E1-E4 result table JSON:
  `/private/tmp/bioframe_bibm2026_results/bibm2026_results_collected.json`
- Collected E1-E4 result table Markdown:
  `/private/tmp/bioframe_bibm2026_results/bibm2026_results_collected.md`

Current smoke result:

- Synthetic 5,000 cells x 3,000 genes, 29,965 non-zeros.
- 5 training shards.
- Split leakage violations: `[]`.
- Multi-worker shard read: about 112,622 samples/s in the local non-sandboxed
  smoke run.
- Backed h5ad loader baseline on the same synthetic h5ad: about 30,767
  samples/s.
- Plain token dump baseline: about 1,874,485 samples/s, but this intentionally
  has no split audit, metadata sidecar, lineage, or multimodal composition.
- CELLxGENE 815k full BioFrame training shards: 100 shards, 2,132,622,715 NNZ,
  write 105.252 s, shard size 17.09 GB, 8-worker read 236,943.681 samples/s,
  batch p50 0.205 ms, batch p95 4.093 ms, span-to-payload ratio 3.910,
  donor-level split leakage violations 0.

## Required External Baseline Feasibility

Current artifact:

- JSON:
  `/private/tmp/bioframe_bibm2026_results/external_baseline_feasibility.json`
- Markdown:
  `/private/tmp/bioframe_bibm2026_results/external_baseline_feasibility.md`

Status:

- `spatialdata`: installed.
- `geopandas`: installed.
- `shapely`: installed.
- `tiledbsoma`: installed, but no same-data SOMA representation exists.
- `cellxgene_census`: installed, but it is not the same local Xenium artifact.

Current smoke artifacts:

- SpatialData/Zarr Xenium subset smoke:
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.json`
  and
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_smoke.md`
- TileDB-SOMA synthetic subset smoke:
  `/private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke.json`
  and
  `/private/tmp/bioframe_bibm2026_results/soma_synthetic_smoke.md`
- SpatialData/Zarr full Xenium dry-run estimate:
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_full_estimate.json`
  and
  `/private/tmp/bioframe_bibm2026_results/spatialdata_xenium_full_estimate.md`
- TileDB-SOMA full CELLxGENE 815k dry-run estimate:
  `/private/tmp/bioframe_bibm2026_results/soma_cellxgene_815k_full_estimate.json`
  and
  `/private/tmp/bioframe_bibm2026_results/soma_cellxgene_815k_full_estimate.md`
- SpatialData/Zarr full Xenium result:
  `/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.json`
  and
  `/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.md`
- TileDB-SOMA full CELLxGENE 815k result:
  `/Volumes/bioframe_scratch/results/soma_cellxgene_815k_full.json`
  and
  `/Volumes/bioframe_scratch/results/soma_cellxgene_815k_full.md`

Current smoke metrics:

- SpatialData/Zarr Xenium subset: write 0.050 s, Q1 window cells p50 1.336
  ms, Q6 transcript/object p50 2.053 ms over the subset.
- TileDB-SOMA synthetic subset: write 0.072 s, obs head p50 6.441 ms, X slice
  p50 10.120 ms.
- SpatialData/Zarr full Xenium dry run: object inputs are 11.94 GB, local free
  disk is 16.63 GB, and risk flags are
  `likely_insufficient_disk_for_full_zarr` and
  `insufficient_free_disk_for_unbounded_full_spatialdata`.
- TileDB-SOMA full CELLxGENE 815k dry run: source BioFrame is 24.32 GB, local
  free disk is 16.63 GB, and risk flags are
  `source_bioframe_larger_than_available_disk`,
  `likely_insufficient_disk_for_full_soma`, and
  `insufficient_free_disk_for_full_atlas_soma`.
- SpatialData/Zarr full Xenium: write 22.080 s, size 1.84 GB, Q1 window cells
  p50 73.976 ms, Q6 transcript/object window p50 15.359 s.
- TileDB-SOMA full CELLxGENE 815k: write 706.217 s, size 4.94 GB, obs head
  p50 314.295 ms, X slice p50 11.739 ms.

Conclusion: SpatialData/Zarr and TileDB-SOMA baselines now have executable
smoke harnesses, full-run dry-run gates, and two completed same-data full
external baselines. TileDB-SOMA required an APFS scratch volume; direct writes
to the external disk filesystem failed even for a small SOMA smoke.

Parkinson full-run command:

```bash
PYTHONPATH=src .venv-cellxgene/bin/python -m bioframe.cli benchmark-discovered-h5ad \
  /path/to/local/user/Downloads/cellxgene_d2 \
  /private/tmp/bioframe_parkinson_e4 \
  --filename-contains parkinsons_complete_rna \
  --delivery-profile training \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --training-workers 8 \
  --training-batches-per-worker 200 \
  --output-json results/e4_parkinson_training.json
```

## Current Gaps Before a Strong Top-Tier Submission

- E1 final table polish: the coverage audit exists, but the paper needs a
  concise final table separating modality, object, relationship, provenance,
  and ecosystem-compatibility coverage across BioFrame, AnnData, SpatialData,
  and native Xenium output.
- E3 interpretation and planner follow-up: the unified 815k benchmark is now
  available, but it shows mixed wins/losses. BioFrame is strong for open,
  metadata, AnnData-like composition, and feature slices; plain stack and SOMA
  win specific low-level row/axis slices. The paper should report these as
  workload-aware results rather than claim universal speedup.
- CELLxGENE Census baseline: TileDB-SOMA local full baseline is complete, but a
  Census-hosted query baseline is still not run on an exactly matching corpus.
  If no matching dataset is available, document it as non-comparable and provide
  a small feasibility artifact.
- Parkinson full-run remains optional: CELLxGENE 815k is the current real atlas
  anchor. Parkinson can be used as a robustness check if time and disk budget
  allow, but it is no longer a blocker for the core BioFrame feasibility claim.
- Optional E4 extension: Xenium/spatial training shard throughput and spatial
  neighborhood sampling would strengthen the multimodal-training story, but
  CELLxGENE 815k training shards with leakage audit are now complete.
