#!/usr/bin/env python3
"""Benchmark E4 training baselines: backed h5ad and plain token dump."""

from __future__ import annotations

import argparse
import json
import random
import statistics
from pathlib import Path
from time import perf_counter
from typing import Any


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--h5ad", type=Path, required=True)
    parser.add_argument("--plain-token-dir", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--batches", type=int, default=200)
    parser.add_argument("--local-window-size", type=int, default=256)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--write-plain-token-dump", action="store_true")
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args(argv)

    if args.write_plain_token_dump or not (args.plain_token_dir / "manifest.json").exists():
        plain_manifest = write_plain_token_dump(args.h5ad, args.plain_token_dir)
    else:
        plain_manifest = json.loads((args.plain_token_dir / "manifest.json").read_text(encoding="utf-8"))
    result = {
        "h5ad": str(args.h5ad),
        "plain_token_dir": str(args.plain_token_dir),
        "parameters": {
            "batch_size": args.batch_size,
            "batches": args.batches,
            "local_window_size": args.local_window_size,
            "seed": args.seed,
        },
        "plain_token_manifest": plain_manifest,
        "methods": {
            "backed_h5ad_loader": benchmark_backed_h5ad(
                args.h5ad,
                batch_size=args.batch_size,
                batches=args.batches,
                local_window_size=args.local_window_size,
                seed=args.seed,
            ),
            "plain_token_dump": benchmark_plain_token_dump(
                args.plain_token_dir / "manifest.json",
                batch_size=args.batch_size,
                batches=args.batches,
                local_window_size=args.local_window_size,
                seed=args.seed,
            ),
        },
    }
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md) if args.output_md else None}, indent=2))
    return 0


