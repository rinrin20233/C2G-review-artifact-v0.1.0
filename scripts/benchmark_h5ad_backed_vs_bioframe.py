#!/usr/bin/env python3
"""Side-by-side backed AnnData and BioFrame analysis-layout benchmark."""

from __future__ import annotations

import argparse
import json
import signal
import statistics
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
from scipy import sparse

from bioframe.dataset import open_dataset
from bioframe.matrix_store import (
    read_csc_zarr_feature_slice,
    read_csr_zarr_cell_slice,
    read_csr_zarr_feature_slice,
)


def timed(fn: Callable[[], Any], repeats: int) -> tuple[Any, list[float]]:
    result: Any = None
    durations: list[float] = []
    for _ in range(max(1, int(repeats))):
        start = time.perf_counter()
        result = fn()
        durations.append(time.perf_counter() - start)
    return result, durations


class OperationTimeout(RuntimeError):
    pass


def timed_maybe_timeout(
    fn: Callable[[], Any],
    repeats: int,
    *,
    timeout_seconds: int | None,
) -> tuple[Any | None, list[float], str | None]:
    if timeout_seconds is None or timeout_seconds <= 0:
        result, durations = timed(fn, repeats)
        return result, durations, None

    def handler(signum: int, frame: Any) -> None:
        raise OperationTimeout(f"operation exceeded {timeout_seconds}s")

    previous = signal.signal(signal.SIGALRM, handler)
    try:
        result: Any = None
        durations: list[float] = []
        for _ in range(max(1, int(repeats))):
            signal.alarm(int(timeout_seconds))
            start = time.perf_counter()
            try:
                result = fn()
                durations.append(time.perf_counter() - start)
            finally:
                signal.alarm(0)
        return result, durations, None
    except OperationTimeout as exc:
        return None, durations, str(exc)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def summary(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    if not ordered:
        return {}
    p95_index = min(len(ordered) - 1, int(np.ceil(0.95 * len(ordered))) - 1)
    return {
        "min_s": float(ordered[0]),
        "median_s": float(statistics.median(ordered)),
        "p95_s": float(ordered[p95_index]),
        "max_s": float(ordered[-1]),
    }


def matrix_nnz(value: Any) -> int:
    if sparse.issparse(value):
        return int(value.nnz)
    return int(np.count_nonzero(value))


def storage_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())


def speedup(baseline: dict[str, float], bioframe: dict[str, float]) -> float | None:
    left = baseline.get("median_s")
    right = bioframe.get("median_s")
    if not left or not right:
        return None
    return float(left / right)


def bioframe_anndata_view(ds: Any, cell_ids: tuple[str, ...], feature_ids: tuple[str, ...]) -> Any:
    import anndata as ad

    try:
        return ds.to_anndata(cells=cell_ids, features=feature_ids)
    except ValueError as exc:
        if "obs_point_lookup_sqlite" not in str(exc):
            raise
        matrix = ds.X.select(cells=cell_ids, features=feature_ids)
        obs = ds.obs().loc[list(cell_ids)].drop(columns=["__bioframe_order"], errors="ignore")
        var = ds.var().loc[list(feature_ids)].drop(columns=["__bioframe_order"], errors="ignore")
        return ad.AnnData(X=matrix, obs=obs.copy(), var=var.copy())


def storage_ref(manifest: dict[str, Any], layout_id: str) -> str | None:
    for layout in manifest.get("physical_layouts", []):
        if layout.get("layout_id") == layout_id:
            refs = layout.get("storage_refs") or []
            if refs:
                return str(refs[0])
    return None


