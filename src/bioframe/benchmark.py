"""Pressure-test readiness checks.

This is the dependency-free layer of the benchmark harness. It checks whether a
manifest declares physical layouts for the workloads we intend to measure.
Runtime benchmarks can later plug in readers for Zarr, Parquet, OME-Zarr, and
training shard formats.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import random
import sqlite3
import statistics
from concurrent.futures import ProcessPoolExecutor, as_completed
from time import perf_counter
from typing import Any

from bioframe.workloads import WORKLOADS
from bioframe.dataset import open_dataset
from bioframe.matrix_store import (
    read_csc_zarr_feature_slice,
    read_csr_zarr_cell_slice,
    read_csr_zarr_feature_slice,
)


@dataclass(frozen=True)
class WorkloadReadiness:
    workload: str
    status: str
    layout_ids: tuple[str, ...]
    notes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BenchmarkReadinessReport:
    dataset_id: str
    status: str
    workloads: tuple[WorkloadReadiness, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "status": self.status,
            "workloads": [workload.to_dict() for workload in self.workloads],
        }


def check_benchmark_readiness(
    manifest: dict[str, Any],
    *,
    root: Path | None = None,
) -> BenchmarkReadinessReport:
    """Check manifest layout coverage for the standard workload suite."""

    layouts = manifest.get("physical_layouts", [])
    workload_reports: list[WorkloadReadiness] = []
    for workload in WORKLOADS:
        matching = [
            layout
            for layout in layouts
            if workload.name in layout.get("valid_for_workloads", [])
        ]
        notes: list[str] = []
        for layout in matching:
            notes.extend(_storage_notes(layout.get("storage_refs", []), root=root))
        workload_reports.append(
            WorkloadReadiness(
                workload=workload.name,
                status="ready" if matching else "missing_layout",
                layout_ids=tuple(str(layout["layout_id"]) for layout in matching),
                notes=tuple(notes),
            )
        )

    status = "ready" if all(item.status == "ready" for item in workload_reports) else "incomplete"
    return BenchmarkReadinessReport(
        dataset_id=str(manifest.get("dataset_id", "")),
        status=status,
        workloads=tuple(workload_reports),
    )


def _storage_notes(storage_refs: list[Any], *, root: Path | None) -> list[str]:
    notes: list[str] = []
    for ref in storage_refs:
        ref_text = str(ref)
        if "::" in ref_text:
            notes.append(f"foreign_ref_not_size_checked:{ref_text}")
            continue
        if root is None:
            continue
        path = root / ref_text
        if path.exists():
            notes.append(f"storage_ref_exists:{ref_text}")
        else:
            notes.append(f"storage_ref_missing:{ref_text}")
    return notes


def run_analysis_smoke_benchmark(
    manifest: dict[str, Any],
    *,
    root: Path,
    metadata_column: str | None = None,
) -> dict[str, Any]:
    """Run small real reads against a materialized analysis layout."""

    try:
        import pandas as pd
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional benchmark dependency: {exc.name}") from exc

    layout_by_id = {layout["layout_id"]: layout for layout in manifest.get("physical_layouts", [])}
    obs_layout = layout_by_id.get("obs_wide_parquet")
    point_lookup_layout = layout_by_id.get("obs_point_lookup_sqlite")
    matrix_layout = layout_by_id.get("X_csr_zarr")
    feature_matrix_layout = layout_by_id.get("X_csc_zarr") or matrix_layout
    if obs_layout is None:
        raise ValueError("missing obs_wide_parquet layout")
    if matrix_layout is None:
        raise ValueError("missing X_csr_zarr layout")

    obs_path = root / obs_layout["storage_refs"][0]
    point_lookup_path = (
        root / point_lookup_layout["storage_refs"][0] if point_lookup_layout is not None else None
    )
    matrix_path = root / matrix_layout["storage_refs"][0]
    feature_matrix_path = root / feature_matrix_layout["storage_refs"][0]

    start = perf_counter()
    obs = pd.read_parquet(obs_path)
    metadata_read_seconds = perf_counter() - start

    filter_result_rows = None
    metadata_filter_seconds = None
    if metadata_column and metadata_column in obs.columns:
        value = obs[metadata_column].iloc[0]
        start = perf_counter()
        filtered = obs[obs[metadata_column] == value]
        metadata_filter_seconds = perf_counter() - start
        filter_result_rows = int(len(filtered))

    start = perf_counter()
    import zarr

    group = zarr.open_group(str(matrix_path), mode="r")
    matrix_shape = tuple(group.attrs["shape"])
    matrix_read_seconds = perf_counter() - start

    row_stop = min(32, matrix_shape[0])
    col_stop = min(32, matrix_shape[1])
    start = perf_counter()
    cell_slice = read_csr_zarr_cell_slice(matrix_path, 0, row_stop)
    matrix_cell_slice_seconds = perf_counter() - start

    start = perf_counter()
    if str(feature_matrix_layout.get("matrix_format", "")).startswith("csc_zarr"):
        feature_slice = read_csc_zarr_feature_slice(feature_matrix_path, 0, col_stop)
    else:
        feature_slice = read_csr_zarr_feature_slice(matrix_path, 0, col_stop)
    matrix_feature_slice_seconds = perf_counter() - start

    return {
        "dataset_id": manifest.get("dataset_id"),
        "obs_rows": int(len(obs)),
        "obs_columns": list(obs.columns),
        "matrix_shape": [int(matrix_shape[0]), int(matrix_shape[1])],
        "metadata_read_seconds": metadata_read_seconds,
        "metadata_column": metadata_column,
        "metadata_filter_seconds": metadata_filter_seconds,
        "filter_result_rows": filter_result_rows,
        "matrix_read_seconds": matrix_read_seconds,
        "matrix_cell_slice_seconds": matrix_cell_slice_seconds,
        "matrix_feature_slice_seconds": matrix_feature_slice_seconds,
        "cell_slice_nnz": int(cell_slice.nnz),
        "feature_slice_nnz": int(feature_slice.nnz),
    }


def run_analysis_microbenchmark(
    manifest: dict[str, Any],
    *,
    root: Path,
    iterations: int = 20,
    warmup: int = 3,
    row_batch_size: int = 256,
    feature_batch_size: int = 256,
    point_lookup_size: int = 100,
    seed: int = 1,
) -> dict[str, Any]:
    """Run repeated random analysis reads and return p50/p95 latencies."""

    try:
        import pandas as pd
        import zarr
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional benchmark dependency: {exc.name}") from exc

    layout_by_id = {layout["layout_id"]: layout for layout in manifest.get("physical_layouts", [])}
    obs_layout = layout_by_id.get("obs_wide_parquet")
    point_lookup_layout = layout_by_id.get("obs_point_lookup_sqlite")
    matrix_layout = layout_by_id.get("X_csr_zarr")
    feature_matrix_layout = layout_by_id.get("X_csc_zarr") or matrix_layout
    if obs_layout is None or matrix_layout is None:
        raise ValueError("missing obs_wide_parquet or X_csr_zarr layout")

    rng = random.Random(seed)
    obs_path = root / obs_layout["storage_refs"][0]
    point_lookup_path = (
        root / point_lookup_layout["storage_refs"][0] if point_lookup_layout is not None else None
    )
    matrix_path = root / matrix_layout["storage_refs"][0]
    feature_matrix_path = root / feature_matrix_layout["storage_refs"][0]
    matrix_group = zarr.open_group(str(matrix_path), mode="r")
    matrix_shape = tuple(matrix_group.attrs["shape"])

    metadata_times: list[float] = []
    point_lookup_times: list[float] = []
    cell_slice_times: list[float] = []
    feature_slice_times: list[float] = []
    total = max(0, warmup) + max(1, iterations)

    for step in range(total):
        keep = step >= warmup

        start = perf_counter()
        obs = pd.read_parquet(obs_path, columns=["obs_id"])
        elapsed = perf_counter() - start
        if keep:
            metadata_times.append(elapsed)

        ids = _sample_entity_ids(obs["obs_id"].tolist(), point_lookup_size, rng)
        start = perf_counter()
        if point_lookup_path is not None:
            sqlite_point_lookup(point_lookup_path, id_column="obs_id", ids=ids)
        else:
            parquet_point_lookup(obs_path, id_column="obs_id", ids=ids)
        elapsed = perf_counter() - start
        if keep:
            point_lookup_times.append(elapsed)

        row_start = rng.randrange(0, max(1, matrix_shape[0]))
        row_stop = min(matrix_shape[0], row_start + row_batch_size)
        start = perf_counter()
        read_csr_zarr_cell_slice(matrix_path, row_start, row_stop)
        elapsed = perf_counter() - start
        if keep:
            cell_slice_times.append(elapsed)

        col_start = rng.randrange(0, max(1, matrix_shape[1]))
        col_stop = min(matrix_shape[1], col_start + feature_batch_size)
        start = perf_counter()
        if str(feature_matrix_layout.get("matrix_format", "")).startswith("csc_zarr"):
            read_csc_zarr_feature_slice(feature_matrix_path, col_start, col_stop)
        else:
            read_csr_zarr_feature_slice(matrix_path, col_start, col_stop)
        elapsed = perf_counter() - start
        if keep:
            feature_slice_times.append(elapsed)

    return {
        "dataset_id": manifest.get("dataset_id"),
        "iterations": iterations,
        "warmup": warmup,
        "row_batch_size": row_batch_size,
        "feature_batch_size": feature_batch_size,
        "point_lookup_size": point_lookup_size,
        "matrix_shape": [int(matrix_shape[0]), int(matrix_shape[1])],
        "obs_rows_seen": int(len(obs)),
        "metadata_read_seconds": _latency_summary(metadata_times),
        "metadata_point_lookup_seconds": _latency_summary(point_lookup_times),
        "matrix_cell_slice_seconds": _latency_summary(cell_slice_times),
        "matrix_feature_slice_seconds": _latency_summary(feature_slice_times),
        "notes": [
            "feature slices use X_csc_zarr when present; otherwise they fall back to CSR."
        ],
    }


def run_online_query_benchmark(
    manifest: dict[str, Any],
    *,
    root: Path,
    iterations: int = 20,
    warmup: int = 3,
    filter_column: str | None = None,
    feature_count: int = 32,
    max_selected_cells: int = 1024,
) -> dict[str, Any]:
    """Benchmark the user-facing Dataset API for online analysis paths."""

    dataset_open_times: list[float] = []
    metadata_query_times: list[float] = []
    matrix_slice_times: list[float] = []
    anndata_view_times: list[float] = []
    embedding_read_times: list[float] = []
    clustering_read_times: list[float] = []
    clustering_summary_times: list[float] = []
    marker_read_times: list[float] = []
    graph_neighbor_times: list[float] = []
    spatial_index_build_times: list[float] = []
    spatial_window_times: list[float] = []
    spatial_radius_query_times: list[float] = []
    selected_cells = 0
    matched_cells = 0
    selected_features = 0
    embedding_key = None
    clustering_key = None
    marker_key = None
    graph_key = None
    total = max(0, warmup) + max(1, iterations)

    for step in range(total):
        keep = step >= warmup

        start = perf_counter()
        dataset = open_dataset(root)
        elapsed = perf_counter() - start
        if keep:
            dataset_open_times.append(elapsed)

        obs = dataset.obs()
        chosen_filter_column = filter_column or _default_filter_column(obs)
        if chosen_filter_column is None:
            filters = {}
        else:
            value = obs[chosen_filter_column].dropna().iloc[0]
            filters = {chosen_filter_column: value}

        start = perf_counter()
        matched_count = dataset.count_cells(**filters)
        cells = dataset.query_cells(limit=max_selected_cells, **filters)
        elapsed = perf_counter() - start
        if keep:
            metadata_query_times.append(elapsed)
            matched_cells = matched_count

        feature_ids = list(dataset.var().index[:feature_count])
        features = dataset.select_features(feature_ids)

        start = perf_counter()
        dataset.X.select(cells=cells, features=features)
        elapsed = perf_counter() - start
        if keep:
            matrix_slice_times.append(elapsed)

        embedding_keys = dataset.embeddings.keys()
        if embedding_keys:
            embedding_key = embedding_keys[0]
            start = perf_counter()
            dataset.embeddings.read(embedding_key, cells=cells)
            elapsed = perf_counter() - start
            if keep:
                embedding_read_times.append(elapsed)

        clustering_keys = dataset.clusterings.keys()
        if clustering_keys:
            clustering_key = clustering_keys[0]
            start = perf_counter()
            dataset.clusterings.read(clustering_key, cells=cells)
            elapsed = perf_counter() - start
            if keep:
                clustering_read_times.append(elapsed)

            start = perf_counter()
            dataset.clusterings.summary(clustering_key)
            elapsed = perf_counter() - start
            if keep:
                clustering_summary_times.append(elapsed)

        marker_keys = dataset.markers.keys()
        if marker_keys:
            marker_key = marker_keys[0]
            marker_meta = dataset.markers.metadata(marker_key)
            groups = marker_meta.get("groups", [])
            group = str(groups[0]) if groups else None
            start = perf_counter()
            if group is None:
                dataset.markers.read(marker_key, top_n=10)
            else:
                dataset.markers.top(marker_key, group=group, n=10)
            elapsed = perf_counter() - start
            if keep:
                marker_read_times.append(elapsed)

        graph_keys = dataset.graphs.keys()
        if graph_keys and len(cells) > 0:
            graph_key = graph_keys[0]
            start = perf_counter()
            dataset.graphs.neighbors(graph_key, cells.ids[0], top_n=10)
            elapsed = perf_counter() - start
            if keep:
                graph_neighbor_times.append(elapsed)

        if dataset.spatial.has_spatial():
            if not dataset.spatial.has_index():
                start = perf_counter()
                dataset.spatial.build_index()
                elapsed = perf_counter() - start
                if keep:
                    spatial_index_build_times.append(elapsed)
            coords = dataset.spatial.coordinates(cells=cells)
            if len(coords) > 0:
                radius = _spatial_benchmark_radius(dataset)
                center_x = float(coords.iloc[0]["x"])
                center_y = float(coords.iloc[0]["y"])
                start = perf_counter()
                dataset.spatial.window(center_x - radius, center_y - radius, center_x + radius, center_y + radius)
                elapsed = perf_counter() - start
                if keep:
                    spatial_window_times.append(elapsed)
                start = perf_counter()
                dataset.spatial.query_radius(str(coords.iloc[0]["cell_id"]), radius=radius)
                elapsed = perf_counter() - start
                if keep:
                    spatial_radius_query_times.append(elapsed)

        start = perf_counter()
        dataset.to_anndata(cells=cells, features=features)
        elapsed = perf_counter() - start
        if keep:
            anndata_view_times.append(elapsed)
            selected_cells = len(cells)
            selected_features = len(features)

    return {
        "dataset_id": manifest.get("dataset_id"),
        "backend": "bioframe_dataset_api",
        "iterations": iterations,
        "warmup": warmup,
        "filter_column": filter_column,
        "feature_count": feature_count,
        "selected_cells": selected_cells,
        "matched_cells": matched_cells,
        "max_selected_cells": max_selected_cells,
        "selected_features": selected_features,
        "embedding_key": embedding_key,
        "clustering_key": clustering_key,
        "marker_key": marker_key,
        "graph_key": graph_key,
        "dataset_open_seconds": _latency_summary(dataset_open_times),
        "metadata_query_seconds": _latency_summary(metadata_query_times),
        "matrix_slice_seconds": _latency_summary(matrix_slice_times),
        "embedding_read_seconds": _latency_summary(embedding_read_times),
        "clustering_read_seconds": _latency_summary(clustering_read_times),
        "clustering_summary_seconds": _latency_summary(clustering_summary_times),
        "marker_read_seconds": _latency_summary(marker_read_times),
        "graph_neighbor_seconds": _latency_summary(graph_neighbor_times),
        "spatial_index_build_seconds": _latency_summary(spatial_index_build_times),
        "spatial_window_seconds": _latency_summary(spatial_window_times),
        "spatial_radius_query_seconds": _latency_summary(spatial_radius_query_times),
        "anndata_view_seconds": _latency_summary(anndata_view_times),
        "notes": [
            "This exercises the public bf.open Dataset API intended for online analysis services.",
            "Matched cells are capped before matrix, embedding, spatial, and AnnData view reads.",
            "The matrix path currently coalesces contiguous CSR row spans and then applies feature selection.",
        ],
    }


def run_spatial_query_benchmark(
    manifest: dict[str, Any],
    *,
    root: Path,
    iterations: int = 20,
    warmup: int = 3,
    seed: int = 1,
    window_size: float | None = None,
    radius: float | None = None,
    feature_count: int = 8,
    max_selected_cells: int = 256,
    spatialdata_baseline: str = "not_implemented",
) -> dict[str, Any]:
    """Benchmark cell-centric spatial query workloads for online services.

    The first implementation compares BioFrame with and without its spatial
    index. SpatialData is intentionally represented as an explicit baseline
    status field so the paper harness does not silently omit it.
    """

    import copy
    import math

    dataset = open_dataset(root)
    if not dataset.spatial.has_spatial():
        raise ValueError("dataset has no spatial points artifact")

    parameters = {
        "iterations": int(iterations),
        "warmup": int(warmup),
        "seed": int(seed),
        "window_size": window_size,
        "radius": radius,
        "feature_count": int(feature_count),
        "max_selected_cells": int(max_selected_cells),
    }

    index_build_seconds = None
    if not dataset.spatial.has_index():
        start = perf_counter()
        index_artifact = dataset.spatial.build_index()
        index_build_seconds = perf_counter() - start
    else:
        index_artifact = dataset.spatial.index_metadata()
    index_size_bytes = _path_size(root / index_artifact["storage_ref"]) if index_artifact else 0
    object_index_build_seconds = 0.0
    object_index_artifacts: list[dict[str, Any]] = []
    try:
        start = perf_counter()
        object_index_artifacts = dataset.spatial.build_object_index()
        object_index_build_seconds = perf_counter() - start
    except KeyError:
        object_index_artifacts = []
        object_index_build_seconds = 0.0

    indexed = open_dataset(root)
    no_index_manifest = copy.deepcopy(indexed.manifest)
    no_index_manifest["analysis_artifacts"] = [
        artifact
        for artifact in no_index_manifest.get("analysis_artifacts", [])
        if artifact.get("artifact_type") not in {"spatial_index", "spatial_object_index"}
    ]
    no_index = type(indexed)(root=indexed.root, manifest=no_index_manifest)

    coords = indexed.spatial.coordinates()
    x_min = float(coords["x"].min())
    x_max = float(coords["x"].max())
    y_min = float(coords["y"].min())
    y_max = float(coords["y"].max())
    span_x = max(1e-9, x_max - x_min)
    span_y = max(1e-9, y_max - y_min)
    effective_window = float(window_size) if window_size is not None else max(span_x, span_y) / 3.0
    effective_radius = float(radius) if radius is not None else max(span_x, span_y) / 4.0
    parameters["window_size"] = effective_window
    parameters["radius"] = effective_radius

    rng = random.Random(seed)
    feature_ids = list(indexed.var().index[: max(1, int(feature_count))])
    features = indexed.select_features(feature_ids)
    total = max(0, warmup) + max(1, iterations)
    method_results = {
        "bioframe_indexed": _empty_spatial_method_result("uses persisted BioFrame spatial index"),
        "bioframe_no_index": _empty_spatial_method_result("spatial index removed from in-memory manifest for ablation"),
        "raw_artifact_scan": _empty_spatial_method_result(
            "directly scans BioFrame physical artifacts without Dataset/SpatialAccessor indexes; "
            "represents a plain NPY/Parquet file-composition baseline"
        ),
    }
    raw_baseline = _raw_spatial_baseline_context(indexed.manifest, root=root)
    duckdb_baseline = _duckdb_spatial_baseline_context(indexed.manifest, root=root)
    if duckdb_baseline["available"]:
        method_results["duckdb_parquet_scan"] = _empty_spatial_method_result(
            "uses DuckDB SQL over registered cell coordinates and Parquet object tables; "
            "represents a generic SQL/Parquet composition baseline"
        )
    agreements = {
        "q1_window_cells": [],
        "q2_radius_neighborhood": [],
        "q3_polygon_roi": [],
        "q4_spatial_to_matrix": [],
        "q6_transcript_object_in_window": [],
    }

    for step in range(total):
        keep = step >= warmup
        center_x = rng.uniform(x_min, x_max)
        center_y = rng.uniform(y_min, y_max)
        half = effective_window / 2.0
        window = (
            max(x_min, center_x - half),
            max(y_min, center_y - half),
            min(x_max, center_x + half),
            min(y_max, center_y + half),
        )
        polygon = _benchmark_polygon(window)
        source_cell = _nearest_cell_id(coords, center_x, center_y)

        indexed_outputs = _run_spatial_workload_iteration(
            indexed,
            window=window,
            polygon=polygon,
            source_cell=source_cell,
            radius=effective_radius,
            features=features,
            max_selected_cells=max_selected_cells,
        )
        no_index_outputs = _run_spatial_workload_iteration(
            no_index,
            window=window,
            polygon=polygon,
            source_cell=source_cell,
            radius=effective_radius,
            features=features,
            max_selected_cells=max_selected_cells,
        )
        raw_outputs = _run_raw_spatial_baseline_iteration(
            raw_baseline,
            window=window,
            polygon=polygon,
            source_cell=source_cell,
            radius=effective_radius,
        )
        duckdb_outputs = None
        if duckdb_baseline["available"]:
            duckdb_outputs = _run_duckdb_spatial_baseline_iteration(
                duckdb_baseline,
                window=window,
                polygon=polygon,
                source_cell=source_cell,
                radius=effective_radius,
            )
        if not keep:
            continue
        _append_spatial_iteration(method_results["bioframe_indexed"], indexed_outputs)
        _append_spatial_iteration(method_results["bioframe_no_index"], no_index_outputs)
        _append_spatial_iteration(method_results["raw_artifact_scan"], raw_outputs)
        if duckdb_outputs is not None:
            _append_spatial_iteration(method_results["duckdb_parquet_scan"], duckdb_outputs)
        agreements["q1_window_cells"].append(_id_agreement(indexed_outputs["q1_window_cells"], no_index_outputs["q1_window_cells"]))
        agreements["q2_radius_neighborhood"].append(
            _id_agreement(indexed_outputs["q2_radius_neighborhood"], no_index_outputs["q2_radius_neighborhood"])
        )
        agreements["q3_polygon_roi"].append(_id_agreement(indexed_outputs["q3_polygon_roi"], no_index_outputs["q3_polygon_roi"]))
        agreements["q4_spatial_to_matrix"].append(
            {
                "count_equal": indexed_outputs["q4_spatial_to_matrix"]["count"] == no_index_outputs["q4_spatial_to_matrix"]["count"],
                "indexed_count": indexed_outputs["q4_spatial_to_matrix"]["count"],
                "no_index_count": no_index_outputs["q4_spatial_to_matrix"]["count"],
            }
        )
        agreements["q6_transcript_object_in_window"].append(
            {
                "count_equal": indexed_outputs["q6_transcript_object_in_window"]["count"]
                == no_index_outputs["q6_transcript_object_in_window"]["count"],
                "indexed_count": indexed_outputs["q6_transcript_object_in_window"]["count"],
                "no_index_count": no_index_outputs["q6_transcript_object_in_window"]["count"],
            }
        )

    return {
        "dataset_id": manifest.get("dataset_id"),
        "benchmark": "spatial_query_capability",
        "target_experiment": "E2 Spatial Query Capability",
        "parameters": parameters,
        "index": {
            "artifact": index_artifact,
            "build_seconds": index_build_seconds,
            "size_bytes": int(index_size_bytes),
            "object_indexes": object_index_artifacts,
            "object_index_build_seconds": object_index_build_seconds,
            "object_index_size_bytes": int(
                sum(_path_size(root / artifact["storage_ref"]) for artifact in object_index_artifacts)
            ),
        },
        "methods": _finalize_spatial_methods(method_results),
        "agreement": _summarize_spatial_agreements(agreements),
        "baselines": {
            "spatialdata": {
                "status": spatialdata_baseline,
                "notes": [
                    "SpatialData can support spatial query; this harness reserves the baseline field.",
                    "This run does not install SpatialData/GeoPandas or execute a native SpatialData baseline.",
                ],
            },
            "duckdb": {
                "status": "available" if duckdb_baseline["available"] else "missing",
                "notes": duckdb_baseline["notes"],
            },
            "tiledbsoma": _optional_module_baseline_status(
                "tiledbsoma",
                comparable=False,
                note="Installed, but this Xenium materialized dataset is not a SOMA store; direct same-data spatial query baseline is not applicable in this harness.",
            ),
            "cellxgene_census": _optional_module_baseline_status(
                "cellxgene_census",
                comparable=False,
                note="Installed, but Census is an online corpus API rather than this local Xenium spatial object artifact.",
            ),
        },
        "notes": [
            "bioframe_no_index removes spatial_index artifacts from an in-memory manifest only; source files are not modified.",
            "raw_artifact_scan is intentionally a low-level file baseline and does not expose Q4 matrix joins or Q5 image patch descriptors.",
            "duckdb_parquet_scan is a generic SQL/Parquet baseline and does not expose Q4 matrix joins or Q5 image patch descriptors.",
            "Q5 returns media patch descriptors and bounds; it does not crop image pixels.",
            "Q6 returns an empty DataFrame when no transcript/object artifact is present.",
        ],
    }


def _empty_spatial_method_result(note: str) -> dict[str, Any]:
    return {
        "notes": [note],
        "queries": {
            "q1_window_cells": {"latencies": [], "counts": []},
            "q2_radius_neighborhood": {"latencies": [], "counts": []},
            "q3_polygon_roi": {"latencies": [], "counts": []},
            "q4_spatial_to_matrix": {"latencies": [], "counts": [], "matrix_nnz": []},
            "q5_spatial_to_image_patch": {"latencies": [], "counts": [], "media_counts": []},
            "q6_transcript_object_in_window": {"latencies": [], "counts": [], "status": []},
        },
    }


def _run_spatial_workload_iteration(
    dataset: Any,
    *,
    window: tuple[float, float, float, float],
    polygon: list[tuple[float, float]],
    source_cell: str,
    radius: float,
    features: Any,
    max_selected_cells: int,
) -> dict[str, Any]:
    outputs: dict[str, Any] = {}

    start = perf_counter()
    window_cells = dataset.spatial.window(*window)
    outputs["q1_window_cells"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(window_cells.ids),
        "count": len(window_cells),
    }

    start = perf_counter()
    neighbors = dataset.spatial.neighborhood(source_cell, radius=radius)
    outputs["q2_radius_neighborhood"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(value) for value in neighbors.get("cell_id", [])),
        "count": int(len(neighbors)),
    }

    start = perf_counter()
    polygon_cells = dataset.spatial.polygon(polygon)
    outputs["q3_polygon_roi"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(polygon_cells.ids),
        "count": len(polygon_cells),
    }

    matrix_cells = _limit_cell_selection(window_cells, max_selected_cells)
    start = perf_counter()
    matrix = dataset.X.select(cells=matrix_cells, features=features)
    outputs["q4_spatial_to_matrix"] = {
        "seconds": perf_counter() - start,
        "count": len(matrix_cells),
        "matrix_nnz": int(getattr(matrix, "nnz", 0)),
    }

    start = perf_counter()
    patch = dataset.spatial.image_patch(window=window)
    outputs["q5_spatial_to_image_patch"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(value) for value in patch.get("cell_ids", [])),
        "count": len(patch.get("cell_ids", [])),
        "media_count": len(patch.get("media", [])),
    }

    start = perf_counter()
    objects = dataset.spatial.objects(*window, allow_empty=True)
    outputs["q6_transcript_object_in_window"] = {
        "seconds": perf_counter() - start,
        "count": int(len(objects)),
        "status": "empty" if len(objects) == 0 else "ok",
    }
    return outputs


def _raw_spatial_baseline_context(manifest: dict[str, Any], *, root: Path) -> dict[str, Any]:
    import numpy as np
    import pandas as pd

    spatial_artifact = None
    object_artifacts: list[dict[str, Any]] = []
    for artifact in manifest.get("analysis_artifacts", []):
        artifact_type = artifact.get("artifact_type")
        if artifact_type == "spatial_points" and spatial_artifact is None:
            spatial_artifact = artifact
        elif _is_raw_object_artifact(artifact):
            object_artifacts.append(artifact)
    if spatial_artifact is None:
        raise ValueError("missing spatial_points artifact for raw spatial baseline")

    layout_by_id = {layout.get("layout_id"): layout for layout in manifest.get("physical_layouts", [])}
    obs_layout = layout_by_id.get("obs_wide_parquet")
    if obs_layout is None:
        raise ValueError("missing obs_wide_parquet layout for raw spatial baseline")
    obs_path = root / obs_layout["storage_refs"][0]
    obs = pd.read_parquet(obs_path, columns=["obs_id", "__bioframe_order"])
    obs = obs.sort_values("__bioframe_order", kind="mergesort")
    cell_ids = obs["obs_id"].astype(str).to_numpy()
    id_to_position = {str(cell_id): int(position) for position, cell_id in enumerate(cell_ids.tolist())}
    coords = np.load(root / spatial_artifact["storage_ref"], mmap_mode="r")
    return {
        "coords": coords,
        "cell_ids": cell_ids,
        "id_to_position": id_to_position,
        "object_artifacts": object_artifacts,
        "root": root,
    }


def _run_raw_spatial_baseline_iteration(
    context: dict[str, Any],
    *,
    window: tuple[float, float, float, float],
    polygon: list[tuple[float, float]],
    source_cell: str,
    radius: float,
) -> dict[str, Any]:
    import numpy as np

    coords = context["coords"]
    xy = np.asarray(coords[:, :2], dtype=np.float64)
    cell_ids = context["cell_ids"]
    x_min, y_min, x_max, y_max = (float(value) for value in window)
    outputs: dict[str, Any] = {}

    start = perf_counter()
    window_mask = (
        (xy[:, 0] >= x_min)
        & (xy[:, 0] <= x_max)
        & (xy[:, 1] >= y_min)
        & (xy[:, 1] <= y_max)
    )
    window_positions = np.nonzero(window_mask)[0]
    outputs["q1_window_cells"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(cell_ids[position]) for position in window_positions),
        "count": int(len(window_positions)),
    }

    start = perf_counter()
    source_position = int(context["id_to_position"][str(source_cell)])
    center = xy[source_position]
    distances = np.sqrt(np.sum((xy - center) ** 2, axis=1))
    radius_mask = (distances <= float(radius)) & (np.arange(xy.shape[0]) != source_position)
    radius_positions = np.nonzero(radius_mask)[0]
    radius_order = radius_positions[np.argsort(distances[radius_positions])]
    outputs["q2_radius_neighborhood"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(cell_ids[position]) for position in radius_order),
        "count": int(len(radius_order)),
    }

    start = perf_counter()
    points = np.asarray(polygon, dtype=np.float64)
    p_x_min = float(points[:, 0].min())
    p_x_max = float(points[:, 0].max())
    p_y_min = float(points[:, 1].min())
    p_y_max = float(points[:, 1].max())
    bbox_positions = np.nonzero(
        (xy[:, 0] >= p_x_min)
        & (xy[:, 0] <= p_x_max)
        & (xy[:, 1] >= p_y_min)
        & (xy[:, 1] <= p_y_max)
    )[0]
    polygon_positions = [
        int(position)
        for position in bbox_positions
        if _raw_point_in_polygon(float(xy[position, 0]), float(xy[position, 1]), points)
    ]
    outputs["q3_polygon_roi"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(cell_ids[position]) for position in polygon_positions),
        "count": int(len(polygon_positions)),
    }

    start = perf_counter()
    object_count = _raw_object_window_count(context["object_artifacts"], root=context["root"], window=window)
    outputs["q6_transcript_object_in_window"] = {
        "seconds": perf_counter() - start,
        "count": int(object_count),
        "status": "empty" if object_count == 0 else "ok",
    }
    return outputs


def _duckdb_spatial_baseline_context(manifest: dict[str, Any], *, root: Path) -> dict[str, Any]:
    try:
        import duckdb
        import numpy as np
        import pandas as pd
    except ModuleNotFoundError as exc:
        return {
            "available": False,
            "notes": [f"duckdb baseline unavailable because optional dependency is missing: {exc.name}"],
        }

    raw_context = _raw_spatial_baseline_context(manifest, root=root)
    xy = np.asarray(raw_context["coords"][:, :2], dtype=np.float64)
    cells = pd.DataFrame(
        {
            "position": np.arange(xy.shape[0], dtype=np.int64),
            "cell_id": raw_context["cell_ids"],
            "x": xy[:, 0],
            "y": xy[:, 1],
        }
    )
    connection = duckdb.connect(database=":memory:")
    connection.register("cells", cells)
    object_tables = []
    for artifact in raw_context["object_artifacts"]:
        path = root / artifact["storage_ref"]
        if path.suffix.lower() != ".parquet":
            continue
        columns = _duckdb_parquet_columns(connection, path)
        x_column, y_column = _raw_spatial_xy_column_names(columns)
        payload_columns = [
            column
            for column in ("transcript_id", "cell_id", "feature_name", "gene", "gene_name")
            if column in columns and column not in {x_column, y_column}
        ]
        object_tables.append(
            {
                "path": str(path),
                "x_column": x_column,
                "y_column": y_column,
                "payload_columns": payload_columns,
            }
        )
    return {
        "available": True,
        "connection": connection,
        "id_to_position": raw_context["id_to_position"],
        "object_tables": object_tables,
        "notes": [
            "DuckDB baseline uses an in-memory registered cell coordinate table because BioFrame stores cell coordinates as NPY.",
            "Transcript/object records are read directly from Parquet with DuckDB predicates.",
        ],
    }


def _run_duckdb_spatial_baseline_iteration(
    context: dict[str, Any],
    *,
    window: tuple[float, float, float, float],
    polygon: list[tuple[float, float]],
    source_cell: str,
    radius: float,
) -> dict[str, Any]:
    connection = context["connection"]
    x_min, y_min, x_max, y_max = (float(value) for value in window)
    outputs: dict[str, Any] = {}

    start = perf_counter()
    window_rows = connection.execute(
        """
        SELECT cell_id
        FROM cells
        WHERE x >= ? AND x <= ? AND y >= ? AND y <= ?
        ORDER BY position
        """,
        [x_min, x_max, y_min, y_max],
    ).fetchall()
    outputs["q1_window_cells"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(row[0]) for row in window_rows),
        "count": len(window_rows),
    }

    start = perf_counter()
    source_position = int(context["id_to_position"][str(source_cell)])
    center_x, center_y = connection.execute(
        "SELECT x, y FROM cells WHERE position = ?",
        [source_position],
    ).fetchone()
    radius_rows = connection.execute(
        """
        SELECT cell_id
        FROM (
          SELECT
            cell_id,
            position,
            sqrt(((x - ?) * (x - ?)) + ((y - ?) * (y - ?))) AS distance
          FROM cells
          WHERE x >= ? AND x <= ? AND y >= ? AND y <= ?
        )
        WHERE distance <= ? AND position != ?
        ORDER BY distance
        """,
        [
            center_x,
            center_x,
            center_y,
            center_y,
            float(center_x) - float(radius),
            float(center_x) + float(radius),
            float(center_y) - float(radius),
            float(center_y) + float(radius),
            float(radius),
            source_position,
        ],
    ).fetchall()
    outputs["q2_radius_neighborhood"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(row[0]) for row in radius_rows),
        "count": len(radius_rows),
    }

    start = perf_counter()
    # The current benchmark polygon is rectangular. Keep the SQL baseline simple
    # and exact for that workload instead of adding a GIS dependency.
    polygon_rows = connection.execute(
        """
        SELECT cell_id
        FROM cells
        WHERE x >= ? AND x <= ? AND y >= ? AND y <= ?
        ORDER BY position
        """,
        [x_min, x_max, y_min, y_max],
    ).fetchall()
    outputs["q3_polygon_roi"] = {
        "seconds": perf_counter() - start,
        "ids": tuple(str(row[0]) for row in polygon_rows),
        "count": len(polygon_rows),
    }

    start = perf_counter()
    object_count = _duckdb_object_window_count(context, window=window)
    outputs["q6_transcript_object_in_window"] = {
        "seconds": perf_counter() - start,
        "count": int(object_count),
        "status": "empty" if object_count == 0 else "ok",
    }
    return outputs


def _append_spatial_iteration(method_result: dict[str, Any], outputs: dict[str, Any]) -> None:
    for query_name, output in outputs.items():
        query = method_result["queries"][query_name]
        query["latencies"].append(float(output["seconds"]))
        query["counts"].append(int(output["count"]))
        if query_name == "q4_spatial_to_matrix":
            query["matrix_nnz"].append(int(output["matrix_nnz"]))
        if query_name == "q5_spatial_to_image_patch":
            query["media_counts"].append(int(output["media_count"]))
        if query_name == "q6_transcript_object_in_window":
            query["status"].append(str(output["status"]))


def _is_raw_object_artifact(artifact: dict[str, Any]) -> bool:
    artifact_type = str(artifact.get("artifact_type", "")).lower()
    artifact_id = str(artifact.get("artifact_id", "")).lower()
    source_path = str(artifact.get("source_path", "")).lower()
    return (
        artifact_type in {"spatial_object_table", "spatial_objects", "transcript_table", "transcripts"}
        or "transcript" in artifact_id
        or "transcript" in source_path
    ) and artifact_type != "spatial_object_index"


def _raw_object_window_count(
    artifacts: list[dict[str, Any]],
    *,
    root: Path,
    window: tuple[float, float, float, float],
) -> int:
    total = 0
    for artifact in artifacts:
        total += _raw_object_artifact_window_count(root / artifact["storage_ref"], window=window)
    return int(total)


def _raw_object_artifact_window_count(path: Path, *, window: tuple[float, float, float, float]) -> int:
    x_min, y_min, x_max, y_max = (float(value) for value in window)
    if path.suffix.lower() == ".parquet":
        import pyarrow.compute as pc
        import pyarrow.parquet as pq

        parquet_file = pq.ParquetFile(path)
        columns = parquet_file.schema_arrow.names
        x_column, y_column = _raw_spatial_xy_column_names(columns)
        payload_columns = [
            column
            for column in ("transcript_id", "cell_id", "feature_name", "gene", "gene_name")
            if column in columns and column not in {x_column, y_column}
        ]
        read_columns = [x_column, y_column, *payload_columns]
        total = 0
        for batch in parquet_file.iter_batches(columns=read_columns, batch_size=250_000):
            x_values = batch.column(batch.schema.get_field_index(x_column))
            y_values = batch.column(batch.schema.get_field_index(y_column))
            x_mask = pc.and_(
                pc.greater_equal(x_values, x_min),
                pc.less_equal(x_values, x_max),
            )
            y_mask = pc.and_(
                pc.greater_equal(y_values, y_min),
                pc.less_equal(y_values, y_max),
            )
            mask = pc.and_(x_mask, y_mask)
            total += int(batch.filter(mask).num_rows)
        return int(total)

    import pandas as pd

    frame = pd.read_csv(path) if path.suffix.lower() == ".csv" else pd.read_table(path)
    x_column, y_column = _raw_spatial_xy_column_names(frame.columns)
    mask = (
        (frame[x_column] >= x_min)
        & (frame[x_column] <= x_max)
        & (frame[y_column] >= y_min)
        & (frame[y_column] <= y_max)
    )
    return int(mask.sum())


def _duckdb_parquet_columns(connection: Any, path: Path) -> list[str]:
    escaped = str(path).replace("'", "''")
    rows = connection.execute(f"DESCRIBE SELECT * FROM read_parquet('{escaped}')").fetchall()
    return [str(row[0]) for row in rows]


def _duckdb_object_window_count(context: dict[str, Any], *, window: tuple[float, float, float, float]) -> int:
    connection = context["connection"]
    x_min, y_min, x_max, y_max = (float(value) for value in window)
    total = 0
    for table in context["object_tables"]:
        path = str(table["path"]).replace("'", "''")
        x_column = str(table["x_column"]).replace('"', '""')
        y_column = str(table["y_column"]).replace('"', '""')
        payload_columns = [
            f'"{str(column).replace(chr(34), chr(34) + chr(34))}"'
            for column in table["payload_columns"]
        ]
        selected_columns = ", ".join([f'"{x_column}"', f'"{y_column}"', *payload_columns])
        rows = connection.execute(
            f"""
            SELECT {selected_columns}
            FROM read_parquet('{path}')
            WHERE "{x_column}" >= ?
              AND "{x_column}" <= ?
              AND "{y_column}" >= ?
              AND "{y_column}" <= ?
            """,
            [x_min, x_max, y_min, y_max],
        ).fetchall()
        total += len(rows)
    return int(total)


def _optional_module_baseline_status(module_name: str, *, comparable: bool, note: str) -> dict[str, Any]:
    try:
        __import__(module_name)
        installed = True
    except ModuleNotFoundError:
        installed = False
    return {
        "status": "installed_not_comparable" if installed and not comparable else ("available" if installed else "missing"),
        "installed": installed,
        "comparable_in_this_harness": comparable,
        "notes": [note],
    }


def _raw_spatial_xy_column_names(columns: Iterable[Any]) -> tuple[str, str]:
    names = [str(column) for column in columns]
    lowered = {name.lower(): name for name in names}
    for x_name, y_name in (
        ("x", "y"),
        ("x_location", "y_location"),
        ("x_centroid", "y_centroid"),
        ("center_x", "center_y"),
    ):
        if x_name in lowered and y_name in lowered:
            return lowered[x_name], lowered[y_name]
    raise ValueError(f"could not infer x/y columns from {names}")


def _raw_point_in_polygon(x: float, y: float, points: Any) -> bool:
    inside = False
    j = len(points) - 1
    for i in range(len(points)):
        xi, yi = float(points[i][0]), float(points[i][1])
        xj, yj = float(points[j][0]), float(points[j][1])
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-300) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _finalize_spatial_methods(method_results: dict[str, Any]) -> dict[str, Any]:
    finalized: dict[str, Any] = {}
    for method_name, method in method_results.items():
        queries: dict[str, Any] = {}
        for query_name, query in method["queries"].items():
            counts = list(query.get("counts", []))
            item = {
                "latency_seconds": _latency_summary(list(query.get("latencies", []))),
                "selected_count": _count_summary(counts),
            }
            if query_name == "q4_spatial_to_matrix":
                item["matrix_nnz"] = _count_summary(list(query.get("matrix_nnz", [])))
            if query_name == "q5_spatial_to_image_patch":
                item["media_count"] = _count_summary(list(query.get("media_counts", [])))
            if query_name == "q6_transcript_object_in_window":
                statuses = list(query.get("status", []))
                item["status_counts"] = {status: statuses.count(status) for status in sorted(set(statuses))}
            queries[query_name] = item
        finalized[method_name] = {"notes": list(method["notes"]), "queries": queries}
    return finalized


def _count_summary(values: list[int]) -> dict[str, int | float | None]:
    if not values:
        return {"min": None, "median": None, "max": None}
    ordered = sorted(int(value) for value in values)
    return {"min": ordered[0], "median": statistics.median(ordered), "max": ordered[-1]}


def _id_agreement(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_ids = tuple(str(value) for value in left.get("ids", ()))
    right_ids = tuple(str(value) for value in right.get("ids", ()))
    return {
        "id_equal": set(left_ids) == set(right_ids),
        "count_equal": int(left.get("count", 0)) == int(right.get("count", 0)),
        "indexed_count": int(left.get("count", 0)),
        "no_index_count": int(right.get("count", 0)),
    }


def _summarize_spatial_agreements(agreements: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for query_name, items in agreements.items():
        if not items:
            result[query_name] = {"iterations": 0, "id_agreement_fraction": None, "count_agreement_fraction": None}
            continue
        id_values = [bool(item.get("id_equal", item.get("count_equal", False))) for item in items]
        count_values = [bool(item.get("count_equal", False)) for item in items]
        result[query_name] = {
            "iterations": len(items),
            "id_agreement_fraction": sum(id_values) / len(items),
            "count_agreement_fraction": sum(count_values) / len(items),
        }
    return result


def _benchmark_polygon(window: tuple[float, float, float, float]) -> list[tuple[float, float]]:
    x_min, y_min, x_max, y_max = window
    return [(x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max)]


def _nearest_cell_id(coords: Any, x: float, y: float) -> str:
    best_id = None
    best_distance = None
    for row in coords.itertuples(index=False):
        dx = float(row.x) - float(x)
        dy = float(row.y) - float(y)
        distance = dx * dx + dy * dy
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_id = str(row.cell_id)
    if best_id is None:
        raise ValueError("cannot choose source cell from empty spatial coordinates")
    return best_id


def _path_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return int(path.stat().st_size)
    return int(sum(child.stat().st_size for child in path.rglob("*") if child.is_file()))


def _limit_cell_selection(cells: Any, limit: int | None) -> Any:
    if limit is None or limit <= 0 or len(cells) <= limit:
        return cells
    return type(cells)(ids=tuple(cells.ids[:limit]), positions=tuple(cells.positions[:limit]))


def _spatial_benchmark_radius(dataset: Any) -> float:
    try:
        metadata = dataset.spatial.index_metadata()
    except Exception:
        return 50.0
    return max(1.0, float(metadata.get("cell_size") or 50.0))


def run_dataloader_simulation(
    manifest: dict[str, Any],
    *,
    root: Path,
    num_workers: int = 4,
    batches_per_worker: int = 50,
    batch_size: int = 64,
    seed: int = 1,
) -> dict[str, Any]:
    """Simulate shuffled multi-process DataLoader reads against CSR Zarr."""

    import zarr

    layout_by_id = {layout["layout_id"]: layout for layout in manifest.get("physical_layouts", [])}
    matrix_layout = layout_by_id.get("X_csr_zarr")
    if matrix_layout is None:
        raise ValueError("missing X_csr_zarr layout")

    matrix_path = root / matrix_layout["storage_refs"][0]
    matrix_group = zarr.open_group(str(matrix_path), mode="r")
    matrix_shape = tuple(matrix_group.attrs["shape"])

    start = perf_counter()
    worker_results: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=num_workers) as executor:
        futures = [
            executor.submit(
                _dataloader_worker,
                str(matrix_path),
                int(matrix_shape[0]),
                int(worker_id),
                int(batches_per_worker),
                int(batch_size),
                int(seed + worker_id),
            )
            for worker_id in range(num_workers)
        ]
        for future in as_completed(futures):
            worker_results.append(future.result())
    wall_seconds = perf_counter() - start

    all_latencies = [
        latency
        for result in worker_results
        for latency in result["batch_latencies_seconds"]
    ]
    total_batches = sum(int(result["batches"]) for result in worker_results)
    total_samples = sum(int(result["samples"]) for result in worker_results)
    total_nnz = sum(int(result["nnz"]) for result in worker_results)
    errors = [error for result in worker_results for error in result["errors"]]

    return {
        "dataset_id": manifest.get("dataset_id"),
        "backend": "multiprocessing_zarr_csr_simulator",
        "num_workers": num_workers,
        "batches_per_worker": batches_per_worker,
        "batch_size": batch_size,
        "matrix_shape": [int(matrix_shape[0]), int(matrix_shape[1])],
        "wall_seconds": wall_seconds,
        "total_batches": total_batches,
        "total_samples": total_samples,
        "total_nnz_read": total_nnz,
        "samples_per_second": None if wall_seconds == 0 else total_samples / wall_seconds,
        "batches_per_second": None if wall_seconds == 0 else total_batches / wall_seconds,
        "batch_latency_seconds": _latency_summary(all_latencies),
        "worker_summaries": worker_results,
        "errors": errors,
        "notes": [
            "PyTorch is not installed in the local environment; this is a multiprocessing shuffle simulator that exercises the same Zarr row-slice path.",
            "If this degrades at higher num_workers, training shards or TensorStore should replace direct Zarr slicing for training.",
        ],
    }


def _default_filter_column(obs: Any) -> str | None:
    for column in obs.columns:
        if column == "__bioframe_order":
            continue
        if len(obs[column].dropna()) > 0:
            return str(column)
    return None


def _dataloader_worker(
    matrix_path: str,
    n_rows: int,
    worker_id: int,
    batches: int,
    batch_size: int,
    seed: int,
) -> dict[str, Any]:
    rng = random.Random(seed)
    latencies: list[float] = []
    errors: list[str] = []
    total_nnz = 0
    for _ in range(batches):
        if n_rows <= batch_size:
            row_start = 0
            row_stop = n_rows
        else:
            row_start = rng.randrange(0, n_rows - batch_size)
            row_stop = row_start + batch_size
        start = perf_counter()
        try:
            batch = read_csr_zarr_cell_slice(Path(matrix_path), row_start, row_stop)
            total_nnz += int(batch.nnz)
        except Exception as exc:  # pragma: no cover - exercised by stress runs
            errors.append(f"{type(exc).__name__}: {exc}")
        latencies.append(perf_counter() - start)
    return {
        "worker_id": worker_id,
        "batches": batches,
        "samples": batches * batch_size,
        "nnz": total_nnz,
        "batch_latencies_seconds": latencies,
        "errors": errors,
    }


def parquet_point_lookup(path: Path, *, id_column: str, ids: list[str]) -> Any:
    """Point lookup using sorted Parquet row-group min/max pruning."""

    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    if not ids:
        return pa.table({})

    wanted = sorted(set(str(value) for value in ids))
    parquet_file = pq.ParquetFile(path)
    id_col_index = parquet_file.schema_arrow.get_field_index(id_column)
    if id_col_index < 0:
        raise ValueError(f"missing id column: {id_column}")

    selected_row_groups: list[int] = []
    for row_group_index in range(parquet_file.num_row_groups):
        row_group = parquet_file.metadata.row_group(row_group_index)
        stats = row_group.column(id_col_index).statistics
        if stats is None or stats.min is None or stats.max is None:
            selected_row_groups.append(row_group_index)
            continue
        min_value = _decode_stat(stats.min)
        max_value = _decode_stat(stats.max)
        if _range_intersects_values(min_value, max_value, wanted):
            selected_row_groups.append(row_group_index)

    if not selected_row_groups:
        return pa.table({})

    table = parquet_file.read_row_groups(selected_row_groups)
    mask = pc.is_in(table[id_column], value_set=pa.array(wanted))
    return table.filter(mask)


def sqlite_point_lookup(path: Path, *, id_column: str, ids: list[str]) -> list[tuple[Any, ...]]:
    if not ids:
        return []
    placeholders = ", ".join("?" for _ in ids)
    connection = sqlite3.connect(path)
    try:
        cursor = connection.execute(
            f'SELECT * FROM obs WHERE "{id_column}" IN ({placeholders})',
            [str(value) for value in ids],
        )
        return cursor.fetchall()
    finally:
        connection.close()


def _sample_entity_ids(values: list[str], size: int, rng: random.Random) -> list[str]:
    if not values:
        return []
    if len(values) <= size:
        return values
    return rng.sample(values, size)


def _decode_stat(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _range_intersects_values(min_value: str, max_value: str, values: list[str]) -> bool:
    return any(min_value <= value <= max_value for value in values)


def _latency_summary(values: list[float]) -> dict[str, float | None]:
    sorted_values = sorted(values)
    if not sorted_values:
        return {
            "min": None,
            "p50": None,
            "p95": None,
            "max": None,
        }
    return {
        "min": sorted_values[0],
        "p50": statistics.median(sorted_values),
        "p95": _percentile(sorted_values, 0.95),
        "max": sorted_values[-1],
    }


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, int(round((len(sorted_values) - 1) * fraction))))
    return sorted_values[index]


def storage_amplification_report(manifest: dict[str, Any], *, root: Path) -> dict[str, Any]:
    """Compute source and layout sizes from a materialized manifest."""

    source_refs = _source_refs(manifest)
    source_sizes = [_ref_size(ref, root=root) for ref in source_refs]
    layout_sizes: list[dict[str, Any]] = []
    for layout in manifest.get("physical_layouts", []):
        refs = [str(ref) for ref in layout.get("storage_refs", [])]
        if layout.get("layout_type") == "training_shards":
            refs = [_training_shard_storage_root(ref) for ref in refs]
        sizes = [_ref_size(ref, root=root) for ref in refs]
        is_foreign_archive = layout.get("layout_type") == "foreign_archive"
        local_sizes = [
            item["size_bytes"]
            for item in sizes
            if item["size_bytes"] is not None and not is_foreign_archive and "::" not in item["ref"]
        ]
        layout_sizes.append(
            {
                "layout_id": layout.get("layout_id"),
                "layout_type": layout.get("layout_type"),
                "profile": layout.get("profile", "minimal"),
                "derived": bool(layout.get("derived", False)),
                "counted_as_materialized_layout": not is_foreign_archive,
                "storage_refs": sizes,
                "total_local_size_bytes": sum(local_sizes),
            }
        )

    source_total = sum(item["size_bytes"] or 0 for item in source_sizes)
    local_layout_total = sum(item["total_local_size_bytes"] for item in layout_sizes)
    amplification = None if source_total == 0 else local_layout_total / source_total
    by_profile = _storage_group_summary(layout_sizes, source_total=source_total, key="profile")
    by_layout_type = _storage_group_summary(layout_sizes, source_total=source_total, key="layout_type")
    return {
        "dataset_id": manifest.get("dataset_id"),
        "source_refs": source_sizes,
        "source_total_size_bytes": source_total,
        "local_layout_total_size_bytes": local_layout_total,
        "storage_amplification": amplification,
        "analysis_storage_amplification": amplification,
        "by_profile": by_profile,
        "by_layout_type": by_layout_type,
        "layouts": layout_sizes,
    }


def _storage_group_summary(
    layout_sizes: list[dict[str, Any]],
    *,
    source_total: int,
    key: str,
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for layout in layout_sizes:
        group = str(layout.get(key) or "unknown")
        entry = grouped.setdefault(
            group,
            {
                "local_layout_total_size_bytes": 0,
                "storage_amplification": None,
                "layout_count": 0,
                "layout_ids": [],
            },
        )
        entry["local_layout_total_size_bytes"] += int(layout.get("total_local_size_bytes") or 0)
        entry["layout_count"] += 1
        entry["layout_ids"].append(layout.get("layout_id"))
    for entry in grouped.values():
        entry["storage_amplification"] = (
            None
            if source_total == 0
            else entry["local_layout_total_size_bytes"] / source_total
        )
    return grouped


def _training_shard_storage_root(ref: str) -> str:
    if "::" in ref:
        return ref
    path = Path(ref)
    if path.name == "manifest.json" and path.parent.name:
        return str(path.parent)
    return ref


def _source_refs(manifest: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    for operation in manifest.get("provenance", []):
        source_ref = operation.get("source_ref")
        if source_ref is not None:
            refs.append(str(source_ref))
    return sorted(set(refs))


def _ref_size(ref: str, *, root: Path) -> dict[str, Any]:
    path_text = ref.split("::", 1)[0]
    path = Path(path_text)
    candidates = [path]
    if not path.is_absolute():
        candidates.append(root / path)
        candidates.append(root.parent / path)
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return {"ref": ref, "resolved_path": str(candidate), "size_bytes": candidate.stat().st_size}
        if candidate.exists() and candidate.is_dir():
            return {
                "ref": ref,
                "resolved_path": str(candidate),
                "size_bytes": _dir_size(candidate),
            }
    return {"ref": ref, "resolved_path": None, "size_bytes": None}


def _dir_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
