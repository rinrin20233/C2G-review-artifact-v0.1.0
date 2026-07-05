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

DEFAULT_MONTH="$("$PYTHON_BIN" - <<'PY'
from datetime import datetime, timezone
print(datetime.now(timezone.utc).strftime("%Y-%m"))
PY
)"
MONTH="${2:-${PUBLIC_COLLECTION_MONTH:-$DEFAULT_MONTH}}"
VERSION="${3:-${PUBLIC_COLLECTION_VERSION:-${MONTH//-/.}-public-collection}}"
DEFAULT_ROOT="/tmp/bioframe_public_collection_${MONTH//-/_}"
ROOT="${1:-${PUBLIC_COLLECTION_ROOT:-$DEFAULT_ROOT}}"
MAX_DOWNLOAD_BYTES="${MAX_DOWNLOAD_BYTES:-100000000}"
MATERIALIZE_TOP_N="${MATERIALIZE_TOP_N:-3}"
CELLXGENE_LIMIT_COLLECTIONS="${CELLXGENE_LIMIT_COLLECTIONS:-3}"
CELLXGENE_LIMIT_DATASETS="${CELLXGENE_LIMIT_DATASETS:-25}"
SOURCE_STRATEGY_PATH="${SOURCE_STRATEGY_PATH:-examples/seed_manifests/public_collection_source_strategy.v1.json}"
PREVIOUS_RELEASE_DIR="${PUBLIC_COLLECTION_PREVIOUS_RELEASE_DIR:-}"
MONTHLY_DRY_RUN="${PUBLIC_COLLECTION_MONTHLY_DRY_RUN:-0}"

