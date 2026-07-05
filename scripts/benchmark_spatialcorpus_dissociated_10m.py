#!/usr/bin/env python3
"""Select and benchmark ~10M dissociated cells from SpatialCorpus-style h5ad files.

The script deliberately excludes obvious spatial-technology files by filename
unless they are explicitly included. It can run as a dry-run selector on a local
directory of h5ad files, or execute BioFrame's e2e benchmark per selected file.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
import shutil
from pathlib import Path
from typing import Any


SPATIAL_EXCLUDE_TOKENS = (
    "xenium",
    "cosmx",
    "merfish",
    "visium",
    "starmap",
    "seqfish",
    "slide",
    "stereo",
    "spatial",
)


def h5ad_files(input_dir: Path) -> list[Path]:
    return sorted(path for path in input_dir.rglob("*.h5ad") if path.is_file())


def is_dissociated_candidate(path: Path, include_spatial: bool) -> bool:
    if include_spatial:
        return True
    name = path.name.lower()
    return not any(token in name for token in SPATIAL_EXCLUDE_TOKENS)


def inspect_h5ad(path: Path) -> dict[str, Any]:
    import anndata as ad

    started = time.perf_counter()
    data = ad.read_h5ad(path, backed="r")
    try:
        obs_columns = [str(value) for value in data.obs.columns[:80]]
        var_columns = [str(value) for value in data.var.columns[:80]]
        uns_keys = [str(value) for value in list(data.uns.keys())[:80]]
        result = {
            "path": str(path),
            "name": path.name,
            "size_bytes": int(path.stat().st_size),
            "n_obs": int(data.n_obs),
            "n_vars": int(data.n_vars),
            "obs_columns": obs_columns,
            "var_columns": var_columns,
            "uns_keys": uns_keys,
            "has_spatial_uns": "spatial" in data.uns,
            "inspect_seconds": time.perf_counter() - started,
        }
    finally:
        data.file.close()
    return result


def select_until_target(records: list[dict[str, Any]], target_cells: int) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    total = 0
    for record in sorted(records, key=lambda item: (-int(item["n_obs"]), item["name"])):
        selected.append(record)
        total += int(record["n_obs"])
        if total >= target_cells:
            break
    return selected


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


def benchmark_selected(args: argparse.Namespace, selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output_root = Path(args.output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for index, record in enumerate(selected, start=1):
        source = Path(record["path"])
        dataset_id = f"spatialcorpus_dissociated_{index:03d}_{source.stem}".replace(" ", "_")
        artifact_dir = output_root / f"{dataset_id}.bioframe"
        json_path = output_root / f"{dataset_id}.benchmark.json"
        command = [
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
            "--training-workers",
            str(args.training_workers),
            "--training-batches-per-worker",
            str(args.training_batches_per_worker),
            "--training-batch-size",
            str(args.training_batch_size),
            "--output-json",
            str(json_path),
        ]
        if args.skip_training_benchmark:
            command.append("--skip-training-benchmark")
        if args.roundtrip_export:
            command.extend(["--roundtrip-export-path", str(output_root / f"{dataset_id}.roundtrip.h5ad")])
        result = {
            "source": record,
            "artifact_dir": str(artifact_dir),
            "benchmark_json": str(json_path),
            "run": run_command(command, Path(args.repo_root)),
        }
        if args.cleanup_artifacts and artifact_dir.exists():
            shutil.rmtree(artifact_dir)
            result["artifact_cleaned_up"] = True
        results.append(result)
        if result["run"]["returncode"] != 0 and args.stop_on_error:
            break
    return results


def write_summary(result: dict[str, Any], output_json: Path, output_md: Path) -> None:
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    selected = result["selected"]
    total_cells = sum(int(item["n_obs"]) for item in selected)
    total_size = sum(int(item["size_bytes"]) for item in selected)
    lines = [
        "# SpatialCorpus-110M Dissociated 10M Benchmark Plan",
        "",
        f"- target cells: {result['target_cells']:,}",
        f"- selected files: {len(selected)}",
        f"- selected cells: {total_cells:,}",
        f"- selected source size: {total_size / (1024 ** 3):.3f} GiB",
        f"- dry run: {result['dry_run']}",
        "",
        "| file | cells | genes | GiB | has `uns['spatial']` |",
        "|---|---:|---:|---:|---:|",
    ]
    for item in selected:
        lines.append(
            f"| `{item['name']}` | {int(item['n_obs']):,} | {int(item['n_vars']):,} | "
            f"{int(item['size_bytes']) / (1024 ** 3):.3f} | {item['has_spatial_uns']} |"
        )
    if result.get("benchmarks"):
        lines.extend(["", "## Benchmark Runs", ""])
        for item in result["benchmarks"]:
            run = item["run"]
            status = "ok" if run["returncode"] == 0 else f"failed ({run['returncode']})"
            lines.append(f"- `{Path(item['source']['path']).name}`: {status}, {run['seconds']:.1f}s")
    output_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, required=True, help="Directory containing downloaded .h5ad files")
    parser.add_argument("--target-cells", type=int, default=10_000_000)
    parser.add_argument("--include-spatial", action="store_true", help="Disable filename-based spatial exclusion")
    parser.add_argument("--dry-run", action="store_true", help="Only inspect/select files; do not run BioFrame")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-root", type=Path, default=Path("/private/tmp/bioframe_spatialcorpus_dissociated_10m"))
    parser.add_argument("--output-json", type=Path, default=Path("/private/tmp/bioframe_spatialcorpus_dissociated_10m_summary.json"))
    parser.add_argument("--output-md", type=Path, default=Path("/private/tmp/bioframe_spatialcorpus_dissociated_10m_summary.md"))
    parser.add_argument("--delivery-profile", choices=["minimal", "analysis", "training", "full"], default="analysis")
    parser.add_argument("--metadata-index", choices=["point", "online"], default="online")
    parser.add_argument("--feature-count", type=int, default=32)
    parser.add_argument("--training-workers", type=int, default=4)
    parser.add_argument("--training-batches-per-worker", type=int, default=40)
    parser.add_argument("--training-batch-size", type=int, default=64)
    parser.add_argument("--skip-training-benchmark", action="store_true")
    parser.add_argument("--roundtrip-export", action="store_true")
    parser.add_argument("--cleanup-artifacts", action="store_true")
    parser.add_argument("--stop-on-error", action="store_true")
    args = parser.parse_args()

    candidates = [path for path in h5ad_files(args.input_dir) if is_dissociated_candidate(path, args.include_spatial)]
    records = [inspect_h5ad(path) for path in candidates]
    selected = select_until_target(records, args.target_cells)
    result: dict[str, Any] = {
        "target_cells": int(args.target_cells),
        "input_dir": str(args.input_dir),
        "candidate_count": len(candidates),
        "dry_run": bool(args.dry_run),
        "selected": selected,
    }
    if not args.dry_run:
        result["benchmarks"] = benchmark_selected(args, selected)
    write_summary(result, args.output_json, args.output_md)
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md)}, indent=2))


if __name__ == "__main__":
    main()
