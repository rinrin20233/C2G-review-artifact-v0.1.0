#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-.venv/bin/python}"
RUN_ROOT="${RUN_ROOT:-/private/tmp/bioframe_cellxgene_1m_delivery}"
DISCOVERY_ROOTS="${DISCOVERY_ROOTS:-/path/to/local/user/Downloads /private/tmp}"
MIN_FREE_BYTES="${MIN_FREE_BYTES:-150000000000}"
TARGET_OBS="${TARGET_OBS:-1000000}"
TARGET_TOLERANCE="${TARGET_TOLERANCE:-0}"
MIN_VARS="${MIN_VARS:-10000}"
MIN_SIZE_BYTES="${MIN_SIZE_BYTES:-1000000000}"
REQUIRE_CANDIDATE="${REQUIRE_CANDIDATE:-0}"
WATCH_INTERVAL_SECONDS="${WATCH_INTERVAL_SECONDS:-0}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-1}"
RUN_LABEL="${RUN_LABEL:-cellxgene_${TARGET_OBS}}"
OUTPUT_DIR="${OUTPUT_DIR:-$RUN_ROOT/${RUN_LABEL}.bioframe}"
DATASET_ID="${DATASET_ID:-$RUN_LABEL}"
DELIVERY_PROFILE="${DELIVERY_PROFILE:-full}"
ONLINE_FILTER_COLUMN="${ONLINE_FILTER_COLUMN:-donor_id}"
MAX_SELECTED_CELLS="${MAX_SELECTED_CELLS:-1024}"
METADATA_COLUMNS="${METADATA_COLUMNS:-cell_type,donor_id}"
SPLIT_COLUMNS="${SPLIT_COLUMNS:-donor_id}"
TRAINING_WORKERS="${TRAINING_WORKERS:-8}"
TRAINING_BATCHES_PER_WORKER="${TRAINING_BATCHES_PER_WORKER:-200}"
TRAINING_BATCH_SIZE="${TRAINING_BATCH_SIZE:-64}"
SKIP_TRAINING_BENCHMARK="${SKIP_TRAINING_BENCHMARK:-0}"
MAX_ANALYSIS_STORAGE_AMP="${MAX_ANALYSIS_STORAGE_AMP:-1.6}"
MAX_FINAL_STORAGE_AMP="${MAX_FINAL_STORAGE_AMP:-5.0}"
MAX_TRAINING_STORAGE_AMP="${MAX_TRAINING_STORAGE_AMP:-2.0}"
MAX_MATRIX_SLICE_P95_MS="${MAX_MATRIX_SLICE_P95_MS:-150.0}"

mkdir -p "$RUN_ROOT"
DISCOVERY_JSON="$RUN_ROOT/${RUN_LABEL}_discovery.json"
DISCOVERY_STDOUT="$RUN_ROOT/${RUN_LABEL}_discovery.stdout.json"
WAITING_JSON="$RUN_ROOT/${RUN_LABEL}_waiting.json"
DELIVERY_JSON="$RUN_ROOT/${RUN_LABEL}_delivery_report.json"
SUMMARY_JSON="$RUN_ROOT/${RUN_LABEL}_delivery_summary.json"
SUMMARY_MD="$RUN_ROOT/${RUN_LABEL}_delivery_summary.md"
ROUNDTRIP_H5AD="${ROUNDTRIP_H5AD:-$RUN_ROOT/${RUN_LABEL}_roundtrip.h5ad}"

read -r -a ROOT_ARGS <<< "$DISCOVERY_ROOTS"

run_once() {
  local attempt="$1"
  local attempt_waiting_json="$WAITING_JSON"
  local attempt_discovery_json="$DISCOVERY_JSON"
  local attempt_discovery_stdout="$DISCOVERY_STDOUT"
  if [[ "$attempt" != "1" ]]; then
    attempt_waiting_json="$RUN_ROOT/${RUN_LABEL}_waiting_attempt_${attempt}.json"
    attempt_discovery_json="$RUN_ROOT/${RUN_LABEL}_discovery_attempt_${attempt}.json"
    attempt_discovery_stdout="$RUN_ROOT/${RUN_LABEL}_discovery_attempt_${attempt}.stdout.json"
  fi

  PYTHONPATH=src "$PYTHON_BIN" -m bioframe.cli discover-h5ad \
    "${ROOT_ARGS[@]}" \
    --target-obs "$TARGET_OBS" \
    --target-tolerance "$TARGET_TOLERANCE" \
    --min-vars "$MIN_VARS" \
    --min-size-bytes "$MIN_SIZE_BYTES" \
    --ignore-invalid \
    --output-json "$attempt_discovery_json" > "$attempt_discovery_stdout"

  local candidate_count
  candidate_count="$(
    "$PYTHON_BIN" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("count", 0))' "$attempt_discovery_json"
  )"

  if [[ "$candidate_count" == "0" ]]; then
    "$PYTHON_BIN" -c '
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

