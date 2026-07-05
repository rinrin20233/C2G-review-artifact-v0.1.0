# Schema v0

BioFrame is a logical IR plus a registry of physical layouts. It is not a single storage format.

## Core Rule

```text
Logical model: normalized and semantically complete.
Physical layouts: denormalized, workload-specific, and replaceable.
```

## Top-Level Manifest

```text
bioframe_version
dataset_id
dataset_version
created_at
logical_schema
catalogs
physical_layouts
foreign_payloads
provenance
quality_gates
```

## Logical Objects

### Entity

An entity is any biological, technical, or derived object that may be measured, related, indexed, or queried.

Required fields:

```text
entity_id
entity_type
dataset_id
```

Large datasets should not inline millions of entities into `manifest.json`.
They should store entities in catalog tables and reference them from:

```text
entity_catalogs:
  entity_type
  id_column
  storage_ref
```

### Metadata Model

Cell-level wide metadata is an analysis view, not the canonical metadata model.
Canonical metadata should preserve biological hierarchy:

```text
metadata_model:
  canonical: hierarchical_metadata
  analysis_view: obs_wide_parquet
  levels:
    - donor
    - sample
    - batch
    - cell
  relationship_layout: metadata_hierarchy_parquet
```

Common entity types:

```text
donor
specimen
sample
section
field_of_view
cell
nucleus
spot
bead
transcript
tissue_region
image_tile
feature
perturbation
```

### Assay

An assay describes a measurement process and its target entities.

Required fields:

```text
assay_id
assay_type
platform
target_entity_type
feature_entity_type
raw_unit
```

### Matrix

A matrix is one physical expression of an assay, not the assay itself.

Required fields:

```text
matrix_id
assay_id
row_entity_type
column_entity_type
value_type
storage_ref
encoding
chunking
```

### Coordinate System

Coordinate systems are versioned and independent from entities.

Required fields:

```text
coordinate_system_id
scope_entity_id
dimension
unit
axis_order
parent_coordinate_system_id
transform_to_parent_ref
```

Coordinate classes:

```text
observed
working
reference
```

### Geometry

Geometries describe shape, not only centroid position.

Supported types:

```text
point
bounding_box
polygon
multipolygon
mask_ref
mesh_ref
```

### Relationship

Relationships are first-class and may be materialized into graph layouts.

Common relationship types:

```text
belongs_to
part_of
located_in
measured_by
derived_from
matched_to
neighbor_of
contains
covers
perturbed_by
annotated_as
```

### Provenance

Provenance is tiered:

```text
P0 raw lineage: immutable source artifact checksums and acquisition metadata.
P1 canonical pipeline: reproducible processing steps used for release.
P2 exploratory: lightweight logs that may be compacted or discarded.
P3 training derivation: shard generation, split policy, sampling, and leakage controls.
```

### Foreign Payload

Foreign payloads preserve fields BioFrame cannot yet understand.

Required fields:

```text
payload_id
source_format
source_path
storage_ref
roundtrip_policy
checksum
```
