# Lossless Interop

Interop is a survival condition. BioFrame must not become another data island.

## Compatibility Levels

```text
C0 Archive Lossless
  Preserve the original artifact with checksum and immutable source reference.

C1 Structural Lossless
  Preserve all fields, arrays, nested metadata, dtypes, index order, and unknown payloads.

C2 Semantic Lossless
  Promote key source objects into BioFrame-native entities, assays, matrices, coordinates,
  graphs, media, relationships, and provenance while retaining source maps.
```

## MVP Targets

```text
h5ad: C2
SpatialData: C1-C2
OME-Zarr images: C1, with coordinate and channel metadata promoted to C2
MuData: C1-C2
Seurat: C1 first, C2 later
```

## Source Map Contract

Every imported source object must produce a source-map entry:

```text
source_format
source_path
bioframe_object_type
bioframe_object_id
transform_applied
roundtrip_policy
loss_policy
```

`loss_policy` must be one of:

```text
lossless
foreign_payload_preserved
unsupported_blocked
lossy_explicit
```

Implicit lossy conversion is a bug.

## h5ad Mapping

```text
obs_names -> observation entity ids
var_names -> feature entity ids
X -> primary assay matrix
layers -> assay matrix layers
raw -> raw matrix view
obs -> materialized observation metadata view
var -> feature metadata view
obsm -> embeddings, coordinates, or foreign payloads
varm -> feature-side embeddings or foreign payloads
obsp -> graph layouts
varp -> feature graph layouts
uns -> structured BioFrame objects where recognized, foreign payload otherwise
```

Round-trip checks:

```text
index order equality
matrix equality
sparse format and dtype preservation where possible
categorical dtype and category order equality
missing value semantic equality
uns nested structure equality
obsm/varm/obsp/varp equality
```

## SpatialData Mapping

```text
tables -> assay-backed observation tables
images -> media objects
labels -> mask media objects
points -> coordinate or transcript tables
shapes -> geometry tables
coordinate systems -> coordinate system catalog
transformations -> transform refs
```

Round-trip checks:

```text
coordinate system equality
transform equality or reference-preserving equivalence
image pyramid metadata equality
shape geometry equality
table-link equality
```