discovery_path = Path(sys.argv[1])
waiting_path = Path(sys.argv[2])
attempt = int(sys.argv[3])
report = json.loads(discovery_path.read_text(encoding="utf-8"))
waiting = {
    "status": "waiting_for_candidate",
    "attempt": attempt,
    "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    "message": "no h5ad candidate matched discovery filters",
    "discovery_report": str(discovery_path),
    "target_obs": report.get("filters", {}).get("target_obs"),
    "target_tolerance": report.get("filters", {}).get("target_tolerance"),
    "candidate_count": report.get("count", 0),
    "target_miss_count": report.get("target_miss_count", 0),
    "top_target_miss": (report.get("target_misses") or [None])[0],
}
waiting_path.write_text(json.dumps(waiting, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(json.dumps(waiting, indent=2, sort_keys=True))
' "$attempt_discovery_json" "$attempt_waiting_json" "$attempt"
    return 2
  fi
  local training_args=()
  if [[ "$SKIP_TRAINING_BENCHMARK" == "1" ]]; then
    training_args+=(--skip-training-benchmark)
  fi
  PYTHONPATH=src "$PYTHON_BIN" -m bioframe.cli deliver-h5ad \
    "${ROOT_ARGS[@]}" \
    "$OUTPUT_DIR" \
    --target-obs "$TARGET_OBS" \
    --target-tolerance "$TARGET_TOLERANCE" \
    --min-vars "$MIN_VARS" \
    --min-size-bytes "$MIN_SIZE_BYTES" \
    --min-free-bytes "$MIN_FREE_BYTES" \
    --ignore-invalid \
    --dataset-id "$DATASET_ID" \
    --delivery-profile "$DELIVERY_PROFILE" \
    --metadata-index online \
    --online-filter-column "$ONLINE_FILTER_COLUMN" \
    --max-selected-cells "$MAX_SELECTED_CELLS" \
    --metadata-columns "$METADATA_COLUMNS" \
    --split-columns "$SPLIT_COLUMNS" \
    --val-fraction 0.1 \
    --test-fraction 0.1 \
    --training-workers "$TRAINING_WORKERS" \
    --training-batches-per-worker "$TRAINING_BATCHES_PER_WORKER" \
    --training-batch-size "$TRAINING_BATCH_SIZE" \
    "${training_args[@]}" \
    --roundtrip-export-path "$ROUNDTRIP_H5AD" \
    --output-json "$DELIVERY_JSON" \
    --summary-json "$SUMMARY_JSON" \
    --summary-md "$SUMMARY_MD" \
    --max-analysis-storage-amp "$MAX_ANALYSIS_STORAGE_AMP" \
    --max-final-storage-amp "$MAX_FINAL_STORAGE_AMP" \
    --max-training-storage-amp "$MAX_TRAINING_STORAGE_AMP" \
    --max-matrix-slice-p95-ms "$MAX_MATRIX_SLICE_P95_MS"
}

attempt=1
while true; do
  set +e
  run_once "$attempt"
  code=$?
  set -e
  if [[ "$code" -eq 0 ]]; then
    exit 0
  fi
  if [[ "$code" -ne 2 ]]; then
    exit "$code"
  fi
  if [[ "$REQUIRE_CANDIDATE" == "1" && "$WATCH_INTERVAL_SECONDS" == "0" ]]; then
    exit 2
  fi
  if [[ "$attempt" -ge "$MAX_ATTEMPTS" ]]; then
    if [[ "$REQUIRE_CANDIDATE" == "1" ]]; then
      exit 2
    fi
    exit 0
  fi
  if [[ "$WATCH_INTERVAL_SECONDS" == "0" ]]; then
    if [[ "$REQUIRE_CANDIDATE" == "1" ]]; then
      exit 2
    fi
    exit 0
  fi
  sleep "$WATCH_INTERVAL_SECONDS"
  attempt=$((attempt + 1))
done
