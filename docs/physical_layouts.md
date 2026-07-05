# Physical Layouts

BioFrame separates logical truth from physical speed.

## Layout Registry

Each manifest contains a layout registry:

```text
layout_id
layout_type
logical_inputs
storage_refs
materialization_version
created_by_operation_id
valid_for_workloads
```

## Analysis Layout

Analysis layouts are denormalized for scientist-facing workflows.

Typical artifacts:

```text
obs_wide.parquet
var_wide.parquet
donors.parquet
samples.parquet
batches.parquet
metadata_relationships.parquet
obs_point_lookup.sqlite
matrix_cell_major.csr.zarr
matrix_gene_major.csc.zarr
obsp_spatial_neighbors.csr
spatial_coordinates.parquet
geometry.geoparquet
```

Reads should not perform live entity joins when an analysis view exists.

Matrix layouts are immutable snapshots. Incremental import should create delta
layouts and later compact them into a new layout version; it should not mutate
CSR and CSC arrays in place.

```text
matrix_format: csr_zarr_v2 | csc_zarr_v2
immutable: true
layout_version: "1"
chunk_policy:
  mode: nnz_targeted_v1
  target_nnz_per_chunk
  target_units_per_indptr_chunk
  observed_distribution:
    axis
    nnz_p50
    nnz_p95
    nnz_p99
    nnz_max
```

`obs_wide.parquet` is an analysis view. Canonical metadata should be modeled as
hierarchical tables plus relationships:

```text
donors.parquet
samples.parquet
batches.parquet
metadata_relationships.parquet
```

Metadata lookup has two physical modes:

```text
metadata_index: point
  obs_point_lookup.sqlite
  - obs_id primary key
  - __bioframe_order for matrix-position routing
  - no per-column secondary indexes
  - lowest storage footprint

metadata_index: online
  obs_point_lookup.sqlite
  - obs_id primary key
  - __bioframe_order for matrix-position routing
  - per-column B-tree indexes
  - low-cardinality obs_value_counts side table
  - optimized for interactive equality/IN filters and count+page queries
```

Use `point` for economical local analysis and `online` for hosted services or
interactive atlas browsing where metadata latency is a first-class gate.

## Training Layout

Training layouts are first-class products, not temporary exports.

Training shards should be self-contained:

```text
sample metadata needed for filtering
feature ids or feature dictionary ref
center tokens
neighbor tokens
local coordinates
edge indices
image patch bytes or stable refs
labels, masks, or task targets
split id
preprocessing version
```

The expected tradeoff is controlled storage amplification in exchange for sequential read throughput.

## Spatial Index Layout

Spatial range and neighborhood queries require dedicated indexes:

```text
R-tree or packed Hilbert index for points/geometries
CSR/CSC blocks for neighbor graphs
tile index for image patches
coordinate-system-aware bounding boxes
```

## Foreign Layout

Foreign payloads store source-format objects that BioFrame cannot yet promote. They must be source-mapped and checksumed so round-trip export can remain lossless.
