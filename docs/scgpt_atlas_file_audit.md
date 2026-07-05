# scGPT CellXGene Atlas File Audit

This note records what the public scGPT CellXGene reference atlas contains and
how its FAISS atlas-building script works. It is meant as a design reference for
BioFrame atlas construction.

## Public Folder Contents

Downloaded folder:

```text
/private/tmp/scgpt_cellxgene_faiss_index/
  index.faiss         809M
  index_config.json   357B
  meta.h5ad           1.4G
```

Important: `meta.h5ad` is not a standard AnnData object. It is an HDF5 sidecar
with one dataset:

```text
/meta_labels
  shape: 35,096,827
  dtype: object/string labels
```

Sample labels:

```text
CD16-positive, CD56-dim natural killer cell, human
CD14-positive monocyte
CD8-positive, alpha-beta memory T cell
regulatory T cell
```

## Index Config

The downloaded `index_config.json` contains:

```json
{
  "embedding_dir": "/scratch/hdd001/home/haotian/cellxgene_cencus_embed/",
  "meta_dir": null,
  "recursive": true,
  "embedding_file_suffix": ".h5ad",
  "meta_file_suffix": null,
  "embedding_key": null,
  "meta_key": "cell_type",
  "gpu": true,
  "num_workers": 1,
  "index_desc": "PCA64,IVF16384_HNSW32,PQ16",
  "num_embeddings": 35096827,
  "num_features": 512,
  "nprobe": 128
}
```

This confirms that the released atlas is a 35.1M-cell embedding/index artifact,
not a raw expression matrix.

## Official Builder Logic

Official source:

- `https://raw.githubusercontent.com/bowang-lab/scGPT/main/tutorials/build_atlas_index_faiss.py`

The builder expects a directory of `.h5ad` embedding files. For each file:

1. Load the file with `scanpy.read`.
2. Read embeddings from `adata.X` when `embedding_key` is `None`.
3. Convert embeddings to dense `float32`.
4. Read labels from `adata.obs[meta_key]`, default `cell_type`.
5. Concatenate all embeddings into one large `float32` matrix.
6. Concatenate all labels into one array.
7. Build a FAISS index using `faiss.index_factory`.
8. Train the index on all embeddings.
9. Add all embeddings to the index.
10. Save:
    - `index.faiss`
    - `meta.h5ad`, containing only `meta_labels`
    - `index_config.json`

The default index factory string is:

```text
PCA64,IVF16384_HNSW32,PQ16
```

Meaning:

- compress/search 512-dimensional embeddings through a PCA-64 transform;
- use an IVF coarse quantizer with 16,384 clusters;
- use HNSW32 for the IVF quantizer;
- store product-quantized vectors with PQ16.

The builder sets `nprobe` automatically for IVF indexes. For 16,384 clusters,
the released config uses:

```text
nprobe = 128
```

## Query Logic

The tutorial loads:

```python
index, meta_labels = load_index(index_dir)
```

Then for query cell embeddings:

```python
distances, idx = index.search(query_embeddings, k)
neighbor_labels = meta_labels[idx]
predictions = vote(neighbor_labels)
```

The script provides two voting utilities:

- `vote`: simple majority vote among nearest-neighbor labels.
- `weighted_vote`: adjusts votes by inverse global label frequency.

## Design Lessons For BioFrame

The scGPT atlas layout is effective because it separates three concerns:

1. **Reference vectors** are compressed into a FAISS index.
2. **Labels** are stored as an aligned sidecar array.
3. **Build provenance** is stored in a small JSON config.

BioFrame should generalize this into a first-class reference artifact view:

```text
reference_atlas/
  manifest.json
  vectors/
    embedding_model: scGPT
    embedding_dim: 512
    source_cell_count: 35,096,827
  indexes/
    faiss/
      index.faiss
      index_config.json
  labels/
    cell_type_dictionary.parquet
    cell_label_codes.arrow or zarr
  provenance/
    source_census_version
    source_filters
    embedding_model_checksum
    build_script_checksum
    split/leakage policy when applicable
```

Compared with scGPT's public folder, BioFrame should improve:

- Use a clearer extension than `meta.h5ad` for non-AnnData sidecars.
- Store label dictionaries and integer codes instead of only variable-length
  object strings.
