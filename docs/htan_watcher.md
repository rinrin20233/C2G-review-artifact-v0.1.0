# HTAN Offline Watcher

The HTAN watcher is offline-first. It parses local HTAN portal exports and emits
BioFrame DatasetOps layered registry tables.

v0 supports a biospecimen metadata export:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-htan out/htan_bu \
  --biospecimens /path/to/table_data.tsv
```

When HTAN exports are downloaded as several layered metadata files, point the
watcher at the containing directory and let it classify common exports:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-htan out/htan_bu \
  --metadata-dir /path/to/htan_downloaded_exports \
  --atlas-id HTA3 \
  --atlas-name "HTAN BU"
```

The directory scanner recognizes biospecimen tables, component index JSON files,
portal bundles containing HTAN component JSON, and Synapse/HTAN file manifests.
It writes `htan_metadata_discovery.json` next to the layered catalog so the
curator can see which files were used and which local files were ignored.

It can also build the file/component entry table from the HTAN portal bundle or
an already extracted component index:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-htan out/htan_bu \
  --portal-bundle /path/to/explore-page-bundle.js \
  --atlas-id HTA3 \
  --atlas-name "HTAN BU"

PYTHONPATH=src python -m bioframe.cli datasets-watch-htan out/htan_bu \
  --component-index /path/to/htan_components.json \
  --atlas-id HTA3 \
  --atlas-name "HTAN BU"
```

If a file-level export from Synapse or HTAN is available, pass it as an
additional manifest. Repeat `--file-manifest` for multiple component exports:

```bash
PYTHONPATH=src python -m bioframe.cli datasets-watch-htan out/htan_bu \
  --component-index /path/to/htan_components.json \
  --file-manifest /path/to/scrna_level1_files.tsv \
  --file-manifest /path/to/imaging_level2_files.tsv \
  --atlas-id HTA3 \
  --atlas-name "HTAN BU"
```

Output:

```text
out/htan_bu/
  collections.htan.csv
  datasets.htan.csv
  samples.htan.csv
  assets.htan.csv
  htan_components.json
  htan_metadata_discovery.json
  layered_catalog.json
  validation.json
```

Mapping:

```text
HTAN Biospecimen ID -> samples.sample_id / samples.biospecimen_id
Participant ID      -> samples.donor_id
Atlas Name / ID     -> collection and inferred metadata dataset
Biospecimen Type    -> samples.sample_type
Preservation Method -> samples.preservation
Tumor Tissue Type   -> sample notes
Synapse ID          -> sample notes when present
```

Because a biospecimen table is not a file manifest, v0 creates one
`metadata_table` asset that points to the local biospecimen export.

When a portal bundle/component index is supplied, v0 creates one dataset and one
`synapse_component` asset per HTAN component. The `source_url` is the Synapse
entity page, for example `https://www.synapse.org/Synapse:syn39147409`. These
component assets are the reproducible entry points for expanding to file-level
rows through Synapse table/folder APIs in a network environment that can access
Synapse.

When `--file-manifest` is supplied, v0 creates one `file` asset per manifest row.
The parser accepts common Synapse/HTAN export columns, including:

```text
Synapse ID / synapseId / entityId -> assets.asset_id and source_url
parentId / Parent Synapse ID      -> component dataset assignment
File Name / filename / name       -> notes and format inference
File Format / fileFormat          -> assets.asset_format
Size / contentSize / bytes        -> assets.bytes
md5 / checksum / etag             -> assets.checksum
HTAN Biospecimen ID               -> notes for later sample-file relation
HTAN Data File ID                 -> notes
```

The current registry schema only allows `assets.sample_id` references within the
same dataset. HTAN biospecimens and assay files often live in different
component datasets, so the watcher records biospecimen IDs in `notes` for now.
A later registry revision should add an explicit cross-dataset sample/file
relation table.
