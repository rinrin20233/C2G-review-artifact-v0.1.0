#!/usr/bin/env python3
"""Run a unified E3 online-access benchmark across BioFrame and baselines."""

from __future__ import annotations

import argparse
import json
import random
import statistics
from pathlib import Path
from time import perf_counter
from typing import Any

from bioframe.dataset import CellSelection, open_dataset
from bioframe.matrix_store import read_csc_zarr_feature_slice, read_csr_zarr_cell_slice


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--h5ad", type=Path)
    parser.add_argument("--soma", type=Path)
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--cell-counts", default="256,1024,8192")
    parser.add_argument("--feature-counts", default="8,64,512")
    parser.add_argument("--filter-column")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--run-anndata-memory", action="store_true")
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
    ds = open_dataset(args.manifest)
    cell_counts = _parse_ints(args.cell_counts)
    feature_counts = _parse_ints(args.feature_counts)
    obs = ds.obs()
    filter_column = args.filter_column or _default_filter_column(obs)
    filter_value = None if filter_column is None else obs[filter_column].dropna().iloc[0]
    rng = random.Random(args.seed)
    total = max(0, args.warmup) + max(1, args.iterations)
    context = _context(ds)

    methods: dict[str, Any] = {
        "bioframe": _benchmark_bioframe(ds, filter_column, filter_value, cell_counts, feature_counts, total, args.warmup),
        "plain_stack": _benchmark_plain(ds, context, filter_column, filter_value, cell_counts, feature_counts, total, args.warmup, rng),
    }
    if args.h5ad:
        methods["anndata_backed"] = _benchmark_anndata(args.h5ad, cell_counts, feature_counts, total, args.warmup, backed=True)
        if args.run_anndata_memory:
            methods["anndata_in_memory"] = _benchmark_anndata(args.h5ad, cell_counts, feature_counts, total, args.warmup, backed=False)
    if args.soma:
        methods["tiledbsoma"] = _benchmark_soma(args.soma, cell_counts, feature_counts, total, args.warmup)

    return {
        "dataset_id": ds.dataset_id,
        "shape": [int(ds.shape[0]), int(ds.shape[1])],
        "parameters": {
            "iterations": int(args.iterations),
            "warmup": int(args.warmup),
            "cell_counts": cell_counts,
            "feature_counts": feature_counts,
            "filter_column": filter_column,
            "filter_value": None if filter_value is None else str(filter_value),
            "run_anndata_memory": bool(args.run_anndata_memory),
        },
        "methods": methods,
        "notes": [
            "Unified E3 benchmark keeps workload names and sizes aligned across available methods.",
            "SOMA row/feature slices use axis-query integer coordinates over the already ingested SOMA store.",
            "AnnData backed measures h5ad backed matrix slicing; in-memory AnnData is optional because it can exceed memory.",
        ],
    }


def _benchmark_bioframe(ds: Any, filter_column: str | None, filter_value: Any, cell_counts: list[int], feature_counts: list[int], total: int, warmup: int) -> dict[str, Any]:
    timings = _new_workload_timings(cell_counts, feature_counts)
    for step in range(total):
        keep = step >= warmup
        start = perf_counter()
        reopened = open_dataset(ds.root)
        _record(timings, "open_dataset", perf_counter() - start, keep)
        filters = {filter_column: filter_value} if filter_column else {}
        for cell_count in cell_counts:
            start = perf_counter()
            cells = _query_cells_with_fallback(reopened, cell_count, filters)
            _record(timings, f"metadata_filter_{cell_count}", perf_counter() - start, keep, len(cells))
            features = reopened.select_features(list(reopened.var().index[: min(feature_counts[0], reopened.shape[1])]))
            start = perf_counter()
            matrix = reopened.X.select(cells=cells, features=features)
            _touch_matrix(matrix)
            _record(timings, f"metadata_to_matrix_{cell_count}x{feature_counts[0]}", perf_counter() - start, keep, len(cells))
        for cell_count in cell_counts:
            cells = _head_cells(reopened, cell_count)
            features = reopened.select_features(list(reopened.var().index[: min(feature_counts[0], reopened.shape[1])]))
            start = perf_counter()
            matrix = reopened.X.select(cells=cells, features=features)
            _touch_matrix(matrix)
            _record(timings, f"row_slice_{cell_count}", perf_counter() - start, keep, len(cells))
        cells = _head_cells(reopened, min(cell_counts[0], reopened.shape[0]))
        for feature_count in feature_counts:
            features = reopened.select_features(list(reopened.var().index[: min(feature_count, reopened.shape[1])]))
            start = perf_counter()
            matrix = reopened.X.select(cells=cells, features=features)
            _touch_matrix(matrix)
            _record(timings, f"feature_slice_{feature_count}", perf_counter() - start, keep, feature_count)
        cells = _head_cells(reopened, min(cell_counts[0], reopened.shape[0]))
        features = reopened.select_features(list(reopened.var().index[: min(feature_counts[0], reopened.shape[1])]))
        start = perf_counter()
        try:
            adata = reopened.to_anndata(cells=cells, features=features)
        except ValueError as exc:
            if "obs_point_lookup_sqlite" not in str(exc):
                raise
            adata = _manual_anndata_view(reopened, cells=cells, features=features)
        _touch_matrix(adata.X)
        _record(timings, f"anndata_view_{cell_counts[0]}x{feature_counts[0]}", perf_counter() - start, keep, len(cells))
    return _summarize_method(timings)


