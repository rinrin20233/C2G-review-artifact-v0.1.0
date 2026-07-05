# C2G v0.1.1 Claim Alignment

C2G v0.1.1 is organized around four review-artifact claims. The artifact is
not intended to show that one storage path dominates every primitive scan.
It is intended to make a cell-centric logical layer explicit, then derive
auditable physical layouts for repeated analysis, spatial, and training
workloads.

## Claim 1: Cell-Centric Logical Coverage

The logical layer represents heterogeneous cell-level objects while preserving
AnnData compatibility. C2G records entities, assays, matrices, coordinates,
geometries, media references, graphs, relationships, source maps, provenance,
foreign payloads, and training derivations in a single manifest contract.

The supported compatibility path in this artifact is lossless `.h5ad`
import/export for the audited subset: `obs`, `var`, categorical dictionaries,
CSR matrices, layers, embeddings, pairwise matrices, raw views, and archived
foreign payloads. Compatibility is structural and semantic; it is not a
byte-for-byte `.h5ad` identity claim.

## Claim 2: Profile-Specific Physical Layouts

C2G separates logical truth from physical speed. The `minimal` profile keeps
the compatibility receiver small, while `analysis` and `training` add derived
layouts that can be regenerated or evicted without invalidating the lossless
core.

This claim should be read as workload-specific, not universal. C2G may improve
the access paths its profile targets, such as feature-major analytical slices
or indexed composed spatial queries. Plain Zarr/Parquet/DuckDB paths,
TileDB-SOMA, or other specialized stores can be faster for narrower primitive
operations. The artifact therefore exposes layout readiness, storage reporting,
and benchmark commands rather than hiding materialization costs.

## Claim 3: Composable Spatial Access

Spatial selections are modeled as cell-centric selections that can compose with
matrices, transcript objects, media descriptors, boundary geometry, and stable
cell identifiers. This is distinct from claiming that every spatial predicate
is fastest through the same index.

The expected execution policy is cost-aware routing. Object-heavy and composed
queries may benefit from C2G indexes and accessors. Simple radius or window
predicates may be better served by raw scans, DuckDB, or another specialized
backend. C2G keeps those tradeoffs visible through separate indexed, no-index,
and baseline benchmark paths.

## Claim 4: Auditable Training-Derived Views

Training layouts are first-class derived outputs. The current RNA sparse-token
writer records shard metadata, split policy, sidecar metadata, length binning,
and leakage audits so downstream training inputs can be inspected and
reproduced.

The training claim is scoped to input-pipeline readiness.
`benchmark-training-shards` measures shard-read and tensorization-style
throughput surfaces for input preparation; it does not claim full
model-training speed, GPU transfer performance, optimizer behavior, or
end-to-end deep-learning throughput.

## Non-Claims

- C2G is not a replacement for AnnData, SpatialData, TileDB-SOMA, DuckDB,
  Zarr, Parquet, or OME-Zarr.
- C2G is not expected to be fastest for every primitive query.
- C2G does not yet provide complete SpatialData-native import/export.
- C2G does not yet implement OME-Zarr image pyramid ingestion.
- Current training layouts focus on RNA sparse-token shards; richer ATAC,
  perturbation, multiome, and image-patch training layouts remain future work.

## Artifact Hygiene

This anonymized release excludes manuscript sources, rendered paper PDFs,
local benchmark scratch paths, generated release bundles, and personal machine
paths. The public artifact keeps source code, tests, small fixtures,
documentation, schemas, and CI configuration needed to inspect the claims above.
