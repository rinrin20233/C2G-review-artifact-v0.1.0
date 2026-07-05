# Stress Test Spec

The first engineering milestone is a pressure test, not a polished library.

## Dataset Classes

Use at least three public dataset classes:

```text
large_sc_atlas
  Millions of cells, many donors/samples/batches, dense metadata.

spatial_transcriptomics
  Coordinates, images, shapes/segmentation, spatial metadata, neighbor queries.

paired_or_multimodal
  Multiome, scRNA plus spatial reference, perturbation, or image-expression pairing.
```

## Required Workloads

```text
import_roundtrip
  Import source artifact, export equivalent artifact, compare structure and values.

metadata_filter
  Filter by donor/sample/tissue/disease/platform/cell_type.

matrix_cell_slice
  Read random and contiguous cell batches.

matrix_feature_slice
  Read random and contiguous gene/feature batches.

spatial_range_query
  Query entities in bounding boxes and near tissue regions.

neighbor_fetch
  Fetch k-hop local neighborhoods for random cells/spots.

training_shard_write
  Build self-contained model-ready shards.

training_shard_read
  Measure input-pipeline shard read and tensorization-style throughput.

storage_amplification
  Compare source size, C2G logical size, analysis views, training shards.

peak_memory
  Track maximum memory during import, materialization, and shard generation.
```

## Quality Gates

```text
lossless_interop
  No implicit lossy conversion is allowed.

analysis_latency
  Report p50/p95/mean/std against scoped baselines for each workload. A layout
  passes only for the workloads it targets; C2G does not claim universal
  dominance over primitive AnnData, SpatialData, SOMA, DuckDB, Zarr, or Parquet
  access paths.

training_throughput
  Training-derived layouts must be auditable and should improve scoped input
  preparation workloads. The gate covers shard read and tensorization-style
  input throughput, not full model training, GPU transfer, or optimizer time.

storage_amplification
  Amplification and build time must be reported by layout and justified by
  workload. Expensive indexes should include break-even or amortization notes.

leakage_control
  Training split policies must support donor/sample/specimen-level separation.
```

## Metrics

```text
import_time_seconds
export_time_seconds
roundtrip_check_seconds
manifest_size_bytes
metadata_query_p50_ms
metadata_query_p95_ms
matrix_slice_p50_ms
matrix_slice_p95_ms
spatial_query_p50_ms
spatial_query_p95_ms
neighbor_fetch_p50_ms
neighbor_fetch_p95_ms
training_shard_write_mb_per_second
training_shard_read_samples_per_second
input_tensorization_samples_per_second
peak_memory_mb
source_size_bytes
logical_size_bytes
analysis_layout_size_bytes
training_layout_size_bytes
layout_build_time_seconds
storage_amplification_by_profile
query_break_even_count
```

## Claim-Aligned Interpretation

Stress-test outputs should separate capability evidence from performance
evidence:

- Capability audits check whether C2G can represent and round-trip cell-level
  objects, source maps, provenance, spatial entities, and training derivations.
- Workload-parity benchmarks compare specific physical layouts with scoped
  baselines for the same operation and dataset.
- Negative or mixed results are expected. Simple primitive predicates may favor
  raw scans, DuckDB, SOMA, or source-native paths. C2G's intended advantage is
  cell-centric composition, repeatability, provenance, and explicit
  materialization tradeoffs.
