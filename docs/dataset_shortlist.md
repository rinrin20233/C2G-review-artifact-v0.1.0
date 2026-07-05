# Dataset Shortlist

The pressure test should use several dataset families, because no single public resource stresses every BioFrame design risk.

## Tier 1: Interop Baselines

### CELLxGENE / HCA-style h5ad datasets

Purpose:

```text
large scRNA matrices
obs/var categorical fidelity
feature and cell slicing
AnnData round-trip
donor/sample split policies
```

Primary risk exposed:

```text
BioFrame analysis views must not be much slower than h5ad-backed AnnData for common reads.
```

Candidate source:

```text
CELLxGENE Census and Human Cell Atlas data portal exports.
https://chanzuckerberg.github.io/cellxgene-census/
https://data.humancellatlas.org/
```

### SpatialData examples

Purpose:

```text
SpatialData structural round-trip
tables/images/labels/points/shapes linkage
coordinate system and transform preservation
```

Primary risk exposed:

```text
BioFrame must preserve SpatialData's object graph without flattening away image and transform semantics.
```

Candidate source:

```text
SpatialData tutorials and public examples.
https://spatialdata.scverse.org/
```

## Tier 2: Spatial Multimodal Stress

### HuBMAP spatial and single-cell datasets

Candidate source:

```text
https://portal.hubmapconsortium.org/
```

Purpose:

```text
multi-modal human tissue data
metadata-rich donor/specimen/sample hierarchy
2D/3D spatial views
large image references
Vitessce-style visualization compatibility
```

Primary risk exposed:

```text
Catalog, provenance, and layout registry complexity under real consortium metadata.
```

### HEST-1k

Candidate source:

```text
https://github.com/mahmoodlab/hest
```

Purpose:

```text
spatial transcriptomics paired with whole-slide images
image-expression training shard generation
tile and patch indexing
storage amplification measurement
```

Primary risk exposed:

```text
Training layouts must provide higher read throughput than ad hoc sampling from analysis formats.
```

## Tier 3: Platform-Specific Spatial Resolution

### 10x Xenium / Visium public examples

Candidate source:

```text
https://www.10xgenomics.com/datasets
```

Purpose:

```text
transcript tables
cell segmentation polygons
cell-level spatial coordinates
platform-specific metadata preservation
```

Primary risk exposed:

```text
Coordinate and geometry schema must handle raw observed coordinates, registered coordinates, and segmentation-derived cell geometry.
```

## Selection Rule

The first real-data sprint should include:

```text
1 large h5ad-style scRNA dataset
1 SpatialData-compatible dataset
1 image-paired spatial transcriptomics dataset
1 high-resolution segmentation/transcript-table dataset
```

Each dataset must have a declared expected compatibility level:

```text
C0 archive lossless
C1 structural lossless
C2 semantic lossless
```
