#!/usr/bin/env python3
"""Run backed AnnData vs BioFrame baselines on SpatialCorpus h5ad files.

This wrapper is intentionally disk-conservative: for each selected h5ad it
builds one BioFrame analysis artifact, runs the existing side-by-side baseline,
then optionally removes the temporary BioFrame artifact.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def rows_from_metrics(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def select_rows(rows: list[dict[str, str]], args: argparse.Namespace) -> list[dict[str, str]]:
    if args.file_name:
        wanted = set(args.file_name)
        selected = [row for row in rows if row["name"] in wanted]
    elif args.strategy == "slowest-matrix":
        selected = sorted(rows, key=lambda row: float(row["matrix_p95"]), reverse=True)
    elif args.strategy == "largest":
        selected = sorted(rows, key=lambda row: int(row["cells"]), reverse=True)
    elif args.strategy == "storage-heavy":
        selected = sorted(rows, key=lambda row: float(row["storage_amp"]), reverse=True)
    else:
        selected = list(rows)
    return selected[: args.limit]


def find_h5ad(input_dir: Path, name: str) -> Path:
    matches = sorted(path for path in input_dir.rglob(name) if path.is_file())
    if not matches:
        raise FileNotFoundError(f"could not find {name!r} under {input_dir}")
    return matches[0]


def run_command(command: list[str], cwd: Path) -> dict[str, Any]:
    started = time.perf_counter()
    completed = subprocess.run(command, cwd=cwd, text=True, capture_output=True)
    return {
        "command": command,
        "returncode": completed.returncode,
        "seconds": time.perf_counter() - started,
        "stdout_tail": completed.stdout[-4000:],
        "stderr_tail": completed.stderr[-4000:],
    }


def load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def median_ms(summary: dict[str, Any] | None) -> float | None:
    if not summary:
        return None
    value = summary.get("median_s")
    return None if value is None else float(value) * 1000.0


def op_row(result: dict[str, Any], operation: str) -> dict[str, Any]:
    op = (result.get("operations") or {}).get(operation) or {}
    return {
        "anndata_ms": median_ms(op.get("anndata_backed")),
        "bioframe_ms": median_ms(op.get("bioframe")),
        "speedup": op.get("speedup_backed_over_bioframe"),
        "error": op.get("anndata_backed_error"),
    }


def benchmark_one(row: dict[str, str], args: argparse.Namespace) -> dict[str, Any]:
    source = find_h5ad(args.input_dir, row["name"])
    dataset_id = f"spatialcorpus_baseline_{source.stem}".replace(" ", "_")
    artifact_dir = args.output_root / f"{dataset_id}.bioframe"
    e2e_json = args.output_root / f"{dataset_id}.e2e.json"
    baseline_json = args.output_root / f"{dataset_id}.backed_vs_bioframe.json"
    baseline_md = args.output_root / f"{dataset_id}.backed_vs_bioframe.md"

    e2e_cmd = [
        sys.executable,
        "-m",
        "bioframe.cli",
        "benchmark-e2e",
        str(source),
        str(artifact_dir),
        "--dataset-id",
        dataset_id,
        "--delivery-profile",
        args.delivery_profile,
        "--metadata-index",
        args.metadata_index,
        "--feature-count",
        str(args.feature_count),
        "--max-matrix-slice-p95-ms",
        str(args.max_matrix_slice_p95_ms),
        "--skip-training-benchmark",
        "--output-json",
        str(e2e_json),
    ]
    baseline_cmd = [
        sys.executable,
        "scripts/benchmark_h5ad_backed_vs_bioframe.py",
        "--h5ad",
        str(source),
        "--bioframe",
        str(artifact_dir / "manifest.json"),
        "--cell-count",
        str(args.cell_count),
        "--feature-count",
        str(args.feature_count),
        "--repeats",
        str(args.repeats),
        "--operation-timeout-seconds",
        str(args.operation_timeout_seconds),
        "--output-json",
        str(baseline_json),
        "--output-md",
        str(baseline_md),
    ]

    e2e_run = run_command(e2e_cmd, args.repo_root)
    baseline_run: dict[str, Any] | None = None
    if e2e_run["returncode"] == 0:
        baseline_run = run_command(baseline_cmd, args.repo_root)
    if args.cleanup_artifacts and artifact_dir.exists():
        shutil.rmtree(artifact_dir)

    return {
        "source_metrics": row,
        "source_h5ad": str(source),
        "artifact_dir": str(artifact_dir),
        "e2e_json": str(e2e_json),
        "baseline_json": str(baseline_json),
        "baseline_md": str(baseline_md),
        "e2e_run": e2e_run,
        "baseline_run": baseline_run,
        "e2e": load_json(e2e_json),
        "baseline": load_json(baseline_json),
        "artifact_cleaned_up": bool(args.cleanup_artifacts),
    }


def write_outputs(result: dict[str, Any], output_json: Path, output_md: Path) -> None:
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# SpatialCorpus Backed AnnData vs BioFrame Baseline",
        "",
        f"- strategy: `{result['strategy']}`",
        f"- selected files: {len(result['results'])}",
        f"- delivery profile: `{result['delivery_profile']}`",
        f"- cleanup artifacts: {result['cleanup_artifacts']}",
        "",
        "| file | cells | genes | operation | AnnData ms | BioFrame ms | speedup | note |",
        "|---|---:|---:|---|---:|---:|---:|---|",
    ]
    for item in result["results"]:
        source = item["source_metrics"]
        baseline = item.get("baseline")
        if not baseline:
            note = "baseline missing"
            lines.append(
                f"| `{source['name']}` | {int(source['cells']):,} | {int(source['genes']):,} | all | NA | NA | NA | {note} |"
            )
            continue
        for op_name in ("open", "matrix_cell_slice", "matrix_feature_slice", "anndata_view"):
            op = op_row(baseline, op_name)
            anndata = "timeout" if op["anndata_ms"] is None else f"{op['anndata_ms']:.3f}"
            bioframe = "NA" if op["bioframe_ms"] is None else f"{op['bioframe_ms']:.3f}"
            speedup = "NA" if op["speedup"] is None else f"{float(op['speedup']):.2f}x"
            note = op["error"] or ""
            lines.append(
                f"| `{source['name']}` | {int(source['cells']):,} | {int(source['genes']):,} | "
                f"{op_name} | {anndata} | {bioframe} | {speedup} | {note} |"
            )
    output_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--metrics-csv", type=Path, required=True)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-root", type=Path, default=Path("/private/tmp/bioframe_spatialcorpus_backed_baseline"))
    parser.add_argument("--output-json", type=Path, default=Path("/private/tmp/bioframe_spatialcorpus_backed_baseline_summary.json"))
    parser.add_argument("--output-md", type=Path, default=Path("/private/tmp/bioframe_spatialcorpus_backed_baseline_summary.md"))
    parser.add_argument("--strategy", choices=["slowest-matrix", "largest", "storage-heavy", "input-order"], default="slowest-matrix")
    parser.add_argument("--file-name", action="append", help="Exact h5ad filename to include; can be repeated")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--delivery-profile", choices=["minimal", "analysis", "training", "full"], default="analysis")
    parser.add_argument("--metadata-index", choices=["point", "online"], default="online")
    parser.add_argument("--cell-count", type=int, default=256)
    parser.add_argument("--feature-count", type=int, default=8)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--operation-timeout-seconds", type=int, default=30)
    parser.add_argument(
        "--max-matrix-slice-p95-ms",
        type=float,
        default=1_000.0,
        help="relaxed e2e gate used only to allow baseline diagnostics to proceed",
    )
    parser.add_argument("--cleanup-artifacts", action="store_true")
    args = parser.parse_args()

    args.output_root.mkdir(parents=True, exist_ok=True)
    rows = rows_from_metrics(args.metrics_csv)
    selected = select_rows(rows, args)
    results = [benchmark_one(row, args) for row in selected]
    result = {
        "strategy": args.strategy,
        "delivery_profile": args.delivery_profile,
        "metadata_index": args.metadata_index,
        "cleanup_artifacts": bool(args.cleanup_artifacts),
        "results": results,
    }
    write_outputs(result, args.output_json, args.output_md)
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md)}, indent=2))


if __name__ == "__main__":
    main()
