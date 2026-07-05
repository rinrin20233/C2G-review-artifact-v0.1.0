"""Benchmark workload definitions for the C2G pressure test."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Workload:
    name: str
    purpose: str
    primary_metrics: tuple[str, ...]


WORKLOADS: tuple[Workload, ...] = (
    Workload(
        "import_roundtrip",
        "Import a source artifact, export a compatible artifact, and compare structure and values.",
        ("import_time_seconds", "export_time_seconds", "roundtrip_check_seconds"),
    ),
    Workload(
        "metadata_filter",
        "Filter entities by donor, sample, tissue, disease, platform, and annotation metadata.",
        ("metadata_query_p50_ms", "metadata_query_p95_ms"),
    ),
    Workload(
        "matrix_cell_slice",
        "Read random and contiguous cell batches.",
        ("matrix_slice_p50_ms", "matrix_slice_p95_ms", "peak_memory_mb"),
    ),
    Workload(
        "matrix_feature_slice",
        "Read random and contiguous feature batches.",
        ("matrix_slice_p50_ms", "matrix_slice_p95_ms", "peak_memory_mb"),
    ),
    Workload(
        "spatial_range_query",
        "Query entities in coordinate bounding boxes and near tissue regions.",
        ("spatial_query_p50_ms", "spatial_query_p95_ms"),
    ),
    Workload(
        "neighbor_fetch",
        "Fetch k-hop local neighborhoods for random cells or spots.",
        ("neighbor_fetch_p50_ms", "neighbor_fetch_p95_ms"),
    ),
    Workload(
        "training_shard_write",
        "Build self-contained model-ready training shards.",
        ("training_shard_write_mb_per_second", "peak_memory_mb"),
    ),
    Workload(
        "training_shard_read",
        "Measure input-pipeline shard read and ragged batch assembly throughput.",
        ("training_shard_read_samples_per_second", "peak_memory_mb"),
    ),
    Workload(
        "storage_amplification",
        "Compare source, logical, analysis-layout, and training-layout sizes.",
        (
            "source_size_bytes",
            "logical_size_bytes",
            "analysis_layout_size_bytes",
            "training_layout_size_bytes",
        ),
    ),
)


def workload_table() -> str:
    """Return a readable workload table."""

    lines = ["name\tpurpose\tprimary_metrics"]
    for workload in WORKLOADS:
        lines.append(
            f"{workload.name}\t{workload.purpose}\t{', '.join(workload.primary_metrics)}"
        )
    return "\n".join(lines)
