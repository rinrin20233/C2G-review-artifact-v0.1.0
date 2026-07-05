# GEO Offline Watcher

The GEO watcher is offline-first at the catalog layer. It parses local GEO
series/sample/file manifests and emits BioFrame DatasetOps layered registry
tables.

For common GSE inputs, first export GEO SOFT metadata into that local manifest:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-export-geo-series-manifest \
  out/geo_series.tsv \
  --accession GSE178361 \
  --accession GSE318562
```

By default this command reads the NCBI GEO family SOFT gzip path
(`.../geo/series/GSEnnn/GSE*/soft/GSE*_family.soft.gz`) so sample and
supplementary-file metadata are included when GEO exposes them.

Then run the offline watcher:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-geo out/geo \
  --manifest out/geo_series.tsv
```

Repeat `--manifest` to merge multiple exported tables.

Output:

```text
out/geo/
  collections.geo.csv
  datasets.geo.csv
  samples.geo.csv
  assets.geo.csv
  layered_catalog.json
  validation.json
```

Recommended manifest columns:

```text
GSE / series_accession         -> datasets.dataset_id / datasets.accession
Series Title / series_title    -> datasets.title
Summary / summary              -> dataset notes and domain inference
GSM / sample_accession         -> samples.sample_id
Sample Title / sample_title    -> sample notes
Organism / species             -> dataset/sample organism
Tissue / source_name           -> tissue metadata
supplementary_file / ftp / url -> file assets
SRA Run / run_accession        -> SRA run assets
platform / assay / technology  -> assay and omics-domain inference
PMID / DOI                     -> publication metadata
```

v0 treats GEO as a repository-level collection (`collection_id=geo`) and each
GSE series as a dataset. GEO licensing, consent, and redistribution status vary
by study, so records are marked `license=unknown` and `redistributable=false`
for downstream review. In monthly releases, GEO records are therefore
recipe-only unless a curator adds explicit redistribution evidence and a
supported materializable asset.

The watcher infers coarse domains from title/summary/platform text:

```text
Visium, Xenium, MERFISH, CosMx, spatial -> spatial_omics
single-cell, scRNA, snRNA, scATAC       -> single_cell_omics
bulk, RNA-seq, DNA-seq                  -> bulk_omics
otherwise                               -> metadata
```
