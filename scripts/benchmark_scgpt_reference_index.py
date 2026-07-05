#!/usr/bin/env python3
"""Benchmark a scGPT/CellXGene FAISS reference index artifact.

This benchmark intentionally targets the public scGPT reference-atlas asset:
a prebuilt FAISS embedding index plus optional metadata labels. It does not
pretend that the FAISS folder is a raw 33M-cell expression matrix.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np


def timed(fn: Callable[[], Any], repeats: int) -> tuple[Any, list[float]]:
    result: Any = None
    durations: list[float] = []
    for _ in range(max(1, int(repeats))):
        start = time.perf_counter()
        result = fn()
        durations.append(time.perf_counter() - start)
    return result, durations


def summary(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    if not ordered:
        return {}
    p95_index = min(len(ordered) - 1, int(math.ceil(0.95 * len(ordered))) - 1)
    return {
        "min_s": float(ordered[0]),
        "median_s": float(statistics.median(ordered)),
        "p95_s": float(ordered[p95_index]),
        "max_s": float(ordered[-1]),
    }


def size_bytes(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())


def find_index_file(index_dir: Path, requested: Path | None) -> Path:
    if requested is not None:
        return requested
    candidates: list[Path] = []
    for pattern in ("*.index", "*.faiss", "*faiss*", "*index*"):
        candidates.extend(path for path in index_dir.rglob(pattern) if path.is_file())
    unique = sorted(set(candidates), key=lambda path: (path.stat().st_size, str(path)), reverse=True)
    if not unique:
        raise FileNotFoundError(f"no FAISS index file found under {index_dir}")
    return unique[0]


def inspect_hdf5(path: Path) -> dict[str, Any] | None:
    if path.suffix.lower() not in {".h5", ".hdf5", ".h5ad"}:
        return None
    try:
        import h5py  # type: ignore
    except ImportError:
        return {"error": "h5py is not installed"}
    datasets: list[dict[str, Any]] = []
    try:
        with h5py.File(path, "r") as handle:
            def visit(name: str, obj: Any) -> None:
                if len(datasets) >= 20 or not hasattr(obj, "shape"):
                    return
                datasets.append(
                    {
                        "name": name,
                        "shape": [int(value) for value in obj.shape],
                        "dtype": str(obj.dtype),
                    }
                )

            handle.visititems(visit)
    except Exception as exc:  # pragma: no cover - best-effort artifact inspection
        return {"error": str(exc)}
    return {"datasets": datasets}


def find_metadata_files(index_dir: Path) -> list[dict[str, Any]]:
    suffixes = {
        ".csv",
        ".tsv",
        ".json",
        ".jsonl",
        ".pkl",
        ".pickle",
        ".npy",
        ".npz",
        ".parquet",
        ".h5",
        ".hdf5",
        ".h5ad",
    }
    records: list[dict[str, Any]] = []
    for path in sorted(index_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in suffixes:
            record = {"path": str(path), "size_bytes": int(path.stat().st_size)}
            hdf5 = inspect_hdf5(path)
            if hdf5 is not None:
                record["hdf5"] = hdf5
            records.append(record)
    return records


def make_queries(index: Any, query_count: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    dim = int(index.d)
    queries = rng.normal(size=(int(query_count), dim)).astype("float32")
    norms = np.linalg.norm(queries, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return queries / norms


def run(args: argparse.Namespace) -> dict[str, Any]:
    try:
        import faiss  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "faiss is not installed. Install faiss-cpu in the active environment "
            "before running the scGPT reference-index benchmark."
        ) from exc

    index_dir = Path(args.index_dir)
    index_file = find_index_file(index_dir, args.index_file)
    load_result, load_times = timed(lambda: faiss.read_index(str(index_file)), args.load_repeats)
    index = load_result
    if args.use_gpu:
        if faiss.get_num_gpus() <= 0:
            raise RuntimeError("--use-gpu requested but faiss reports zero GPUs")
        resources = faiss.StandardGpuResources()
        index = faiss.index_cpu_to_gpu(resources, 0, index)

    queries = make_queries(index, args.query_count, args.seed)
    search_result, search_times = timed(lambda: index.search(queries, args.k), args.search_repeats)
    distances, labels = search_result
    hits = int(labels.size)
    median_search = summary(search_times).get("median_s", 0.0)

    result: dict[str, Any] = {
        "benchmark": "scgpt_reference_faiss_index",
        "interpretation": (
            "Public scGPT CellXGene 33M asset is treated as a reference embedding/index "
            "artifact, not as a raw expression-matrix h5ad benchmark."
        ),
        "index_dir": str(index_dir),
        "index_file": str(index_file),
        "index_dir_size_bytes": size_bytes(index_dir),
        "index_file_size_bytes": size_bytes(index_file),
        "metadata_files": find_metadata_files(index_dir),
        "faiss": {
            "d": int(index.d),
            "ntotal": int(index.ntotal),
            "metric_type": int(index.metric_type),
            "gpu": bool(args.use_gpu),
        },
        "queries": {
            "query_count": int(args.query_count),
            "k": int(args.k),
            "seed": int(args.seed),
            "distance_shape": list(distances.shape),
            "label_shape": list(labels.shape),
            "hits": hits,
        },
        "timings": {
            "load_index": summary(load_times),
            "search": summary(search_times),
        },
        "throughput": {
            "queries_per_second_median": float(args.query_count / median_search) if median_search else None,
            "neighbor_hits_per_second_median": float(hits / median_search) if median_search else None,
        },
    }
    return result


def write_markdown(result: dict[str, Any], output: Path) -> None:
    load = result["timings"]["load_index"]
    search = result["timings"]["search"]
    throughput = result["throughput"]
    lines = [
        "# scGPT Reference Index Benchmark",
        "",
        f"- index dir: `{result['index_dir']}`",
        f"- index file: `{result['index_file']}`",
        f"- index size: {result['index_file_size_bytes'] / (1024 ** 2):.2f} MiB",
        f"- total folder size: {result['index_dir_size_bytes'] / (1024 ** 2):.2f} MiB",
        f"- FAISS ntotal: {result['faiss']['ntotal']:,}",
        f"- FAISS dim: {result['faiss']['d']}",
        f"- query count: {result['queries']['query_count']:,}",
        f"- k: {result['queries']['k']}",
        "",
        "| operation | median ms | p95 ms |",
        "|---|---:|---:|",
        f"| load_index | {load.get('median_s', 0) * 1000:.3f} | {load.get('p95_s', 0) * 1000:.3f} |",
        f"| search | {search.get('median_s', 0) * 1000:.3f} | {search.get('p95_s', 0) * 1000:.3f} |",
        "",
        f"- median query throughput: {throughput['queries_per_second_median']:,.2f} queries/sec",
        f"- median neighbor-hit throughput: {throughput['neighbor_hits_per_second_median']:,.2f} hits/sec",
        "",
        "## Interpretation",
        "",
        result["interpretation"],
    ]
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--index-dir", type=Path, required=True)
    parser.add_argument("--index-file", type=Path)
    parser.add_argument("--query-count", type=int, default=4000)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--load-repeats", type=int, default=1)
    parser.add_argument("--search-repeats", type=int, default=5)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--use-gpu", action="store_true")
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path, required=True)
    args = parser.parse_args()

    result = run(args)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    write_markdown(result, args.output_md)
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md)}, indent=2))


if __name__ == "__main__":
    main()
