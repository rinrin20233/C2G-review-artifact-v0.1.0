#!/usr/bin/env bash
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x ".venv/bin/python" ]]; then
    PYTHON_BIN=".venv/bin/python"
  else
    PYTHON_BIN="python"
  fi
fi

ROOT="${1:-/tmp/bioframe_public_collection_smoke}"
MONTH="${2:-2026-06}"
VERSION="${3:-2026.06-public-smoke}"
MAX_DOWNLOAD_BYTES="${MAX_DOWNLOAD_BYTES:-10000000}"
CELLXGENE_LIMIT_COLLECTIONS="${CELLXGENE_LIMIT_COLLECTIONS:-1}"
CELLXGENE_LIMIT_DATASETS="${CELLXGENE_LIMIT_DATASETS:-10}"
SCANPY_PBMC68K_H5AD="${SCANPY_PBMC68K_H5AD:-}"
SCANPY_SOURCE_URL="${SCANPY_SOURCE_URL:-https://raw.githubusercontent.com/scverse/scanpy/main/src/scanpy/datasets/10x_pbmc68k_reduced.h5ad}"

case "$ROOT" in
  /private/tmp/*|/tmp/*) ;;
  *)
    echo "Refusing to clear non-temporary root: $ROOT" >&2
    exit 2
    ;;
esac

if [[ -z "$SCANPY_PBMC68K_H5AD" ]]; then
  for candidate in \
    ".venv-cellxgene/lib/python3.12/site-packages/scanpy/datasets/10x_pbmc68k_reduced.h5ad" \
    ".venv/lib/python3.12/site-packages/scanpy/datasets/10x_pbmc68k_reduced.h5ad" \
    ".venv/lib/python3.11/site-packages/scanpy/datasets/10x_pbmc68k_reduced.h5ad"
  do
    if [[ -f "$candidate" ]]; then
      SCANPY_PBMC68K_H5AD="$candidate"
      break
    fi
  done
fi

rm -rf "$ROOT"
mkdir -p "$ROOT/run/downloads"

if [[ -z "$SCANPY_PBMC68K_H5AD" || ! -f "$SCANPY_PBMC68K_H5AD" ]]; then
  SCANPY_PBMC68K_H5AD="$ROOT/run/downloads/10x_pbmc68k_reduced.h5ad"
  curl -L --fail --silent --show-error "$SCANPY_SOURCE_URL" -o "$SCANPY_PBMC68K_H5AD"
fi

if [[ ! -f "$SCANPY_PBMC68K_H5AD" ]]; then
  echo "Scanpy PBMC68k reduced h5ad not found and download failed." >&2
  exit 2
fi

SHA256="$(LC_ALL=C LANG=C shasum -a 256 "$SCANPY_PBMC68K_H5AD" | awk '{print $1}')"
BYTES="$(wc -c < "$SCANPY_PBMC68K_H5AD" | tr -d ' ')"

cat > "$ROOT/run/curated_public_assets.raw.tsv" <<TSV
collection_id	collection_title	provider	landing_page	download_page	dataset_id	title	omics_domain	sample_id	organism	tissue	disease	sample_type	platform	assay	modalities	cell_count	feature_count	citation	publication_doi	asset_id	asset_type	asset_format	local_path	asset_source_url	source_download_page	checksum	checksum_algorithm	bytes	license	redistributable	license_url	terms_url	is_primary	notes
scanpy_examples	Scanpy packaged example datasets	scverse Scanpy	https://scanpy.readthedocs.io/	https://github.com/scverse/scanpy	scanpy_10x_pbmc68k_reduced	Scanpy bundled 10x PBMC68k reduced h5ad	single_cell_omics	scanpy_pbmc68k_donor_a	human	peripheral blood	normal	single cells	10x Genomics	single_cell_rna_seq	transcriptomics	700	765	10x PBMC68k reduced example distributed with Scanpy; original PBMC 68k dataset from 10x Genomics.	10.1186/s13059-017-1382-0	scanpy_10x_pbmc68k_reduced_h5ad	h5ad	h5ad	$SCANPY_PBMC68K_H5AD	$SCANPY_SOURCE_URL	https://github.com/scverse/scanpy/tree/main/src/scanpy/datasets	$SHA256	sha256	$BYTES	BSD-3-Clause	true	https://github.com/scverse/scanpy/blob/main/LICENSE	https://github.com/scverse/scanpy	true	Small real h5ad seed for exercising BioFrame materialized public collection release.
TSV

cat > "$ROOT/run/source_strategy.json" <<JSON
{
  "schema_version": "bioframe.public_collection_source_strategy.v1",
  "name": "BioFrame public collection smoke source strategy",
  "description": "Bounded smoke strategy with one legal local h5ad materialization candidate and live CELLxGENE recipe records.",
  "source_policy": {
    "include_domains": ["single_cell_omics"],
    "recipe_only_sources": ["cellxgene_discover"],
    "materialization_candidate_sources": ["curated_scanpy_fixture"]
  },
  "license_policy": {
    "require_redistributable_for_materialization": true,
    "require_complete_asset_metadata": true,
    "allow_review_reason": ["unknown_license"]
  }
}
JSON

cat > "$ROOT/config.json" <<JSON
{
  "root": "$ROOT/datasetops",
  "month": "$MONTH",
  "version": "$VERSION",
  "work_dir": "$ROOT/run",
  "cellxgene_discover": {
    "enabled": true,
    "manifest_output": "$ROOT/run/cellxgene_discover.tsv",
    "watcher_output_dir": "$ROOT/run/cellxgene",
    "limit_collections": $CELLXGENE_LIMIT_COLLECTIONS,
    "limit_datasets": $CELLXGENE_LIMIT_DATASETS,
    "license": "unknown",
    "redistributable": false
  },
  "enrichment": {
    "input": "$ROOT/run/curated_public_assets.raw.tsv",
    "output": "$ROOT/run/curated_public_assets.tsv",
    "overwrite": false,
    "download_sources": false,
    "max_download_bytes": $MAX_DOWNLOAD_BYTES
  },
  "triage": {
    "enabled": true,
    "report": "$ROOT/run/curated_asset_triage.json",
    "max_recommended_bytes": $MAX_DOWNLOAD_BYTES,
    "apply_policy": true,
    "policy_output": "$ROOT/run/curated_public_assets.policy.tsv",
    "materialize_top_n": 1,
    "materialize_tier": ["high", "medium"]
  },
  "release": {
    "min_materialized": 1,
    "min_spatial_materialized": 0,
    "require_recipe": true,
    "allow_review_reason": ["unknown_license"],
    "reviewer": "public-collection-smoke",
    "notes": "Config-driven public collection smoke with one legal materialized h5ad and live CELLxGENE recipe records."
  }
}
JSON

"$PYTHON_BIN" -m compileall -q src scripts
PYTHONPATH=src "$PYTHON_BIN" -m bioframe.cli datasets-run-curated-assets-config "$ROOT/config.json"
PYTHONPATH=src "$PYTHON_BIN" -m bioframe.cli datasets-verify-release-bundle "$ROOT/datasetops" --version "$VERSION"
"$PYTHON_BIN" scripts/write_public_collection_review_packet.py "$ROOT" --month "$MONTH" --version "$VERSION"
"$PYTHON_BIN" scripts/audit_public_collection_lifecycle.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --output "$ROOT/datasetops/releases/$VERSION/publication_lifecycle_audit.json"

echo "Config-driven public collection smoke release written to: $ROOT/datasetops/releases/$VERSION"
echo "Materialization plan: $ROOT/datasetops/releases/$VERSION/materialization_plan.json"
echo "Publication review packet: $ROOT/datasetops/releases/$VERSION/publication_review_packet.json"
echo "Publication lifecycle audit: $ROOT/datasetops/releases/$VERSION/publication_lifecycle_audit.json"
