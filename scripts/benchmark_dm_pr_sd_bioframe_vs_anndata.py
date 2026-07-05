#!/usr/bin/env python3
"""Compare the legacy AnnData path with BioFrame on DM_PR / DM_SD bin50 data."""

from __future__ import annotations

import argparse
import gc
import json
import statistics
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
from scipy import sparse

from bioframe.dataset import open_dataset
from bioframe.matrix_store import read_csc_zarr_feature_slice


DEFAULT_SAMPLES = {
    "DM_PR_bin50": {
        "h5ad": "/path/to/local/user/Downloads/DM_PR_analysis/C04874D3.bin50_1.0.h5ad",
        "bioframe": "/private/tmp/bioframe_dm_pr_bin50.bioframe",
    },
    "DM_SD_bin50": {
        "h5ad": "/path/to/local/user/Downloads/DM_SD_analysis/D05114A1.bin50_1.0.h5ad",
        "bioframe": "/private/tmp/bioframe_dm_sd_bin50.bioframe",
    },
}


def timed(fn: Callable[[], Any], repeats: int = 1) -> tuple[Any, list[float]]:
    result: Any = None
    durations: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        result = fn()
        durations.append(time.perf_counter() - start)
    return result, durations


def summarize(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    p95_index = min(len(ordered) - 1, int(np.ceil(0.95 * len(ordered))) - 1)
    return {
        "min_s": float(min(values)),
        "median_s": float(statistics.median(values)),
        "p95_s": float(ordered[p95_index]),
        "max_s": float(max(values)),
    }


def dir_size(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            total += child.stat().st_size
    return total


def matrix_nnz(matrix: Any) -> int:
    if sparse.issparse(matrix):
        return int(matrix.nnz)
    return int(np.count_nonzero(matrix))


def choose_leiden(obs: pd.DataFrame) -> str:
    counts = obs["leiden"].astype(str).value_counts()
    return str(counts.index[0])


def spatial_window_from_obs(obs: pd.DataFrame) -> tuple[float, float, float, float]:
    x = obs["x"].astype(float).to_numpy()
    y = obs["y"].astype(float).to_numpy()
    x_mid = float(np.median(x))
    y_mid = float(np.median(y))
    x_span = max(float(np.quantile(x, 0.60) - np.quantile(x, 0.40)), 1.0)
    y_span = max(float(np.quantile(y, 0.60) - np.quantile(y, 0.40)), 1.0)
    return (
        x_mid - x_span / 2,
        y_mid - y_span / 2,
        x_mid + x_span / 2,
        y_mid + y_span / 2,
    )


def original_spatial_window(obs: pd.DataFrame, bounds: tuple[float, float, float, float]) -> int:
    x_min, y_min, x_max, y_max = bounds
    mask = (
        (obs["x"].astype(float) >= x_min)
        & (obs["x"].astype(float) <= x_max)
        & (obs["y"].astype(float) >= y_min)
        & (obs["y"].astype(float) <= y_max)
    )
    return int(mask.sum())


def benchmark_sample(name: str, h5ad_path: Path, bioframe_path: Path, *, limit: int, repeats: int) -> dict[str, Any]:
    import anndata as ad

    sample: dict[str, Any] = {
        "name": name,
        "source_h5ad": str(h5ad_path),
        "bioframe": str(bioframe_path),
        "source_size_bytes": h5ad_path.stat().st_size,
        "bioframe_size_bytes": dir_size(bioframe_path),
    }
    sample["bioframe_storage_amp_vs_source"] = sample["bioframe_size_bytes"] / sample["source_size_bytes"]

    adata, read_times = timed(lambda: ad.read_h5ad(h5ad_path), repeats=1)
    sample["shape"] = [int(adata.n_obs), int(adata.n_vars)]
    sample["original_read_h5ad"] = summarize(read_times)

    _, csr_times = timed(lambda: adata.X.tocsr() if sparse.issparse(adata.X) else sparse.csr_matrix(adata.X), repeats=1)
    sample["original_prepare_csr"] = summarize(csr_times)
    x_csr = adata.X.tocsr() if sparse.issparse(adata.X) else sparse.csr_matrix(adata.X)

    leiden = choose_leiden(adata.obs)
    positions = np.flatnonzero(adata.obs["leiden"].astype(str).to_numpy() == leiden)[:limit]
    feature_count = min(32, int(adata.n_vars))
    feature_positions = np.arange(feature_count, dtype=np.int64)
    bounds = spatial_window_from_obs(adata.obs)

    ds, open_times = timed(lambda: open_dataset(bioframe_path), repeats=1)
    sample["bioframe_open_dataset"] = summarize(open_times)

    selection = ds.query_cells(leiden=leiden, limit=limit)
    features = ds.select_features([str(adata.var.index[index]) for index in feature_positions])

    operations: dict[str, Any] = {}

    original_meta, original_meta_times = timed(
        lambda: adata.obs[adata.obs["leiden"].astype(str) == leiden].iloc[:limit],
        repeats=repeats,
    )
    bio_meta, bio_meta_times = timed(lambda: ds.query_cells(leiden=leiden, limit=limit), repeats=repeats)
    operations["metadata_query"] = {
        "filter": {"leiden": leiden, "limit": limit},
        "original": summarize(original_meta_times),
        "bioframe": summarize(bio_meta_times),
        "rows_original": int(len(original_meta)),
        "rows_bioframe": int(len(bio_meta)),
    }

    original_slice, original_slice_times = timed(
        lambda: x_csr[positions, :][:, feature_positions],
        repeats=repeats,
    )
    bio_slice, bio_slice_times = timed(lambda: ds.X.select(cells=selection, features=features), repeats=repeats)
    operations["matrix_cell_slice"] = {
        "shape": [int(len(positions)), int(feature_count)],
        "original": summarize(original_slice_times),
        "bioframe": summarize(bio_slice_times),
        "nnz_original": matrix_nnz(original_slice),
        "nnz_bioframe": matrix_nnz(bio_slice),
    }

    csc_path = bioframe_path / "matrices" / "X.csc.zarr"
    original_feature, original_feature_times = timed(lambda: x_csr[:, :feature_count], repeats=repeats)
    bio_feature, bio_feature_times = timed(lambda: read_csc_zarr_feature_slice(csc_path, 0, feature_count), repeats=repeats)
    operations["matrix_feature_slice"] = {
        "shape": [int(adata.n_obs), int(feature_count)],
        "original": summarize(original_feature_times),
        "bioframe": summarize(bio_feature_times),
        "nnz_original": matrix_nnz(original_feature),
        "nnz_bioframe": matrix_nnz(bio_feature),
    }

    original_view, original_view_times = timed(lambda: adata[positions, :][:, feature_positions].copy(), repeats=repeats)
    bio_view, bio_view_times = timed(lambda: ds.to_anndata(cells=selection, features=features), repeats=repeats)
    operations["anndata_view"] = {
        "shape": [int(original_view.n_obs), int(original_view.n_vars)],
        "original": summarize(original_view_times),
        "bioframe": summarize(bio_view_times),
        "bioframe_obsm_keys": list(bio_view.obsm.keys()),
    }

    original_spatial, original_spatial_times = timed(lambda: original_spatial_window(adata.obs, bounds), repeats=repeats)
    bio_spatial, bio_spatial_times = timed(lambda: ds.spatial.window(*bounds), repeats=repeats)
    operations["spatial_window"] = {
        "bounds": [float(value) for value in bounds],
        "original": summarize(original_spatial_times),
        "bioframe": summarize(bio_spatial_times),
        "rows_original": int(original_spatial),
        "rows_bioframe": int(len(bio_spatial)),
    }

    backed, backed_open_times = timed(lambda: ad.read_h5ad(h5ad_path, backed="r"), repeats=1)
    backed_metrics: dict[str, Any] = {"open": summarize(backed_open_times)}
    try:
        _, backed_cell_times = timed(lambda: backed.X[positions, :feature_count], repeats=repeats)
        _, backed_feature_times = timed(lambda: backed.X[:, :feature_count], repeats=repeats)
        _, backed_view_times = timed(lambda: backed[positions, :feature_count].to_memory().copy(), repeats=repeats)
        backed_metrics.update(
            {
                "matrix_cell_slice": summarize(backed_cell_times),
                "matrix_feature_slice": summarize(backed_feature_times),
                "anndata_view": summarize(backed_view_times),
            }
        )
    finally:
        backed.file.close()

    sample["selected_leiden"] = leiden
    sample["operations"] = operations
    sample["original_backed"] = backed_metrics

    del adata, x_csr, ds
    gc.collect()
    return sample


def speedup(original: dict[str, float], bioframe: dict[str, float], key: str = "median_s") -> float | None:
    lhs = original.get(key)
    rhs = bioframe.get(key)
    if not lhs or not rhs:
        return None
    return float(lhs / rhs)


def write_markdown(results: dict[str, Any], output: Path) -> None:
    lines = [
        "# DM_PR / DM_SD: AnnData vs BioFrame Benchmark",
        "",
        f"- repeats per hot operation: {results['repeats']}",
        f"- selected cells per matrix/view query: {results['limit']}",
        "",
    ]
    for sample in results["samples"]:
        lines.extend(
            [
                f"## {sample['name']}",
                "",
                f"- shape: {sample['shape'][0]:,} cells x {sample['shape'][1]:,} genes",
                f"- source h5ad: {sample['source_size_bytes'] / 1e6:.1f} MB",
                f"- BioFrame layout: {sample['bioframe_size_bytes'] / 1e6:.1f} MB ({sample['bioframe_storage_amp_vs_source']:.3f}x source)",
                f"- AnnData full read median: {sample['original_read_h5ad']['median_s']:.3f} s",
                f"- AnnData backed open median: {sample['original_backed']['open']['median_s']:.3f} s",
                f"- BioFrame open median: {sample['bioframe_open_dataset']['median_s']:.4f} s",
                "",
                "| operation | AnnData median ms | BioFrame median ms | speedup (AnnData/BioFrame) | notes |",
                "|---|---:|---:|---:|---|",
            ]
        )
        for op_name, op in sample["operations"].items():
            original = op["original"]
            bioframe = op["bioframe"]
            ratio = speedup(original, bioframe)
            note = ""
            if "shape" in op:
                note = f"shape={op['shape'][0]}x{op['shape'][1]}"
            elif "rows_original" in op:
                note = f"rows={op['rows_original']}/{op['rows_bioframe']}"
            lines.append(
                f"| {op_name} | {original['median_s'] * 1000:.3f} | {bioframe['median_s'] * 1000:.3f} | "
                f"{ratio:.2f}x | {note} |"
            )
        lines.extend(
            [
                "",
                "| backed operation | AnnData backed median ms | BioFrame median ms | speedup (backed/BioFrame) |",
                "|---|---:|---:|---:|",
            ]
        )
        backed_name_map = {
            "matrix_cell_slice": "matrix_cell_slice",
            "matrix_feature_slice": "matrix_feature_slice",
            "anndata_view": "anndata_view",
        }
        for backed_name, op_name in backed_name_map.items():
            backed = sample["original_backed"][backed_name]
            bioframe = sample["operations"][op_name]["bioframe"]
            ratio = speedup(backed, bioframe)
            lines.append(
                f"| {backed_name} | {backed['median_s'] * 1000:.3f} | "
                f"{bioframe['median_s'] * 1000:.3f} | {ratio:.2f}x |"
            )
        lines.append("")
    output.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=256)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output-json", type=Path, default=Path("/private/tmp/bioframe_dm_pr_sd_ann_data_vs_bioframe_benchmark.json"))
    parser.add_argument("--output-md", type=Path, default=Path("/private/tmp/bioframe_dm_pr_sd_ann_data_vs_bioframe_benchmark.md"))
    args = parser.parse_args()

    results = {"limit": int(args.limit), "repeats": int(args.repeats), "samples": []}
    for name, paths in DEFAULT_SAMPLES.items():
        results["samples"].append(
            benchmark_sample(
                name,
                Path(paths["h5ad"]),
                Path(paths["bioframe"]),
                limit=int(args.limit),
                repeats=int(args.repeats),
            )
        )

    args.output_json.write_text(json.dumps(results, indent=2, sort_keys=True), encoding="utf-8")
    write_markdown(results, args.output_md)
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md)}, indent=2))


if __name__ == "__main__":
    main()
