#!/usr/bin/env bash
set -euo pipefail

ROOT="${1:-/private/tmp/bioframe_spatial_h5ad_seed_collection}"
MONTH="${2:-2026-06}"
VERSION="${3:-2026.06-spatial-h5ad-seed}"
MAX_DOWNLOAD_BYTES="${MAX_DOWNLOAD_BYTES:-20000000000}"

SPATIAL_H5AD="${SPATIAL_H5AD:-}"
SPATIAL_DATASET_ID="${SPATIAL_DATASET_ID:-spatial_h5ad_seed}"
SPATIAL_TITLE="${SPATIAL_TITLE:-Spatial h5ad seed}"
SPATIAL_COLLECTION_ID="${SPATIAL_COLLECTION_ID:-spatial_h5ad_public_seed}"
SPATIAL_COLLECTION_TITLE="${SPATIAL_COLLECTION_TITLE:-Spatial h5ad public seed}"
SPATIAL_PROVIDER="${SPATIAL_PROVIDER:-curated}"
SPATIAL_SOURCE_URL="${SPATIAL_SOURCE_URL:-}"
SPATIAL_LANDING_PAGE="${SPATIAL_LANDING_PAGE:-${SPATIAL_SOURCE_URL:-https://example.org/spatial-h5ad-seed}}"
SPATIAL_DOWNLOAD_PAGE="${SPATIAL_DOWNLOAD_PAGE:-$SPATIAL_LANDING_PAGE}"
SPATIAL_LICENSE="${SPATIAL_LICENSE:-CC-BY-4.0}"
SPATIAL_LICENSE_URL="${SPATIAL_LICENSE_URL:-https://creativecommons.org/licenses/by/4.0/}"
SPATIAL_TERMS_URL="${SPATIAL_TERMS_URL:-$SPATIAL_LICENSE_URL}"
SPATIAL_CITATION="${SPATIAL_CITATION:-Curated spatial h5ad seed}"
SPATIAL_PUBLICATION_DOI="${SPATIAL_PUBLICATION_DOI:-}"
SPATIAL_ORGANISM="${SPATIAL_ORGANISM:-human}"
SPATIAL_ORGANISM_ONTOLOGY_ID="${SPATIAL_ORGANISM_ONTOLOGY_ID:-NCBITaxon:9606}"
SPATIAL_TISSUE="${SPATIAL_TISSUE:-unknown tissue}"
SPATIAL_DISEASE="${SPATIAL_DISEASE:-unknown}"
SPATIAL_PLATFORM="${SPATIAL_PLATFORM:-spatial h5ad}"
SPATIAL_ASSAY="${SPATIAL_ASSAY:-spatial_transcriptomics}"
SPATIAL_MODALITIES="${SPATIAL_MODALITIES:-transcriptomics|spatial_coordinates}"
SPATIAL_NOTES="${SPATIAL_NOTES:-Evidence-backed spatial h5ad seed with obsm/spatial coordinates.}"

