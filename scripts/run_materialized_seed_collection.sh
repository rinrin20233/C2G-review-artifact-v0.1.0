#!/usr/bin/env bash
set -euo pipefail

ROOT="${1:-/private/tmp/bioframe_materialized_seed_collection}"
MONTH="${2:-2026-06}"
VERSION="${3:-2026.06-materialized-seed}"
MAX_DOWNLOAD_BYTES="${MAX_DOWNLOAD_BYTES:-10000000}"
SCANPY_PBMC68K_H5AD="${SCANPY_PBMC68K_H5AD:-}"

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

if [[ ! -f "$SCANPY_PBMC68K_H5AD" ]]; then
  echo "Scanpy PBMC68k reduced h5ad not found. Set SCANPY_PBMC68K_H5AD=/path/to/10x_pbmc68k_reduced.h5ad" >&2
  exit 2
fi

rm -rf "$ROOT"
mkdir -p "$ROOT/watchers/scanpy_pbmc68k"

SHA256="$(LC_ALL=C LANG=C shasum -a 256 "$SCANPY_PBMC68K_H5AD" | awk '{print $1}')"
BYTES="$(wc -c < "$SCANPY_PBMC68K_H5AD" | tr -d ' ')"

cat > "$ROOT/watchers/scanpy_pbmc68k/collections.scanpy.csv" <<CSV
collection_id,title,source_type,provider,landing_page,download_page,description,license,redistributable,access_type,access_controlled,release,last_updated,license_url,terms_url,citation,publication_doi,notes
scanpy_examples,Scanpy packaged example datasets,package,scverse Scanpy,https://scanpy.readthedocs.io/,https://github.com/scverse/scanpy,Example datasets distributed with the Scanpy package.,BSD-3-Clause,true,open,false,1.12.1,2026-06-17,https://github.com/scverse/scanpy/blob/main/LICENSE,https://github.com/scverse/scanpy,Scanpy package metadata and bundled PBMC68k reduced h5ad,10.1186/s13059-017-1382-0,Offline materialized seed uses the h5ad bundled in the installed Scanpy package; production can fetch the public source URL.
CSV

cat > "$ROOT/watchers/scanpy_pbmc68k/datasets.scanpy.csv" <<CSV
dataset_id,collection_id,title,domain,study_name,source_format,source_url,landing_page,download_page,license,redistributable,access_type,access_controlled,organism,organism_ontology_id,tissue,disease,sample_type,platform,technology,assay,modalities,has_annotations,reference_genome,matrix_unit,cell_count,feature_count,citation,publication_doi,release,last_updated,license_url,terms_url,notes,priority
scanpy_10x_pbmc68k_reduced,scanpy_examples,Scanpy bundled 10x PBMC68k reduced h5ad,single_cell_omics,10x PBMC68k reduced Scanpy example,h5ad,https://raw.githubusercontent.com/scverse/scanpy/main/src/scanpy/datasets/10x_pbmc68k_reduced.h5ad,https://scanpy.readthedocs.io/en/stable/generated/scanpy.datasets.pbmc68k_reduced.html,https://github.com/scverse/scanpy/tree/main/src/scanpy/datasets,BSD-3-Clause,true,open,false,human,NCBITaxon:9606,peripheral blood,normal,single cells,10x Genomics,Chromium,single_cell_rna_seq,transcriptomics,true,GRCh38,counts,700,765,10x PBMC68k reduced example distributed with Scanpy; original PBMC 68k dataset from 10x Genomics.,10.1186/s13059-017-1382-0,scanpy-1.12.1,2026-06-17,https://github.com/scverse/scanpy/blob/main/LICENSE,https://github.com/scverse/scanpy,Small real h5ad seed for exercising BioFrame materialized public collection release.,high
CSV

cat > "$ROOT/watchers/scanpy_pbmc68k/samples.scanpy.csv" <<CSV
sample_id,dataset_id,organism,tissue,disease,sample_type,notes
scanpy_pbmc68k_donor_a,scanpy_10x_pbmc68k_reduced,human,peripheral blood,normal,single cells,Reduced PBMC68k example sample distributed with Scanpy.
CSV

cat > "$ROOT/watchers/scanpy_pbmc68k/assets.scanpy.csv" <<CSV
asset_id,dataset_id,sample_id,asset_type,asset_format,local_path,source_url,source_download_page,checksum,checksum_algorithm,bytes,access_type,access_controlled,license,redistributable,license_url,terms_url,is_primary,notes
scanpy_10x_pbmc68k_reduced_h5ad,scanpy_10x_pbmc68k_reduced,scanpy_pbmc68k_donor_a,h5ad,h5ad,$SCANPY_PBMC68K_H5AD,https://raw.githubusercontent.com/scverse/scanpy/main/src/scanpy/datasets/10x_pbmc68k_reduced.h5ad,https://github.com/scverse/scanpy/tree/main/src/scanpy/datasets,$SHA256,sha256,$BYTES,open,false,BSD-3-Clause,true,https://github.com/scverse/scanpy/blob/main/LICENSE,https://github.com/scverse/scanpy,true,Real h5ad bundled with Scanpy; source URL retained for recipe reproducibility.
CSV

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-build-layered-catalog \
  "$ROOT/watchers/scanpy_pbmc68k/layered_catalog.json" \
  --collections "$ROOT/watchers/scanpy_pbmc68k/collections.scanpy.csv" \
  --datasets "$ROOT/watchers/scanpy_pbmc68k/datasets.scanpy.csv" \
  --samples "$ROOT/watchers/scanpy_pbmc68k/samples.scanpy.csv" \
  --assets "$ROOT/watchers/scanpy_pbmc68k/assets.scanpy.csv"

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-watch-cellxgene \
  "$ROOT/watchers/cellxgene" \
  --manifest examples/seed_manifests/cellxgene_seed.tsv

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-watch-geo \
  "$ROOT/watchers/geo" \
  --manifest examples/seed_manifests/geo_spatial_seed.tsv

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-run-layered-monthly-release \
  "$ROOT/datasetops" \
  --month "$MONTH" \
  --version "$VERSION" \
  --layered-catalog "$ROOT/watchers/scanpy_pbmc68k/layered_catalog.json" \
  --layered-catalog "$ROOT/watchers/cellxgene/layered_catalog.json" \
  --layered-catalog "$ROOT/watchers/geo/layered_catalog.json" \
  --allow-review-reason unknown_license \
  --reviewer materialized-seed-smoke \
  --notes "Seed release includes one evidence-backed materialized Scanpy PBMC68k h5ad plus recipe-only real source records." \
  --max-download-bytes "$MAX_DOWNLOAD_BYTES" \
  --min-materialized 1 \
  --require-recipe

echo "Materialized seed release written to: $ROOT/datasetops/releases/$VERSION"
