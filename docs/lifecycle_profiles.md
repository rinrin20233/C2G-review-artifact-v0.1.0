# BioFrame Lifecycle Profiles

BioFrame separates the lossless logical dataset from optional physical layouts.
The core contract is:

1. Import must preserve enough information to export back to the source ecology.
2. Optimize may add derived layouts for faster analysis or training.
3. Evict may delete derived layouts without breaking lossless export.

## Profiles

### minimal

`minimal` is the low-write, low-storage import profile. It stores the h5ad-compatible
core: `obs`, `var`, category dictionaries, CSR `X`, CSR layers, embeddings,
graphs, raw, and archived `uns` payloads when present.

It intentionally avoids derived accelerators such as CSC matrix companions,
SQLite point indexes, hierarchy relationship tables, and training shards.

```bash
bioframe import input.h5ad atlas.bioframe --profile minimal
bioframe export-h5ad atlas.bioframe/manifest.json roundtrip.h5ad
```

### analysis

`analysis` adds read-optimized derived layouts:

- CSC companions for feature-major access.
- SQLite metadata lookup for `obs_id` and, optionally, online equality filters.
- Hierarchical metadata tables for donor/sample/batch relationships.

```bash
bioframe optimize atlas.bioframe/manifest.json --for analysis --metadata-index point
bioframe benchmark-online-query atlas.bioframe/manifest.json
```

`--metadata-index point` is the economical default. It stores `obs_id` and
`__bioframe_order` for point lookup and matrix-position routing. Use
`--metadata-index online` for hosted atlas browsing: it adds per-column B-tree
indexes and low-cardinality value-count tables so count+page metadata filters
avoid full obs scans.

```bash
bioframe optimize atlas.bioframe/manifest.json --for analysis --metadata-index online
```

### training

`training` adds RNA sparse-token training shards from the analysis manifest.
The current writer supports length binning and metadata sidecars so DataLoader
workloads can avoid long-tail read amplification.

```bash
bioframe optimize atlas.bioframe/manifest.json --for training --metadata-columns cell_type,batch
bioframe benchmark-training-shards atlas.bioframe/training_shards/manifest.json
```

## Eviction

Derived layouts are marked with `derived: true`. Eviction removes those physical
files and updates the manifest while preserving the lossless core.

```bash
bioframe evict atlas.bioframe/manifest.json --profile analysis
bioframe evict atlas.bioframe/manifest.json --profile training
```

After eviction, `export-h5ad` should still work. This makes BioFrame suitable
for economical workflows: import once, optimize when needed, and evict caches
when storage pressure matters.

## Storage Reports

`bioframe storage-report` reports both total amplification and grouped costs.
Use `by_profile` to explain where bytes are spent:

- `minimal`: lossless h5ad-compatible core.
- `analysis`: CSC, metadata indexes, hierarchy tables, spatial indexes.
- `training`: derived training shards.

Use `by_layout_type` to inspect physical bottlenecks such as
`metadata_point_index`, `analysis_matrix`, or `training_shards`.

Quality gates should use the grouped fields where possible. A total
amplification number is useful for capacity planning, but it can hide the fact
that `minimal`, `analysis`, and `training` serve different product goals and
can be evicted independently.
