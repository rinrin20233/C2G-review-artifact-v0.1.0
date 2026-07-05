#!/usr/bin/env python3
"""Create and benchmark a small same-data TileDB-SOMA baseline."""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
from pathlib import Path
from time import perf_counter
from typing import Any

from bioframe.dataset import CellSelection, open_dataset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output_soma", type=Path)
    parser.add_argument("--max-cells", type=int, default=5000)
    parser.add_argument("--max-features", type=int, default=1000)
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--cell-count", type=int, default=256)
    parser.add_argument("--feature-count", type=int, default=16)
    parser.add_argument("--dry-run-estimate", action="store_true")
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
    import tiledbsoma
    import tiledbsoma.io

    dataset = open_dataset(args.manifest)
    if args.dry_run_estimate:
        return _dry_run_estimate(dataset, args)
    n_cells = min(int(args.max_cells), dataset.shape[0])
    n_features = min(int(args.max_features), dataset.shape[1])
    cell_ids = tuple(str(value) for value in dataset.obs().sort_values("__bioframe_order").index[:n_cells])
    cells = CellSelection(ids=cell_ids, positions=tuple(range(n_cells)))
    features = dataset.select_features(tuple(str(value) for value in dataset.var().sort_values("__bioframe_order").index[:n_features]))
    if _should_use_manual_anndata_view(cells):
        adata = _manual_anndata_view(dataset, cells=cells, features=features)
    else:
        try:
            adata = dataset.to_anndata(cells=cells, features=features)
        except Exception as exc:
            if "obs_point_lookup_sqlite" not in str(exc) and "too many SQL variables" not in str(exc):
                raise
            adata = _manual_anndata_view(dataset, cells=cells, features=features)
    if args.output_soma.exists():
        shutil.rmtree(args.output_soma)
    start = perf_counter()
    tiledbsoma.io.from_anndata(str(args.output_soma), adata, measurement_name="RNA")
    write_seconds = perf_counter() - start

    obs_times: list[float] = []
    x_times: list[float] = []
    for _ in range(int(args.iterations)):
        start = perf_counter()
        with tiledbsoma.Experiment.open(str(args.output_soma)) as exp:
            obs = exp.obs.read().concat().to_pandas().head(int(args.cell_count))
        obs_times.append(perf_counter() - start)
        start = perf_counter()
        with tiledbsoma.Experiment.open(str(args.output_soma)) as exp:
            query = exp.axis_query(
                measurement_name="RNA",
                obs_query=tiledbsoma.AxisQuery(coords=(slice(0, min(int(args.cell_count), n_cells) - 1),)),
                var_query=tiledbsoma.AxisQuery(coords=(slice(0, min(int(args.feature_count), n_features) - 1),)),
            )
            table = query.X("data").tables().concat()
            _ = table.num_rows
        x_times.append(perf_counter() - start)
    return {
        "dataset_id": dataset.dataset_id,
        "baseline": "tiledbsoma_full" if n_cells == dataset.shape[0] and n_features == dataset.shape[1] else "tiledbsoma_smoke",
        "status": "complete",
        "output_soma": str(args.output_soma),
        "shape": [n_cells, n_features],
        "write_seconds": write_seconds,
        "soma_size_bytes": _path_size(args.output_soma),
        "queries": {
            "obs_head": {"latency_seconds": _latency_summary(obs_times), "count": int(len(obs))},
            "x_slice": {"latency_seconds": _latency_summary(x_times), "count": int(table.num_rows)},
        },
        "notes": [
            "Smoke baseline uses a subset AnnData view ingested into SOMA.",
            "Full baseline requires same-data Parkinson/Xenium SOMA ingestion and workload parity with E3.",
        ],
    }


