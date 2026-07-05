#!/usr/bin/env python3
"""Record hardware, filesystem, Python env, and benchmark cache scope."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--e3-online-json", type=Path)
    parser.add_argument("--spatial-query-json", type=Path)
    parser.add_argument("--training-benchmark-json", type=Path)
    parser.add_argument("--cache-probe-json", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args(argv)

    result = build_report(args)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md) if args.output_md else None}, indent=2))
    return 0


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "status": "complete",
        "environment": environment(),
        "cache_protocol": {
            "declared_scope": "warm-cache/local-artifact unless an individual workload says otherwise",
            "cold_cache_status": "not_run",
            "cold_cache_reason": (
                "No OS-level cache purge was run in this reviewer sprint. On macOS, a true cold-cache "
                "comparison would require privileged purge/reboot or an isolated runner. Existing numbers "
                "should be reported as local warm-cache or process-cold/warm depending on the source artifact."
            ),
            "run_counts": "See per-artifact benchmark parameters and workload latency arrays.",
        },
        "representative_workloads": representative_workloads(args),
        "process_cold_vs_warm_probe": load_json(args.cache_probe_json),
        "source_artifacts": {
            "e3_online_json": str(args.e3_online_json) if args.e3_online_json else None,
            "spatial_query_json": str(args.spatial_query_json) if args.spatial_query_json else None,
            "training_benchmark_json": str(args.training_benchmark_json) if args.training_benchmark_json else None,
            "cache_probe_json": str(args.cache_probe_json) if args.cache_probe_json else None,
        },
    }


def environment() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "mac_ver": platform.mac_ver()[0],
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_brand": cmd(["sysctl", "-n", "machdep.cpu.brand_string"]),
        "cpu_count_logical": os.cpu_count(),
        "memory_bytes": memory_bytes(),
        "python": {
            "executable": sys.executable,
            "version": sys.version.replace("\n", " "),
            "prefix": sys.prefix,
        },
        "filesystem": {
            "/path/to/local/user": df("/path/to/local/user"),
            "/private/tmp": df("/private/tmp"),
            "/Volumes/bioframe_scratch": df("/Volumes/bioframe_scratch"),
            "/Volumes/little bean": df("/Volumes/little bean"),
        },
        "package_versions": package_versions(),
    }


def cmd(argv: list[str]) -> str:
    try:
        return subprocess.check_output(argv, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ""


def memory_bytes() -> int | None:
    raw = cmd(["sysctl", "-n", "hw.memsize"])
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    try:
        import psutil

        return int(psutil.virtual_memory().total)
    except Exception:
        return None


def df(path: str) -> dict[str, Any]:
    try:
        output = subprocess.check_output(["df", "-k", path], text=True, stderr=subprocess.DEVNULL).splitlines()
        if len(output) < 2:
            return {"status": "not_available"}
        parts = output[1].split()
        return {
            "filesystem": parts[0],
            "size_kib": int(parts[1]),
            "used_kib": int(parts[2]),
            "available_kib": int(parts[3]),
            "capacity": parts[4],
            "mount": parts[-1],
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def package_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for name in ["anndata", "numpy", "pandas", "pyarrow", "scipy", "zarr", "duckdb", "tiledbsoma", "spatialdata"]:
        try:
            module = __import__(name)
            versions[name] = str(getattr(module, "__version__", "unknown"))
        except Exception as exc:
            versions[name] = f"not_available:{type(exc).__name__}"
    return versions


def load_json(path: Path | None) -> dict[str, Any]:
    if not path or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def representative_workloads(args: argparse.Namespace) -> dict[str, Any]:
    e3 = load_json(args.e3_online_json)
    spatial = load_json(args.spatial_query_json)
    training = load_json(args.training_benchmark_json)
    workloads: dict[str, Any] = {}

    for method in ["bioframe", "anndata_backed", "plain_stack", "tiledbsoma"]:
        method_workloads = e3.get("methods", {}).get(method, {}).get("workloads", {})
        for name in ["open_dataset", "metadata_filter_8192", "feature_slice_512"]:
            if name in method_workloads:
                workloads[f"e3/{method}/{name}"] = {
                    "cache_scope": "warm-cache/local-artifact",
                    "latency_seconds": method_workloads[name].get("latency_seconds"),
                    "count": method_workloads[name].get("count"),
                }

    for method, payload in spatial.get("methods", {}).items():
        method_workloads = payload.get("workloads", {})
        for name in ["q3_polygon_roi", "q6_transcript_object_in_window", "q4_spatial_to_matrix"]:
            if name in method_workloads:
                workloads[f"e2/{method}/{name}"] = {
                    "cache_scope": "warm-cache/local-artifact",
                    "latency_seconds": method_workloads[name].get("latency_seconds"),
                    "selected_count": method_workloads[name].get("selected_count"),
                    "object_count": method_workloads[name].get("object_count"),
                }

    if training:
        workloads["e4/c2g_training_shards/read_and_ragged_batch_assembly"] = {
            "cache_scope": "warm-cache/local-artifact",
            "samples_per_second": training.get("samples_per_second"),
            "batch_latency_seconds": training.get("batch_latency_seconds"),
            "num_workers": training.get("num_workers"),
            "batch_size": training.get("batch_size"),
            "total_batches": training.get("total_batches"),
        }
    return workloads


def render_markdown(result: dict[str, Any]) -> str:
    env = result["environment"]
    lines = [
        "# Benchmark Environment and Cache Scope",
        "",
        f"- platform: `{env.get('platform')}`",
        f"- CPU/chip: `{env.get('cpu_brand') or env.get('processor')}`",
        f"- logical CPUs: {env.get('cpu_count_logical')}",
        f"- memory bytes: {env.get('memory_bytes')}",
        f"- Python: `{env.get('python', {}).get('executable')}`",
        f"- cache scope: {result['cache_protocol']['declared_scope']}",
        f"- cold cache status: {result['cache_protocol']['cold_cache_status']}",
        f"- cold cache reason: {result['cache_protocol']['cold_cache_reason']}",
        "",
        "## Representative Workloads",
    ]
    for name, payload in result["representative_workloads"].items():
        if "samples_per_second" in payload:
            lines.append(f"- `{name}`: {payload['samples_per_second']} samples/s")
        else:
            lat = payload.get("latency_seconds", {})
            lines.append(f"- `{name}`: p50={lat.get('p50')}, p95={lat.get('p95')}, max={lat.get('max')}")
    probe = result.get("process_cold_vs_warm_probe") or {}
    if probe.get("workloads"):
        lines.extend(["", "## Process-Cold vs Same-Process-Warm Probe"])
        for name, payload in probe["workloads"].items():
            if payload.get("status") != "complete":
                lines.append(f"- `{name}`: {payload.get('status')}")
                continue
            cold = payload.get("process_cold_seconds", {})
            warm = payload.get("same_process_warm_seconds", {})
            lines.append(
                f"- `{name}`: cold p50={cold.get('p50')}, warm p50={warm.get('p50')}, "
                f"ratio={payload.get('cold_to_warm_ratio_median')}"
            )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
