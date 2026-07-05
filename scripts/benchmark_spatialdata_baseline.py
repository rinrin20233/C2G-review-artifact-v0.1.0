#!/usr/bin/env python3
"""Create and benchmark a small same-data SpatialData/Zarr baseline."""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
from pathlib import Path
from time import perf_counter
from typing import Any

from bioframe.dataset import open_dataset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output_zarr", type=Path)
    parser.add_argument("--max-cells", type=int, default=10_000)
    parser.add_argument("--max-objects", type=int, default=100_000)
    parser.add_argument("--object-mode", choices=["head", "dask-parquet"], default="head")
    parser.add_argument("--dry-run-estimate", action="store_true")
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--window-size", type=float, default=500.0)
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
    import dask.dataframe as dd
    import geopandas as gpd
    import numpy as np
    import pandas as pd
    import spatialdata as sd
    from shapely.geometry import Point
    from spatialdata.models import PointsModel, ShapesModel

    dataset = open_dataset(args.manifest)
    if args.dry_run_estimate:
        return _dry_run_estimate(dataset, args)
    coords = dataset.spatial.coordinates().head(int(args.max_cells)).copy()
    coords["cell_id"] = coords["cell_id"].astype(str)
    points_pdf = coords[["cell_id", "x", "y"]].copy()
    points_ddf = dd.from_pandas(points_pdf, npartitions=1)
    cell_points = PointsModel.parse(points_ddf, coordinates={"x": "x", "y": "y"})
    shapes = gpd.GeoDataFrame(
        {"cell_id": points_pdf["cell_id"], "radius": 1.0},
        geometry=[Point(float(x), float(y)) for x, y in zip(points_pdf["x"], points_pdf["y"])],
        crs=None,
    )
    cell_shapes = ShapesModel.parse(shapes)

    object_frame = _read_object_subset(dataset, max_objects=int(args.max_objects), object_mode=args.object_mode)
    points = {"cells": cell_points}
    if object_frame is not None and len(object_frame) > 0:
        if hasattr(object_frame, "compute"):
            object_ddf = _normalize_xy_columns_dask(object_frame)
        else:
            object_frame = _normalize_xy_columns(object_frame)
            object_ddf = dd.from_pandas(object_frame, npartitions=1)
        points["transcripts"] = PointsModel.parse(object_ddf, coordinates={"x": "x", "y": "y"})

    sdata = sd.SpatialData(points=points, shapes={"cell_centroids": cell_shapes})
    if args.output_zarr.exists():
        shutil.rmtree(args.output_zarr)
    start = perf_counter()
    sdata.write(str(args.output_zarr))
    write_seconds = perf_counter() - start
    removed_sidecars = _remove_appledouble_sidecars(args.output_zarr)
    loaded = sd.read_zarr(str(args.output_zarr))

    rng = np.random.default_rng(int(args.seed))
    x_min, x_max = float(points_pdf["x"].min()), float(points_pdf["x"].max())
    y_min, y_max = float(points_pdf["y"].min()), float(points_pdf["y"].max())
    half = float(args.window_size) / 2.0
    q1_times: list[float] = []
    q6_times: list[float] = []
    q1_counts: list[int] = []
    q6_counts: list[int] = []
    for _ in range(int(args.iterations)):
        cx = float(rng.uniform(x_min, x_max))
        cy = float(rng.uniform(y_min, y_max))
        window = (max(x_min, cx - half), max(y_min, cy - half), min(x_max, cx + half), min(y_max, cy + half))
        start = perf_counter()
        cells = loaded.points["cells"].compute()
        cells_sel = cells[(cells["x"] >= window[0]) & (cells["x"] <= window[2]) & (cells["y"] >= window[1]) & (cells["y"] <= window[3])]
        q1_times.append(perf_counter() - start)
        q1_counts.append(int(len(cells_sel)))
        if "transcripts" in loaded.points:
            start = perf_counter()
            tx = loaded.points["transcripts"].compute()
            tx_sel = tx[(tx["x"] >= window[0]) & (tx["x"] <= window[2]) & (tx["y"] >= window[1]) & (tx["y"] <= window[3])]
            q6_times.append(perf_counter() - start)
            q6_counts.append(int(len(tx_sel)))
    return {
        "dataset_id": dataset.dataset_id,
        "baseline": "spatialdata_zarr_full" if int(args.max_objects) == 0 else "spatialdata_zarr_smoke",
        "status": "complete",
        "output_zarr": str(args.output_zarr),
        "max_cells": int(args.max_cells),
        "max_objects": int(args.max_objects),
        "write_seconds": write_seconds,
        "zarr_size_bytes": _path_size(args.output_zarr),
        "removed_appledouble_sidecars": removed_sidecars,
        "queries": {
            "q1_window_cells": {"latency_seconds": _latency_summary(q1_times), "count": _count_summary(q1_counts)},
            "q6_transcript_object_window": {"latency_seconds": _latency_summary(q6_times), "count": _count_summary(q6_counts)},
        },
        "notes": [
            "Smoke baseline computes Dask points in-memory per query; it is not optimized SpatialData indexing.",
            "Full baseline requires same-data full Xenium SpatialData/Zarr conversion and query tuning.",
        ],
    }


