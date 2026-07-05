# C2G

C2G is a v0 prototype for cell-centric data infrastructure across single-cell
multi-omics and spatial multi-omics.

The core design rule is:

```text
Write normalized, read denormalized.
```

C2G keeps the logical record explicit: cells, assays, coordinates,
geometries, media references, graphs, relationships, provenance, and foreign
payloads remain visible in the manifest and materialized artifact. Workload
layouts are then derived from that logical source of truth for analysis,
spatial query, round-trip interoperability, and model training.

## What v0 Includes

- Manifest validation and lifecycle profiles for C2G artifacts.
- Lossless `.h5ad` import/export with source maps, category dictionaries, raw
  views, embeddings, pairwise matrices, and foreign payload preservation.
- Analysis layouts using Parquet tables, CSR/CSC Zarr matrices, metadata
  indexes, and spatial query indexes.
- Training layouts using sparse RNA token shards with split and leakage audits.
- Xenium-style spatial delivery paths and small real-data pressure-test tools.
- DatasetOps utilities for layered public collection registries, release
  checks, handoff bundles, and monthly collection workflows.

C2G intentionally does not invent a new binary matrix or image format. It
uses common substrates such as Arrow/Parquet, Zarr/N5, OME-Zarr/OME-TIFF,
GeoParquet/WKB, CSR/CSC blocks, and portable training shards.

## Status

This is an experimental v0 release. It is suitable for schema experiments,
interoperability pressure tests, artifact audits, and reproducible benchmark
harnesses. The API and file layout may still change.

This repository is the anonymized review artifact for C2G v0.1.1. Manuscript
sources, rendered paper PDFs, local benchmark scratch paths, generated release
bundles, and personal machine paths are intentionally excluded or generalized
for double-blind review. The repository keeps the source code, tests, small
fixtures, documentation, and CI configuration needed to inspect and reproduce
the software artifact.

## Claim Scope

C2G v0.1.1 is claim-aligned rather than fastest-system-aligned. It supports a
cell-centric logical layer, profile-specific physical layouts, composable
spatial access, and auditable training-derived views. It does not claim to
dominate every primitive scan: plain Zarr/Parquet/DuckDB paths, TileDB-SOMA,
SpatialData, or source-native readers may be faster for narrower operations.
C2G is most useful when repeated workloads need stable cell identifiers,
provenance, round-trip compatibility, spatial-to-matrix/media composition, and
profile-aware materialization costs.

Known gaps:

- SpatialData-native import/export is not complete beyond the current h5ad and
  Xenium-compatible paths.
- OME-Zarr image pyramid ingestion and image-patch training shards are not yet
  implemented.
- ATAC, perturbation, and richer multiome training shard layouts are future
  work.
- Round-trip equality targets structural, categorical, and sampled matrix
  fidelity, not byte-for-byte `.h5ad` identity.

## Install

Use Python 3.10 or newer. Python 3.11 or 3.12 is recommended for the full
interop stack.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[interop,dev]"
```

For lightweight schema-only use, omit the optional extras:

```bash
python -m pip install -e .
```

## Quick Start

Validate a manifest and inspect workload readiness:

```bash
c2g validate examples/minimal_manifest.json
c2g readiness examples/minimal_manifest.json
c2g workloads
```

Import an `.h5ad` file into the minimal lossless profile:

```bash
c2g import path/to/source.h5ad out/my_dataset.c2g \
  --dataset-id my_dataset \
  --profile minimal
```

Materialize analysis and training layouts only when needed:

```bash
c2g optimize out/my_dataset.c2g/manifest.json \
  --for analysis \
  --metadata-index online

c2g optimize out/my_dataset.c2g/manifest.json \
  --for training \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1
```

Run a compact artifact audit:

```bash
c2g benchmark-artifact out/my_dataset.c2g/manifest.json \
  --online-filter-column cell_type \
  --max-selected-cells 256 \
  --training-workers 4 \
  --training-batches-per-worker 40 \
  --training-batch-size 64
```

Export back to `.h5ad` and compare structure:

```bash
c2g export-h5ad out/my_dataset.c2g/manifest.json out/roundtrip.h5ad
c2g compare-h5ad-structure path/to/source.h5ad out/roundtrip.h5ad
```

## Repository Layout

```text
src/                          C2G Python package implementation
tests/                        Unit and integration tests
docs/                         Design notes and pressure-test documentation
examples/                     Tiny fixtures and seed manifests
schemas/                      DatasetOps JSON schemas
scripts/                      Benchmark, release, and audit helpers
```

## Tests

Run the local test suite with:

```bash
python -m pytest -q
```

The GitHub Actions CI workflow installs `.[interop]` on Python 3.11 and runs the
test suite with `unittest`. Manual workflow inputs can also verify delivery
packages, evidence bundles, release manifests, promoted baselines, and compact
release summaries.

## Documentation

- [Schema v0](docs/schema_v0.md)
- [Lossless Interop](docs/lossless_interop.md)
- [Lifecycle Profiles](docs/lifecycle_profiles.md)
- [Physical Layouts](docs/physical_layouts.md)
- [C2G v0.1.1 Claim Alignment](docs/claim_alignment_v0.1.1.md)
- [Stress Test Spec](docs/stress_test_spec.md)
- [DatasetOps Layered Registry v0](docs/datasetops_layered_registry_v0.md)
- [Seed Manifests](examples/seed_manifests/README.md)

## License

C2G is released under the Apache License 2.0. See [LICENSE](LICENSE).