def _benchmark_plain(ds: Any, context: dict[str, Any], filter_column: str | None, filter_value: Any, cell_counts: list[int], feature_counts: list[int], total: int, warmup: int, rng: random.Random) -> dict[str, Any]:
    import duckdb
    import pandas as pd

    timings = _new_workload_timings(cell_counts, feature_counts)
    obs_path = context["obs_path"]
    matrix_path = context["matrix_path"]
    csc_path = context.get("csc_path")
    obs = pd.read_parquet(obs_path)
    for step in range(total):
        keep = step >= warmup
        start = perf_counter()
        _ = pd.read_parquet(obs_path, columns=["obs_id", "__bioframe_order"] if "obs_id" in pd.read_parquet(obs_path).columns else None)
        _record(timings, "open_dataset", perf_counter() - start, keep)
        for cell_count in cell_counts:
            start = perf_counter()
            if filter_column:
                selected = obs[obs[filter_column] == filter_value].head(cell_count)
            else:
                selected = obs.head(cell_count)
            _record(timings, f"metadata_filter_{cell_count}", perf_counter() - start, keep, int(len(selected)))
            if "__bioframe_order" in selected:
                positions = sorted(int(value) for value in selected["__bioframe_order"].to_numpy()[:cell_count])
                if positions:
                    row_start, row_stop = min(positions), max(positions) + 1
                else:
                    row_start, row_stop = 0, 0
            else:
                row_start, row_stop = 0, min(cell_count, ds.shape[0])
            start = perf_counter()
            matrix = read_csr_zarr_cell_slice(matrix_path, row_start, row_stop)[:, : min(feature_counts[0], ds.shape[1])]
            _touch_matrix(matrix)
            _record(timings, f"metadata_to_matrix_{cell_count}x{feature_counts[0]}", perf_counter() - start, keep, int(len(selected)))
        start = perf_counter()
        con = duckdb.connect(database=":memory:")
        try:
            if filter_column:
                _ = con.execute(f'SELECT COUNT(*) FROM read_parquet(?) WHERE "{filter_column}" = ?', [str(obs_path), filter_value]).fetchone()
            else:
                _ = con.execute("SELECT COUNT(*) FROM read_parquet(?)", [str(obs_path)]).fetchone()
        finally:
            con.close()
        _record(timings, "duckdb_metadata_count", perf_counter() - start, keep)
        for cell_count in cell_counts:
            row_start = rng.randrange(0, max(1, ds.shape[0] - cell_count))
            row_stop = min(ds.shape[0], row_start + cell_count)
            start = perf_counter()
            matrix = read_csr_zarr_cell_slice(matrix_path, row_start, row_stop)[:, : min(feature_counts[0], ds.shape[1])]
            _touch_matrix(matrix)
            _record(timings, f"row_slice_{cell_count}", perf_counter() - start, keep, row_stop - row_start)
        for feature_count in feature_counts:
            start = perf_counter()
            if csc_path is not None:
                matrix = read_csc_zarr_feature_slice(csc_path, 0, min(feature_count, ds.shape[1]))
            else:
                matrix = read_csr_zarr_cell_slice(matrix_path, 0, min(cell_counts[0], ds.shape[0]))[:, : min(feature_count, ds.shape[1])]
            _touch_matrix(matrix)
            _record(timings, f"feature_slice_{feature_count}", perf_counter() - start, keep, feature_count)
    return _summarize_method(timings)