def render_markdown(result: dict[str, Any]) -> str:
    if result.get("status") == "dry_run_estimate":
        lines = [
            "# TileDB-SOMA Baseline Dry-Run Estimate",
            "",
            f"- dataset: `{result['dataset_id']}`",
            f"- output soma: `{result['output_soma']}`",
            f"- requested shape: {result['requested_shape'][0]} x {result['requested_shape'][1]}",
            f"- source BioFrame size bytes: {result['source_bioframe_size_bytes']}",
            f"- available bytes: {result['available_bytes']}",
            f"- risk flags: {', '.join(result['risk_flags']) if result['risk_flags'] else 'none'}",
        ]
        if result.get("notes"):
            lines.extend(["", "## Notes", ""])
            lines.extend(f"- {note}" for note in result["notes"])
        return "\n".join(lines) + "\n"

    lines = [
        "# TileDB-SOMA Baseline Smoke",
        "",
        f"- dataset: `{result['dataset_id']}`",
        f"- output soma: `{result['output_soma']}`",
        f"- shape: {result['shape'][0]} x {result['shape'][1]}",
        f"- write seconds: {result['write_seconds']:.3f}",
        "",
        "| query | p50 ms | p95 ms | count |",
        "|---|---:|---:|---:|",
    ]
    for name, query in result["queries"].items():
        lat = query["latency_seconds"]
        lines.append(f"| `{name}` | {_fmt_ms(lat['p50'])} | {_fmt_ms(lat['p95'])} | {query['count']} |")
    return "\n".join(lines) + "\n"


def _manual_anndata_view(dataset: Any, *, cells: CellSelection, features: Any) -> Any:
    import anndata as ad

    matrix = dataset.X.select(cells=cells, features=features)
    obs = dataset.obs().sort_values("__bioframe_order", kind="mergesort").iloc[list(cells.positions)].copy()
    var = dataset.var().sort_values("__bioframe_order", kind="mergesort").iloc[list(features.positions)].copy()
    obs = obs.drop(columns=["__bioframe_order"], errors="ignore")
    var = var.drop(columns=["__bioframe_order"], errors="ignore")
    return ad.AnnData(X=matrix, obs=obs, var=var)


def _should_use_manual_anndata_view(cells: CellSelection) -> bool:
    return len(cells) > 900


def _dry_run_estimate(dataset: Any, args: argparse.Namespace) -> dict[str, Any]:
    disk = shutil.disk_usage(args.output_soma.parent)
    requested_cells = min(int(args.max_cells), dataset.shape[0])
    requested_features = min(int(args.max_features), dataset.shape[1])
    source_size = _path_size(dataset.root)
    risk_flags: list[str] = []
    if source_size > int(disk.free):
        risk_flags.append("source_bioframe_larger_than_available_disk")
    if source_size * 2 > int(disk.free):
        risk_flags.append("likely_insufficient_disk_for_full_soma")
    if requested_cells >= dataset.shape[0] * 0.9 and int(disk.free) < 50 * 1024**3:
        risk_flags.append("insufficient_free_disk_for_full_atlas_soma")
    return {
        "dataset_id": dataset.dataset_id,
        "baseline": "tiledbsoma_full_estimate",
        "status": "dry_run_estimate",
        "output_soma": str(args.output_soma),
        "dataset_shape": [int(dataset.shape[0]), int(dataset.shape[1])],
        "requested_shape": [int(requested_cells), int(requested_features)],
        "source_bioframe_size_bytes": int(source_size),
        "available_bytes": int(disk.free),
        "risk_flags": risk_flags,
        "notes": [
            "This dry run does not write TileDB-SOMA.",
            "Full SOMA ingestion duplicates matrix and metadata into a separate store and should run on a volume with enough free space.",
        ],
    }


def _path_size(path: Path) -> int:
    return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())


def _latency_summary(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "p50": None, "p95": None, "max": None}
    ordered = sorted(values)
    return {"min": ordered[0], "p50": statistics.median(ordered), "p95": ordered[min(len(ordered)-1, int(round((len(ordered)-1)*0.95)))], "max": ordered[-1]}


def _fmt_ms(value: Any) -> str:
    return "" if value is None else f"{float(value) * 1000:.3f}"


if __name__ == "__main__":
    raise SystemExit(main())
