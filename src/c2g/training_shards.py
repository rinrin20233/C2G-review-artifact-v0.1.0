"""RNA-only training shard prototype.

The hot path is a struct-of-arrays layout:

```
shard_000000/
  offsets.i64
  gene_ids.i32
  values.f32
```

Shards are sample pools, not pre-baked batches. Epoch-level randomization should
be implemented by shard order plus shard-local sample permutations.
"""

from __future__ import annotations

import json
import hashlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
import random
import shutil
import statistics
from time import perf_counter
from typing import Any


@dataclass(frozen=True)
class TrainingShardWriteResult:
    output_dir: Path
    manifest_path: Path
    n_samples: int
    n_features: int
    n_shards: int
    nnz: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_dir": str(self.output_dir),
            "manifest_path": str(self.manifest_path),
            "n_samples": self.n_samples,
            "n_features": self.n_features,
            "n_shards": self.n_shards,
            "nnz": self.nnz,
        }


def write_rna_training_shards(
    analysis_manifest: dict[str, Any],
    *,
    analysis_root: Path,
    output_dir: Path,
    shard_size: int = 8192,
    length_binning: bool = False,
    n_length_bins: int = 8,
    preload_nnz_limit: int = 100_000_000,
    metadata_columns: tuple[str, ...] = (),
    split_columns: tuple[str, ...] = (),
    val_fraction: float = 0.0,
    test_fraction: float = 0.0,
    split_seed: int = 1,
) -> TrainingShardWriteResult:
    """Write RNA sparse token training shards from `X_csr_zarr`."""

    import numpy as np
    import zarr

    layout = _layout_by_id(analysis_manifest, "X_csr_zarr")
    matrix_path = analysis_root / layout["storage_refs"][0]
    group = zarr.open_group(str(matrix_path), mode="r")
    n_samples, n_features = [int(value) for value in group.attrs["shape"]]
    indptr = group["indptr"][:]
    nnz_per_sample = np.diff(indptr)
    preloaded_indices = None
    preloaded_data = None
    matrix_nnz = int(group.attrs.get("nnz", 0))
    if length_binning and matrix_nnz <= int(preload_nnz_limit):
        preloaded_indices = np.asarray(group["indices"][:], dtype=np.int32)
        preloaded_data = np.asarray(group["data"][:], dtype=np.float32)
    effective_length_binning = bool(length_binning)
    planner_name = "source_contiguous_v1"
    if effective_length_binning:
        planner_name = "length_binned_v1" if preloaded_indices is not None else "length_binned_external_v1"
    sidecar_columns = tuple(dict.fromkeys(tuple(metadata_columns) + tuple(split_columns)))
    if not sidecar_columns and (val_fraction > 0 or test_fraction > 0):
        sidecar_columns = ("obs_id",)
    metadata_table = _read_ordered_obs_metadata(
        analysis_manifest,
        analysis_root=analysis_root,
        columns=sidecar_columns,
    )
    split_assignments, split_policy = _build_split_assignments(
        metadata_table,
        n_samples=n_samples,
        split_columns=split_columns,
        val_fraction=val_fraction,
        test_fraction=test_fraction,
        seed=split_seed,
    )
    if effective_length_binning and preloaded_indices is None:
        row_groups = _planned_segment_binned_row_groups(
            n_samples,
            shard_size=shard_size,
            nnz_per_sample=nnz_per_sample,
            n_length_bins=n_length_bins,
        )
    else:
        row_groups = _planned_row_groups(
            n_samples,
            shard_size=shard_size,
            nnz_per_sample=nnz_per_sample,
            length_binning=effective_length_binning,
            n_length_bins=n_length_bins,
        )

    _clear_existing_training_shards(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    shard_records: list[dict[str, Any]] = []
    total_nnz = 0
    shard_id = 0
    for row_indices in row_groups:
        if not effective_length_binning and row_indices:
            row_start = int(row_indices[0])
            row_stop = int(row_indices[-1] + 1)
            global_indptr = indptr[row_start : row_stop + 1]
            data_start = int(global_indptr[0])
            data_stop = int(global_indptr[-1])
            offsets = np.asarray(global_indptr - data_start, dtype=np.int64)
            gene_ids = np.asarray(group["indices"][data_start:data_stop], dtype=np.int32)
            values = np.asarray(group["data"][data_start:data_stop], dtype=np.float32)
        else:
            if preloaded_indices is None or preloaded_data is None:
                offsets, gene_ids, values = _read_external_row_group(group, indptr, row_indices, np=np)
            else:
                offsets_list = [0]
                gene_chunks: list[Any] = []
                value_chunks: list[Any] = []
                for row_index in row_indices:
                    data_start = int(indptr[row_index])
                    data_stop = int(indptr[row_index + 1])
                    gene_chunks.append(preloaded_indices[data_start:data_stop])
                    value_chunks.append(preloaded_data[data_start:data_stop])
                    offsets_list.append(offsets_list[-1] + data_stop - data_start)
                offsets = np.asarray(offsets_list, dtype=np.int64)
                gene_ids = np.concatenate(gene_chunks) if gene_chunks else np.asarray([], dtype=np.int32)
                values = np.concatenate(value_chunks) if value_chunks else np.asarray([], dtype=np.float32)

        shard_dir = output_dir / f"shard_{shard_id:06d}"
        shard_dir.mkdir(parents=True, exist_ok=True)
        offsets.tofile(shard_dir / "offsets.i64")
        gene_ids.tofile(shard_dir / "gene_ids.i32")
        values.tofile(shard_dir / "values.f32")
        row_indices_array = np.asarray(row_indices, dtype=np.int64)
        row_indices_array.tofile(shard_dir / "sample_indices.i64")
        files = {
            "offsets": "offsets.i64",
            "gene_ids": "gene_ids.i32",
            "values": "values.f32",
            "sample_indices": "sample_indices.i64",
        }
        if metadata_table is not None:
            metadata_path = shard_dir / "sample_metadata.parquet"
            shard_metadata = metadata_table.iloc[row_indices_array].copy()
            shard_metadata["split"] = [split_assignments[int(row_index)] for row_index in row_indices_array]
            shard_metadata.to_parquet(metadata_path, index=False)
            files["sample_metadata"] = metadata_path.name
        local_nnz = nnz_per_sample[row_indices_array] if row_indices_array.size else np.asarray([], dtype=np.int64)
        record = {
            "shard_id": shard_id,
            "path": shard_dir.name,
            "sample_start": int(row_indices_array.min()) if row_indices_array.size else 0,
            "sample_stop": int(row_indices_array.max() + 1) if row_indices_array.size else 0,
            "sample_order": (
                "length_binned_preloaded"
                if effective_length_binning and preloaded_indices is not None
                else "length_binned_external"
                if effective_length_binning
                else "source_contiguous"
            ),
            "n_samples": int(row_indices_array.size),
            "nnz": int(values.size),
            "nnz_min": int(local_nnz.min()) if local_nnz.size else 0,
            "nnz_p50": float(np.percentile(local_nnz, 50)) if local_nnz.size else 0.0,
            "nnz_p95": float(np.percentile(local_nnz, 95)) if local_nnz.size else 0.0,
            "nnz_max": int(local_nnz.max()) if local_nnz.size else 0,
            "files": files,
        }
        shard_records.append(record)
        total_nnz += int(values.size)
        shard_id += 1

    manifest = {
        "training_shard_version": "rna_sparse_tokens_v1",
        "source_dataset_id": analysis_manifest.get("dataset_id"),
        "source_layout_id": "X_csr_zarr",
        "layout": "struct_of_arrays",
        "sample_unit": "cell",
        "feature_unit": "gene",
        "metadata_columns": list(metadata_columns),
        "split_policy": split_policy,
        "dtype": {
            "offsets": "int64",
            "gene_ids": "int32",
            "values": "float32",
        },
        "alignment": {
            "record_layout": "ragged_offsets",
            "padding_policy": "none",
        },
        "shuffle_policy": {
            "shard_is_not_batch": True,
            "recommended": (
                "shuffle shard order, rotate through a bounded shard window, "
                "then shuffle samples within bounded row windows"
            ),
        },
        "n_samples": n_samples,
        "n_features": n_features,
        "shard_size": shard_size,
        "planner": {
            "name": planner_name,
            "requested_length_binning": bool(length_binning),
            "length_binning": bool(effective_length_binning),
            "n_length_bins": int(n_length_bins) if effective_length_binning else None,
            "external_segment_size": (
                int(max(1, shard_size // max(1, int(n_length_bins))))
                if effective_length_binning and preloaded_indices is None
                else None
            ),
            "preload_nnz_limit": int(preload_nnz_limit) if length_binning else None,
            "preloaded_matrix_arrays": bool(preloaded_indices is not None),
            "fallback_reason": None,
            "goal": "bound within-shard nnz variance while preserving shard-level shuffle",
        },
        "n_shards": len(shard_records),
        "nnz": total_nnz,
        "shards": shard_records,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return TrainingShardWriteResult(
        output_dir=output_dir,
        manifest_path=manifest_path,
        n_samples=n_samples,
        n_features=n_features,
        n_shards=len(shard_records),
        nnz=total_nnz,
    )


def audit_training_shards(shard_manifest_path: Path) -> dict[str, Any]:
    """Report shard balance and nnz long-tail risk."""

    manifest = json.loads(shard_manifest_path.read_text(encoding="utf-8"))
    shards = list(manifest.get("shards", []))
    n_samples = [int(shard.get("n_samples", 0)) for shard in shards]
    nnz = [int(shard.get("nnz", 0)) for shard in shards]
    nnz_p95 = [float(shard.get("nnz_p95", 0.0)) for shard in shards]
    nnz_max = [float(shard.get("nnz_max", 0.0)) for shard in shards]
    density_ratios = [
        (max_value / p95_value)
        for max_value, p95_value in zip(nnz_max, nnz_p95)
        if p95_value > 0
    ]
    metadata_balance = _metadata_balance_report(shard_manifest_path.parent, shards)
    split_audit = _split_audit_report(
        shard_manifest_path.parent,
        shards,
        manifest.get("split_policy", {}),
    )
    return {
        "source_dataset_id": manifest.get("source_dataset_id"),
        "training_shard_version": manifest.get("training_shard_version"),
        "planner": manifest.get("planner", {}),
        "n_shards": len(shards),
        "n_samples": sum(n_samples),
        "nnz": sum(nnz),
        "samples_per_shard": _numeric_summary(n_samples),
        "nnz_per_shard": _numeric_summary(nnz),
        "shard_max_to_p95_nnz_ratio": _numeric_summary(density_ratios),
        "metadata_balance": metadata_balance,
        "split_audit": split_audit,
        "risk_flags": _shard_risk_flags(n_samples, nnz, density_ratios, metadata_balance, split_audit),
    }


def _clear_existing_training_shards(output_dir: Path) -> None:
    if not output_dir.exists():
        return
    for child in output_dir.iterdir():
        if child.is_dir() and child.name.startswith("shard_"):
            shutil.rmtree(child)
        elif child.is_file() and child.name == "manifest.json":
            child.unlink()


def benchmark_training_shards(
    shard_manifest_path: Path,
    *,
    num_workers: int = 4,
    batches_per_worker: int = 200,
    batch_size: int = 64,
    shuffle_window_shards: int = 4,
    sampling_mode: str = "span",
    local_window_size: int | None = None,
    seed: int = 1,
    target_samples_per_second: float = 50_000.0,
    baseline_samples_per_second: float | None = None,
    include_worker_summaries: bool = False,
) -> dict[str, Any]:
    """Benchmark input-pipeline reads from training shards, not full model training."""

    manifest = json.loads(shard_manifest_path.read_text(encoding="utf-8"))
    root = shard_manifest_path.parent
    start = perf_counter()
    worker_results: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=num_workers) as executor:
        futures = [
            executor.submit(
                _shard_worker,
                str(root),
                manifest,
                worker_id,
                batches_per_worker,
                batch_size,
                shuffle_window_shards,
                sampling_mode,
                local_window_size,
                seed + worker_id,
            )
            for worker_id in range(num_workers)
        ]
        for future in as_completed(futures):
            worker_results.append(future.result())
    wall_seconds = perf_counter() - start

    latencies = [
        latency
        for result in worker_results
        for latency in result["batch_latencies_seconds"]
    ]
    total_batches = sum(int(result["batches"]) for result in worker_results)
    total_samples = sum(int(result["samples"]) for result in worker_results)
    total_nnz = sum(int(result["nnz"]) for result in worker_results)
    total_span_nnz = sum(int(result["span_nnz"]) for result in worker_results)
    errors = [error for result in worker_results for error in result["errors"]]
    unique_shards = sorted(
        {
            shard_id
            for result in worker_results
            for shard_id in result["unique_shards"]
        }
    )

    samples_per_second = None if wall_seconds == 0 else total_samples / wall_seconds
    result = {
        "dataset_id": manifest.get("source_dataset_id"),
        "backend": "multiprocessing_training_shard_simulator",
        "benchmark_scope": (
            "input_pipeline_shard_read_and_ragged_batch_assembly_only; "
            "excludes model forward/backward, optimizer, GPU transfer, and pinned memory"
        ),
        "num_workers": num_workers,
        "batches_per_worker": batches_per_worker,
        "batch_size": batch_size,
        "shuffle_window_shards": shuffle_window_shards,
        "sampling_mode": sampling_mode,
        "local_window_size": local_window_size or batch_size,
        "wall_seconds": wall_seconds,
        "total_batches": total_batches,
        "total_samples": total_samples,
        "total_nnz_read": total_nnz,
        "total_span_nnz_read": total_span_nnz,
        "span_to_payload_ratio": None if total_nnz == 0 else total_span_nnz / total_nnz,
        "unique_shards_seen": unique_shards,
        "unique_shards_seen_count": len(unique_shards),
        "samples_per_second": samples_per_second,
        "target_samples_per_second": target_samples_per_second,
        "meets_target_samples_per_second": (
            False if samples_per_second is None else samples_per_second >= target_samples_per_second
        ),
        "baseline_samples_per_second": baseline_samples_per_second,
        "speedup_vs_baseline": (
            None
            if samples_per_second is None
            or baseline_samples_per_second is None
            or baseline_samples_per_second == 0
            else samples_per_second / baseline_samples_per_second
        ),
        "batches_per_second": None if wall_seconds == 0 else total_batches / wall_seconds,
        "batch_latency_seconds": _latency_summary(latencies),
        "worker_summary_count": len(worker_results),
        "errors": errors,
        "notes": [
            "Prototype does not yet allocate pinned memory; it measures input shard read and ragged batch assembly pressure.",
            "This benchmark should not be reported as end-to-end model training speed.",
            "Shard is a sample pool, not a batch; span sampling bounds physical read amplification while shard/window shuffle preserves coarse randomness.",
        ],
    }
    if include_worker_summaries:
        result["worker_summaries"] = worker_results
    return result


def _shard_worker(
    root: str,
    manifest: dict[str, Any],
    worker_id: int,
    batches: int,
    batch_size: int,
    shuffle_window_shards: int,
    sampling_mode: str,
    local_window_size: int | None,
    seed: int,
) -> dict[str, Any]:
    import numpy as np

    rng = random.Random(seed)
    shards = list(manifest["shards"])
    rng.shuffle(shards)
    window_size = max(1, min(int(shuffle_window_shards), len(shards)))
    latencies: list[float] = []
    errors: list[str] = []
    total_nnz = 0
    total_span_nnz = 0
    unique_shards: set[int] = set()
    loaded: dict[int, tuple[Any, Any, Any, dict[str, Any], dict[str, Any]]] = {}
    local_window_size = max(batch_size, int(local_window_size or batch_size))

    for batch_index in range(batches):
        start = perf_counter()
        try:
            window_start = ((batch_index // max(1, window_size)) * window_size) % len(shards)
            shard_window = [shards[(window_start + offset) % len(shards)] for offset in range(window_size)]
            if sampling_mode == "span":
                shard_record = shard_window[batch_index % len(shard_window)]
            else:
                shard_record = rng.choice(shard_window)
            shard_id = int(shard_record["shard_id"])
            unique_shards.add(shard_id)
            if shard_id not in loaded:
                shard_dir = Path(root) / shard_record["path"]
                offsets = np.memmap(shard_dir / "offsets.i64", dtype=np.int64, mode="r")
                gene_ids = np.memmap(shard_dir / "gene_ids.i32", dtype=np.int32, mode="r")
                values = np.memmap(shard_dir / "values.f32", dtype=np.float32, mode="r")
                loaded[shard_id] = (
                    offsets,
                    gene_ids,
                    values,
                    shard_record,
                    {"window_order": [], "window_position": 0},
                )
                if len(loaded) > window_size:
                    oldest = next(iter(loaded))
                    del loaded[oldest]

            offsets, gene_ids, values, record, state = loaded[shard_id]
            n_samples = int(record["n_samples"])
            if n_samples <= batch_size:
                local_ids = list(range(n_samples))
            elif sampling_mode == "span":
                window_order = state["window_order"]
                window_position = int(state["window_position"])
                if window_position >= len(window_order):
                    window_order = list(range(0, n_samples, local_window_size))
                    rng.shuffle(window_order)
                    state["window_order"] = window_order
                    window_position = 0
                base = int(window_order[window_position])
                state["window_position"] = window_position + 1
                candidate_stop = min(n_samples, base + local_window_size)
                candidate_count = candidate_stop - base
                if candidate_count <= batch_size:
                    local_ids = list(range(base, candidate_stop))
                else:
                    local_ids = rng.sample(range(base, candidate_stop), batch_size)
            else:
                local_ids = rng.sample(range(n_samples), batch_size)
            # Sort by offset to coalesce physical reads, then expose the same set of
            # shuffled samples to a later collator/permutation stage.
            local_ids.sort(key=lambda idx: int(offsets[idx]))
            ranges = [(int(offsets[idx]), int(offsets[idx + 1])) for idx in local_ids]
            if ranges:
                span_start = min(start for start, _ in ranges)
                span_stop = max(stop for _, stop in ranges)
                payload_nnz = sum(stop - start for start, stop in ranges)
                span_nnz = span_stop - span_start
                # Force a real memory read/copy from the contiguous span.
                batch_gene_ids = np.asarray(gene_ids[span_start:span_stop])
                batch_values = np.asarray(values[span_start:span_stop])
                total_nnz += int(payload_nnz + batch_gene_ids.size * 0)
                total_span_nnz += int(span_nnz + batch_values.size * 0)
        except Exception as exc:  # pragma: no cover - stress path
            errors.append(f"{type(exc).__name__}: {exc}")
        latencies.append(perf_counter() - start)

    return {
        "worker_id": worker_id,
        "batches": batches,
        "samples": batches * batch_size,
        "nnz": total_nnz,
        "span_nnz": total_span_nnz,
        "unique_shards": sorted(unique_shards),
        "batch_latencies_seconds": latencies,
        "errors": errors,
    }


def _layout_by_id(manifest: dict[str, Any], layout_id: str) -> dict[str, Any]:
    for layout in manifest.get("physical_layouts", []):
        if layout.get("layout_id") == layout_id:
            return layout
    raise ValueError(f"missing layout: {layout_id}")


def _planned_row_groups(
    n_samples: int,
    *,
    shard_size: int,
    nnz_per_sample: Any,
    length_binning: bool,
    n_length_bins: int,
) -> list[list[int]]:
    if not length_binning:
        return [
            list(range(row_start, min(n_samples, row_start + shard_size)))
            for row_start in range(0, n_samples, shard_size)
        ]
    import numpy as np

    order = np.argsort(nnz_per_sample, kind="mergesort")
    bins = np.array_split(order, max(1, int(n_length_bins)))
    groups: list[list[int]] = []
    leftovers: list[int] = []
    for bin_indices in bins:
        for start in range(0, len(bin_indices), shard_size):
            chunk = [int(value) for value in bin_indices[start : start + shard_size]]
            if len(chunk) == shard_size:
                groups.append(chunk)
            else:
                leftovers.extend(chunk)
    for start in range(0, len(leftovers), shard_size):
        groups.append(leftovers[start : start + shard_size])
    return groups


def _planned_segment_binned_row_groups(
    n_samples: int,
    *,
    shard_size: int,
    nnz_per_sample: Any,
    n_length_bins: int,
) -> list[list[int]]:
    """Balance shard nnz using contiguous source segments, not per-row random reads."""

    import math
    import numpy as np

    effective_shard_size = max(1, int(shard_size))
    segment_size = max(1, effective_shard_size // max(1, int(n_length_bins)))
    segments: list[dict[str, Any]] = []
    for start in range(0, n_samples, segment_size):
        stop = min(n_samples, start + segment_size)
        segments.append(
            {
                "start": start,
                "stop": stop,
                "n_samples": stop - start,
                "nnz": int(np.asarray(nnz_per_sample[start:stop], dtype=np.int64).sum()),
            }
        )

    n_shards = max(1, math.ceil(n_samples / effective_shard_size))
    shard_bins: list[dict[str, Any]] = [
        {"segments": [], "n_samples": 0, "nnz": 0}
        for _ in range(n_shards)
    ]
    for segment in sorted(segments, key=lambda item: (-int(item["nnz"]), int(item["start"]))):
        eligible = [
            shard
            for shard in shard_bins
            if int(shard["n_samples"]) + int(segment["n_samples"]) <= effective_shard_size
        ]
        if not eligible:
            eligible = shard_bins
        target = min(eligible, key=lambda item: (int(item["nnz"]), int(item["n_samples"])))
        target["segments"].append(segment)
        target["n_samples"] = int(target["n_samples"]) + int(segment["n_samples"])
        target["nnz"] = int(target["nnz"]) + int(segment["nnz"])

    groups: list[list[int]] = []
    for shard in shard_bins:
        rows: list[int] = []
        for segment in sorted(shard["segments"], key=lambda item: int(item["start"])):
            rows.extend(range(int(segment["start"]), int(segment["stop"])))
        if rows:
            groups.append(rows)
    return groups


def _read_external_row_group(group: Any, indptr: Any, row_indices: list[int], *, np: Any) -> tuple[Any, Any, Any]:
    if not row_indices:
        return (
            np.asarray([0], dtype=np.int64),
            np.asarray([], dtype=np.int32),
            np.asarray([], dtype=np.float32),
        )
    sorted_rows = sorted(int(row_index) for row_index in row_indices)
    offsets_list = [0]
    gene_chunks: list[Any] = []
    value_chunks: list[Any] = []
    run_start = sorted_rows[0]
    previous = run_start
    for row_index in sorted_rows[1:] + [None]:
        if row_index is not None and row_index == previous + 1:
            previous = row_index
            continue
        run_stop = previous + 1
        run_indptr = indptr[run_start : run_stop + 1]
        data_start = int(run_indptr[0])
        data_stop = int(run_indptr[-1])
        if data_stop > data_start:
            gene_chunks.append(np.asarray(group["indices"][data_start:data_stop], dtype=np.int32))
            value_chunks.append(np.asarray(group["data"][data_start:data_stop], dtype=np.float32))
        run_offsets = np.asarray(run_indptr[1:] - data_start + offsets_list[-1], dtype=np.int64)
        offsets_list.extend(int(value) for value in run_offsets)
        if row_index is not None:
            run_start = row_index
            previous = row_index
    offsets = np.asarray(offsets_list, dtype=np.int64)
    gene_ids = np.concatenate(gene_chunks) if gene_chunks else np.asarray([], dtype=np.int32)
    values = np.concatenate(value_chunks) if value_chunks else np.asarray([], dtype=np.float32)
    return offsets, gene_ids, values


def _read_ordered_obs_metadata(
    analysis_manifest: dict[str, Any],
    *,
    analysis_root: Path,
    columns: tuple[str, ...],
) -> Any | None:
    if not columns:
        return None
    import pandas as pd

    layout = _layout_by_id(analysis_manifest, "obs_wide_parquet")
    table = pd.read_parquet(analysis_root / layout["storage_refs"][0])
    if "__c2g_order" not in table.columns:
        table.insert(1, "__c2g_order", range(len(table)))
    requested = list(dict.fromkeys(["obs_id", "__c2g_order"] + [column for column in columns if column in table.columns]))
    missing = [column for column in columns if column not in table.columns]
    if missing:
        raise ValueError(f"metadata columns not found in obs_wide: {missing}")
    return table[requested].sort_values("__c2g_order", kind="mergesort").reset_index(drop=True)


def _build_split_assignments(
    metadata_table: Any | None,
    *,
    n_samples: int,
    split_columns: tuple[str, ...],
    val_fraction: float,
    test_fraction: float,
    seed: int,
) -> tuple[list[str], dict[str, Any]]:
    if val_fraction < 0 or test_fraction < 0 or val_fraction + test_fraction >= 1:
        raise ValueError("split fractions must be non-negative and sum to less than 1")
    if val_fraction == 0 and test_fraction == 0:
        return ["train"] * n_samples, {
            "name": "single_train_split",
            "split_columns": list(split_columns),
            "fractions": {"train": 1.0, "val": 0.0, "test": 0.0},
            "leakage_unit": "none",
            "seed": int(seed),
        }
    if metadata_table is None:
        raise ValueError("split fractions require obs metadata; include split columns or obs_id")

    import pandas as pd

    table = metadata_table.reset_index(drop=True)
    if split_columns:
        missing = [column for column in split_columns if column not in table.columns]
        if missing:
            raise ValueError(f"split columns not found in obs metadata: {missing}")
        group_values = table[list(split_columns)].astype(str).agg("\x1f".join, axis=1)
        leakage_unit = ",".join(split_columns)
    else:
        group_values = table["obs_id"].astype(str)
        leakage_unit = "obs_id"
    group_table = pd.DataFrame({"group": group_values})
    group_sizes = group_table["group"].value_counts(dropna=False).to_dict()
    groups = sorted(group_sizes, key=lambda value: _stable_group_score(str(value), seed))
    target = {
        "test": int(round(n_samples * test_fraction)),
        "val": int(round(n_samples * val_fraction)),
    }
    split_by_group: dict[str, str] = {}
    counts = {"train": 0, "val": 0, "test": 0}
    for group in groups:
        size = int(group_sizes[group])
        if counts["test"] < target["test"]:
            split = "test"
        elif counts["val"] < target["val"]:
            split = "val"
        else:
            split = "train"
        split_by_group[str(group)] = split
        counts[split] += size
    assignments = [split_by_group[str(group)] for group in group_values]
    return assignments, {
        "name": "group_hash_split_v1" if split_columns else "sample_hash_split_v1",
        "split_columns": list(split_columns),
        "fractions": {
            "train": 1.0 - float(val_fraction) - float(test_fraction),
            "val": float(val_fraction),
            "test": float(test_fraction),
        },
        "actual_counts": counts,
        "leakage_unit": leakage_unit,
        "seed": int(seed),
    }


def _stable_group_score(value: str, seed: int) -> int:
    digest = hashlib.sha256(f"{seed}:{value}".encode("utf-8")).hexdigest()
    return int(digest[:16], 16)


def _metadata_balance_report(root: Path, shards: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        import pandas as pd
    except ModuleNotFoundError:
        return {}

    frames = []
    for shard in shards:
        metadata_file = shard.get("files", {}).get("sample_metadata")
        if not metadata_file:
            continue
        frame = pd.read_parquet(root / str(shard["path"]) / str(metadata_file))
        frame["__shard_id"] = int(shard["shard_id"])
        frames.append(frame)
    if not frames:
        return {}

    table = pd.concat(frames, ignore_index=True)
    report: dict[str, Any] = {}
    for column in table.columns:
        if column in {"obs_id", "__c2g_order", "__shard_id"}:
            continue
        global_counts = table[column].astype(str).value_counts(dropna=False)
        shard_max_fractions: list[float] = []
        for _, shard_frame in table.groupby("__shard_id"):
            fractions = shard_frame[column].astype(str).value_counts(dropna=False, normalize=True)
            if len(fractions):
                shard_max_fractions.append(float(fractions.max()))
        report[str(column)] = {
            "n_categories": int(len(global_counts)),
            "global_top": {
                str(index): int(value)
                for index, value in global_counts.head(8).items()
            },
            "shard_max_category_fraction": _numeric_summary(shard_max_fractions),
        }
    return report


def _split_audit_report(root: Path, shards: list[dict[str, Any]], split_policy: dict[str, Any]) -> dict[str, Any]:
    try:
        import pandas as pd
    except ModuleNotFoundError:
        return {}
    frames = []
    for shard in shards:
        metadata_file = shard.get("files", {}).get("sample_metadata")
        if not metadata_file:
            continue
        frame = pd.read_parquet(root / str(shard["path"]) / str(metadata_file))
        frames.append(frame)
    if not frames:
        return {"split_counts": {}, "leakage_violations": [], "policy": split_policy}
    table = pd.concat(frames, ignore_index=True)
    if "split" not in table.columns:
        return {"split_counts": {}, "leakage_violations": ["missing_split_column"], "policy": split_policy}
    split_counts = {
        str(index): int(value)
        for index, value in table["split"].astype(str).value_counts(dropna=False).items()
    }
    split_columns = [str(column) for column in split_policy.get("split_columns", [])]
    leakage_violations: list[str] = []
    if split_columns:
        missing = [column for column in split_columns if column not in table.columns]
        if missing:
            leakage_violations.extend(f"missing_split_column:{column}" for column in missing)
        else:
            grouped = table[split_columns + ["split"]].astype(str)
            grouped["__group"] = grouped[split_columns].agg("\x1f".join, axis=1)
            for group, group_frame in grouped.groupby("__group"):
                splits = sorted(set(group_frame["split"]))
                if len(splits) > 1:
                    leakage_violations.append(f"{group}:{','.join(splits)}")
                    if len(leakage_violations) >= 20:
                        break
    return {
        "split_counts": split_counts,
        "leakage_violations": leakage_violations,
        "policy": split_policy,
    }


def _numeric_summary(values: list[int] | list[float]) -> dict[str, float]:
    if not values:
        return {"min": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    sorted_values = sorted(float(value) for value in values)
    return {
        "min": sorted_values[0],
        "p50": statistics.median(sorted_values),
        "p95": _percentile(sorted_values, 0.95),
        "max": sorted_values[-1],
    }


def _shard_risk_flags(
    n_samples: list[int],
    nnz: list[int],
    density_ratios: list[float],
    metadata_balance: dict[str, Any] | None = None,
    split_audit: dict[str, Any] | None = None,
) -> list[str]:
    flags: list[str] = []
    if density_ratios and max(density_ratios) > 10:
        flags.append("high_within_shard_nnz_tail")
    if _outlier_fraction_below(n_samples, max(n_samples) * 0.5 if n_samples else 0.0) > 0.05:
        flags.append("uneven_sample_counts")
    nnz_reference = _percentile(sorted(float(value) for value in nnz), 0.95) if nnz else 0.0
    if nnz_reference and nnz and max(float(value) for value in nnz) > nnz_reference * 2.0:
        flags.append("uneven_shard_payloads")
    for column, report in (metadata_balance or {}).items():
        if column == "split":
            continue
        max_fraction = report.get("shard_max_category_fraction", {}).get("max", 0.0)
        if float(max_fraction) > 0.8:
            flags.append(f"metadata_imbalance:{column}")
    if split_audit and split_audit.get("leakage_violations"):
        flags.append("split_leakage")
    return flags


def _outlier_fraction_below(values: list[int] | list[float], threshold: float) -> float:
    if not values:
        return 0.0
    count = sum(1 for value in values if float(value) < float(threshold))
    return count / len(values)


def _latency_summary(values: list[float]) -> dict[str, float]:
    sorted_values = sorted(values)
    if not sorted_values:
        return {"min": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "min": sorted_values[0],
        "p50": statistics.median(sorted_values),
        "p95": _percentile(sorted_values, 0.95),
        "max": sorted_values[-1],
    }


def _percentile(sorted_values: list[float], fraction: float) -> float:
    index = min(len(sorted_values) - 1, max(0, int(round((len(sorted_values) - 1) * fraction))))
    return sorted_values[index]