def _benchmark_anndata(h5ad: Path, cell_counts: list[int], feature_counts: list[int], total: int, warmup: int, *, backed: bool) -> dict[str, Any]:
    import anndata as ad

    timings = _new_workload_timings(cell_counts, feature_counts)
    adata = None
    if not backed:
        start = perf_counter()
        adata = ad.read_h5ad(h5ad)
        open_once = perf_counter() - start
    else:
        open_once = None
    try:
        for step in range(total):
            keep = step >= warmup
            if backed:
                start = perf_counter()
                adata = ad.read_h5ad(h5ad, backed="r")
                _record(timings, "open_dataset", perf_counter() - start, keep)
            else:
                _record(timings, "open_dataset", float(open_once or 0.0), keep)
            assert adata is not None
            for cell_count in cell_counts:
                start = perf_counter()
                view = adata[: min(cell_count, adata.n_obs), : min(feature_counts[0], adata.n_vars)].X
                _touch_matrix(view)
                _record(timings, f"row_slice_{cell_count}", perf_counter() - start, keep, min(cell_count, adata.n_obs))
            for feature_count in feature_counts:
                start = perf_counter()
                view = adata[: min(cell_counts[0], adata.n_obs), : min(feature_count, adata.n_vars)].X
                _touch_matrix(view)
                _record(timings, f"feature_slice_{feature_count}", perf_counter() - start, keep, min(feature_count, adata.n_vars))
            start = perf_counter()
            obs = adata.obs.head(min(cell_counts[0], adata.n_obs)).copy()
            _record(timings, f"metadata_filter_{cell_counts[0]}", perf_counter() - start, keep, len(obs))
            if backed:
                adata.file.close()
                adata = None
    finally:
        if backed and adata is not None:
            adata.file.close()
    result = _summarize_method(timings)
    result["mode"] = "backed" if backed else "in_memory"
    return result


def _benchmark_soma(soma: Path, cell_counts: list[int], feature_counts: list[int], total: int, warmup: int) -> dict[str, Any]:
    import tiledbsoma

    timings = _new_workload_timings(cell_counts, feature_counts)
    for step in range(total):
        keep = step >= warmup
        start = perf_counter()
        exp = tiledbsoma.Experiment.open(str(soma))
        _record(timings, "open_dataset", perf_counter() - start, keep)
        try:
            for cell_count in cell_counts:
                start = perf_counter()
                obs = exp.obs.read(coords=(slice(0, max(0, cell_count - 1)),)).concat().to_pandas()
                _record(timings, f"metadata_filter_{cell_count}", perf_counter() - start, keep, int(len(obs)))
                start = perf_counter()
                query = exp.axis_query(
                    measurement_name="RNA",
                    obs_query=tiledbsoma.AxisQuery(coords=(slice(0, max(0, cell_count - 1)),)),
                    var_query=tiledbsoma.AxisQuery(coords=(slice(0, max(0, feature_counts[0] - 1)),)),
                )
                table = query.X("data").tables().concat()
                _ = table.num_rows
                _record(timings, f"metadata_to_matrix_{cell_count}x{feature_counts[0]}", perf_counter() - start, keep, int(table.num_rows))
            for cell_count in cell_counts:
                start = perf_counter()
                query = exp.axis_query(
                    measurement_name="RNA",
                    obs_query=tiledbsoma.AxisQuery(coords=(slice(0, max(0, cell_count - 1)),)),
                    var_query=tiledbsoma.AxisQuery(coords=(slice(0, max(0, feature_counts[0] - 1)),)),
                )
                table = query.X("data").tables().concat()
                _record(timings, f"row_slice_{cell_count}", perf_counter() - start, keep, int(table.num_rows))
            for feature_count in feature_counts:
                start = perf_counter()
                query = exp.axis_query(
                    measurement_name="RNA",
                    obs_query=tiledbsoma.AxisQuery(coords=(slice(0, max(0, cell_counts[0] - 1)),)),
                    var_query=tiledbsoma.AxisQuery(coords=(slice(0, max(0, feature_count - 1)),)),
                )
                table = query.X("data").tables().concat()
                _record(timings, f"feature_slice_{feature_count}", perf_counter() - start, keep, int(table.num_rows))
        finally:
            exp.close()
    return _summarize_method(timings)


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# E3 Unified Online Benchmark",
        "",
        f"- dataset: `{result['dataset_id']}`",
        f"- shape: {result['shape'][0]} x {result['shape'][1]}",
        "",
        "| method | workload | p50 ms | p95 ms | median count |",
        "|---|---|---:|---:|---:|",
    ]
    for method_name, method in result["methods"].items():
        for workload, metrics in method.get("workloads", {}).items():
            lat = metrics.get("latency_seconds", {})
            count = metrics.get("count", {})
            lines.append(f"| `{method_name}` | `{workload}` | {_fmt_ms(lat.get('p50'))} | {_fmt_ms(lat.get('p95'))} | {count.get('median', '')} |")
    return "\n".join(lines) + "\n"