def _dry_run_estimate(dataset: Any, args: argparse.Namespace) -> dict[str, Any]:
    object_paths = []
    for artifact in dataset.manifest.get("analysis_artifacts", []):
        if "transcript" not in str(artifact.get("artifact_id", "")).lower() and "transcript" not in str(artifact.get("source_path", "")).lower():
            continue
        path = dataset.root / artifact["storage_ref"]
        object_paths.append(str(path))
    disk = shutil.disk_usage(args.output_zarr.parent)
    return {
        "dataset_id": dataset.dataset_id,
        "baseline": "spatialdata_zarr_full_estimate",
        "status": "dry_run_estimate",
        "output_zarr": str(args.output_zarr),
        "max_cells": int(args.max_cells),
        "max_objects": int(args.max_objects),
        "object_mode": args.object_mode,
        "object_paths": object_paths,
        "object_input_size_bytes": sum(Path(path).stat().st_size for path in object_paths if Path(path).exists()),
        "available_bytes": int(disk.free),
        "risk_flags": _estimate_risk_flags(object_paths, available_bytes=int(disk.free), max_objects=int(args.max_objects)),
        "notes": [
            "This dry run does not write SpatialData/Zarr.",
            "Full Dask/Parquet mode may still materialize substantial Zarr data and metadata.",
        ],
    }


def _estimate_risk_flags(object_paths: list[str], *, available_bytes: int, max_objects: int) -> list[str]:
    flags: list[str] = []
    input_size = sum(Path(path).stat().st_size for path in object_paths if Path(path).exists())
    if input_size > available_bytes:
        flags.append("object_input_larger_than_available_disk")
    if input_size * 2 > available_bytes:
        flags.append("likely_insufficient_disk_for_full_zarr")
    if max_objects == 0 and object_paths and available_bytes < 50 * 1024**3:
        flags.append("insufficient_free_disk_for_unbounded_full_spatialdata")
    if max_objects > 10_000_000:
        flags.append("large_object_count_requires_long_run")
    return flags


def _read_object_subset(dataset: Any, *, max_objects: int, object_mode: str) -> Any | None:
    import pandas as pd

    for artifact in dataset.manifest.get("analysis_artifacts", []):
        if "transcript" not in str(artifact.get("artifact_id", "")).lower() and "transcript" not in str(artifact.get("source_path", "")).lower():
            continue
        path = dataset.root / artifact["storage_ref"]
        if path.suffix.lower() == ".parquet":
            if object_mode == "dask-parquet":
                import dask.dataframe as dd

                frame = dd.read_parquet(path)
                if max_objects > 0:
                    return frame.head(max_objects, compute=True)
                return frame
            import pyarrow.parquet as pq

            parquet_file = pq.ParquetFile(path)
            try:
                batch = next(parquet_file.iter_batches(batch_size=max(1, max_objects)))
            except StopIteration:
                return pd.DataFrame()
            return batch.to_pandas().head(max_objects)
        if path.suffix.lower() == ".csv":
            return pd.read_csv(path, nrows=max_objects)
    return None