case "$ROOT" in
  /private/tmp/*|/tmp/*) ;;
  *)
    echo "Refusing to clear non-temporary root: $ROOT" >&2
    exit 2
    ;;
esac

if [[ -z "$SPATIAL_H5AD" || ! -f "$SPATIAL_H5AD" ]]; then
  echo "Set SPATIAL_H5AD=/path/to/a spatial .h5ad file containing obsm/spatial" >&2
  exit 2
fi

SPATIAL_INFO_JSON="$(
  PYTHONPATH=src .venv/bin/python - "$SPATIAL_H5AD" <<'PY'
import json
import sys
from pathlib import Path

import anndata as ad

path = Path(sys.argv[1])
adata = ad.read_h5ad(path, backed="r")
if "spatial" not in adata.obsm:
    raise SystemExit("SPATIAL_H5AD must contain obsm['spatial']")
shape = tuple(int(value) for value in adata.obsm["spatial"].shape)
if len(shape) != 2 or shape[1] < 2:
    raise SystemExit(f"obsm['spatial'] must be a 2D coordinate array with at least 2 columns; observed {shape}")
print(json.dumps({"n_obs": int(adata.n_obs), "n_vars": int(adata.n_vars), "spatial_shape": shape}))
PY
)"

CELL_COUNT="$(PYTHONPATH=src .venv/bin/python -c 'import json,sys; print(json.loads(sys.argv[1])["n_obs"])' "$SPATIAL_INFO_JSON")"
FEATURE_COUNT="$(PYTHONPATH=src .venv/bin/python -c 'import json,sys; print(json.loads(sys.argv[1])["n_vars"])' "$SPATIAL_INFO_JSON")"
SHA256="$(PYTHONPATH=src .venv/bin/python - "$SPATIAL_H5AD" <<'PY'
import hashlib
import sys
from pathlib import Path

path = Path(sys.argv[1])
digest = hashlib.sha256()
with path.open("rb") as handle:
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)
print(digest.hexdigest())
PY
)"
BYTES="$(wc -c < "$SPATIAL_H5AD" | tr -d ' ')"

rm -rf "$ROOT"
mkdir -p "$ROOT/watchers/spatial_h5ad"

cat > "$ROOT/watchers/spatial_h5ad/collections.spatial_h5ad.csv" <<CSV
collection_id,title,source_type,provider,landing_page,download_page,description,license,redistributable,access_type,access_controlled,release,last_updated,license_url,terms_url,citation,publication_doi,notes
$SPATIAL_COLLECTION_ID,$SPATIAL_COLLECTION_TITLE,curated,$SPATIAL_PROVIDER,$SPATIAL_LANDING_PAGE,$SPATIAL_DOWNLOAD_PAGE,Curated spatial h5ad collection seed.,$SPATIAL_LICENSE,true,open,false,$VERSION,$MONTH-01,$SPATIAL_LICENSE_URL,$SPATIAL_TERMS_URL,$SPATIAL_CITATION,$SPATIAL_PUBLICATION_DOI,$SPATIAL_NOTES
CSV

cat > "$ROOT/watchers/spatial_h5ad/datasets.spatial_h5ad.csv" <<CSV
dataset_id,collection_id,title,domain,study_name,source_format,source_url,landing_page,download_page,license,redistributable,access_type,access_controlled,organism,organism_ontology_id,tissue,disease,sample_type,platform,technology,assay,modalities,has_spatial_coordinates,has_annotations,matrix_unit,cell_count,feature_count,citation,publication_doi,release,last_updated,license_url,terms_url,notes,priority
$SPATIAL_DATASET_ID,$SPATIAL_COLLECTION_ID,$SPATIAL_TITLE,spatial_omics,$SPATIAL_TITLE,h5ad,$SPATIAL_SOURCE_URL,$SPATIAL_LANDING_PAGE,$SPATIAL_DOWNLOAD_PAGE,$SPATIAL_LICENSE,true,open,false,$SPATIAL_ORGANISM,$SPATIAL_ORGANISM_ONTOLOGY_ID,$SPATIAL_TISSUE,$SPATIAL_DISEASE,tissue section,$SPATIAL_PLATFORM,$SPATIAL_PLATFORM,$SPATIAL_ASSAY,$SPATIAL_MODALITIES,true,true,counts,$CELL_COUNT,$FEATURE_COUNT,$SPATIAL_CITATION,$SPATIAL_PUBLICATION_DOI,$VERSION,$MONTH-01,$SPATIAL_LICENSE_URL,$SPATIAL_TERMS_URL,$SPATIAL_NOTES,high
CSV

cat > "$ROOT/watchers/spatial_h5ad/samples.spatial_h5ad.csv" <<CSV
sample_id,dataset_id,organism,tissue,disease,sample_type,notes
${SPATIAL_DATASET_ID}_sample,$SPATIAL_DATASET_ID,$SPATIAL_ORGANISM,$SPATIAL_TISSUE,$SPATIAL_DISEASE,tissue section,Spatial h5ad seed sample.
CSV

cat > "$ROOT/watchers/spatial_h5ad/assets.spatial_h5ad.csv" <<CSV
asset_id,dataset_id,sample_id,asset_type,asset_format,local_path,source_url,source_download_page,checksum,checksum_algorithm,bytes,access_type,access_controlled,license,redistributable,license_url,terms_url,is_primary,notes
${SPATIAL_DATASET_ID}_h5ad,$SPATIAL_DATASET_ID,${SPATIAL_DATASET_ID}_sample,h5ad,h5ad,$SPATIAL_H5AD,$SPATIAL_SOURCE_URL,$SPATIAL_DOWNLOAD_PAGE,$SHA256,sha256,$BYTES,open,false,$SPATIAL_LICENSE,true,$SPATIAL_LICENSE_URL,$SPATIAL_TERMS_URL,true,Spatial h5ad with obsm/spatial coordinates.
CSV

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-build-layered-catalog \
  "$ROOT/watchers/spatial_h5ad/layered_catalog.json" \
  --collections "$ROOT/watchers/spatial_h5ad/collections.spatial_h5ad.csv" \
  --datasets "$ROOT/watchers/spatial_h5ad/datasets.spatial_h5ad.csv" \
  --samples "$ROOT/watchers/spatial_h5ad/samples.spatial_h5ad.csv" \
  --assets "$ROOT/watchers/spatial_h5ad/assets.spatial_h5ad.csv"

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-run-layered-monthly-release \
  "$ROOT/datasetops" \
  --month "$MONTH" \
  --version "$VERSION" \
  --layered-catalog "$ROOT/watchers/spatial_h5ad/layered_catalog.json" \
  --max-download-bytes "$MAX_DOWNLOAD_BYTES" \
  --min-materialized 1 \
  --min-spatial-materialized 1

echo "Spatial h5ad seed release written to: $ROOT/datasetops/releases/$VERSION"