def _context(ds: Any) -> dict[str, Any]:
    layouts = {layout.get("layout_id"): layout for layout in ds.manifest.get("physical_layouts", [])}
    csc_ref = layouts.get("X_csc_zarr", {}).get("storage_refs", [None])[0]
    return {
        "obs_path": ds.root / layouts["obs_wide_parquet"]["storage_refs"][0],
        "matrix_path": ds.root / layouts["X_csr_zarr"]["storage_refs"][0],
        "csc_path": ds.root / csc_ref if csc_ref else None,
    }


def _new_workload_timings(cell_counts: list[int], feature_counts: list[int]) -> dict[str, dict[str, list[Any]]]:
    names = ["open_dataset", "duckdb_metadata_count"]
    for cell_count in cell_counts:
        names.extend([f"metadata_filter_{cell_count}", f"metadata_to_matrix_{cell_count}x{feature_counts[0]}", f"row_slice_{cell_count}"])
    for feature_count in feature_counts:
        names.append(f"feature_slice_{feature_count}")
    names.append(f"anndata_view_{cell_counts[0]}x{feature_counts[0]}")
    return {name: {"times": [], "counts": []} for name in dict.fromkeys(names)}


def _record(timings: dict[str, dict[str, list[Any]]], name: str, elapsed: float, keep: bool, count: int | None = None) -> None:
    if not keep:
        return
    timings.setdefault(name, {"times": [], "counts": []})
    timings[name]["times"].append(float(elapsed))
    if count is not None:
        timings[name]["counts"].append(int(count))


def _summarize_method(timings: dict[str, dict[str, list[Any]]]) -> dict[str, Any]:
    return {
        "status": "complete",
        "workloads": {
            name: {
                "latency_seconds": _latency_summary(values["times"]),
                "count": _count_summary(values["counts"]),
            }
            for name, values in timings.items()
            if values["times"]
        },
    }


def _head_cells(ds: Any, count: int) -> CellSelection:
    ordered = ds.obs().sort_values("__bioframe_order", kind="mergesort").head(count)
    return CellSelection(ids=tuple(str(index) for index in ordered.index), positions=tuple(int(value) for value in ordered["__bioframe_order"]))


def _query_cells_with_fallback(ds: Any, count: int, filters: dict[str, Any]) -> CellSelection:
    try:
        return ds.query_cells(limit=count, **filters)
    except ValueError as exc:
        if "obs_point_lookup_sqlite" not in str(exc):
            raise
    obs = ds.obs()
    selected = obs
    for column, value in filters.items():
        selected = selected[selected[column] == value]
    selected = selected.sort_values("__bioframe_order", kind="mergesort").head(count)
    return CellSelection(ids=tuple(str(index) for index in selected.index), positions=tuple(int(value) for value in selected["__bioframe_order"]))


def _manual_anndata_view(ds: Any, *, cells: CellSelection, features: Any) -> Any:
    import anndata as ad

    matrix = ds.X.select(cells=cells, features=features)
    obs = ds.obs().sort_values("__bioframe_order", kind="mergesort").iloc[list(cells.positions)].copy()
    var = ds.var().sort_values("__bioframe_order", kind="mergesort").iloc[list(features.positions)].copy()
    return ad.AnnData(
        X=matrix,
        obs=obs.drop(columns=["__bioframe_order"], errors="ignore"),
        var=var.drop(columns=["__bioframe_order"], errors="ignore"),
    )


def _default_filter_column(obs: Any) -> str | None:
    for preferred in ("donor_id", "sample_id", "cell_type", "disease"):
        if preferred in obs.columns and len(obs[preferred].dropna()) > 0:
            return preferred
    for column in obs.columns:
        if column != "__bioframe_order" and len(obs[column].dropna()) > 0:
            return str(column)
    return None


def _parse_ints(value: str) -> list[int]:
    return [int(item.strip()) for item in value.split(",") if item.strip()]


def _touch_matrix(matrix: Any) -> int:
    import numpy as np
    from scipy import sparse

    if sparse.issparse(matrix):
        return int(matrix.nnz)
    if hasattr(matrix, "to_memory"):
        matrix = matrix.to_memory()
    return int(np.asarray(matrix).size)


def _latency_summary(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "p50": None, "p95": None, "max": None}
    ordered = sorted(values)
    return {"min": ordered[0], "p50": statistics.median(ordered), "p95": ordered[min(len(ordered) - 1, int(round((len(ordered) - 1) * 0.95)))], "max": ordered[-1]}


def _count_summary(values: list[int]) -> dict[str, float | int | None]:
    if not values:
        return {"min": None, "median": None, "max": None}
    ordered = sorted(values)
    return {"min": ordered[0], "median": statistics.median(ordered), "max": ordered[-1]}


def _fmt_ms(value: Any) -> str:
    return "" if value is None else f"{float(value) * 1000:.3f}"


if __name__ == "__main__":
    raise SystemExit(main())