def _normalize_xy_columns(frame: Any) -> Any:
    columns = {str(column).lower(): str(column) for column in frame.columns}
    for x_name, y_name in (("x", "y"), ("x_location", "y_location"), ("x_centroid", "y_centroid")):
        if x_name in columns and y_name in columns:
            result = frame.copy()
            result["x"] = result[columns[x_name]]
            result["y"] = result[columns[y_name]]
            return result
    raise KeyError("object table does not contain recognizable x/y columns")


def _normalize_xy_columns_dask(frame: Any) -> Any:
    columns = {str(column).lower(): str(column) for column in frame.columns}
    for x_name, y_name in (("x", "y"), ("x_location", "y_location"), ("x_centroid", "y_centroid")):
        if x_name in columns and y_name in columns:
            result = frame.copy()
            result["x"] = result[columns[x_name]]
            result["y"] = result[columns[y_name]]
            return result
    raise KeyError("object table does not contain recognizable x/y columns")


def render_markdown(result: dict[str, Any]) -> str:
    if result.get("status") == "dry_run_estimate":
        lines = [
            "# SpatialData/Zarr Baseline Dry-Run Estimate",
            "",
            f"- dataset: `{result['dataset_id']}`",
            f"- output zarr: `{result['output_zarr']}`",
            f"- max cells: {result['max_cells']}",
            f"- max objects: {result['max_objects']}",
            f"- object mode: `{result['object_mode']}`",
            f"- object input size bytes: {result['object_input_size_bytes']}",
            f"- available bytes: {result['available_bytes']}",
            f"- risk flags: {', '.join(result['risk_flags']) if result['risk_flags'] else 'none'}",
            "",
            "## Object Paths",
            "",
        ]
        for path in result.get("object_paths", []):
            lines.append(f"- `{path}`")
        if result.get("notes"):
            lines.extend(["", "## Notes", ""])
            lines.extend(f"- {note}" for note in result["notes"])
        return "\n".join(lines) + "\n"

    lines = [
        "# SpatialData/Zarr Baseline Smoke",
        "",
        f"- dataset: `{result['dataset_id']}`",
        f"- output zarr: `{result['output_zarr']}`",
        f"- write seconds: {result['write_seconds']:.3f}",
        f"- zarr size bytes: {result['zarr_size_bytes']}",
        "",
        "| query | p50 ms | p95 ms | median count |",
        "|---|---:|---:|---:|",
    ]
    for name, query in result["queries"].items():
        lat = query["latency_seconds"]
        count = query["count"]
        lines.append(f"| `{name}` | {_fmt_ms(lat['p50'])} | {_fmt_ms(lat['p95'])} | {count['median']} |")
    return "\n".join(lines) + "\n"


def _path_size(path: Path) -> int:
    return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())


def _remove_appledouble_sidecars(path: Path) -> int:
    removed = 0
    for child in path.rglob("._*"):
        if child.is_file():
            child.unlink()
            removed += 1
    return removed


def _latency_summary(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "p50": None, "p95": None, "max": None}
    ordered = sorted(values)
    return {"min": ordered[0], "p50": statistics.median(ordered), "p95": ordered[min(len(ordered)-1, int(round((len(ordered)-1)*0.95)))], "max": ordered[-1]}


def _count_summary(values: list[int]) -> dict[str, float | int | None]:
    if not values:
        return {"min": None, "median": None, "max": None}
    ordered = sorted(values)
    return {"min": ordered[0], "median": statistics.median(ordered), "max": ordered[-1]}


def _fmt_ms(value: Any) -> str:
    return "" if value is None else f"{float(value) * 1000:.3f}"


if __name__ == "__main__":
    raise SystemExit(main())