case "$ROOT" in
  /private/tmp/*|/tmp/*) ;;
  *)
    echo "Refusing to clear non-temporary root: $ROOT" >&2
    exit 2
    ;;
esac

rm -rf "$ROOT"
mkdir -p "$ROOT/run"

"$PYTHON_BIN" scripts/write_public_collection_monthly_config.py \
  --strategy "$SOURCE_STRATEGY_PATH" \
  --output "$ROOT/config.json" \
  --root "$ROOT/datasetops" \
  --month "$MONTH" \
  --version "$VERSION" \
  --work-dir "$ROOT/run" \
  --materialize-top-n "$MATERIALIZE_TOP_N" \
  --max-download-bytes "$MAX_DOWNLOAD_BYTES" \
  --cellxgene-limit-collections "$CELLXGENE_LIMIT_COLLECTIONS" \
  --cellxgene-limit-datasets "$CELLXGENE_LIMIT_DATASETS"

if [[ "$MONTHLY_DRY_RUN" == "1" ]]; then
  DRY_CREATED_AT="$("$PYTHON_BIN" - <<'PY'
from datetime import datetime, timezone
print(datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"))
PY
)"
  RELEASE_DIR="$ROOT/datasetops/releases/$VERSION"
  LOG_DIR="$ROOT/datasetops/logs/$MONTH"
  REGISTRY_DIR="$ROOT/public_registry"
  mkdir -p "$RELEASE_DIR" "$LOG_DIR" "$REGISTRY_DIR"
  printf '{"status":"released"}\n' > "$RELEASE_DIR/release_summary.json"
  printf '{"status":"ok"}\n' > "$LOG_DIR/monthly_release_run.json"
  printf '{"status":"ok"}\n' > "$LOG_DIR/monthly_run_summary.json"
  printf '{"status":"ready_for_curator_review","created_at":"%s"}\n' "$DRY_CREATED_AT" > "$RELEASE_DIR/publication_review_packet.json"
  printf 'ready\n' > "$RELEASE_DIR/publication_review_packet.md"
  printf '{"status":"ready_for_curator_acceptance","created_at":"%s"}\n' "$DRY_CREATED_AT" > "$RELEASE_DIR/publication_acceptance_checklist.json"
  printf 'ready\n' > "$RELEASE_DIR/publication_acceptance_checklist.md"
  printf '{"status":"ready_for_review"}\n' > "$RELEASE_DIR/publication_lifecycle_audit.json"
  printf '{"status":"ready_for_review","created_at":"%s"}\n' "$DRY_CREATED_AT" > "$RELEASE_DIR/publication_readiness.json"
  "$PYTHON_BIN" scripts/write_public_collection_monthly_delta.py \
    "$RELEASE_DIR" \
    --releases-dir "$ROOT/datasetops/releases" \
    --output-json "$REGISTRY_DIR/$VERSION.release_delta.json" \
    --output-md "$REGISTRY_DIR/$VERSION.release_delta.md"
  "$PYTHON_BIN" scripts/build_public_collection_operations_dashboard.py \
    --release-dir "$RELEASE_DIR" \
    --output-json "$REGISTRY_DIR/public_collection_operations_dashboard.json" \
    --output-md "$REGISTRY_DIR/public_collection_operations_dashboard.md"
  "$PYTHON_BIN" scripts/audit_public_collection_release_states.py \
    "$REGISTRY_DIR/public_collection_operations_dashboard.json" \
    --output "$REGISTRY_DIR/public_collection_release_state_audit.json" \
    --output-md "$REGISTRY_DIR/public_collection_release_state_audit.md" || true
  "$PYTHON_BIN" scripts/build_public_collection_portal_manifest.py \
    --dashboard "$REGISTRY_DIR/public_collection_operations_dashboard.json" \
    --release-delta "$REGISTRY_DIR/$VERSION.release_delta.json" \
    --output-json "$REGISTRY_DIR/public_collection_portal_manifest.json" \
    --output-md "$REGISTRY_DIR/public_collection_portal_manifest.md"
  "$PYTHON_BIN" scripts/build_public_collection_release_history.py \
    --dashboard "$REGISTRY_DIR/public_collection_operations_dashboard.json" \
    --release-delta "$REGISTRY_DIR/$VERSION.release_delta.json" \
    --release-dir "$RELEASE_DIR" \
    --output-json "$REGISTRY_DIR/public_collection_release_history.json" \
    --output-md "$REGISTRY_DIR/public_collection_release_history.md"
  "$PYTHON_BIN" scripts/verify_public_collection_public_registry.py \
    "$REGISTRY_DIR" \
    --output "$REGISTRY_DIR/public_collection_public_registry_verification.json"
  "$PYTHON_BIN" scripts/build_public_collection_scale_summary.py \
    "$RELEASE_DIR" \
    --release-delta "$REGISTRY_DIR/$VERSION.release_delta.json" \
    --monthly-handoff "$REGISTRY_DIR/$VERSION.monthly_handoff.json" \
    --output "$RELEASE_DIR/public_collection_scale_summary.json" \
    --output-md "$RELEASE_DIR/public_collection_scale_summary.md"
  "$PYTHON_BIN" scripts/write_public_collection_monthly_handoff.py \
    "$ROOT" \
    --month "$MONTH" \
    --version "$VERSION" \
    --output-json "$REGISTRY_DIR/$VERSION.monthly_handoff.json" \
    --output-md "$REGISTRY_DIR/$VERSION.monthly_handoff.md"
  "$PYTHON_BIN" scripts/build_public_collection_release_history.py \
    --dashboard "$REGISTRY_DIR/public_collection_operations_dashboard.json" \
    --release-delta "$REGISTRY_DIR/$VERSION.release_delta.json" \
    --release-dir "$RELEASE_DIR" \
    --monthly-handoff "$REGISTRY_DIR/$VERSION.monthly_handoff.json" \
    --output-json "$REGISTRY_DIR/public_collection_release_history.json" \
    --output-md "$REGISTRY_DIR/public_collection_release_history.md"
  "$PYTHON_BIN" scripts/verify_public_collection_public_registry.py \
    "$REGISTRY_DIR" \
    --output "$REGISTRY_DIR/public_collection_public_registry_verification.json"
  echo "Public collection release written to: $ROOT/datasetops/releases/$VERSION"
  echo "Source strategy: $ROOT/run/source_strategy.json"
  echo "Run log: $ROOT/datasetops/logs/$MONTH/monthly_release_run.json"
  echo "Monthly run summary: $ROOT/datasetops/logs/$MONTH/monthly_run_summary.json"
  echo "Release summary: $ROOT/datasetops/releases/$VERSION/release_summary.json"
  echo "Publication review packet: $ROOT/datasetops/releases/$VERSION/publication_review_packet.json"
  echo "Publication acceptance checklist: $ROOT/datasetops/releases/$VERSION/publication_acceptance_checklist.json"
  echo "Publication lifecycle audit: $ROOT/datasetops/releases/$VERSION/publication_lifecycle_audit.json"
  echo "Publication readiness: $ROOT/datasetops/releases/$VERSION/publication_readiness.json"
  echo "Monthly release delta: $ROOT/public_registry/$VERSION.release_delta.json"
  echo "Operations dashboard: $ROOT/public_registry/public_collection_operations_dashboard.json"
  echo "Release state audit: $ROOT/public_registry/public_collection_release_state_audit.json"
  echo "Portal manifest: $ROOT/public_registry/public_collection_portal_manifest.json"
  echo "Public registry verification: $ROOT/public_registry/public_collection_public_registry_verification.json"
  echo "Scale summary: $ROOT/datasetops/releases/$VERSION/public_collection_scale_summary.json"
  echo "Monthly handoff: $ROOT/public_registry/$VERSION.monthly_handoff.json"
  echo "Release history: $ROOT/public_registry/public_collection_release_history.json"
  exit 0
fi

PYTHONPATH=src "$PYTHON_BIN" -m bioframe.cli datasets-run-curated-assets-config "$ROOT/config.json"
PYTHONPATH=src "$PYTHON_BIN" -m bioframe.cli datasets-verify-release-bundle "$ROOT/datasetops" --version "$VERSION"
"$PYTHON_BIN" scripts/build_public_collection_source_coverage.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --source-strategy "$ROOT/run/source_strategy.json" \
  --monthly-summary "$ROOT/datasetops/logs/$MONTH/monthly_run_summary.json" \
  --output "$ROOT/datasetops/releases/$VERSION/public_collection_source_coverage.json" \
  --output-md "$ROOT/datasetops/releases/$VERSION/public_collection_source_coverage.md"
"$PYTHON_BIN" scripts/verify_public_collection_scope.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --require-recipe-only \
  --output "$ROOT/datasetops/releases/$VERSION/public_collection_scope_verification.json" \
  --output-md "$ROOT/datasetops/releases/$VERSION/public_collection_scope_verification.md"
"$PYTHON_BIN" scripts/build_public_collection_data_body_manifest.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --output "$ROOT/datasetops/releases/$VERSION/public_collection_data_body_manifest.json" \
  --output-md "$ROOT/datasetops/releases/$VERSION/public_collection_data_body_manifest.md"
mkdir -p "$ROOT/public_registry"
if [[ -n "$PREVIOUS_RELEASE_DIR" ]]; then
  "$PYTHON_BIN" scripts/write_public_collection_monthly_delta.py \
    "$ROOT/datasetops/releases/$VERSION" \
    --previous-release-dir "$PREVIOUS_RELEASE_DIR" \
    --releases-dir "$ROOT/datasetops/releases" \
    --output-json "$ROOT/public_registry/$VERSION.release_delta.json" \
    --output-md "$ROOT/public_registry/$VERSION.release_delta.md"
else
  "$PYTHON_BIN" scripts/write_public_collection_monthly_delta.py \
    "$ROOT/datasetops/releases/$VERSION" \
    --releases-dir "$ROOT/datasetops/releases" \
    --output-json "$ROOT/public_registry/$VERSION.release_delta.json" \
    --output-md "$ROOT/public_registry/$VERSION.release_delta.md"
fi
"$PYTHON_BIN" scripts/build_public_collection_scale_summary.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --source-coverage "$ROOT/datasetops/releases/$VERSION/public_collection_source_coverage.json" \
  --scope-verification "$ROOT/datasetops/releases/$VERSION/public_collection_scope_verification.json" \
  --data-body-manifest "$ROOT/datasetops/releases/$VERSION/public_collection_data_body_manifest.json" \
  --release-delta "$ROOT/public_registry/$VERSION.release_delta.json" \
  --output "$ROOT/datasetops/releases/$VERSION/public_collection_scale_summary.json" \
  --output-md "$ROOT/datasetops/releases/$VERSION/public_collection_scale_summary.md"
"$PYTHON_BIN" scripts/write_public_collection_review_packet.py "$ROOT" --month "$MONTH" --version "$VERSION"
"$PYTHON_BIN" scripts/write_public_collection_acceptance_checklist.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --source-strategy "$ROOT/run/source_strategy.json"
"$PYTHON_BIN" scripts/audit_public_collection_lifecycle.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --output "$ROOT/datasetops/releases/$VERSION/publication_lifecycle_audit.json"
"$PYTHON_BIN" scripts/verify_public_collection_publication.py \
  "$ROOT/datasetops/releases/$VERSION" \
  --output "$ROOT/datasetops/releases/$VERSION/publication_readiness.json"
"$PYTHON_BIN" scripts/build_public_collection_operations_dashboard.py \
  --release-dir "$ROOT/datasetops/releases/$VERSION" \
  --output-json "$ROOT/public_registry/public_collection_operations_dashboard.json" \
  --output-md "$ROOT/public_registry/public_collection_operations_dashboard.md"
"$PYTHON_BIN" scripts/audit_public_collection_release_states.py \
  "$ROOT/public_registry/public_collection_operations_dashboard.json" \
  --output "$ROOT/public_registry/public_collection_release_state_audit.json" \
  --output-md "$ROOT/public_registry/public_collection_release_state_audit.md" || true
"$PYTHON_BIN" scripts/build_public_collection_portal_manifest.py \
  --dashboard "$ROOT/public_registry/public_collection_operations_dashboard.json" \
  --release-delta "$ROOT/public_registry/$VERSION.release_delta.json" \
  --output-json "$ROOT/public_registry/public_collection_portal_manifest.json" \
  --output-md "$ROOT/public_registry/public_collection_portal_manifest.md"
"$PYTHON_BIN" scripts/build_public_collection_release_history.py \
  --dashboard "$ROOT/public_registry/public_collection_operations_dashboard.json" \
  --release-delta "$ROOT/public_registry/$VERSION.release_delta.json" \
  --release-dir "$ROOT/datasetops/releases/$VERSION" \
  --output-json "$ROOT/public_registry/public_collection_release_history.json" \
  --output-md "$ROOT/public_registry/public_collection_release_history.md"
"$PYTHON_BIN" scripts/verify_public_collection_public_registry.py \
  "$ROOT/public_registry" \
  --output "$ROOT/public_registry/public_collection_public_registry_verification.json"
"$PYTHON_BIN" scripts/write_public_collection_monthly_handoff.py \
  "$ROOT" \
  --month "$MONTH" \
  --version "$VERSION" \
  --output-json "$ROOT/public_registry/$VERSION.monthly_handoff.json" \
  --output-md "$ROOT/public_registry/$VERSION.monthly_handoff.md"
"$PYTHON_BIN" scripts/build_public_collection_release_history.py \
  --dashboard "$ROOT/public_registry/public_collection_operations_dashboard.json" \
  --release-delta "$ROOT/public_registry/$VERSION.release_delta.json" \
  --release-dir "$ROOT/datasetops/releases/$VERSION" \
  --monthly-handoff "$ROOT/public_registry/$VERSION.monthly_handoff.json" \
  --output-json "$ROOT/public_registry/public_collection_release_history.json" \
  --output-md "$ROOT/public_registry/public_collection_release_history.md"
"$PYTHON_BIN" scripts/verify_public_collection_public_registry.py \
  "$ROOT/public_registry" \
  --output "$ROOT/public_registry/public_collection_public_registry_verification.json"

echo "Public collection release written to: $ROOT/datasetops/releases/$VERSION"
echo "Source strategy: $ROOT/run/source_strategy.json"
echo "Run log: $ROOT/datasetops/logs/$MONTH/monthly_release_run.json"
echo "Monthly run summary: $ROOT/datasetops/logs/$MONTH/monthly_run_summary.json"
echo "Release summary: $ROOT/datasetops/releases/$VERSION/release_summary.json"
echo "Publication review packet: $ROOT/datasetops/releases/$VERSION/publication_review_packet.json"
echo "Publication acceptance checklist: $ROOT/datasetops/releases/$VERSION/publication_acceptance_checklist.json"
echo "Publication lifecycle audit: $ROOT/datasetops/releases/$VERSION/publication_lifecycle_audit.json"
echo "Publication readiness: $ROOT/datasetops/releases/$VERSION/publication_readiness.json"
echo "Source coverage: $ROOT/datasetops/releases/$VERSION/public_collection_source_coverage.json"
echo "Scope verification: $ROOT/datasetops/releases/$VERSION/public_collection_scope_verification.json"
echo "Data body manifest: $ROOT/datasetops/releases/$VERSION/public_collection_data_body_manifest.json"
echo "Monthly release delta: $ROOT/public_registry/$VERSION.release_delta.json"
echo "Operations dashboard: $ROOT/public_registry/public_collection_operations_dashboard.json"
echo "Release state audit: $ROOT/public_registry/public_collection_release_state_audit.json"
echo "Portal manifest: $ROOT/public_registry/public_collection_portal_manifest.json"
echo "Public registry verification: $ROOT/public_registry/public_collection_public_registry_verification.json"
echo "Scale summary: $ROOT/datasetops/releases/$VERSION/public_collection_scale_summary.json"
echo "Monthly handoff: $ROOT/public_registry/$VERSION.monthly_handoff.json"
echo "Release history: $ROOT/public_registry/public_collection_release_history.json"
