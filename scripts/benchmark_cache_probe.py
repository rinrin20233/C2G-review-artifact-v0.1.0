#!/usr/bin/env python3
"""Small process-cold vs same-process-warm cache-scope probe."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from statistics import median
from typing import Any


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--spatial-manifest", type=Path, required=True)
    parser.add_argument("--training-manifest", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args(argv)

    result = run(args)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md) if args.output_md else None}, indent=2))
    return 0


def run(args: argparse.Namespace) -> dict[str, Any]:
    workloads = [
        ("open_dataset", cache_probe_code("open_dataset", args.manifest)),
        ("metadata_filter_8192", cache_probe_code("metadata_filter_8192", args.manifest)),
        ("feature_slice_512", cache_probe_code("feature_slice_512", args.manifest)),
        ("spatial_polygon_roi", cache_probe_code("spatial_polygon_roi", args.spatial_manifest)),
        ("spatial_object_window", cache_probe_code("spatial_object_window", args.spatial_manifest)),
        ("training_shard_read", cache_probe_code("training_shard_read", args.training_manifest)),
    ]
    results: dict[str, Any] = {}
    for name, code in workloads:
        runs = [run_subprocess(code) for _ in range(max(1, int(args.repeats)))]
        results[name] = summarize_runs(runs)
    return {
        "status": "complete",
        "cache_scope": "process-cold subprocess first access versus same-process second access; not OS true cold-cache",
        "true_cold_cache": {
            "status": "not_run",
            "reason": "OS page-cache purge/reboot was not performed.",
        },
        "parameters": {
            "repeats": int(args.repeats),
            "manifest": str(args.manifest),
            "spatial_manifest": str(args.spatial_manifest),
            "training_manifest": str(args.training_manifest),
        },
        "workloads": results,
    }


def run_subprocess(code: str) -> dict[str, Any]:
    env = dict(os.environ)
    env["PYTHONPATH"] = "src:."
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd="/path/to/local/user/dev/bioframe",
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        return {
            "status": "error",
            "returncode": completed.returncode,
            "stderr": completed.stderr[-2000:],
        }
    return json.loads(completed.stdout)


def summarize_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    errors = [run for run in runs if run.get("status") != "complete"]
    ok = [run for run in runs if run.get("status") == "complete"]
    if not ok:
        return {"status": "error", "errors": errors}
    cold = [float(run["process_cold_seconds"]) for run in ok]
    warm = [float(run["same_process_warm_seconds"]) for run in ok]
    return {
        "status": "complete" if not errors else "partial",
        "runs": ok,
        "errors": errors,
        "process_cold_seconds": summary(cold),
        "same_process_warm_seconds": summary(warm),
        "cold_to_warm_ratio_median": (median(cold) / median(warm)) if median(warm) else None,
    }


def summary(values: list[float]) -> dict[str, float]:
    values = sorted(float(value) for value in values)
    return {
        "min": values[0],
        "p50": median(values),
        "max": values[-1],
    }


def cache_probe_code(workload: str, path: Path) -> str:
    path_text = str(path)
    return textwrap.dedent(
        f"""
        import json
        from time import perf_counter

        from bioframe.dataset import CellSelection, open_dataset

        path = {path_text!r}
        workload = {workload!r}

        def touch_matrix(matrix):
            _ = matrix.shape
            if hasattr(matrix, "nnz"):
                _ = matrix.nnz
            elif hasattr(matrix, "sum"):
                _ = matrix.sum()

        def operation():
            if workload == "training_shard_read":
                import json as _json
                import numpy as np
                from pathlib import Path
                manifest_path = Path(path)
                manifest = _json.loads(manifest_path.read_text())
                shard = manifest["shards"][0]
                shard_dir = manifest_path.parent / shard["path"]
                offsets = np.memmap(shard_dir / "offsets.i64", dtype=np.int64, mode="r")
                gene_ids = np.memmap(shard_dir / "gene_ids.i32", dtype=np.int32, mode="r")
                values = np.memmap(shard_dir / "values.f32", dtype=np.float32, mode="r")
                total = 0
                for base in range(0, min(512, int(shard["n_samples"]) - 64), 64):
                    start = int(offsets[base])
                    stop = int(offsets[base + 64])
                    total += int(np.asarray(gene_ids[start:stop]).size)
                    total += int(np.asarray(values[start:stop]).size)
                return total

            ds = open_dataset(path)
            if workload == "open_dataset":
                return int(ds.shape[0])
            if workload == "metadata_filter_8192":
                obs = ds.obs()
                column = "cell_type" if "cell_type" in obs.columns else None
                if column:
                    value = obs[column].dropna().iloc[0]
                    return int(len(obs[obs[column] == value].head(8192)))
                return int(len(obs.head(8192)))
            if workload == "feature_slice_512":
                obs = ds.obs().head(256)
                cells = CellSelection(
                    ids=tuple(str(value) for value in obs.index),
                    positions=tuple(int(value) for value in obs["__bioframe_order"]),
                )
                features = ds.select_features(list(ds.var().index[:512]))
                matrix = ds.X.select(cells=cells, features=features)
                touch_matrix(matrix)
                return int(matrix.shape[0] * matrix.shape[1])
            if workload == "spatial_polygon_roi":
                vertices = [
                    (5356.4716796875, 166.3907470703125),
                    (5856.4716796875, 166.3907470703125),
                    (5856.4716796875, 666.3907470703125),
                    (5356.4716796875, 666.3907470703125),
                ]
                return len(ds.spatial.polygon(vertices))
            if workload == "spatial_object_window":
                frame = ds.spatial.objects(5356.4716796875, 166.3907470703125, 5856.4716796875, 666.3907470703125)
                return int(len(frame))
            raise ValueError(workload)

        start = perf_counter()
        cold_count = operation()
        cold = perf_counter() - start
        start = perf_counter()
        warm_count = operation()
        warm = perf_counter() - start
        print(json.dumps({{
            "status": "complete",
            "workload": workload,
            "process_cold_seconds": cold,
            "same_process_warm_seconds": warm,
            "cold_count": int(cold_count),
            "warm_count": int(warm_count),
        }}))
        """
    )


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Benchmark Cache Probe",
        "",
        f"- cache scope: {result['cache_scope']}",
        f"- true cold cache: {result['true_cold_cache']['status']}",
        f"- true cold reason: {result['true_cold_cache']['reason']}",
        "",
        "## Workloads",
    ]
    for name, payload in result["workloads"].items():
        if payload.get("status") != "complete":
            lines.append(f"- `{name}`: {payload.get('status')}")
            continue
        cold = payload["process_cold_seconds"]
        warm = payload["same_process_warm_seconds"]
        lines.append(
            f"- `{name}`: process-cold p50={cold['p50']:.6f}s, "
            f"same-process-warm p50={warm['p50']:.6f}s, "
            f"ratio={payload.get('cold_to_warm_ratio_median'):.3f}"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
