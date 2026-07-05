# DatasetOps Layered Registry v0

The v0 registry separates source governance into four layers:

```text
collection -> dataset -> sample -> asset
```

The registry covers both spatial (multi-)omics and single-cell (multi-)omics.
HTAN and other portal watchers should first emit this layered registry, then the
monthly release pipeline can project it into release sources.

## Collections

Collections describe portals, consortia, atlases, or source indexes.

Required:

```text
collection_id
title
provider
landing_page
```

Recommended:

```text
source_type
download_page
description
license
redistributable
access_type
access_controlled
release
last_updated
license_url
terms_url
license_evidence_url
redistribution_terms_url
controlled_access_repository
citation
publication_doi
pmid
notes
```

## Datasets

Datasets describe a logical unit that can be reviewed, released, converted, or
benchmarked.

Required:

```text
dataset_id
collection_id
title
omics_domain
assay
modalities
```

`omics_domain` must be one of:

```text
spatial_omics
single_cell_omics
bulk_omics
metadata
```

Recommended:

```text
study_name
accession
data_level
source_format
source_url
landing_page
download_page
license
redistributable
license_url
terms_url
license_evidence_url
redistribution_terms_url
access_type
access_controlled
organism
organism_ontology_id
tissue
tissue_ontology_id
disease
disease_ontology_id
cancer_type
tumor_site
sample_type
preservation
platform
technology
has_spatial_coordinates
has_morphology_image
has_segmentation
has_cell_boundaries
has_annotations
reference_genome
matrix_unit
coordinate_unit
donor_count
sample_count
biospecimen_count
cell_count
spot_count
feature_count
citation
publication_doi
pmid
release
last_updated
priority
notes
```

## Samples

Samples describe donor, biospecimen, section, or sample-level records. v0 does
not split donors into a separate table; `donor_id` is recorded here.

Required:

```text
sample_id
dataset_id
```

Recommended:

```text
donor_id
biospecimen_id
section_id
organism
tissue
disease
cancer_type
tumor_site
sample_type
preservation
sex
age
development_stage
spatial_region
notes
```

## Assets

Assets describe actual files or fetchable source records.

Required:

```text
asset_id
dataset_id
asset_type
asset_format
```

At least one locator should be available:

```text
source_url
local_path
checksum
```

Recommended:

```text
sample_id
source_download_page
checksum_algorithm
bytes
access_type
access_controlled
license
redistributable
license_url
terms_url
license_evidence_url
redistribution_terms_url
is_primary
notes
```

For materialized releases, `redistributable=true` should be backed by at least
one evidence anchor such as `license_url`, `terms_url`, `source_landing_page`,
`source_download_page`, `citation`, `publication_doi`, or `pmid`. Alias fields
`license_evidence_url`, `license_page`, and `redistribution_terms_url` are
normalized by the pipeline.

## Validation

```bash
PYTHONPATH=src python -m bioframe.cli datasets-validate-layered-catalog layered_catalog.json
```

Validation checks:

- Required fields.
- Unique collection and dataset IDs.
- Unique sample keys within each dataset.
- Unique asset keys within each dataset.
- Dataset references to collections.
- Sample and asset references to datasets.
- Asset sample references within the same dataset.
- `omics_domain` and `access_type` enums.
- Asset locator presence.

Warnings report incomplete but usable records, such as missing assets, missing
samples, unknown collection licenses, or spatial datasets that do not declare
spatial coordinates.

## HTAN Offline-First Target

The first HTAN watcher should parse a locally downloaded/exported HTAN manifest
or CSV/JSON export and emit:

```text
collections.htan.csv
datasets.htan.csv
samples.htan.csv
assets.htan.csv
```

It should not download large data files in v0.
