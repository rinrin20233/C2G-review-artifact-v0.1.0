# CELLxGENE Offline Watcher

The CELLxGENE watcher is offline-first. It parses local CELLxGENE Discover or
Census dataset manifests and emits BioFrame DatasetOps layered registry tables.

For monthly automation, first export a bounded snapshot from the public
CELLxGENE Discover API:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-export-cellxgene-discover-manifest \
  out/cellxgene_discover.tsv \
  --limit-collections 10 \
  --limit-datasets 100
```

Then feed the exported manifest into the offline watcher:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-cellxgene out/cellxgene \
  --manifest out/cellxgene_discover.tsv
```

Repeat `--manifest` to merge multiple exported tables.

Output:

```text
out/cellxgene/
  collections.cellxgene.csv
  datasets.cellxgene.csv
  samples.cellxgene.csv
  assets.cellxgene.csv
  layered_catalog.json
  validation.json
```

Recommended manifest columns:

```text
dataset_id / dataset_uuid       -> datasets.dataset_id / datasets.accession
dataset_title / title           -> datasets.title
collection_name / collection_id -> dataset notes
organism / tissue / disease     -> biological metadata
assay / platform                -> assay metadata
cell_count / donor_count        -> dataset scale metadata
sample_id / donor_id            -> optional samples table
h5ad_url / download_url / s3    -> h5ad or cloud-object assets
license / redistributable       -> policy metadata
doi / pmid / publication        -> citation metadata
```

The live Discover export uses the public API endpoint:

```text
https://api.cellxgene.cziscience.com/curation/v1/collections
```

The collection-list response is expanded through per-collection detail requests
so the manifest includes H5AD asset URLs and byte sizes when available.
CELLxGENE exposes downloadable H5AD assets, but the API response does not
encode dataset-level redistribution rights. For that reason the export defaults
to:

```text
license: unknown
redistributable: false
terms_url: https://cellxgene.cziscience.com/tos/
```

Curators can override those fields only after adding explicit license evidence.
Until then, CELLxGENE Discover rows should be treated as recipe-only entries in
public releases.

v0 treats CELLxGENE Discover as a repository-level collection
(`collection_id=cellxgene_discover`) and each CELLxGENE dataset as a DatasetOps
dataset. This makes CELLxGENE the preferred first large-scale single-cell source
for monthly collection building.

The watcher currently assumes CELLxGENE rows are single-cell omics:

```text
omics_domain: single_cell_omics
modalities: transcriptomics
```

If assay text includes ATAC, multiome, or chromatin terms, modalities are
recorded as:

```text
transcriptomics|chromatin_accessibility
```