- Preserve source cell IDs so retrieved neighbors can be traced back to source
  datasets.
- Record ontology IDs for labels, not only free-text cell type names.
- Separate vector payloads, search indexes, labels, and provenance in the
  manifest instead of relying on convention.
- Support multiple indexes over the same embeddings, such as exact/IVF/PQ/HNSW
  variants for different latency-memory tradeoffs.

## Original CELLxGENE Corpus Construction Logic

The upstream raw cell corpus is not described as a static list of collection
`.h5ad` downloads. The scGPT repository contains a dedicated CELLxGENE Census
pipeline under:

```text
data/cellxgene/
  README.md
  data_config.py
  build_soma_idx.py
  download_partition.py
  build_large_scale_data.py
  metainfo.json
  query_list.txt
  cancer_list.txt
```

Official repository source:

- `https://github.com/bowang-lab/scGPT/tree/main/data/cellxgene`

The pipeline uses CELLxGENE Census release:

```text
VERSION = "2023-05-08"
```

The documented workflow is:

```text
CELLxGENE Census query
  -> soma_joinid index files
  -> h5ad partitions, max 200,000 cells each
  -> scBank / scb files for high-performance pretraining I/O
```

The query list is:

```text
heart
blood
brain
lung
kidney
intestine
pancreas
others
pan-cancer
```

For normal pretraining data, `data_config.py` builds filters like:

```python
suspension_type != 'na' and disease == 'normal' and tissue_general == '{tissue}'
```

For `others`, it selects normal cells outside the named major tissues. For
`pan-cancer`, it selects diseases listed in `cancer_list.txt`.

`build_soma_idx.py` opens the Census and writes one `{query_name}.idx` file:

```python
cell_metadata = census["census_data"]["homo_sapiens"].obs.read(
    value_filter=VALUE_FILTER[query_name],
    column_names=["soma_joinid"],
)
```

`download_partition.py` then reads those `soma_joinid` values, takes one
partition, and materializes it as h5ad:

```python
adata = cellxgene_census.get_anndata(
    census,
    organism="Homo sapiens",
    obs_coords=id_partition,
)
adata.write_h5ad(query_adata_path)
```

The resulting files are organized by query:

```text
DATA_PATH/
  heart/
    partition_0.h5ad
    partition_1.h5ad
    ...
  blood/
    partition_0.h5ad
    ...
```

The repository README says each partition contains at most 200,000 cells, with
the limit controlled by `MAX_PARTITION_SIZE` in the shell wrapper.

`build_large_scale_data.py` then converts a directory of partition/dataset
h5ad files into scGPT's `scBank` format. It preserves counts in
`adata.layers["counts"]`, filters genes, and writes high-performance `.scb`
databanks.

There is also a `metainfo.json` containing 60 CELLxGENE `.cxg` URLs and names.
This appears to be a metadata helper for collection-style h5ad files, not the
main Census partitioning mechanism used by the README workflow. A local
summary was written to:

```text
/private/tmp/scgpt_cellxgene_metainfo_summary.tsv
```

## Local Benchmark Result

Using CPU FAISS on the downloaded public folder:

```text
FAISS ntotal: 35,096,827
FAISS dim: 512
index.faiss: 808.62 MiB
full folder: 2250.00 MiB
median index load: 290.643 ms
median search for 4,000 synthetic queries at k=10: 846.780 ms
search p95: 865.373 ms
median throughput: 4,723.78 queries/sec
```

Artifact paths:

```text
/private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.json
/private/tmp/bioframe_scgpt_cellxgene_faiss_benchmark.md
```

## Related Public Corpus Check: Nicheformer

Correction from the 2026-06-29 discussion: unlike scGPT's public reference
atlas, Nicheformer does publish a large `.h5ad` corpus on HuggingFace:

- `https://huggingface.co/datasets/theislab/SpatialCorpus-110M`

The HuggingFace page reports:

```text
Files: 135 .h5ad files
Size: 405 GB
```

This means Nicheformer's SpatialCorpus-110M is a concrete candidate for a
BioFrame large-scale spatial `.h5ad` ingestion benchmark. It should be treated
separately from the GitHub `data/spatialcorpus-110M` exemplar scripts, which
show how selected datasets can be downloaded/preprocessed but are not the full
published corpus themselves.
