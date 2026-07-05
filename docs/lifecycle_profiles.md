# C2G Lifecycle Profiles

C2G separates the lossless logical dataset from optional physical layouts.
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
c2g import input.h5ad atlas.c2g --profile minimal
c2g export-h5ad atlas.c2g/manifest.json roundtrip.h5ad
```

### analysis

`analysis` adds read-optimized derived layouts:

- CSC companions for feature-major access.
- SQLite metadata lookup for `obs_id` and, optionally, online equality filters.
- Hierarchical metadata tables for donor/sample/batch relationships.

```bash
c2g optimize atlas.c2g/manifest.json --for analysis --metadata-index point
c2g benchmark-online-query atlas.c2g/manifest.json
```

`--metadata-index point` is the economical default. It stores `obs_id` and
`__bioframe_order` for point lookup and matrix-position routing. Use
`--metadata-index online` for hosted atlas browsing: it adds per-column B-tree
indexes and low-cardinality value-count tables so count+page metadata filters
avoid full obs scans.

```bash
c2g optimize atlas.c2g/manifest.json --for analysis --metadata-index online
```

### training

`training` adds RNA sparse-token training shards from the analysis manifest.
The current writer supports length binning and metadata sidecars so DataLoader
workloads can avoid long-tail read amplification.

```bash
c2g optimize atlas.c2g/manifest.json --for training --metadata-columns cell_type,batch
c2g benchmark-training-shards atlas.c2g/training_shards/manifest.json
```

## Eviction

Derived layouts are marked with `derived: true`. Eviction removes those physical
files and updates the manifest while preserving the lossless core.

```bash
c2g evict atlas.c2g/manifest.json --profile analysis
c2g evict atlas.c2g/manifest.json --profile training
```

After eviction, `export-h5ad` should still work. This makes C2G suitable
for economical workflows: import once, optimize when needed, and evict caches
when storage pressure matters.

## Storage Reports

`c2g storage-report` reports both total amplification and grouped costs.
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