def write_plain_token_dump(h5ad_path: Path, output_dir: Path) -> dict[str, Any]:
    import anndata as ad
    import numpy as np
    from scipy import sparse

    output_dir.mkdir(parents=True, exist_ok=True)
    adata = ad.read_h5ad(h5ad_path)
    matrix = adata.X
    if not sparse.isspmatrix_csr(matrix):
        matrix = sparse.csr_matrix(matrix)
    matrix = matrix.astype("float32")
    offsets = matrix.indptr.astype("int64", copy=False)
    gene_ids = matrix.indices.astype("int32", copy=False)
    values = matrix.data.astype("float32", copy=False)
    offsets.tofile(output_dir / "offsets.i64")
    gene_ids.tofile(output_dir / "gene_ids.i32")
    values.tofile(output_dir / "values.f32")
    manifest = {
        "format": "plain_rna_sparse_tokens_v1",
        "source_h5ad": str(h5ad_path),
        "n_samples": int(matrix.shape[0]),
        "n_features": int(matrix.shape[1]),
        "nnz": int(matrix.nnz),
        "files": {
            "offsets": "offsets.i64",
            "gene_ids": "gene_ids.i32",
            "values": "values.f32",
        },
        "notes": [
            "Single-file plain token dump baseline with no split/provenance/shard policy.",
            "Used as a lower-level throughput baseline, not as a C2G replacement.",
        ],
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def benchmark_backed_h5ad(
    h5ad_path: Path,
    *,
    batch_size: int,
    batches: int,
    local_window_size: int,
    seed: int,
) -> dict[str, Any]:
    import anndata as ad

    rng = random.Random(seed)
    start = perf_counter()
    adata = ad.read_h5ad(h5ad_path, backed="r")
    open_seconds = perf_counter() - start
    latencies: list[float] = []
    total_samples = 0
    total_nnz = 0
    try:
        n_samples = int(adata.n_obs)
        for _ in range(batches):
            if n_samples <= batch_size:
                row_start = 0
                row_stop = n_samples
            else:
                span = max(batch_size, min(local_window_size, n_samples))
                row_start = rng.randrange(0, max(1, n_samples - span + 1))
                rows = sorted(rng.sample(range(row_start, row_start + span), min(batch_size, span)))
                start = perf_counter()
                batch = adata.X[rows, :]
                latencies.append(perf_counter() - start)
                total_samples += len(rows)
                total_nnz += _nnz(batch)
                continue
            start = perf_counter()
            batch = adata.X[row_start:row_stop, :]
            latencies.append(perf_counter() - start)
            total_samples += row_stop - row_start
            total_nnz += _nnz(batch)
    finally:
        adata.file.close()
    wall_seconds = open_seconds + sum(latencies)
    return {
        "backend": "anndata_backed_h5ad",
        "open_seconds": open_seconds,
        "batches": batches,
        "total_samples": total_samples,
        "total_nnz": total_nnz,
        "wall_seconds": wall_seconds,
        "samples_per_second": None if wall_seconds == 0 else total_samples / wall_seconds,
        "batch_latency_seconds": _latency_summary(latencies),
    }


def benchmark_plain_token_dump(
    manifest_path: Path,
    *,
    batch_size: int,
    batches: int,
    local_window_size: int,
    seed: int,
) -> dict[str, Any]:
    import numpy as np

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    root = manifest_path.parent
    offsets = np.memmap(root / manifest["files"]["offsets"], dtype=np.int64, mode="r")
    gene_ids = np.memmap(root / manifest["files"]["gene_ids"], dtype=np.int32, mode="r")
    values = np.memmap(root / manifest["files"]["values"], dtype=np.float32, mode="r")
    n_samples = int(manifest["n_samples"])
    rng = random.Random(seed)
    latencies: list[float] = []
    total_samples = 0
    total_nnz = 0
    total_span_nnz = 0
    wall_start = perf_counter()
    for _ in range(batches):
        start = perf_counter()
        if n_samples <= batch_size:
            rows = list(range(n_samples))
        else:
            span = max(batch_size, min(local_window_size, n_samples))
            row_start = rng.randrange(0, max(1, n_samples - span + 1))
            rows = sorted(rng.sample(range(row_start, row_start + span), min(batch_size, span)))
        ranges = [(int(offsets[row]), int(offsets[row + 1])) for row in rows]
        if ranges:
            span_start = min(item[0] for item in ranges)
            span_stop = max(item[1] for item in ranges)
            payload_nnz = sum(stop - start for start, stop in ranges)
            batch_gene_ids = np.asarray(gene_ids[span_start:span_stop])
            batch_values = np.asarray(values[span_start:span_stop])
            total_nnz += int(payload_nnz + batch_gene_ids.size * 0 + batch_values.size * 0)
            total_span_nnz += int(span_stop - span_start)
        total_samples += len(rows)
        latencies.append(perf_counter() - start)
    wall_seconds = perf_counter() - wall_start
    return {
        "backend": "plain_token_dump_memmap",
        "batches": batches,
        "total_samples": total_samples,
        "total_nnz": total_nnz,
        "total_span_nnz": total_span_nnz,
        "span_to_payload_ratio": None if total_nnz == 0 else total_span_nnz / total_nnz,
        "wall_seconds": wall_seconds,
        "samples_per_second": None if wall_seconds == 0 else total_samples / wall_seconds,
        "batch_latency_seconds": _latency_summary(latencies),
        "notes": [
            "No split audit, metadata sidecar, lineage, or multimodal composition.",
            "This baseline measures raw local token memmap throughput only.",
        ],
    }


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# E4 Training Baselines",
        "",
        f"- h5ad: `{result['h5ad']}`",
        f"- plain token dir: `{result['plain_token_dir']}`",
        "",
        "| method | samples/s | batch p50 ms | batch p95 ms | notes |",
        "|---|---:|---:|---:|---|",
    ]
    for name, method in result["methods"].items():
        latency = method["batch_latency_seconds"]
        p50 = latency.get("p50")
        p95 = latency.get("p95")
        lines.append(
            f"| `{name}` | {_fmt(method.get('samples_per_second'))} | {_fmt_ms(p50)} | {_fmt_ms(p95)} | {'; '.join(method.get('notes', []))} |"
        )
    return "\n".join(lines) + "\n"


def _nnz(value: Any) -> int:
    import numpy as np
    from scipy import sparse

    if sparse.issparse(value):
        return int(value.nnz)
    return int(np.count_nonzero(value))


def _latency_summary(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "p50": None, "p95": None, "max": None}
    ordered = sorted(values)
    return {
        "min": ordered[0],
        "p50": statistics.median(ordered),
        "p95": ordered[min(len(ordered) - 1, int(round((len(ordered) - 1) * 0.95)))],
        "max": ordered[-1],
    }


def _fmt(value: Any) -> str:
    return "" if value is None else f"{float(value):.3f}"


def _fmt_ms(value: Any) -> str:
    return "" if value is None else f"{float(value) * 1000:.3f}"


if __name__ == "__main__":
    raise SystemExit(main())