def run(args: argparse.Namespace) -> dict[str, Any]:
    import anndata as ad

    h5ad_path = Path(args.h5ad)
    bioframe_input = Path(args.bioframe)
    ds = open_dataset(bioframe_input)
    bioframe_root = ds.root
    shape = ds.shape
    row_start = max(0, int(args.row_start))
    row_stop = min(shape[0], row_start + int(args.cell_count))
    col_start = max(0, int(args.col_start))
    col_stop = min(shape[1], col_start + int(args.feature_count))
    if row_stop <= row_start:
        raise ValueError("empty row slice")
    if col_stop <= col_start:
        raise ValueError("empty feature slice")

    result: dict[str, Any] = {
        "dataset_id": ds.dataset_id,
        "source_h5ad": str(h5ad_path),
        "bioframe": str(bioframe_root),
        "bioframe_input": str(bioframe_input),
        "shape": [int(shape[0]), int(shape[1])],
        "slice": {
            "row_start": row_start,
            "row_stop": row_stop,
            "col_start": col_start,
            "col_stop": col_stop,
        },
        "repeats": int(args.repeats),
        "source_size_bytes": storage_size(h5ad_path),
        "bioframe_size_bytes": storage_size(bioframe_root),
    }
    result["bioframe_size_over_source"] = result["bioframe_size_bytes"] / result["source_size_bytes"]

    _, backed_open = timed(lambda: ad.read_h5ad(h5ad_path, backed="r"), 1)
    backed = ad.read_h5ad(h5ad_path, backed="r")
    try:
        x_csr_ref = storage_ref(ds.manifest, "X_csr_zarr")
        if x_csr_ref is None:
            raise KeyError("layout not found: X_csr_zarr")
        x_csr_path = bioframe_root / x_csr_ref
        x_csc_ref = storage_ref(ds.manifest, "X_csc_zarr")
        x_csc_path = bioframe_root / x_csc_ref if x_csc_ref is not None else None

        backed_cell, backed_cell_times = timed(lambda: backed.X[row_start:row_stop, col_start:col_stop], args.repeats)
        bio_cell, bio_cell_times = timed(
            lambda: read_csr_zarr_cell_slice(x_csr_path, row_start, row_stop)[:, col_start:col_stop],
            args.repeats,
        )
        backed_feature, backed_feature_times, backed_feature_error = timed_maybe_timeout(
            lambda: backed.X[:, col_start:col_stop],
            args.repeats,
            timeout_seconds=args.operation_timeout_seconds,
        )
        if x_csc_path is not None:
            bio_feature_layout = "X_csc_zarr"
            bio_feature, bio_feature_times = timed(
                lambda: read_csc_zarr_feature_slice(x_csc_path, col_start, col_stop),
                args.repeats,
            )
        else:
            bio_feature_layout = "X_csr_zarr_fallback"
            bio_feature, bio_feature_times = timed(
                lambda: read_csr_zarr_feature_slice(x_csr_path, col_start, col_stop),
                args.repeats,
            )
        backed_view, backed_view_times = timed(
            lambda: backed[row_start:row_stop, col_start:col_stop].to_memory().copy(),
            args.repeats,
        )
        cell_ids = tuple(str(value) for value in ds.obs().sort_values("__bioframe_order").index[row_start:row_stop])
        feature_ids = tuple(str(value) for value in ds.var().sort_values("__bioframe_order").index[col_start:col_stop])
        bio_view, bio_view_times = timed(lambda: bioframe_anndata_view(ds, cell_ids, feature_ids), args.repeats)
    finally:
        backed.file.close()

    operations = {
        "open": {
            "anndata_backed": summary(backed_open),
            "bioframe": summary(timed(lambda: open_dataset(bioframe_root), args.repeats)[1]),
        },
        "matrix_cell_slice": {
            "shape": [row_stop - row_start, col_stop - col_start],
            "anndata_backed": summary(backed_cell_times),
            "bioframe": summary(bio_cell_times),
            "nnz_anndata_backed": matrix_nnz(backed_cell),
            "nnz_bioframe": matrix_nnz(bio_cell),
        },
        "matrix_feature_slice": {
            "shape": [shape[0], col_stop - col_start],
            "bioframe_layout": bio_feature_layout,
            "anndata_backed": summary(backed_feature_times),
            "anndata_backed_error": backed_feature_error,
            "bioframe": summary(bio_feature_times),
            "nnz_anndata_backed": matrix_nnz(backed_feature) if backed_feature is not None else None,
            "nnz_bioframe": matrix_nnz(bio_feature),
        },
        "anndata_view": {
            "shape": [row_stop - row_start, col_stop - col_start],
            "anndata_backed": summary(backed_view_times),
            "bioframe": summary(bio_view_times),
            "view_shape_anndata_backed": [int(backed_view.n_obs), int(backed_view.n_vars)],
            "view_shape_bioframe": [int(bio_view.n_obs), int(bio_view.n_vars)],
        },
    }
    for operation in operations.values():
        operation["speedup_backed_over_bioframe"] = speedup(
            operation["anndata_backed"],
            operation["bioframe"],
        )
    result["operations"] = operations
    return result


def write_markdown(result: dict[str, Any], output: Path) -> None:
    lines = [
        "# Backed AnnData vs BioFrame Analysis Layout",
        "",
        f"- dataset: `{result['dataset_id']}`",
        f"- shape: {result['shape'][0]:,} cells x {result['shape'][1]:,} features",
        f"- source h5ad: `{result['source_h5ad']}`",
        f"- BioFrame: `{result['bioframe']}`",
        f"- repeats: {result['repeats']}",
        f"- BioFrame size/source: {result['bioframe_size_over_source']:.3f}x",
        "",
        "| operation | backed AnnData median ms | BioFrame median ms | speedup backed/BioFrame |",
        "|---|---:|---:|---:|",
    ]
    for name, op in result["operations"].items():
        backed_summary = op["anndata_backed"]
        backed = backed_summary["median_s"] * 1000 if backed_summary else None
        bioframe = op["bioframe"]["median_s"] * 1000
        ratio = op.get("speedup_backed_over_bioframe")
        ratio_text = "NA" if ratio is None else f"{ratio:.2f}x"
        backed_text = "timeout" if backed is None else f"{backed:.3f}"
        if op.get("anndata_backed_error"):
            backed_text = f"{backed_text} ({op['anndata_backed_error']})"
        lines.append(f"| {name} | {backed_text} | {bioframe:.3f} | {ratio_text} |")
    lines.extend(
        [
            "",
            "## Paper Interpretation",
            "",
            "Use this artifact to support online-style access claims. A speedup greater",
            "than 1.0 means BioFrame is faster than backed AnnData for that operation;",
            "values below 1.0 should be reported honestly as cases where backed AnnData",
            "or in-memory AnnData remains competitive.",
        ]
    )
    output.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--h5ad", type=Path, required=True)
    parser.add_argument("--bioframe", type=Path, required=True, help="BioFrame directory or manifest path")
    parser.add_argument("--row-start", type=int, default=0)
    parser.add_argument("--cell-count", type=int, default=256)
    parser.add_argument("--col-start", type=int, default=0)
    parser.add_argument("--feature-count", type=int, default=8)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument(
        "--operation-timeout-seconds",
        type=int,
        default=120,
        help="per-repeat timeout; use 0 to disable",
    )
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
