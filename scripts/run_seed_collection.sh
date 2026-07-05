#!/usr/bin/env bash
set -euo pipefail

ROOT="${1:-/private/tmp/bioframe_seed_collection}"
MONTH="${2:-2026-06}"
VERSION="${3:-2026.06-seed}"
MAX_DOWNLOAD_BYTES="${MAX_DOWNLOAD_BYTES:-}"

case "$ROOT" in
  /private/tmp/*|/tmp/*) ;;
  *)
    echo "Refusing to clear non-temporary root: $ROOT" >&2
    exit 2
    ;;
esac

rm -rf "$ROOT"
mkdir -p "$ROOT/watchers"

RUN_ARGS=()
if [[ -n "$MAX_DOWNLOAD_BYTES" ]]; then
  RUN_ARGS+=(--max-download-bytes "$MAX_DOWNLOAD_BYTES")
fi

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-watch-cellxgene \
  "$ROOT/watchers/cellxgene" \
  --manifest examples/seed_manifests/cellxgene_seed.tsv

PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-watch-geo \
  "$ROOT/watchers/geo" \
  --manifest examples/seed_manifests/geo_spatial_seed.tsv

if [[ ${#RUN_ARGS[@]} -gt 0 ]]; then
  PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-run-layered-monthly-release \
    "$ROOT/datasetops" \
    --month "$MONTH" \
    --version "$VERSION" \
    --layered-catalog "$ROOT/watchers/cellxgene/layered_catalog.json" \
    --layered-catalog "$ROOT/watchers/geo/layered_catalog.json" \
    --allow-review-reason unknown_license \
    --reviewer seed-smoke \
    --notes "Seed smoke release only; production releases require evidence-backed license review." \
    --require-recipe \
    "${RUN_ARGS[@]}"
else
  PYTHONPATH=src .venv/bin/python -m bioframe.cli datasets-run-layered-monthly-release \
    "$ROOT/datasetops" \
    --month "$MONTH" \
    --version "$VERSION" \
    --layered-catalog "$ROOT/watchers/cellxgene/layered_catalog.json" \
    --layered-catalog "$ROOT/watchers/geo/layered_catalog.json" \
    --allow-review-reason unknown_license \
    --reviewer seed-smoke \
    --notes "Seed smoke release only; production releases require evidence-backed license review." \
    --require-recipe
fi

echo "Seed release written to: $ROOT/datasetops/releases/$VERSION"
