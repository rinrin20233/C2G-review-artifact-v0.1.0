#!/usr/bin/env python3
"""Benchmark E3 plain reference stack against BioFrame online API."""

from __future__ import annotations

import argparse
import json
import random
import statistics
from pathlib import Path
from time import perf_counter
from typing import Any

from bioframe.dataset import CellSelection
from bioframe.dataset import open_dataset
from bioframe.matrix_store import read_csc_zarr_feature_slice, read_csr_zarr_cell_slice


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--iterations", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--cell-count", type=int, default=512)
    parser.add_argument("--feature-count", type=int, default=16)
    parser.add_argument("--filter-column")
    parser.add_argument("--seed", type=int, default=1)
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
    import duckdb
    import pandas as pd

    ds = open_dataset(args.manifest)
    root = ds.root
    layout_by_id = {layout.get("layout_id"): layout for layout in ds.manifest.get("physical_layouts", [])}
    obs_path = root / layout_by_id["obs_wide_parquet"]["storage_refs"][0]
    matrix_path = root / layout_by_id["X_csr_zarr"]["storage_refs"][0]
    csc_ref = layout_by_id.get("X_csc_zarr", {}).get("storage_refs", [None])[0]
    csc_path = root / csc_ref if csc_ref else None
    obs = pd.read_parquet(obs_path)
    filter_column = args.filter_column or _default_filter_column(obs)
    rng = random.Random(args.seed)
    total = max(1, int(args.iterations)) + max(0, int(args.warmup))
    timings: dict[str, list[float]] = {
        "bioframe_metadata_to_matrix": [],
        "plain_parquet_filter": [],
        "plain_duckdb_filter": [],
        "plain_zarr_cell_slice": [],
        "plain_zarr_feature_slice": [],
    }
    counts: dict[str, list[int]] = {key: [] for key in timings}
    for step in range(total):
        keep = step >= int(args.warmup)
        value = obs[filter_column].dropna().iloc[0] if filter_column else None
        feature_ids = list(ds.var().index[: int(args.feature_count)])
        features = ds.select_features(feature_ids)
        start = perf_counter()
        try:
            cells = ds.query_cells(limit=int(args.cell_count), **({filter_column: value} if filter_column else {}))
            bioframe_selection_note = "query_cells"
        except ValueError as exc:
            if "obs_point_lookup_sqlite" not in str(exc):
                raise
            ordered = ds.obs().sort_values("__bioframe_order", kind="mergesort").head(int(args.cell_count))
            cells = CellSelection(
                ids=tuple(str(index) for index in ordered.index),
                positions=tuple(int(value) for value in ordered["__bioframe_order"]),
            )
            bioframe_selection_note = "head_fallback_missing_obs_point_lookup_sqlite"
        matrix = ds.X.select(cells=cells, features=features)
        _touch_matrix(matrix)
        elapsed = perf_counter() - start
        if keep:
            timings["bioframe_metadata_to_matrix"].append(elapsed)
            counts["bioframe_metadata_to_matrix"].append(len(cells))

        start = perf_counter()
        if filter_column:
            filtered = obs[obs[filter_column] == value].head(int(args.cell_count))
        else:
            filtered = obs.head(int(args.cell_count))
        elapsed = perf_counter() - start
        if keep:
            timings["plain_parquet_filter"].append(elapsed)
            counts["plain_parquet_filter"].append(int(len(filtered)))

        start = perf_counter()
        con = duckdb.connect(database=":memory:")
        try:
            if filter_column:
                duck_rows = con.execute(
                    f'SELECT * FROM read_parquet(?) WHERE "{filter_column}" = ? LIMIT ?',
                    [str(obs_path), value, int(args.cell_count)],
                ).fetchall()
            else:
                duck_rows = con.execute("SELECT * FROM read_parquet(?) LIMIT ?", [str(obs_path), int(args.cell_count)]).fetchall()
        finally:
            con.close()
        elapsed = perf_counter() - start
        if keep:
            timings["plain_duckdb_filter"].append(elapsed)
            counts["plain_duckdb_filter"].append(len(duck_rows))

        row_start = rng.randrange(0, max(1, ds.shape[0] - int(args.cell_count)))
        row_stop = min(ds.shape[0], row_start + int(args.cell_count))
        start = perf_counter()
        cell_slice = read_csr_zarr_cell_slice(matrix_path, row_start, row_stop)
        _touch_matrix(cell_slice)
        elapsed = perf_counter() - start
        if keep:
            timings["plain_zarr_cell_slice"].append(elapsed)
            counts["plain_zarr_cell_slice"].append(row_stop - row_start)

        col_start = rng.randrange(0, max(1, ds.shape[1] - int(args.feature_count)))
        col_stop = min(ds.shape[1], col_start + int(args.feature_count))
        start = perf_counter()
        if csc_path is not None:
            feature_slice = read_csc_zarr_feature_slice(csc_path, col_start, col_stop)
        else:
            feature_slice = read_csr_zarr_cell_slice(matrix_path, 0, min(ds.shape[0], int(args.cell_count)))[:, col_start:col_stop]
        _touch_matrix(feature_slice)
        elapsed = perf_counter() - start
        if keep:
            timings["plain_zarr_feature_slice"].append(elapsed)
            counts["plain_zarr_feature_slice"].append(col_stop - col_start)

    return {
        "dataset_id": ds.dataset_id,
        "shape": [int(ds.shape[0]), int(ds.shape[1])],
        "parameters": {
            "iterations": int(args.iterations),
            "warmup": int(args.warmup),
            "cell_count": int(args.cell_count),
            "feature_count": int(args.feature_count),
            "filter_column": filter_column,
        },
        "methods": {
            key: {
                "latency_seconds": _latency_summary(values),
                "count": _count_summary(counts[key]),
            }
            for key, values in timings.items()
        },
        "notes": [
            "Plain reference stack uses Parquet metadata, DuckDB metadata, and Zarr matrix reads without C2G logical/profile API composition.",
            "BioFrame method composes metadata query and matrix selection through the public Dataset API.",
            f"BioFrame cell selection path in final iteration: {bioframe_selection_note}.",
        ],
    }


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# E3 Online Plain Stack Benchmark",
        "",
        f"- dataset: `{result['dataset_id']}`",
        f"- shape: {result['shape'][0]} x {result['shape'][1]}",
        "",
        "| method | p50 ms | p95 ms | median count |",
        "|---|---:|---:|---:|",
    ]
    for name, method in result["methods"].items():
        lat = method["latency_seconds"]
        count = method["count"]
        lines.append(f"| `{name}` | {_fmt_ms(lat['p50'])} | {_fmt_ms(lat['p95'])} | {count['median']} |")
    return "\n".join(lines) + "\n"


def _default_filter_column(obs: Any) -> str | None:
    for column in obs.columns:
        if column == "__bioframe_order":
            continue
        if len(obs[column].dropna()) > 0:
            return str(column)
    return None


def _touch_matrix(matrix: Any) -> int:
    return int(getattr(matrix, "nnz", 0))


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


def _count_summary(values: list[int]) -> dict[str, float | int | None]:
    if not values:
        return {"min": None, "median": None, "max": None}
    ordered = sorted(values)
    return {"min": ordered[0], "median": statistics.median(ordered), "max": ordered[-1]}


def _fmt_ms(value: Any) -> str:
    return "" if value is None else f"{float(value) * 1000:.3f}"


if __name__ == "__main__":
    raise SystemExit(main())
