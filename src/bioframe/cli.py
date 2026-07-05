"""Command line interface for the BioFrame prototype."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform as platform_module
import shutil
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import perf_counter
from typing import Callable

from bioframe.dataset import open_dataset
from bioframe.export_h5ad import export_h5ad_analysis
from bioframe.h5ad import AnnDataLikeSummary, inspect_h5ad, plan_h5ad_import
from bioframe.benchmark import (
    check_benchmark_readiness,
    run_analysis_smoke_benchmark,
    run_analysis_microbenchmark,
    run_dataloader_simulation,
    run_online_query_benchmark,
    run_spatial_query_benchmark,
    storage_amplification_report,
)
from bioframe.cellxgene import (
    acquire_cellxgene_census_chunks,
    fetch_cellxgene_census_h5ad,
    summarize_cellxgene_acquisition,
)
from bioframe.datasetops import (
    audit_release,
    assemble_monthly_layered_catalog,
    build_release_candidate,
    build_source_catalog,
    build_layered_catalog,
    convert_month,
    diff_release,
    discover_sources,
    ingest_month,
    init_datasetops,
    layered_catalog_to_source_catalog,
    materialize_monthly_assembly,
    merge_layered_catalogs,
    promote_release_candidate,
    release_month,
    resolve_monthly_review,
    run_layered_monthly_release,
    run_monthly,
    triage_candidates,
    update_release_index,
    validate_month,
    validate_layered_catalog_file,
    verify_release_bundle,
    write_review_queue,
)
from bioframe.interop import manifest_from_interop_plan
from bioframe.lifecycle import evict_layouts, optimize_profile
from bioframe.manifest import validate_manifest
from bioframe.materialize import materialize_h5ad_analysis
from bioframe.roundtrip import assert_anndata_equal, check_interop_plan, compare_h5ad_backed
from bioframe.synthetic import generate_synthetic_h5ad
from bioframe.training_shards import (
    audit_training_shards,
    benchmark_training_shards,
    write_rna_training_shards,
)
from bioframe.watchers.cellxgene import export_cellxgene_discover_api_manifest, watch_cellxgene_offline
from bioframe.watchers.curated_assets import (
    audit_curated_asset_manifests,
    enrich_curated_asset_manifest,
    run_curated_assets_monthly_release,
    run_curated_assets_monthly_release_config,
    triage_curated_asset_manifests,
    watch_curated_assets_offline,
)
from bioframe.watchers.geo import export_geo_search_manifest, export_geo_series_manifest, watch_geo_offline
from bioframe.watchers.htan import watch_htan_offline
from bioframe.watchers.zenodo import export_zenodo_records_manifest, export_zenodo_search_manifest
from bioframe.workloads import workload_table
from bioframe.xenium import xenium_to_h5ad


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bioframe")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser("validate", help="validate a BioFrame manifest")
    validate_parser.add_argument("manifest", type=Path)

    inspect_h5ad_parser = subparsers.add_parser(
        "inspect-h5ad",
        help="inspect an h5ad file and emit a BioFrame interop plan",
    )
    inspect_h5ad_parser.add_argument("path", type=Path)
    inspect_h5ad_parser.add_argument("--dataset-id")

    discover_h5ad_parser = subparsers.add_parser(
        "discover-h5ad",
        help="scan directories for h5ad files and report quick shape/size metadata",
    )
    discover_h5ad_parser.add_argument("roots", nargs="+", type=Path)
    discover_h5ad_parser.add_argument("--min-size-bytes", type=int, default=0)
    discover_h5ad_parser.add_argument("--min-obs", type=int, default=0)
    discover_h5ad_parser.add_argument("--min-vars", type=int, default=0)
    discover_h5ad_parser.add_argument("--target-obs", type=int)
    discover_h5ad_parser.add_argument("--target-tolerance", type=int, default=0)
    discover_h5ad_parser.add_argument("--filename-contains", action="append", default=[])
    discover_h5ad_parser.add_argument("--ignore-invalid", action="store_true")
    discover_h5ad_parser.add_argument(
        "--sha256",
        action="store_true",
        help="include a full-file sha256 digest; this is expensive for large h5ad files",
    )
    discover_h5ad_parser.add_argument("--output-json", type=Path)

    discovered_benchmark_parser = subparsers.add_parser(
        "benchmark-discovered-h5ad",
        help="discover the first matching h5ad and run benchmark-e2e on it",
    )
    discovered_benchmark_parser.add_argument("roots", nargs="+", type=Path)
    discovered_benchmark_parser.add_argument("output_dir", type=Path)
    discovered_benchmark_parser.add_argument("--min-size-bytes", type=int, default=0)
    discovered_benchmark_parser.add_argument("--min-obs", type=int, default=0)
    discovered_benchmark_parser.add_argument("--min-vars", type=int, default=0)
    discovered_benchmark_parser.add_argument("--target-obs", type=int)
    discovered_benchmark_parser.add_argument("--target-tolerance", type=int, default=0)
    discovered_benchmark_parser.add_argument("--filename-contains", action="append", default=[])
    discovered_benchmark_parser.add_argument("--ignore-invalid", action="store_true")
    discovered_benchmark_parser.add_argument(
        "--sha256",
        action="store_true",
        help="include a full-file sha256 digest in the discovery trace before benchmarking",
    )
    discovered_benchmark_parser.add_argument("--dataset-id")
    discovered_benchmark_parser.add_argument(
        "--delivery-profile",
        choices=["minimal", "analysis", "training", "full"],
        default="full",
        help="choose which physical layouts to build during delivery",
    )
    discovered_benchmark_parser.add_argument("--row-group-size", type=int, default=50_000)
    discovered_benchmark_parser.add_argument("--metadata-index", choices=["point", "online"], default="online")
    discovered_benchmark_parser.add_argument("--online-iterations", type=int, default=10)
    discovered_benchmark_parser.add_argument("--online-warmup", type=int, default=2)
    discovered_benchmark_parser.add_argument("--online-filter-column")
    discovered_benchmark_parser.add_argument("--feature-count", type=int, default=32)
    discovered_benchmark_parser.add_argument("--max-selected-cells", type=int, default=1024)
    discovered_benchmark_parser.add_argument("--shard-size", type=int, default=8192)
    discovered_benchmark_parser.add_argument("--n-length-bins", type=int, default=8)
    discovered_benchmark_parser.add_argument("--metadata-columns")
    discovered_benchmark_parser.add_argument("--split-columns")
    discovered_benchmark_parser.add_argument("--val-fraction", type=float, default=0.0)
    discovered_benchmark_parser.add_argument("--test-fraction", type=float, default=0.0)
    discovered_benchmark_parser.add_argument("--split-seed", type=int, default=1)
    discovered_benchmark_parser.add_argument("--training-workers", type=int, default=1)
    discovered_benchmark_parser.add_argument("--training-batches-per-worker", type=int, default=20)
    discovered_benchmark_parser.add_argument("--training-batch-size", type=int, default=64)
    discovered_benchmark_parser.add_argument("--training-shuffle-window-shards", type=int, default=4)
    discovered_benchmark_parser.add_argument("--training-sampling-mode", choices=["span", "random"], default="span")
    discovered_benchmark_parser.add_argument("--training-local-window-size", type=int)
    discovered_benchmark_parser.add_argument("--skip-training-benchmark", action="store_true")
    discovered_benchmark_parser.add_argument("--roundtrip-export-path", type=Path)
    discovered_benchmark_parser.add_argument("--output-json", type=Path)
    discovered_benchmark_parser.add_argument("--max-analysis-storage-amp", type=float, default=1.3)
    discovered_benchmark_parser.add_argument("--max-final-storage-amp", type=float, default=2.0)
    discovered_benchmark_parser.add_argument("--max-training-storage-amp", type=float, default=2.0)
    discovered_benchmark_parser.add_argument("--max-metadata-query-p95-ms", type=float, default=10.0)
    discovered_benchmark_parser.add_argument("--max-matrix-slice-p95-ms", type=float, default=50.0)
    discovered_benchmark_parser.add_argument("--max-spatial-window-p95-ms", type=float, default=20.0)
    discovered_benchmark_parser.add_argument("--max-spatial-radius-p95-ms", type=float, default=50.0)
    discovered_benchmark_parser.add_argument("--min-training-samples-per-second", type=float, default=50_000.0)
    discovered_benchmark_parser.add_argument("--max-training-span-to-payload-ratio", type=float, default=4.0)
    discovered_benchmark_parser.add_argument("--allow-training-risk-flags", action="store_true")

    deliver_h5ad_parser = subparsers.add_parser(
        "deliver-h5ad",
        help="discover an h5ad and produce or refresh a delivery-grade BioFrame audit",
    )
    deliver_h5ad_parser.add_argument("roots", nargs="+", type=Path)
    deliver_h5ad_parser.add_argument("output_dir", type=Path)
    deliver_h5ad_parser.add_argument("--min-size-bytes", type=int, default=0)
    deliver_h5ad_parser.add_argument("--min-obs", type=int, default=0)
    deliver_h5ad_parser.add_argument("--min-vars", type=int, default=0)
    deliver_h5ad_parser.add_argument("--target-obs", type=int)
    deliver_h5ad_parser.add_argument("--target-tolerance", type=int, default=0)
    deliver_h5ad_parser.add_argument("--filename-contains", action="append", default=[])
    deliver_h5ad_parser.add_argument("--ignore-invalid", action="store_true")
    deliver_h5ad_parser.add_argument("--sha256", action="store_true")
    deliver_h5ad_parser.add_argument("--force-rebuild", action="store_true")
    deliver_h5ad_parser.add_argument("--force-export", action="store_true")
    deliver_h5ad_parser.add_argument(
        "--min-free-bytes",
        type=int,
        help="refuse delivery before import/rebuild if output filesystem has less free space than this",
    )
    deliver_h5ad_parser.add_argument("--dataset-id")
    deliver_h5ad_parser.add_argument(
        "--delivery-profile",
        choices=["minimal", "analysis", "training", "full"],
        default="full",
        help="choose which physical layouts to build during delivery",
    )
    deliver_h5ad_parser.add_argument("--row-group-size", type=int, default=50_000)
    deliver_h5ad_parser.add_argument("--metadata-index", choices=["point", "online"], default="online")
    deliver_h5ad_parser.add_argument("--online-iterations", type=int, default=10)
    deliver_h5ad_parser.add_argument("--online-warmup", type=int, default=2)
    deliver_h5ad_parser.add_argument("--online-filter-column")
    deliver_h5ad_parser.add_argument("--feature-count", type=int, default=32)
    deliver_h5ad_parser.add_argument("--max-selected-cells", type=int, default=1024)
    deliver_h5ad_parser.add_argument("--shard-size", type=int, default=8192)
    deliver_h5ad_parser.add_argument("--n-length-bins", type=int, default=8)
    deliver_h5ad_parser.add_argument("--metadata-columns")
    deliver_h5ad_parser.add_argument("--split-columns")
    deliver_h5ad_parser.add_argument("--val-fraction", type=float, default=0.0)
    deliver_h5ad_parser.add_argument("--test-fraction", type=float, default=0.0)
    deliver_h5ad_parser.add_argument("--split-seed", type=int, default=1)
    deliver_h5ad_parser.add_argument("--training-workers", type=int, default=1)
    deliver_h5ad_parser.add_argument("--training-batches-per-worker", type=int, default=20)
    deliver_h5ad_parser.add_argument("--training-batch-size", type=int, default=64)
    deliver_h5ad_parser.add_argument("--training-shuffle-window-shards", type=int, default=4)
    deliver_h5ad_parser.add_argument("--training-sampling-mode", choices=["span", "random"], default="span")
    deliver_h5ad_parser.add_argument("--training-local-window-size", type=int)
    deliver_h5ad_parser.add_argument("--skip-training-benchmark", action="store_true")
    deliver_h5ad_parser.add_argument("--roundtrip-export-path", type=Path)
    deliver_h5ad_parser.add_argument("--output-json", type=Path)
    deliver_h5ad_parser.add_argument("--summary-json", type=Path)
    deliver_h5ad_parser.add_argument("--summary-md", type=Path)
    deliver_h5ad_parser.add_argument("--max-analysis-storage-amp", type=float, default=1.3)
    deliver_h5ad_parser.add_argument("--max-final-storage-amp", type=float, default=2.0)
    deliver_h5ad_parser.add_argument("--max-training-storage-amp", type=float, default=2.0)
    deliver_h5ad_parser.add_argument("--max-metadata-query-p95-ms", type=float, default=10.0)
    deliver_h5ad_parser.add_argument("--max-matrix-slice-p95-ms", type=float, default=50.0)
    deliver_h5ad_parser.add_argument("--max-spatial-window-p95-ms", type=float, default=20.0)
    deliver_h5ad_parser.add_argument("--max-spatial-radius-p95-ms", type=float, default=50.0)
    deliver_h5ad_parser.add_argument("--min-training-samples-per-second", type=float, default=50_000.0)
    deliver_h5ad_parser.add_argument("--max-training-span-to-payload-ratio", type=float, default=4.0)
    deliver_h5ad_parser.add_argument("--allow-training-risk-flags", action="store_true")

    audit_source_parser = subparsers.add_parser(
        "audit-delivery-source",
        help="verify a delivery summary still matches its local source h5ad file",
    )
    audit_source_parser.add_argument("summary", type=Path)
    audit_source_parser.add_argument(
        "--sha256",
        action="store_true",
        help="compute the full source h5ad sha256; expensive for large files",
    )
    audit_source_parser.add_argument("--output-json", type=Path)
    audit_source_parser.add_argument("--output-md", type=Path)

    plan_h5ad_parser = subparsers.add_parser(
        "plan-h5ad-summary",
        help="build an interop plan or manifest from an AnnData-like summary JSON",
    )
    plan_h5ad_parser.add_argument("summary", type=Path)
    plan_h5ad_parser.add_argument("--manifest", action="store_true")
    plan_h5ad_parser.add_argument("--dataset-version", default="0.0.1")
    plan_h5ad_parser.add_argument("--created-at", default="2026-06-16T00:00:00Z")

    materialize_parser = subparsers.add_parser(
        "materialize-h5ad-analysis",
        help="materialize an h5ad file into a minimal BioFrame analysis layout",
    )
    materialize_parser.add_argument("source", type=Path)
    materialize_parser.add_argument("output_dir", type=Path)
    materialize_parser.add_argument("--dataset-id")
    materialize_parser.add_argument("--dataset-version", default="0.0.1")
    materialize_parser.add_argument("--created-at", default="2026-06-16T00:00:00Z")
    materialize_parser.add_argument("--row-group-size", type=int, default=50_000)
    materialize_parser.add_argument("--profile", choices=["minimal", "analysis"], default="analysis")
    materialize_parser.add_argument("--metadata-index", choices=["point", "online"], default="point")

    import_parser = subparsers.add_parser(
        "import",
        help="import an h5ad file into a BioFrame dataset directory",
    )
    import_parser.add_argument("source", type=Path)
    import_parser.add_argument("output_dir", type=Path)
    import_parser.add_argument("--dataset-id")
    import_parser.add_argument("--dataset-version", default="0.0.1")
    import_parser.add_argument("--created-at", default="2026-06-16T00:00:00Z")
    import_parser.add_argument("--row-group-size", type=int, default=50_000)
    import_parser.add_argument("--profile", choices=["minimal", "analysis"], default="minimal")
    import_parser.add_argument("--metadata-index", choices=["point", "online"], default="point")

    xenium_h5ad_parser = subparsers.add_parser(
        "prepare-xenium-h5ad",
        help="convert a local 10x Xenium output bundle into h5ad",
    )
    xenium_h5ad_parser.add_argument("xenium_dir", type=Path)
    xenium_h5ad_parser.add_argument("output_h5ad", type=Path)
    xenium_h5ad_parser.add_argument("--matrix-path", type=Path)
    xenium_h5ad_parser.add_argument("--cells-path", type=Path)
    xenium_h5ad_parser.add_argument("--dataset-id")
    xenium_h5ad_parser.add_argument("--compression", default="gzip")

    xenium_import_parser = subparsers.add_parser(
        "import-xenium",
        help="convert a local 10x Xenium output bundle and import it into BioFrame",
    )
    xenium_import_parser.add_argument("xenium_dir", type=Path)
    xenium_import_parser.add_argument("output_dir", type=Path)
    xenium_import_parser.add_argument("--work-dir", type=Path)
    xenium_import_parser.add_argument("--matrix-path", type=Path)
    xenium_import_parser.add_argument("--cells-path", type=Path)
    xenium_import_parser.add_argument("--dataset-id")
    xenium_import_parser.add_argument("--dataset-version", default="0.0.1")
    xenium_import_parser.add_argument("--created-at", default="2026-06-16T00:00:00Z")
    xenium_import_parser.add_argument("--row-group-size", type=int, default=50_000)
    xenium_import_parser.add_argument("--profile", choices=["minimal", "analysis"], default="analysis")
    xenium_import_parser.add_argument("--metadata-index", choices=["point", "online"], default="point")

    deliver_xenium_parser = subparsers.add_parser(
        "deliver-xenium",
        help="convert/import or refresh-audit a local 10x Xenium BioFrame delivery",
    )
    deliver_xenium_parser.add_argument("xenium_dir", type=Path)
    deliver_xenium_parser.add_argument("output_dir", type=Path)
    deliver_xenium_parser.add_argument("--work-dir", type=Path)
    deliver_xenium_parser.add_argument("--matrix-path", type=Path)
    deliver_xenium_parser.add_argument("--cells-path", type=Path)
    deliver_xenium_parser.add_argument("--source-h5ad", type=Path)
    deliver_xenium_parser.add_argument("--force-rebuild", action="store_true")
    deliver_xenium_parser.add_argument("--dataset-id")
    deliver_xenium_parser.add_argument("--dataset-version", default="0.0.1")
    deliver_xenium_parser.add_argument("--created-at", default="2026-06-16T00:00:00Z")
    deliver_xenium_parser.add_argument("--row-group-size", type=int, default=50_000)
    deliver_xenium_parser.add_argument("--metadata-index", choices=["point", "online"], default="online")
    deliver_xenium_parser.add_argument("--online-iterations", type=int, default=10)
    deliver_xenium_parser.add_argument("--online-warmup", type=int, default=2)
    deliver_xenium_parser.add_argument("--online-filter-column")
    deliver_xenium_parser.add_argument("--feature-count", type=int, default=32)
    deliver_xenium_parser.add_argument("--max-selected-cells", type=int, default=1024)
    deliver_xenium_parser.add_argument("--shard-size", type=int, default=8192)
    deliver_xenium_parser.add_argument("--n-length-bins", type=int, default=8)
    deliver_xenium_parser.add_argument("--metadata-columns")
    deliver_xenium_parser.add_argument("--split-columns")
    deliver_xenium_parser.add_argument("--val-fraction", type=float, default=0.0)
    deliver_xenium_parser.add_argument("--test-fraction", type=float, default=0.0)
    deliver_xenium_parser.add_argument("--split-seed", type=int, default=1)
    deliver_xenium_parser.add_argument("--training-workers", type=int, default=1)
    deliver_xenium_parser.add_argument("--training-batches-per-worker", type=int, default=20)
    deliver_xenium_parser.add_argument("--training-batch-size", type=int, default=64)
    deliver_xenium_parser.add_argument("--training-shuffle-window-shards", type=int, default=4)
    deliver_xenium_parser.add_argument("--training-sampling-mode", choices=["span", "random"], default="span")
    deliver_xenium_parser.add_argument("--training-local-window-size", type=int)
    deliver_xenium_parser.add_argument("--skip-training-benchmark", action="store_true")
    deliver_xenium_parser.add_argument("--output-json", type=Path)
    deliver_xenium_parser.add_argument("--summary-json", type=Path)
    deliver_xenium_parser.add_argument("--summary-md", type=Path)
    deliver_xenium_parser.add_argument("--max-analysis-storage-amp", type=float, default=5.0)
    deliver_xenium_parser.add_argument("--max-final-storage-amp", type=float, default=10.0)
    deliver_xenium_parser.add_argument("--max-training-storage-amp", type=float, default=4.0)
    deliver_xenium_parser.add_argument("--max-metadata-query-p95-ms", type=float, default=10.0)
    deliver_xenium_parser.add_argument("--max-matrix-slice-p95-ms", type=float, default=50.0)
    deliver_xenium_parser.add_argument("--max-spatial-window-p95-ms", type=float, default=20.0)
    deliver_xenium_parser.add_argument("--max-spatial-radius-p95-ms", type=float, default=50.0)
    deliver_xenium_parser.add_argument("--min-training-samples-per-second", type=float, default=50_000.0)
    deliver_xenium_parser.add_argument("--max-training-span-to-payload-ratio", type=float, default=4.0)
    deliver_xenium_parser.add_argument("--allow-training-risk-flags", action="store_true")

    delivery_dashboard_parser = subparsers.add_parser(
        "summarize-deliveries",
        help="combine delivery summary JSON files into a release dashboard",
    )
    delivery_dashboard_parser.add_argument("summaries", nargs="+", type=Path)
    delivery_dashboard_parser.add_argument("--output-json", type=Path)
    delivery_dashboard_parser.add_argument("--output-md", type=Path)
    delivery_dashboard_parser.add_argument(
        "--require-ready",
        action="store_true",
        help="return a non-zero exit code when any delivery is not ready",
    )
    delivery_dashboard_parser.add_argument(
        "--require-no-warnings",
        action="store_true",
        help="with --require-ready, also fail on skipped gates or risk flags",
    )

    delivery_drift_parser = subparsers.add_parser(
        "audit-delivery-drift",
        help="compare two delivery dashboards and gate metric regressions",
    )
    delivery_drift_parser.add_argument("baseline_dashboard", type=Path)
    delivery_drift_parser.add_argument("current_dashboard", type=Path)
    delivery_drift_parser.add_argument("--output-json", type=Path)
    delivery_drift_parser.add_argument("--output-md", type=Path)
    delivery_drift_parser.add_argument("--max-latency-regression-ratio", type=float, default=1.25)
    delivery_drift_parser.add_argument("--max-storage-regression-ratio", type=float, default=1.05)
    delivery_drift_parser.add_argument("--min-throughput-ratio", type=float, default=0.90)
    delivery_drift_parser.add_argument("--require-same-runtime", action="store_true")

    baseline_drift_parser = subparsers.add_parser(
        "audit-delivery-baseline",
        help="compare a current delivery dashboard against a promoted baseline directory",
    )
    baseline_drift_parser.add_argument("baseline_dir", type=Path)
    baseline_drift_parser.add_argument("current_dashboard", type=Path)
    baseline_drift_parser.add_argument("--output-json", type=Path)
    baseline_drift_parser.add_argument("--output-md", type=Path)
    baseline_drift_parser.add_argument("--max-latency-regression-ratio", type=float, default=1.25)
    baseline_drift_parser.add_argument("--max-storage-regression-ratio", type=float, default=1.05)
    baseline_drift_parser.add_argument("--min-throughput-ratio", type=float, default=0.90)
    baseline_drift_parser.add_argument("--require-same-runtime", action="store_true")

    delivery_evidence_parser = subparsers.add_parser(
        "package-delivery-evidence",
        help="write a compact evidence index for delivery summaries, dashboard, and drift report",
    )
    delivery_evidence_parser.add_argument("dashboard", type=Path)
    delivery_evidence_parser.add_argument("--summary", action="append", type=Path, default=[])
    delivery_evidence_parser.add_argument("--source-audit", action="append", type=Path, default=[])
    delivery_evidence_parser.add_argument("--discovery-report", action="append", type=Path, default=[])
    delivery_evidence_parser.add_argument("--drift-report", type=Path)
    delivery_evidence_parser.add_argument("--output-json", type=Path, required=True)
    delivery_evidence_parser.add_argument("--output-md", type=Path)
    delivery_evidence_parser.add_argument("--release-id")
    delivery_evidence_parser.add_argument("--bundle-dir", type=Path)

    verify_evidence_parser = subparsers.add_parser(
        "verify-delivery-evidence",
        help="verify a delivery evidence index and its referenced small evidence artifacts",
    )
    verify_evidence_parser.add_argument("evidence_json", type=Path)
    verify_evidence_parser.add_argument("--bundle-dir", type=Path)
    verify_evidence_parser.add_argument("--prefer-bundle", action="store_true")
    verify_evidence_parser.add_argument("--output-json", type=Path)
    verify_evidence_parser.add_argument("--output-md", type=Path)

    archive_evidence_parser = subparsers.add_parser(
        "archive-delivery-evidence",
        help="archive a verified delivery evidence bundle into a portable tar.gz",
    )
    archive_evidence_parser.add_argument("bundle_dir", type=Path)
    archive_evidence_parser.add_argument("archive_path", type=Path)
    archive_evidence_parser.add_argument("--output-json", type=Path)
    archive_evidence_parser.add_argument("--output-md", type=Path)

    verify_archive_parser = subparsers.add_parser(
        "verify-delivery-evidence-archive",
        help="verify a portable delivery evidence tar.gz by unpacking and checking bundle hashes",
    )
    verify_archive_parser.add_argument("archive_path", type=Path)
    verify_archive_parser.add_argument("--expected-sha256")
    verify_archive_parser.add_argument("--output-json", type=Path)
    verify_archive_parser.add_argument("--output-md", type=Path)

    archive_baseline_parser = subparsers.add_parser(
        "archive-delivery-baseline",
        help="archive a promoted delivery baseline directory into a portable tar.gz",
    )
    archive_baseline_parser.add_argument("baseline_dir", type=Path)
    archive_baseline_parser.add_argument("archive_path", type=Path)
    archive_baseline_parser.add_argument("--output-json", type=Path)
    archive_baseline_parser.add_argument("--output-md", type=Path)

    verify_baseline_archive_parser = subparsers.add_parser(
        "verify-delivery-baseline-archive",
        help="verify a promoted delivery baseline tar.gz by unpacking and checking baseline hashes",
    )
    verify_baseline_archive_parser.add_argument("archive_path", type=Path)
    verify_baseline_archive_parser.add_argument("--expected-sha256")
    verify_baseline_archive_parser.add_argument("--output-json", type=Path)
    verify_baseline_archive_parser.add_argument("--output-md", type=Path)

    verify_package_parser = subparsers.add_parser(
        "verify-delivery-package",
        help="auto-detect and verify a delivery evidence bundle, archive, or acceptance spec",
    )
    verify_package_parser.add_argument("path", type=Path)
    verify_package_parser.add_argument("--expected-sha256")
    verify_package_parser.add_argument("--require-no-warnings", action="store_true")
    verify_package_parser.add_argument("--output-json", type=Path)
    verify_package_parser.add_argument("--output-md", type=Path)

    release_manifest_parser = subparsers.add_parser(
        "write-delivery-release-manifest",
        help="write a small release manifest indexing delivery packages and expected hashes",
    )
    release_manifest_parser.add_argument("output_json", type=Path)
    release_manifest_parser.add_argument("--package", action="append", type=Path, default=[])
    release_manifest_parser.add_argument("--release-id")
    release_manifest_parser.add_argument("--output-md", type=Path)

    verify_release_manifest_parser = subparsers.add_parser(
        "verify-delivery-release-manifest",
        help="verify every package referenced by a delivery release manifest",
    )
    verify_release_manifest_parser.add_argument("manifest_json", type=Path)
    verify_release_manifest_parser.add_argument("--require-no-warnings", action="store_true")
    verify_release_manifest_parser.add_argument("--output-json", type=Path)
    verify_release_manifest_parser.add_argument("--output-md", type=Path)

    package_release_parser = subparsers.add_parser(
        "package-delivery-release",
        help="copy delivery packages into a self-contained handoff directory with a release manifest",
    )
    package_release_parser.add_argument("output_dir", type=Path)
    package_release_parser.add_argument("--package", action="append", type=Path, default=[])
    package_release_parser.add_argument("--release-id")
    package_release_parser.add_argument("--replace", action="store_true")
    package_release_parser.add_argument("--output-json", type=Path)
    package_release_parser.add_argument("--output-md", type=Path)

    archive_release_parser = subparsers.add_parser(
        "archive-delivery-release",
        help="archive a self-contained delivery handoff directory into a portable tar.gz",
    )
    archive_release_parser.add_argument("handoff_dir", type=Path)
    archive_release_parser.add_argument("archive_path", type=Path)
    archive_release_parser.add_argument("--output-json", type=Path)
    archive_release_parser.add_argument("--output-md", type=Path)

    verify_release_archive_parser = subparsers.add_parser(
        "verify-delivery-release-archive",
        help="verify a delivery handoff tar.gz by unpacking and checking its release manifest",
    )
    verify_release_archive_parser.add_argument("archive_path", type=Path)
    verify_release_archive_parser.add_argument("--expected-sha256")
    verify_release_archive_parser.add_argument("--output-json", type=Path)
    verify_release_archive_parser.add_argument("--output-md", type=Path)

    build_release_parser = subparsers.add_parser(
        "build-delivery-release",
        help="build a complete delivery release evidence, baseline, handoff, and acceptance package",
    )
    build_release_parser.add_argument("output_dir", type=Path)
    build_release_parser.add_argument("--summary", action="append", type=Path, default=[], required=True)
    build_release_parser.add_argument("--source-audit", action="append", type=Path, default=[])
    build_release_parser.add_argument("--discovery-report", action="append", type=Path, default=[])
    build_release_parser.add_argument("--release-id")
    build_release_parser.add_argument("--baseline-dashboard", type=Path)
    build_release_parser.add_argument("--baseline-release-summary", type=Path)
    build_release_parser.add_argument("--replace", action="store_true")
    build_release_parser.add_argument("--require-no-warnings", action="store_true")
    build_release_parser.add_argument("--max-latency-regression-ratio", type=float, default=1.25)
    build_release_parser.add_argument("--max-storage-regression-ratio", type=float, default=1.10)
    build_release_parser.add_argument("--min-throughput-ratio", type=float, default=0.80)
    build_release_parser.add_argument("--require-same-runtime", action="store_true")
    build_release_parser.add_argument("--output-json", type=Path)
    build_release_parser.add_argument("--output-md", type=Path)

    verify_release_index_parser = subparsers.add_parser(
        "verify-delivery-release-index",
        help="verify a build-delivery-release index, file hashes, handoff archive, and acceptance spec",
    )
    verify_release_index_parser.add_argument("index_json", type=Path)
    verify_release_index_parser.add_argument("--require-no-warnings", action="store_true")
    verify_release_index_parser.add_argument("--output-json", type=Path)
    verify_release_index_parser.add_argument("--output-md", type=Path)

    archive_release_dir_parser = subparsers.add_parser(
        "archive-delivery-release-dir",
        help="archive a complete build-delivery-release directory into a portable tar.gz",
    )
    archive_release_dir_parser.add_argument("release_dir", type=Path)
    archive_release_dir_parser.add_argument("archive_path", type=Path)
    archive_release_dir_parser.add_argument("--output-json", type=Path)
    archive_release_dir_parser.add_argument("--output-md", type=Path)

    verify_release_dir_archive_parser = subparsers.add_parser(
        "verify-delivery-release-dir-archive",
        help="verify a complete delivery release directory tar.gz by checking its release index",
    )
    verify_release_dir_archive_parser.add_argument("archive_path", type=Path)
    verify_release_dir_archive_parser.add_argument("--expected-sha256")
    verify_release_dir_archive_parser.add_argument("--require-no-warnings", action="store_true")
    verify_release_dir_archive_parser.add_argument("--output-json", type=Path)
    verify_release_dir_archive_parser.add_argument("--output-md", type=Path)

    summarize_release_parser = subparsers.add_parser(
        "summarize-delivery-release",
        help="summarize a release directory, release index, or release archive after verification",
    )
    summarize_release_parser.add_argument("package", type=Path)
    summarize_release_parser.add_argument("--expected-sha256")
    summarize_release_parser.add_argument("--require-no-warnings", action="store_true")
    summarize_release_parser.add_argument("--output-json", type=Path)
    summarize_release_parser.add_argument("--output-md", type=Path)

    compare_release_summaries_parser = subparsers.add_parser(
        "compare-delivery-release-summaries",
        help="compare compact release summaries and gate real-data delivery regressions",
    )
    compare_release_summaries_parser.add_argument("baseline_summary", type=Path)
    compare_release_summaries_parser.add_argument("current_summary", type=Path)
    compare_release_summaries_parser.add_argument("--output-json", type=Path)
    compare_release_summaries_parser.add_argument("--output-md", type=Path)
    compare_release_summaries_parser.add_argument("--max-latency-regression-ratio", type=float, default=1.25)
    compare_release_summaries_parser.add_argument("--max-storage-regression-ratio", type=float, default=1.10)
    compare_release_summaries_parser.add_argument("--min-throughput-ratio", type=float, default=0.80)
    compare_release_summaries_parser.add_argument("--require-same-datasets", action="store_true")

    accept_delivery_parser = subparsers.add_parser(
        "accept-delivery-release",
        help="combine dashboard, drift, evidence, archive, and handoff checks into one release acceptance gate",
    )
    accept_delivery_parser.add_argument("dashboard", type=Path)
    accept_delivery_parser.add_argument("--drift-report", type=Path)
    accept_delivery_parser.add_argument("--evidence-json", type=Path)
    accept_delivery_parser.add_argument("--bundle-dir", type=Path)
    accept_delivery_parser.add_argument("--archive-path", type=Path)
    accept_delivery_parser.add_argument("--expected-archive-sha256")
    accept_delivery_parser.add_argument("--handoff-package", type=Path)
    accept_delivery_parser.add_argument("--expected-handoff-sha256")
    accept_delivery_parser.add_argument("--require-no-warnings", action="store_true")
    accept_delivery_parser.add_argument("--output-json", type=Path)
    accept_delivery_parser.add_argument("--output-md", type=Path)

    write_accept_spec_parser = subparsers.add_parser(
        "write-delivery-acceptance-spec",
        help="write a reusable delivery acceptance spec from delivery artifact paths",
    )
    write_accept_spec_parser.add_argument("output_json", type=Path)
    write_accept_spec_parser.add_argument("--dashboard", type=Path, required=True)
    write_accept_spec_parser.add_argument("--drift-report", type=Path)
    write_accept_spec_parser.add_argument("--evidence-json", type=Path)
    write_accept_spec_parser.add_argument("--bundle-dir", type=Path)
    write_accept_spec_parser.add_argument("--archive-path", type=Path)
    write_accept_spec_parser.add_argument("--archive-report", type=Path)
    write_accept_spec_parser.add_argument("--expected-archive-sha256")
    write_accept_spec_parser.add_argument("--handoff-package", type=Path)
    write_accept_spec_parser.add_argument("--handoff-report", type=Path)
    write_accept_spec_parser.add_argument("--expected-handoff-sha256")
    write_accept_spec_parser.add_argument("--release-id")
    write_accept_spec_parser.add_argument("--require-no-warnings", action="store_true")

    audit_accept_spec_parser = subparsers.add_parser(
        "audit-delivery-acceptance-spec",
        help="audit a delivery acceptance spec for path, schema, and archive digest readiness",
    )
    audit_accept_spec_parser.add_argument("spec_json", type=Path)
    audit_accept_spec_parser.add_argument("--output-json", type=Path)
    audit_accept_spec_parser.add_argument("--output-md", type=Path)

    accept_spec_parser = subparsers.add_parser(
        "accept-delivery-release-spec",
        help="run delivery release acceptance from a JSON spec with stable artifact paths",
    )
    accept_spec_parser.add_argument("spec_json", type=Path)
    accept_spec_parser.add_argument("--output-json", type=Path)
    accept_spec_parser.add_argument("--output-md", type=Path)

    promote_baseline_parser = subparsers.add_parser(
        "promote-delivery-baseline",
        help="promote a passing delivery dashboard into a versioned drift baseline directory",
    )
    promote_baseline_parser.add_argument("dashboard", type=Path)
    promote_baseline_parser.add_argument("baseline_dir", type=Path)
    promote_baseline_parser.add_argument("--acceptance-spec", type=Path)
    promote_baseline_parser.add_argument("--release-id")
    promote_baseline_parser.add_argument("--replace", action="store_true")
    promote_baseline_parser.add_argument("--require-no-warnings", action="store_true")
    promote_baseline_parser.add_argument("--output-json", type=Path)
    promote_baseline_parser.add_argument("--output-md", type=Path)

    cellxgene_parser = subparsers.add_parser(
        "fetch-cellxgene-census",
        help="export a bounded h5ad sample from CELLxGENE Census",
    )
    cellxgene_parser.add_argument("output_h5ad", type=Path)
    cellxgene_parser.add_argument("--organism", default="Homo sapiens")
    cellxgene_parser.add_argument("--census-version", default="stable")
    cellxgene_parser.add_argument("--measurement-name", default="RNA")
    cellxgene_parser.add_argument("--x-name", default="raw")
    cellxgene_parser.add_argument("--n-obs", type=int, default=1_000_000)
    cellxgene_parser.add_argument("--obs-value-filter")
    cellxgene_parser.add_argument("--var-value-filter")
    cellxgene_parser.add_argument("--obs-columns")
    cellxgene_parser.add_argument("--var-columns")
    cellxgene_parser.add_argument("--seed", type=int, default=1)
    cellxgene_parser.add_argument("--manifest-path", type=Path)
    cellxgene_parser.add_argument("--dry-run-obs-only", action="store_true")
    cellxgene_parser.add_argument("--progress", action="store_true")
    cellxgene_parser.add_argument("--engine", choices=["anndata", "soma-blockwise"], default="anndata")
    cellxgene_parser.add_argument("--soma-block-size", type=int, default=1024)

    cellxgene_acquire_parser = subparsers.add_parser(
        "acquire-cellxgene-census",
        help="plan and run resumable chunked CELLxGENE Census acquisition",
    )
    cellxgene_acquire_parser.add_argument("output_dir", type=Path)
    cellxgene_acquire_parser.add_argument("--organism", default="Homo sapiens")
    cellxgene_acquire_parser.add_argument("--census-version", default="stable")
    cellxgene_acquire_parser.add_argument("--measurement-name", default="RNA")
    cellxgene_acquire_parser.add_argument("--x-name", default="raw")
    cellxgene_acquire_parser.add_argument("--n-obs", type=int, default=1_000_000)
    cellxgene_acquire_parser.add_argument("--chunk-size", type=int, default=10_000)
    cellxgene_acquire_parser.add_argument("--obs-value-filter")
    cellxgene_acquire_parser.add_argument("--var-value-filter")
    cellxgene_acquire_parser.add_argument("--obs-columns")
    cellxgene_acquire_parser.add_argument("--var-columns")
    cellxgene_acquire_parser.add_argument("--seed", type=int, default=1)
    cellxgene_acquire_parser.add_argument(
        "--sampling-strategy",
        choices=["contiguous", "random", "stratified"],
        default="contiguous",
    )
    cellxgene_acquire_parser.add_argument("--stratify-columns")
    cellxgene_acquire_parser.add_argument("--engine", choices=["anndata", "soma-blockwise"], default="anndata")
    cellxgene_acquire_parser.add_argument("--soma-block-size", type=int, default=1024)
    cellxgene_acquire_parser.add_argument("--max-retries", type=int, default=2)
    cellxgene_acquire_parser.add_argument("--no-resume", action="store_true")
    cellxgene_acquire_parser.add_argument("--dry-run-plan-only", action="store_true")
    cellxgene_acquire_parser.add_argument(
        "--min-free-bytes",
        type=int,
        help="refuse non-dry-run acquisition if output filesystem has less free space than this",
    )
    cellxgene_acquire_parser.add_argument("--progress", action="store_true")

    cellxgene_summary_parser = subparsers.add_parser(
        "summarize-cellxgene-acquisition",
        help="summarize a CELLxGENE acquisition manifest and estimate 1M cost",
    )
    cellxgene_summary_parser.add_argument("manifest", type=Path)

    optimize_parser = subparsers.add_parser(
        "optimize",
        help="materialize derived BioFrame layouts for analysis or training",
    )
    optimize_parser.add_argument("manifest", type=Path)
    optimize_parser.add_argument("--for", dest="profile", choices=["analysis", "training"], required=True)
    optimize_parser.add_argument("--row-group-size", type=int, default=50_000)
    optimize_parser.add_argument("--metadata-index", choices=["point", "online"], default="point")
    optimize_parser.add_argument("--shard-size", type=int, default=8192)
    optimize_parser.add_argument("--no-length-binning", action="store_true")
    optimize_parser.add_argument("--n-length-bins", type=int, default=8)
    optimize_parser.add_argument("--preload-nnz-limit", type=int, default=100_000_000)
    optimize_parser.add_argument("--metadata-columns")
    optimize_parser.add_argument("--split-columns")
    optimize_parser.add_argument("--val-fraction", type=float, default=0.0)
    optimize_parser.add_argument("--test-fraction", type=float, default=0.0)
    optimize_parser.add_argument("--split-seed", type=int, default=1)

    evict_parser = subparsers.add_parser(
        "evict",
        help="remove derived BioFrame layouts while keeping the lossless core",
    )
    evict_parser.add_argument("manifest", type=Path)
    evict_parser.add_argument("--profile", choices=["analysis", "training"])
    evict_parser.add_argument("--layout-id", action="append", default=[])

    subparsers.add_parser("workloads", help="print the pressure-test workload table")

    readiness_parser = subparsers.add_parser(
        "readiness",
        help="check benchmark workload readiness for a BioFrame manifest",
    )
    readiness_parser.add_argument("manifest", type=Path)

    status_parser = subparsers.add_parser(
        "status",
        help="summarize BioFrame dataset lifecycle status",
    )
    status_parser.add_argument("manifest", type=Path)

    inspect_parser = subparsers.add_parser(
        "inspect",
        help="inspect BioFrame layouts, artifacts, and source-map coverage",
    )
    inspect_parser.add_argument("manifest", type=Path)

    verify_roundtrip_parser = subparsers.add_parser(
        "verify-roundtrip",
        help="export a BioFrame dataset and compare it with the original h5ad",
    )
    verify_roundtrip_parser.add_argument("manifest", type=Path)
    verify_roundtrip_parser.add_argument("--source", type=Path)
    verify_roundtrip_parser.add_argument("--export-path", type=Path)

    compare_h5ad_parser = subparsers.add_parser(
        "compare-h5ad-structure",
        help="compare large h5ad files with backed structural and sampled matrix checks",
    )
    compare_h5ad_parser.add_argument("source", type=Path)
    compare_h5ad_parser.add_argument("exported", type=Path)

    smoke_parser = subparsers.add_parser(
        "benchmark-analysis-smoke",
        help="run small real reads against a materialized analysis layout",
    )
    smoke_parser.add_argument("manifest", type=Path)
    smoke_parser.add_argument("--metadata-column")

    micro_parser = subparsers.add_parser(
        "benchmark-analysis",
        help="run repeated random analysis-layout microbenchmarks",
    )
    micro_parser.add_argument("manifest", type=Path)
    micro_parser.add_argument("--iterations", type=int, default=20)
    micro_parser.add_argument("--warmup", type=int, default=3)
    micro_parser.add_argument("--row-batch-size", type=int, default=256)
    micro_parser.add_argument("--feature-batch-size", type=int, default=256)
    micro_parser.add_argument("--point-lookup-size", type=int, default=100)
    micro_parser.add_argument("--seed", type=int, default=1)

    online_parser = subparsers.add_parser(
        "benchmark-online-query",
        help="benchmark the public Dataset API path for online analysis",
    )
    online_parser.add_argument("manifest", type=Path)
    online_parser.add_argument("--iterations", type=int, default=20)
    online_parser.add_argument("--warmup", type=int, default=3)
    online_parser.add_argument("--filter-column")
    online_parser.add_argument("--feature-count", type=int, default=32)
    online_parser.add_argument("--max-selected-cells", type=int, default=1024)

    dataloader_parser = subparsers.add_parser(
        "benchmark-dataloader-sim",
        help="simulate multi-process shuffled DataLoader reads against CSR Zarr",
    )
    dataloader_parser.add_argument("manifest", type=Path)
    dataloader_parser.add_argument("--num-workers", type=int, default=4)
    dataloader_parser.add_argument("--batches-per-worker", type=int, default=50)
    dataloader_parser.add_argument("--batch-size", type=int, default=64)
    dataloader_parser.add_argument("--seed", type=int, default=1)

    write_shards_parser = subparsers.add_parser(
        "write-training-shards",
        help="write RNA sparse-token training shards from a BioFrame analysis manifest",
    )
    write_shards_parser.add_argument("analysis_manifest", type=Path)
    write_shards_parser.add_argument("output_dir", type=Path)
    write_shards_parser.add_argument("--shard-size", type=int, default=8192)
    write_shards_parser.add_argument("--length-binning", action="store_true")
    write_shards_parser.add_argument("--n-length-bins", type=int, default=8)
    write_shards_parser.add_argument("--preload-nnz-limit", type=int, default=100_000_000)
    write_shards_parser.add_argument(
        "--metadata-columns",
        help="comma-separated obs columns to carry into shard sidecars and audit",
    )
    write_shards_parser.add_argument("--split-columns")
    write_shards_parser.add_argument("--val-fraction", type=float, default=0.0)
    write_shards_parser.add_argument("--test-fraction", type=float, default=0.0)
    write_shards_parser.add_argument("--split-seed", type=int, default=1)

    audit_shards_parser = subparsers.add_parser(
        "audit-training-shards",
        help="audit RNA sparse-token training shard balance and nnz tail risk",
    )
    audit_shards_parser.add_argument("shard_manifest", type=Path)

    export_h5ad_parser = subparsers.add_parser(
        "export-h5ad",
        help="export a BioFrame analysis layout back to h5ad",
    )
    export_h5ad_parser.add_argument("manifest", type=Path)
    export_h5ad_parser.add_argument("output", type=Path)

    roundtrip_h5ad_parser = subparsers.add_parser(
        "roundtrip-h5ad",
        help="materialize an h5ad file, export it back, and assert round-trip equality",
    )
    roundtrip_h5ad_parser.add_argument("source", type=Path)
    roundtrip_h5ad_parser.add_argument("output_dir", type=Path)
    roundtrip_h5ad_parser.add_argument("--export-path", type=Path)
    roundtrip_h5ad_parser.add_argument("--dataset-id")
    roundtrip_h5ad_parser.add_argument("--dataset-version", default="0.0.1")
    roundtrip_h5ad_parser.add_argument("--created-at", default="2026-06-16T00:00:00Z")
    roundtrip_h5ad_parser.add_argument("--row-group-size", type=int, default=50_000)

    benchmark_shards_parser = subparsers.add_parser(
        "benchmark-training-shards",
        help="benchmark multiprocessing reads from RNA sparse-token training shards",
    )
    benchmark_shards_parser.add_argument("shard_manifest", type=Path)
    benchmark_shards_parser.add_argument("--num-workers", type=int, default=4)
    benchmark_shards_parser.add_argument("--batches-per-worker", type=int, default=200)
    benchmark_shards_parser.add_argument("--batch-size", type=int, default=64)
    benchmark_shards_parser.add_argument("--shuffle-window-shards", type=int, default=4)
    benchmark_shards_parser.add_argument("--sampling-mode", choices=["span", "random"], default="span")
    benchmark_shards_parser.add_argument("--local-window-size", type=int)
    benchmark_shards_parser.add_argument("--seed", type=int, default=1)
    benchmark_shards_parser.add_argument("--target-samples-per-second", type=float, default=50_000.0)
    benchmark_shards_parser.add_argument("--baseline-samples-per-second", type=float)
    benchmark_shards_parser.add_argument("--include-worker-summaries", action="store_true")

    e2e_parser = subparsers.add_parser(
        "benchmark-e2e",
        help="run an end-to-end BioFrame import/optimize/analysis/training benchmark",
    )
    e2e_parser.add_argument("source", type=Path)
    e2e_parser.add_argument("output_dir", type=Path)
    e2e_parser.add_argument("--dataset-id")
    e2e_parser.add_argument(
        "--delivery-profile",
        choices=["minimal", "analysis", "training", "full"],
        default="full",
        help="choose which physical layouts to build during the benchmark",
    )
    e2e_parser.add_argument("--row-group-size", type=int, default=50_000)
    e2e_parser.add_argument("--metadata-index", choices=["point", "online"], default="point")
    e2e_parser.add_argument("--online-iterations", type=int, default=10)
    e2e_parser.add_argument("--online-warmup", type=int, default=2)
    e2e_parser.add_argument("--online-filter-column")
    e2e_parser.add_argument("--feature-count", type=int, default=32)
    e2e_parser.add_argument("--max-selected-cells", type=int, default=1024)
    e2e_parser.add_argument("--shard-size", type=int, default=8192)
    e2e_parser.add_argument("--n-length-bins", type=int, default=8)
    e2e_parser.add_argument("--metadata-columns")
    e2e_parser.add_argument("--split-columns")
    e2e_parser.add_argument("--val-fraction", type=float, default=0.0)
    e2e_parser.add_argument("--test-fraction", type=float, default=0.0)
    e2e_parser.add_argument("--split-seed", type=int, default=1)
    e2e_parser.add_argument("--training-workers", type=int, default=1)
    e2e_parser.add_argument("--training-batches-per-worker", type=int, default=20)
    e2e_parser.add_argument("--training-batch-size", type=int, default=64)
    e2e_parser.add_argument("--training-shuffle-window-shards", type=int, default=4)
    e2e_parser.add_argument("--training-sampling-mode", choices=["span", "random"], default="span")
    e2e_parser.add_argument("--training-local-window-size", type=int)
    e2e_parser.add_argument("--skip-training-benchmark", action="store_true")
    e2e_parser.add_argument("--roundtrip-export-path", type=Path)
    e2e_parser.add_argument("--output-json", type=Path)
    e2e_parser.add_argument("--max-analysis-storage-amp", type=float, default=1.3)
    e2e_parser.add_argument("--max-final-storage-amp", type=float, default=2.0)
    e2e_parser.add_argument("--max-training-storage-amp", type=float, default=2.0)
    e2e_parser.add_argument("--max-metadata-query-p95-ms", type=float, default=10.0)
    e2e_parser.add_argument("--max-matrix-slice-p95-ms", type=float, default=50.0)
    e2e_parser.add_argument("--max-spatial-window-p95-ms", type=float, default=20.0)
    e2e_parser.add_argument("--max-spatial-radius-p95-ms", type=float, default=50.0)
    e2e_parser.add_argument("--min-training-samples-per-second", type=float, default=50_000.0)
    e2e_parser.add_argument("--max-training-span-to-payload-ratio", type=float, default=4.0)
    e2e_parser.add_argument("--allow-training-risk-flags", action="store_true")

    artifact_benchmark_parser = subparsers.add_parser(
        "benchmark-artifact",
        help="audit an existing BioFrame artifact without re-importing or rewriting layouts",
    )
    artifact_benchmark_parser.add_argument("manifest", type=Path)
    artifact_benchmark_parser.add_argument("--source", type=Path)
    artifact_benchmark_parser.add_argument("--exported", type=Path)
    artifact_benchmark_parser.add_argument(
        "--delivery-profile",
        choices=["minimal", "analysis", "training", "full"],
        default="full",
        help="interpret quality gates for an existing artifact as this delivery profile",
    )
    artifact_benchmark_parser.add_argument("--online-iterations", type=int, default=10)
    artifact_benchmark_parser.add_argument("--online-warmup", type=int, default=2)
    artifact_benchmark_parser.add_argument("--online-filter-column")
    artifact_benchmark_parser.add_argument("--feature-count", type=int, default=32)
    artifact_benchmark_parser.add_argument("--max-selected-cells", type=int, default=1024)
    artifact_benchmark_parser.add_argument("--training-workers", type=int, default=1)
    artifact_benchmark_parser.add_argument("--training-batches-per-worker", type=int, default=20)
    artifact_benchmark_parser.add_argument("--training-batch-size", type=int, default=64)
    artifact_benchmark_parser.add_argument("--training-shuffle-window-shards", type=int, default=4)
    artifact_benchmark_parser.add_argument("--training-sampling-mode", choices=["span", "random"], default="span")
    artifact_benchmark_parser.add_argument("--training-local-window-size", type=int)
    artifact_benchmark_parser.add_argument("--skip-online-benchmark", action="store_true")
    artifact_benchmark_parser.add_argument("--skip-training-benchmark", action="store_true")
    artifact_benchmark_parser.add_argument("--output-json", type=Path)
    artifact_benchmark_parser.add_argument("--max-analysis-storage-amp", type=float, default=1.3)
    artifact_benchmark_parser.add_argument("--max-final-storage-amp", type=float, default=2.0)
    artifact_benchmark_parser.add_argument("--max-training-storage-amp", type=float, default=2.0)
    artifact_benchmark_parser.add_argument("--max-metadata-query-p95-ms", type=float, default=10.0)
    artifact_benchmark_parser.add_argument("--max-matrix-slice-p95-ms", type=float, default=50.0)
    artifact_benchmark_parser.add_argument("--max-spatial-window-p95-ms", type=float, default=20.0)
    artifact_benchmark_parser.add_argument("--max-spatial-radius-p95-ms", type=float, default=50.0)
    artifact_benchmark_parser.add_argument("--min-training-samples-per-second", type=float, default=50_000.0)
    artifact_benchmark_parser.add_argument("--max-training-span-to-payload-ratio", type=float, default=4.0)
    artifact_benchmark_parser.add_argument("--allow-training-risk-flags", action="store_true")

    spatial_query_parser = subparsers.add_parser(
        "benchmark-spatial-query",
        help="benchmark BioFrame indexed vs no-index spatial query workloads",
    )
    spatial_query_parser.add_argument("manifest", type=Path, help="BioFrame manifest.json or dataset directory")
    spatial_query_parser.add_argument("--iterations", type=int, default=20)
    spatial_query_parser.add_argument("--warmup", type=int, default=3)
    spatial_query_parser.add_argument("--seed", type=int, default=1)
    spatial_query_parser.add_argument("--window-size", type=float)
    spatial_query_parser.add_argument("--radius", type=float)
    spatial_query_parser.add_argument("--feature-count", type=int, default=8)
    spatial_query_parser.add_argument("--max-selected-cells", type=int, default=256)
    spatial_query_parser.add_argument(
        "--spatialdata-baseline",
        default="not_implemented",
        help="status note for reserved SpatialData baseline field",
    )
    spatial_query_parser.add_argument("--output-json", type=Path)

    storage_parser = subparsers.add_parser(
        "storage-report",
        help="report source and materialized layout sizes for a BioFrame manifest",
    )
    storage_parser.add_argument("manifest", type=Path)

    synthetic_parser = subparsers.add_parser(
        "generate-synthetic-h5ad",
        help="generate a sparse synthetic h5ad file for staged pressure tests",
    )
    synthetic_parser.add_argument("path", type=Path)
    synthetic_parser.add_argument("--n-obs", type=int, default=1000)
    synthetic_parser.add_argument("--n-vars", type=int, default=2000)
    synthetic_parser.add_argument("--density", type=float, default=0.001)
    synthetic_parser.add_argument("--n-batches", type=int, default=8)
    synthetic_parser.add_argument("--n-cell-types", type=int, default=16)
    synthetic_parser.add_argument("--seed", type=int, default=1)

    datasetops_init_parser = subparsers.add_parser(
        "datasets-init",
        help="initialize a local DatasetOps workspace",
    )
    datasetops_init_parser.add_argument("root", type=Path)

    datasetops_build_catalog_parser = subparsers.add_parser(
        "datasets-build-catalog",
        help="normalize curated JSON/CSV source lists into a DatasetOps source catalog",
    )
    datasetops_build_catalog_parser.add_argument("output", type=Path)
    datasetops_build_catalog_parser.add_argument("inputs", type=Path, nargs="+")

    datasetops_build_layered_parser = subparsers.add_parser(
        "datasets-build-layered-catalog",
        help="build a layered collection/dataset/sample/asset catalog",
    )
    datasetops_build_layered_parser.add_argument("output", type=Path)
    datasetops_build_layered_parser.add_argument("--collections", type=Path, required=True)
    datasetops_build_layered_parser.add_argument("--datasets", type=Path, required=True)
    datasetops_build_layered_parser.add_argument("--samples", type=Path)
    datasetops_build_layered_parser.add_argument("--assets", type=Path)

    datasetops_layered_to_sources_parser = subparsers.add_parser(
        "datasets-layered-to-sources",
        help="project a layered DatasetOps catalog into a source catalog",
    )
    datasetops_layered_to_sources_parser.add_argument("layered_catalog", type=Path)
    datasetops_layered_to_sources_parser.add_argument("output", type=Path)

    datasetops_merge_layered_parser = subparsers.add_parser(
        "datasets-merge-layered-catalogs",
        help="merge multiple layered DatasetOps catalogs into one catalog",
    )
    datasetops_merge_layered_parser.add_argument("output", type=Path)
    datasetops_merge_layered_parser.add_argument("inputs", type=Path, nargs="+")
    datasetops_merge_layered_parser.add_argument("--review-dir", type=Path)

    datasetops_assemble_monthly_parser = subparsers.add_parser(
        "datasets-assemble-monthly",
        help="assemble watcher layered catalogs into a monthly registry and review gate",
    )
    datasetops_assemble_monthly_parser.add_argument("root", type=Path)
    datasetops_assemble_monthly_parser.add_argument("--month", required=True)
    datasetops_assemble_monthly_parser.add_argument("--layered-catalog", type=Path, action="append", required=True)

    datasetops_release_candidate_parser = subparsers.add_parser(
        "datasets-build-release-candidate",
        help="build a reviewable release candidate from monthly assembly artifacts",
    )
    datasetops_release_candidate_parser.add_argument("root", type=Path)
    datasetops_release_candidate_parser.add_argument("--month", required=True)
    datasetops_release_candidate_parser.add_argument("--version")

    datasetops_materialize_monthly_parser = subparsers.add_parser(
        "datasets-materialize-monthly",
        help="materialize eligible datasets from a monthly layered assembly",
    )
    datasetops_materialize_monthly_parser.add_argument("root", type=Path)
    datasetops_materialize_monthly_parser.add_argument("--month", required=True)
    datasetops_materialize_monthly_parser.add_argument("--max-download-bytes", type=int)

    datasetops_resolve_review_parser = subparsers.add_parser(
        "datasets-resolve-review",
        help="record monthly review overrides and update the assembly gate",
    )
    datasetops_resolve_review_parser.add_argument("root", type=Path)
    datasetops_resolve_review_parser.add_argument("--month", required=True)
    datasetops_resolve_review_parser.add_argument("--allow-reason", action="append", default=[])
    datasetops_resolve_review_parser.add_argument("--reviewer")
    datasetops_resolve_review_parser.add_argument("--notes")

    datasetops_promote_candidate_parser = subparsers.add_parser(
        "datasets-promote-release-candidate",
        help="promote a ready release candidate into formal releases",
    )
    datasetops_promote_candidate_parser.add_argument("root", type=Path)
    datasetops_promote_candidate_parser.add_argument("--version", required=True)

    datasetops_validate_layered_parser = subparsers.add_parser(
        "datasets-validate-layered-catalog",
        help="validate a layered DatasetOps catalog",
    )
    datasetops_validate_layered_parser.add_argument("layered_catalog", type=Path)

    datasetops_watch_htan_parser = subparsers.add_parser(
        "datasets-watch-htan",
        help="build layered DatasetOps tables from local HTAN metadata exports",
    )
    datasetops_watch_htan_parser.add_argument("output_dir", type=Path)
    datasetops_watch_htan_parser.add_argument("--biospecimens", type=Path)
    datasetops_watch_htan_parser.add_argument("--portal-bundle", type=Path)
    datasetops_watch_htan_parser.add_argument("--component-index", type=Path)
    datasetops_watch_htan_parser.add_argument("--file-manifest", type=Path, action="append", default=[])
    datasetops_watch_htan_parser.add_argument("--metadata-dir", type=Path, action="append", default=[])
    datasetops_watch_htan_parser.add_argument("--atlas-id")
    datasetops_watch_htan_parser.add_argument("--atlas-name")

    datasetops_watch_geo_parser = subparsers.add_parser(
        "datasets-watch-geo",
        help="build layered DatasetOps tables from local GEO manifest exports",
    )
    datasetops_watch_geo_parser.add_argument("output_dir", type=Path)
    datasetops_watch_geo_parser.add_argument("--manifest", type=Path, action="append", required=True)

    datasetops_export_geo_parser = subparsers.add_parser(
        "datasets-export-geo-series-manifest",
        help="export GEO GSE SOFT metadata as a DatasetOps watcher manifest",
    )
    datasetops_export_geo_parser.add_argument("output", type=Path)
    datasetops_export_geo_parser.add_argument("--accession", action="append", default=[])
    datasetops_export_geo_parser.add_argument(
        "--accession-manifest",
        type=Path,
        action="append",
        default=[],
        help="TSV/CSV discovery manifest with a series_accession/accession/GSE column",
    )
    datasetops_export_geo_parser.add_argument(
        "--geo-text-url-template",
        default="https://ftp.ncbi.nlm.nih.gov/geo/series/{series_bucket}/{accession}/soft/{accession}_family.soft.gz",
    )

    datasetops_search_geo_parser = subparsers.add_parser(
        "datasets-search-geo-series-manifest",
        help="search NCBI GEO for GSE accessions and write a monthly discovery manifest",
    )
    datasetops_search_geo_parser.add_argument("output", type=Path)
    datasetops_search_geo_parser.add_argument("--query", required=True)
    datasetops_search_geo_parser.add_argument("--limit", type=int, default=25)
    datasetops_search_geo_parser.add_argument(
        "--esearch-url",
        default="https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
    )
    datasetops_search_geo_parser.add_argument(
        "--esummary-url",
        default="https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
    )
    datasetops_search_geo_parser.add_argument("--email")
    datasetops_search_geo_parser.add_argument("--api-key")

    datasetops_watch_cellxgene_parser = subparsers.add_parser(
        "datasets-watch-cellxgene",
        help="build layered DatasetOps tables from local CELLxGENE metadata exports",
    )
    datasetops_watch_cellxgene_parser.add_argument("output_dir", type=Path)
    datasetops_watch_cellxgene_parser.add_argument("--manifest", type=Path, action="append", required=True)

    datasetops_export_cellxgene_parser = subparsers.add_parser(
        "datasets-export-cellxgene-discover-manifest",
        help="export a CELLxGENE Discover API snapshot as a DatasetOps watcher manifest",
    )
    datasetops_export_cellxgene_parser.add_argument("output", type=Path)
    datasetops_export_cellxgene_parser.add_argument("--api-url", default="https://api.cellxgene.cziscience.com/curation/v1/collections")
    datasetops_export_cellxgene_parser.add_argument("--collection-id", action="append", default=[])
    datasetops_export_cellxgene_parser.add_argument("--limit-collections", type=int)
    datasetops_export_cellxgene_parser.add_argument("--limit-datasets", type=int)
    datasetops_export_cellxgene_parser.add_argument("--max-asset-bytes", type=int)
    datasetops_export_cellxgene_parser.add_argument("--redistributable", action="store_true")
    datasetops_export_cellxgene_parser.add_argument("--license", default="unknown")

    datasetops_export_zenodo_parser = subparsers.add_parser(
        "datasets-export-zenodo-records-manifest",
        help="export Zenodo record files as a curated public asset manifest",
    )
    datasetops_export_zenodo_parser.add_argument("output", type=Path)
    datasetops_export_zenodo_parser.add_argument("--record-id", action="append", required=True)
    datasetops_export_zenodo_parser.add_argument("--api-url-template", default="https://zenodo.org/api/records/{record_id}")
    datasetops_export_zenodo_parser.add_argument("--include-file-pattern", action="append", default=[])
    datasetops_export_zenodo_parser.add_argument("--max-asset-bytes", type=int)

    datasetops_search_zenodo_parser = subparsers.add_parser(
        "datasets-search-zenodo-records-manifest",
        help="search Zenodo and export matching files as a curated public asset manifest",
    )
    datasetops_search_zenodo_parser.add_argument("output", type=Path)
    datasetops_search_zenodo_parser.add_argument("--query", required=True)
    datasetops_search_zenodo_parser.add_argument("--search-url", default="https://zenodo.org/api/records")
    datasetops_search_zenodo_parser.add_argument("--size", type=int, default=25)
    datasetops_search_zenodo_parser.add_argument("--sort", default="mostrecent")
    datasetops_search_zenodo_parser.add_argument("--include-file-pattern", action="append", default=[])
    datasetops_search_zenodo_parser.add_argument("--max-asset-bytes", type=int)
    datasetops_search_zenodo_parser.add_argument("--allow-non-redistributable", action="store_true")
    datasetops_search_zenodo_parser.add_argument("--allow-incomplete-asset-metadata", action="store_true")

    datasetops_watch_curated_assets_parser = subparsers.add_parser(
        "datasets-watch-curated-assets",
        help="build layered DatasetOps tables from curator-maintained public asset manifests",
    )
    datasetops_watch_curated_assets_parser.add_argument("output_dir", type=Path)
    datasetops_watch_curated_assets_parser.add_argument("--manifest", type=Path, action="append", required=True)
    datasetops_watch_curated_assets_parser.add_argument("--default-collection-id", default="curated_public_assets")
    datasetops_watch_curated_assets_parser.add_argument(
        "--default-collection-title",
        default="Curated public omics assets",
    )

    datasetops_audit_curated_assets_parser = subparsers.add_parser(
        "datasets-audit-curated-assets",
        help="audit curator-maintained public asset manifests before monthly release",
    )
    datasetops_audit_curated_assets_parser.add_argument("--manifest", type=Path, action="append", required=True)
    datasetops_audit_curated_assets_parser.add_argument("--report", type=Path)
    datasetops_audit_curated_assets_parser.add_argument("--allow-empty-materializable", action="store_true")

    datasetops_triage_curated_assets_parser = subparsers.add_parser(
        "datasets-triage-curated-assets",
        help="score curated public asset manifests for materialization priority",
    )
    datasetops_triage_curated_assets_parser.add_argument("--manifest", type=Path, action="append", required=True)
    datasetops_triage_curated_assets_parser.add_argument("--report", type=Path)
    datasetops_triage_curated_assets_parser.add_argument("--max-recommended-bytes", type=int, default=1_000_000_000)
    datasetops_triage_curated_assets_parser.add_argument("--top-n", type=int)

    datasetops_enrich_curated_assets_parser = subparsers.add_parser(
        "datasets-enrich-curated-assets",
        help="fill checksum, checksum_algorithm, and bytes for curated manifest rows with local_path",
    )
    datasetops_enrich_curated_assets_parser.add_argument("input", type=Path)
    datasetops_enrich_curated_assets_parser.add_argument("output", type=Path)
    datasetops_enrich_curated_assets_parser.add_argument("--overwrite", action="store_true")
    datasetops_enrich_curated_assets_parser.add_argument("--download-sources", action="store_true")
    datasetops_enrich_curated_assets_parser.add_argument("--download-dir", type=Path)
    datasetops_enrich_curated_assets_parser.add_argument("--max-download-bytes", type=int)

    datasetops_run_curated_assets_parser = subparsers.add_parser(
        "datasets-run-curated-assets-monthly-release",
        help="audit curated manifests, build their layered catalog, then run a monthly release",
    )
    datasetops_run_curated_assets_parser.add_argument("root", type=Path)
    datasetops_run_curated_assets_parser.add_argument("--month", required=True)
    datasetops_run_curated_assets_parser.add_argument("--version")
    datasetops_run_curated_assets_parser.add_argument("--manifest", type=Path, action="append", required=True)
    datasetops_run_curated_assets_parser.add_argument("--watcher-output-dir", type=Path)
    datasetops_run_curated_assets_parser.add_argument("--layered-catalog", type=Path, action="append", default=[])
    datasetops_run_curated_assets_parser.add_argument("--allow-review-reason", action="append", default=[])
    datasetops_run_curated_assets_parser.add_argument("--reviewer")
    datasetops_run_curated_assets_parser.add_argument("--notes")
    datasetops_run_curated_assets_parser.add_argument("--max-download-bytes", type=int)
    datasetops_run_curated_assets_parser.add_argument("--min-materialized", type=int, default=0)
    datasetops_run_curated_assets_parser.add_argument("--min-spatial-materialized", type=int, default=0)
    datasetops_run_curated_assets_parser.add_argument("--require-recipe", action="store_true")

    datasetops_run_curated_assets_config_parser = subparsers.add_parser(
        "datasets-run-curated-assets-config",
        help="run a configured curated asset monthly release from a JSON config",
    )
    datasetops_run_curated_assets_config_parser.add_argument("config", type=Path)

    datasetops_discover_parser = subparsers.add_parser(
        "datasets-discover",
        help="build monthly candidates from a source catalog",
    )
    datasetops_discover_parser.add_argument("root", type=Path)
    datasetops_discover_parser.add_argument("source_catalog", type=Path)
    datasetops_discover_parser.add_argument("--month", required=True)

    datasetops_triage_parser = subparsers.add_parser(
        "datasets-triage",
        help="triage monthly candidates into the DatasetOps registry",
    )
    datasetops_triage_parser.add_argument("root", type=Path)
    datasetops_triage_parser.add_argument("--month", required=True)

    datasetops_ingest_parser = subparsers.add_parser(
        "datasets-ingest",
        help="archive source files for a monthly DatasetOps run",
    )
    datasetops_ingest_parser.add_argument("root", type=Path)
    datasetops_ingest_parser.add_argument("--month", required=True)
    datasetops_ingest_parser.add_argument("--max-download-bytes", type=int)

    datasetops_convert_parser = subparsers.add_parser(
        "datasets-convert",
        help="convert monthly DatasetOps sources into canonical BioFrame layouts",
    )
    datasetops_convert_parser.add_argument("root", type=Path)
    datasetops_convert_parser.add_argument("--month", required=True)

    datasetops_validate_parser = subparsers.add_parser(
        "datasets-validate",
        help="validate monthly DatasetOps canonical layouts",
    )
    datasetops_validate_parser.add_argument("root", type=Path)
    datasetops_validate_parser.add_argument("--month", required=True)

    datasetops_review_parser = subparsers.add_parser(
        "datasets-review",
        help="write the monthly DatasetOps manual review queue",
    )
    datasetops_review_parser.add_argument("root", type=Path)
    datasetops_review_parser.add_argument("--month", required=True)

    datasetops_release_parser = subparsers.add_parser(
        "datasets-release",
        help="build a versioned DatasetOps collection release",
    )
    datasetops_release_parser.add_argument("root", type=Path)
    datasetops_release_parser.add_argument("--month", required=True)
    datasetops_release_parser.add_argument("--version")

    datasetops_diff_parser = subparsers.add_parser(
        "datasets-diff",
        help="rebuild diff artifacts for an existing DatasetOps release",
    )
    datasetops_diff_parser.add_argument("root", type=Path)
    datasetops_diff_parser.add_argument("--version", required=True)

    datasetops_audit_release_parser = subparsers.add_parser(
        "datasets-audit-release",
        help="audit a promoted DatasetOps release for publication gates",
    )
    datasetops_audit_release_parser.add_argument("root", type=Path)
    datasetops_audit_release_parser.add_argument("--version", required=True)
    datasetops_audit_release_parser.add_argument("--min-materialized", type=int, default=0)
    datasetops_audit_release_parser.add_argument("--min-spatial-materialized", type=int, default=0)
    datasetops_audit_release_parser.add_argument("--min-single-cell-records", type=int, default=0)
    datasetops_audit_release_parser.add_argument("--min-spatial-records", type=int, default=0)
    datasetops_audit_release_parser.add_argument("--require-recipe", action="store_true")
    datasetops_audit_release_parser.add_argument("--no-license-evidence", action="store_true")
    datasetops_audit_release_parser.add_argument("--no-checksums", action="store_true")

    datasetops_update_release_index_parser = subparsers.add_parser(
        "datasets-update-release-index",
        help="rebuild public DatasetOps release index and latest pointer",
    )
    datasetops_update_release_index_parser.add_argument("root", type=Path)

    datasetops_verify_bundle_parser = subparsers.add_parser(
        "datasets-verify-release-bundle",
        help="verify a release bundle_manifest.json against local files",
    )
    datasetops_verify_bundle_parser.add_argument("root", type=Path)
    datasetops_verify_bundle_parser.add_argument("--version", required=True)

    datasetops_run_layered_release_parser = subparsers.add_parser(
        "datasets-run-layered-monthly-release",
        help="run assembly, review, materialization, candidate, promotion, and audit for layered catalogs",
    )
    datasetops_run_layered_release_parser.add_argument("root", type=Path)
    datasetops_run_layered_release_parser.add_argument("--month", required=True)
    datasetops_run_layered_release_parser.add_argument("--version")
    datasetops_run_layered_release_parser.add_argument("--layered-catalog", type=Path, action="append", required=True)
    datasetops_run_layered_release_parser.add_argument("--allow-review-reason", action="append", default=[])
    datasetops_run_layered_release_parser.add_argument("--reviewer")
    datasetops_run_layered_release_parser.add_argument("--notes")
    datasetops_run_layered_release_parser.add_argument("--max-download-bytes", type=int)
    datasetops_run_layered_release_parser.add_argument("--min-materialized", type=int, default=0)
    datasetops_run_layered_release_parser.add_argument("--min-spatial-materialized", type=int, default=0)
    datasetops_run_layered_release_parser.add_argument("--min-single-cell-records", type=int, default=0)
    datasetops_run_layered_release_parser.add_argument("--min-spatial-records", type=int, default=0)
    datasetops_run_layered_release_parser.add_argument("--require-recipe", action="store_true")

    datasetops_run_parser = subparsers.add_parser(
        "datasets-run-monthly",
        help="run the local DatasetOps MVP end to end",
    )
    datasetops_run_parser.add_argument("root", type=Path)
    datasetops_run_parser.add_argument("source_catalog", type=Path)
    datasetops_run_parser.add_argument("--month", required=True)
    datasetops_run_parser.add_argument("--version")

    args = parser.parse_args(argv)

    if args.command == "validate":
        return _validate(args.manifest)
    if args.command == "workloads":
        print(workload_table())
        return 0
    if args.command == "readiness":
        return _readiness(args.manifest)
    if args.command == "status":
        return _status(args.manifest)
    if args.command == "inspect":
        return _inspect_dataset(args.manifest)
    if args.command == "verify-roundtrip":
        return _verify_roundtrip(args)
    if args.command == "compare-h5ad-structure":
        return _compare_h5ad_structure(args)
    if args.command == "benchmark-analysis-smoke":
        return _benchmark_analysis_smoke(args.manifest, metadata_column=args.metadata_column)
    if args.command == "benchmark-analysis":
        return _benchmark_analysis(args)
    if args.command == "benchmark-online-query":
        return _benchmark_online_query(args)
    if args.command == "benchmark-dataloader-sim":
        return _benchmark_dataloader_sim(args)
    if args.command == "write-training-shards":
        return _write_training_shards(args)
    if args.command == "audit-training-shards":
        return _audit_training_shards(args)
    if args.command == "export-h5ad":
        return _export_h5ad(args)
    if args.command == "roundtrip-h5ad":
        return _roundtrip_h5ad(args)
    if args.command == "benchmark-training-shards":
        return _benchmark_training_shards(args)
    if args.command == "benchmark-e2e":
        return _benchmark_e2e(args)
    if args.command == "benchmark-artifact":
        return _benchmark_artifact(args)
    if args.command == "benchmark-spatial-query":
        return _benchmark_spatial_query(args)
    if args.command == "deliver-h5ad":
        return _deliver_h5ad(args)
    if args.command == "audit-delivery-source":
        return _audit_delivery_source(args)
    if args.command == "storage-report":
        return _storage_report(args.manifest)
    if args.command == "generate-synthetic-h5ad":
        return _generate_synthetic_h5ad(args)
    if args.command == "import":
        return _materialize_h5ad_analysis(
            args.source,
            args.output_dir,
            dataset_id=args.dataset_id,
            dataset_version=args.dataset_version,
            created_at=args.created_at,
            row_group_size=args.row_group_size,
            profile=args.profile,
            metadata_index=args.metadata_index,
        )
    if args.command == "prepare-xenium-h5ad":
        return _prepare_xenium_h5ad(args)
    if args.command == "import-xenium":
        return _import_xenium(args)
    if args.command == "deliver-xenium":
        return _deliver_xenium(args)
    if args.command == "summarize-deliveries":
        return _summarize_deliveries(args)
    if args.command == "audit-delivery-drift":
        return _audit_delivery_drift(args)
    if args.command == "audit-delivery-baseline":
        return _audit_delivery_baseline(args)
    if args.command == "package-delivery-evidence":
        return _package_delivery_evidence(args)
    if args.command == "verify-delivery-evidence":
        return _verify_delivery_evidence(args)
    if args.command == "archive-delivery-evidence":
        return _archive_delivery_evidence(args)
    if args.command == "verify-delivery-evidence-archive":
        return _verify_delivery_evidence_archive(args)
    if args.command == "archive-delivery-baseline":
        return _archive_delivery_baseline(args)
    if args.command == "verify-delivery-baseline-archive":
        return _verify_delivery_baseline_archive(args)
    if args.command == "verify-delivery-package":
        return _verify_delivery_package(args)
    if args.command == "write-delivery-release-manifest":
        return _write_delivery_release_manifest(args)
    if args.command == "verify-delivery-release-manifest":
        return _verify_delivery_release_manifest(args)
    if args.command == "package-delivery-release":
        return _package_delivery_release(args)
    if args.command == "archive-delivery-release":
        return _archive_delivery_release(args)
    if args.command == "verify-delivery-release-archive":
        return _verify_delivery_release_archive(args)
    if args.command == "build-delivery-release":
        return _build_delivery_release_command(args)
    if args.command == "verify-delivery-release-index":
        return _verify_delivery_release_index(args)
    if args.command == "archive-delivery-release-dir":
        return _archive_delivery_release_dir(args)
    if args.command == "verify-delivery-release-dir-archive":
        return _verify_delivery_release_dir_archive(args)
    if args.command == "summarize-delivery-release":
        return _summarize_delivery_release(args)
    if args.command == "compare-delivery-release-summaries":
        return _compare_delivery_release_summaries(args)
    if args.command == "accept-delivery-release":
        return _accept_delivery_release(args)
    if args.command == "write-delivery-acceptance-spec":
        return _write_delivery_acceptance_spec(args)
    if args.command == "audit-delivery-acceptance-spec":
        return _audit_delivery_acceptance_spec(args)
    if args.command == "accept-delivery-release-spec":
        return _accept_delivery_release_spec(args)
    if args.command == "promote-delivery-baseline":
        return _promote_delivery_baseline(args)
    if args.command == "fetch-cellxgene-census":
        return _fetch_cellxgene_census(args)
    if args.command == "acquire-cellxgene-census":
        return _acquire_cellxgene_census(args)
    if args.command == "summarize-cellxgene-acquisition":
        return _summarize_cellxgene_acquisition(args)
    if args.command == "optimize":
        return _optimize(args)
    if args.command == "evict":
        return _evict(args)
    if args.command == "datasets-init":
        return _datasetops_init(args)
    if args.command == "datasets-build-catalog":
        return _datasetops_build_catalog(args)
    if args.command == "datasets-build-layered-catalog":
        return _datasetops_build_layered_catalog(args)
    if args.command == "datasets-layered-to-sources":
        return _datasetops_layered_to_sources(args)
    if args.command == "datasets-merge-layered-catalogs":
        return _datasetops_merge_layered_catalogs(args)
    if args.command == "datasets-assemble-monthly":
        return _datasetops_assemble_monthly(args)
    if args.command == "datasets-build-release-candidate":
        return _datasetops_build_release_candidate(args)
    if args.command == "datasets-materialize-monthly":
        return _datasetops_materialize_monthly(args)
    if args.command == "datasets-resolve-review":
        return _datasetops_resolve_review(args)
    if args.command == "datasets-promote-release-candidate":
        return _datasetops_promote_release_candidate(args)
    if args.command == "datasets-validate-layered-catalog":
        return _datasetops_validate_layered_catalog(args)
    if args.command == "datasets-watch-htan":
        return _datasetops_watch_htan(args)
    if args.command == "datasets-watch-geo":
        return _datasetops_watch_geo(args)
    if args.command == "datasets-export-geo-series-manifest":
        return _datasetops_export_geo_series_manifest(args)
    if args.command == "datasets-search-geo-series-manifest":
        return _datasetops_search_geo_series_manifest(args)
    if args.command == "datasets-watch-cellxgene":
        return _datasetops_watch_cellxgene(args)
    if args.command == "datasets-export-cellxgene-discover-manifest":
        return _datasetops_export_cellxgene_discover_manifest(args)
    if args.command == "datasets-export-zenodo-records-manifest":
        return _datasetops_export_zenodo_records_manifest(args)
    if args.command == "datasets-search-zenodo-records-manifest":
        return _datasetops_search_zenodo_records_manifest(args)
    if args.command == "datasets-watch-curated-assets":
        return _datasetops_watch_curated_assets(args)
    if args.command == "datasets-audit-curated-assets":
        return _datasetops_audit_curated_assets(args)
    if args.command == "datasets-triage-curated-assets":
        return _datasetops_triage_curated_assets(args)
    if args.command == "datasets-enrich-curated-assets":
        return _datasetops_enrich_curated_assets(args)
    if args.command == "datasets-run-curated-assets-monthly-release":
        return _datasetops_run_curated_assets_monthly_release(args)
    if args.command == "datasets-run-curated-assets-config":
        return _datasetops_run_curated_assets_config(args)
    if args.command == "datasets-discover":
        return _datasetops_discover(args)
    if args.command == "datasets-triage":
        return _datasetops_triage(args)
    if args.command == "datasets-ingest":
        return _datasetops_ingest(args)
    if args.command == "datasets-convert":
        return _datasetops_convert(args)
    if args.command == "datasets-validate":
        return _datasetops_validate(args)
    if args.command == "datasets-review":
        return _datasetops_review(args)
    if args.command == "datasets-release":
        return _datasetops_release(args)
    if args.command == "datasets-diff":
        return _datasetops_diff(args)
    if args.command == "datasets-audit-release":
        return _datasetops_audit_release(args)
    if args.command == "datasets-update-release-index":
        return _datasetops_update_release_index(args)
    if args.command == "datasets-verify-release-bundle":
        return _datasetops_verify_release_bundle(args)
    if args.command == "datasets-run-layered-monthly-release":
        return _datasetops_run_layered_monthly_release(args)
    if args.command == "datasets-run-monthly":
        return _datasetops_run_monthly(args)
    if args.command == "inspect-h5ad":
        return _inspect_h5ad(args.path, args.dataset_id)
    if args.command == "discover-h5ad":
        return _discover_h5ad(
            args.roots,
            min_size_bytes=args.min_size_bytes,
            min_obs=args.min_obs,
            min_vars=args.min_vars,
            target_obs=args.target_obs,
            target_tolerance=args.target_tolerance,
            filename_contains=tuple(args.filename_contains),
            ignore_invalid=args.ignore_invalid,
            include_sha256=args.sha256,
            output_json=args.output_json,
        )
    if args.command == "benchmark-discovered-h5ad":
        return _benchmark_discovered_h5ad(args)
    if args.command == "plan-h5ad-summary":
        return _plan_h5ad_summary(
            args.summary,
            emit_manifest=args.manifest,
            dataset_version=args.dataset_version,
            created_at=args.created_at,
        )
    if args.command == "materialize-h5ad-analysis":
        return _materialize_h5ad_analysis(
            args.source,
            args.output_dir,
            dataset_id=args.dataset_id,
            dataset_version=args.dataset_version,
            created_at=args.created_at,
            row_group_size=args.row_group_size,
            profile=args.profile,
            metadata_index=args.metadata_index,
        )

    parser.error(f"unknown command: {args.command}")
    return 2


def _validate(path: Path) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        manifest = validate_manifest(data)
    except Exception as exc:
        print(f"invalid manifest: {exc}", file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "status": "ok",
                "dataset_id": manifest.dataset_id,
                "dataset_version": manifest.dataset_version,
                "layout_ids": manifest.layout_ids,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _inspect_h5ad(path: Path, dataset_id: str | None) -> int:
    plan = inspect_h5ad(path, dataset_id=dataset_id)
    print(json.dumps(plan.to_dict(), indent=2, sort_keys=True))
    return 2 if plan.is_blocked else 0


def _discover_h5ad(
    roots: list[Path],
    *,
    min_size_bytes: int,
    min_obs: int,
    min_vars: int,
    target_obs: int | None,
    target_tolerance: int,
    filename_contains: tuple[str, ...],
    ignore_invalid: bool,
    include_sha256: bool,
    output_json: Path | None,
) -> int:
    report = _discover_h5ad_report(
        roots,
        min_size_bytes=min_size_bytes,
        min_obs=min_obs,
        min_vars=min_vars,
        target_obs=target_obs,
        target_tolerance=target_tolerance,
        filename_contains=filename_contains,
        ignore_invalid=ignore_invalid,
        include_sha256=include_sha256,
    )
    _emit_json_report(report, output_json)
    return 0


def _discover_h5ad_report(
    roots: list[Path],
    *,
    min_size_bytes: int,
    min_obs: int,
    min_vars: int,
    target_obs: int | None,
    target_tolerance: int,
    filename_contains: tuple[str, ...],
    ignore_invalid: bool,
    include_sha256: bool,
) -> dict[str, object]:
    records: list[dict[str, object]] = []
    target_misses: list[dict[str, object]] = []
    errors: list[dict[str, object]] = []
    for root in roots:
        candidates = [root] if root.is_file() else sorted(root.rglob("*.h5ad"))
        for path in candidates:
            if path.suffix != ".h5ad":
                continue
            size_bytes = path.stat().st_size
            if size_bytes < int(min_size_bytes):
                continue
            if filename_contains and not all(token in path.name for token in filename_contains):
                continue
            try:
                record = _quick_h5ad_record(path, include_sha256=include_sha256)
            except Exception as exc:
                if not ignore_invalid:
                    errors.append(
                        {
                            "path": str(path),
                            "size_bytes": size_bytes,
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
                continue
            n_obs = int(record.get("n_obs") or 0)
            n_vars = int(record.get("n_vars") or 0)
            if target_obs is not None:
                delta = n_obs - int(target_obs)
                record["target_obs"] = int(target_obs)
                record["target_delta_obs"] = delta
                record["target_abs_delta_obs"] = abs(delta)
                record["target_delta_fraction"] = delta / float(target_obs) if int(target_obs) else None
            if n_obs < int(min_obs):
                continue
            if n_vars < int(min_vars):
                continue
            if target_obs is not None and abs(n_obs - int(target_obs)) > int(target_tolerance):
                target_misses.append(record)
                continue
            records.append(record)
    records.sort(key=lambda item: (-int(item.get("n_obs") or 0), str(item.get("path"))))
    target_misses.sort(key=lambda item: (abs(int(item.get("target_delta_obs") or 0)), str(item.get("path"))))
    return {
        "roots": [str(root) for root in roots],
        "filters": {
            "min_size_bytes": min_size_bytes,
            "min_obs": min_obs,
            "min_vars": min_vars,
            "target_obs": target_obs,
            "target_tolerance": target_tolerance,
            "filename_contains": list(filename_contains),
            "ignore_invalid": ignore_invalid,
            "sha256": include_sha256,
        },
        "count": len(records),
        "records": records,
        "target_miss_count": len(target_misses),
        "target_misses": target_misses[:20],
        "errors": errors,
    }


def _audit_delivery_source(args: argparse.Namespace) -> int:
    report = _build_delivery_source_audit(args.summary, include_sha256=args.sha256)
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_source_audit_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _build_delivery_source_audit(summary_path: Path, *, include_sha256: bool) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "schema_version": "bioframe.delivery_source_audit.v1",
            "status": "fail",
            "summary_path": str(summary_path),
            "include_sha256": include_sha256,
            "failures": [f"summary_read_error={exc}"],
            "warnings": [],
            "expected_source": {},
            "observed_source": {},
            "checks": [],
        }
    if not isinstance(summary, dict):
        failures.append("summary_not_object")
        source = {}
    else:
        source = summary.get("source", {})
        if not isinstance(source, dict):
            failures.append("source_not_object")
            source = {}
    source_path_value = source.get("path")
    checks: list[dict[str, object]] = []
    observed: dict[str, object] = {}
    if not source_path_value:
        failures.append("source_path_missing")
    else:
        source_path = Path(str(source_path_value))
        if not source_path.exists():
            failures.append("source_missing")
        elif not source_path.is_file():
            failures.append("source_not_file")
        else:
            try:
                observed = _quick_h5ad_record(source_path, include_sha256=include_sha256)
            except Exception as exc:
                failures.append(f"source_read_error={type(exc).__name__}: {exc}")
    if observed:
        for key in ("path", "name", "size_bytes", "modified_time_utc", "n_obs", "n_vars", "x_shape", "raw_x_shape"):
            check = _delivery_source_field_check(source, observed, key)
            checks.append(check)
            if check["status"] == "fail":
                failures.append(str(check["reason"]))
            elif check["status"] == "warn":
                warnings.append(str(check["reason"]))
        expected_sha = source.get("sha256")
        observed_sha = observed.get("sha256")
        if expected_sha and observed_sha:
            check = _delivery_source_field_check(source, observed, "sha256")
            checks.append(check)
            if check["status"] == "fail":
                failures.append(str(check["reason"]))
        elif expected_sha and not observed_sha:
            warnings.append("sha256_expected_but_not_computed")
            checks.append(
                {
                    "field": "sha256",
                    "status": "warn",
                    "expected": expected_sha,
                    "observed": None,
                    "reason": "sha256_expected_but_not_computed",
                }
            )
        elif include_sha256 and observed_sha:
            checks.append(
                {
                    "field": "sha256",
                    "status": "pass",
                    "expected": None,
                    "observed": observed_sha,
                    "reason": "observed_sha256_recorded",
                }
            )
        else:
            checks.append(
                {
                    "field": "sha256",
                    "status": "skip",
                    "expected": expected_sha,
                    "observed": observed_sha,
                    "reason": "sha256_not_requested",
                }
            )
    return {
        "schema_version": "bioframe.delivery_source_audit.v1",
        "status": "pass" if not failures else "fail",
        "summary_path": str(summary_path),
        "dataset_id": summary.get("dataset_id") if isinstance(summary, dict) else None,
        "include_sha256": include_sha256,
        "expected_source": source,
        "observed_source": observed,
        "checks": checks,
        "failures": list(dict.fromkeys(failures)),
        "warnings": list(dict.fromkeys(warnings)),
    }


def _delivery_source_field_check(
    expected_source: dict[str, object],
    observed_source: dict[str, object],
    field: str,
) -> dict[str, object]:
    expected = expected_source.get(field)
    observed = observed_source.get(field)
    if expected is None and observed is None:
        status = "skip"
        reason = f"{field}:both_missing"
    elif expected is None:
        status = "warn"
        reason = f"{field}:missing_in_summary"
    elif observed is None:
        status = "fail"
        reason = f"{field}:missing_in_source"
    elif expected == observed:
        status = "pass"
        reason = "ok"
    else:
        status = "fail"
        reason = f"{field}:mismatch"
    return {
        "field": field,
        "status": status,
        "expected": expected,
        "observed": observed,
        "reason": reason,
    }


def _delivery_source_audit_markdown(report: dict[str, object]) -> str:
    lines = [
        "# BioFrame Delivery Source Audit",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| dataset id | {_md_value(report.get('dataset_id'))} |",
        f"| summary | {_md_value(report.get('summary_path'))} |",
        f"| include sha256 | {_md_value(report.get('include_sha256'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
        "## Checks",
        "",
        "| Field | Status | Expected | Observed | Reason |",
        "|---|---|---|---|---|",
    ]
    checks = report.get("checks", [])
    if not isinstance(checks, list):
        checks = []
    for check in checks:
        if not isinstance(check, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(check.get("field")),
                    _md_value(check.get("status")),
                    _md_value(check.get("expected")),
                    _md_value(check.get("observed")),
                    _md_value(check.get("reason")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _benchmark_discovered_h5ad(args: argparse.Namespace) -> int:
    discovery = _discover_h5ad_report(
        args.roots,
        min_size_bytes=args.min_size_bytes,
        min_obs=args.min_obs,
        min_vars=args.min_vars,
        target_obs=args.target_obs,
        target_tolerance=args.target_tolerance,
        filename_contains=tuple(args.filename_contains),
        ignore_invalid=args.ignore_invalid,
        include_sha256=args.sha256,
    )
    records = discovery.get("records", [])
    if not isinstance(records, list) or not records:
        report = {
            "status": "no_candidate",
            "discovery": discovery,
            "message": "no h5ad matched the requested discovery filters",
        }
        _emit_json_report(report, args.output_json)
        return 0

    selected = records[0]
    source = Path(str(selected["path"]))
    dataset_id = args.dataset_id or source.stem
    roundtrip_export_path = args.roundtrip_export_path
    if roundtrip_export_path is None:
        roundtrip_export_path = args.output_dir.with_suffix(".roundtrip.h5ad")
    e2e_args = argparse.Namespace(
        source=source,
        output_dir=args.output_dir,
        dataset_id=dataset_id,
        delivery_profile=args.delivery_profile,
        row_group_size=args.row_group_size,
        metadata_index=args.metadata_index,
        online_iterations=args.online_iterations,
        online_warmup=args.online_warmup,
        online_filter_column=args.online_filter_column,
        feature_count=args.feature_count,
        max_selected_cells=args.max_selected_cells,
        shard_size=args.shard_size,
        n_length_bins=args.n_length_bins,
        metadata_columns=args.metadata_columns,
        split_columns=args.split_columns,
        val_fraction=args.val_fraction,
        test_fraction=args.test_fraction,
        split_seed=args.split_seed,
        training_workers=args.training_workers,
        training_batches_per_worker=args.training_batches_per_worker,
        training_batch_size=args.training_batch_size,
        training_shuffle_window_shards=args.training_shuffle_window_shards,
        training_sampling_mode=args.training_sampling_mode,
        training_local_window_size=args.training_local_window_size,
        skip_training_benchmark=args.skip_training_benchmark,
        roundtrip_export_path=roundtrip_export_path,
        output_json=args.output_json,
        max_analysis_storage_amp=args.max_analysis_storage_amp,
        max_final_storage_amp=args.max_final_storage_amp,
        max_training_storage_amp=args.max_training_storage_amp,
        max_metadata_query_p95_ms=args.max_metadata_query_p95_ms,
        max_matrix_slice_p95_ms=args.max_matrix_slice_p95_ms,
        max_spatial_window_p95_ms=args.max_spatial_window_p95_ms,
        max_spatial_radius_p95_ms=args.max_spatial_radius_p95_ms,
        min_training_samples_per_second=args.min_training_samples_per_second,
        max_training_span_to_payload_ratio=args.max_training_span_to_payload_ratio,
        allow_training_risk_flags=args.allow_training_risk_flags,
        discovery={
            "selected": selected,
            "filters": discovery.get("filters", {}),
            "roots": discovery.get("roots", []),
            "candidate_count": len(records),
        },
    )
    return _benchmark_e2e(e2e_args)


def _deliver_h5ad(args: argparse.Namespace) -> int:
    discovery = _discover_h5ad_report(
        args.roots,
        min_size_bytes=args.min_size_bytes,
        min_obs=args.min_obs,
        min_vars=args.min_vars,
        target_obs=args.target_obs,
        target_tolerance=args.target_tolerance,
        filename_contains=tuple(args.filename_contains),
        ignore_invalid=args.ignore_invalid,
        include_sha256=args.sha256,
    )
    records = discovery.get("records", [])
    if not isinstance(records, list) or not records:
        report = {
            "status": "no_candidate",
            "delivery_mode": "discovery_only",
            "discovery": discovery,
            "runtime_environment": _runtime_environment(),
            "message": "no h5ad matched the requested delivery filters",
        }
        _emit_delivery_summaries(
            report,
            getattr(args, "summary_json", None),
            getattr(args, "summary_md", None),
        )
        _emit_json_report(report, args.output_json)
        return 0

    selected = records[0]
    source = Path(str(selected["path"]))
    dataset_id = args.dataset_id or source.stem
    roundtrip_export_path = args.roundtrip_export_path or args.output_dir.with_suffix(".roundtrip.h5ad")
    manifest_path = args.output_dir / "manifest.json"
    storage_preflight = _delivery_storage_preflight(
        output_dir=args.output_dir,
        source_record=selected,
        min_free_bytes=getattr(args, "min_free_bytes", None),
    )
    if storage_preflight.get("status") == "low_space":
        report = {
            "status": "blocked_storage_preflight",
            "delivery_mode": "storage_preflight",
            "discovery": discovery,
            "selected": selected,
            "source_path": str(source),
            "output_dir": str(args.output_dir),
            "storage_preflight": storage_preflight,
            "runtime_environment": _runtime_environment(),
            "message": "output filesystem free space is below --min-free-bytes",
        }
        _emit_delivery_summaries(
            report,
            getattr(args, "summary_json", None),
            getattr(args, "summary_md", None),
        )
        _emit_json_report(report, args.output_json)
        return 1
    if manifest_path.exists() and not args.force_rebuild:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if args.force_export or not roundtrip_export_path.exists():
                export_h5ad_analysis(manifest, root=args.output_dir, output_path=roundtrip_export_path)
            audit_args = argparse.Namespace(
                manifest=manifest_path,
                source=source,
                exported=roundtrip_export_path,
                delivery_profile=args.delivery_profile,
                online_iterations=args.online_iterations,
                online_warmup=args.online_warmup,
                online_filter_column=args.online_filter_column,
                feature_count=args.feature_count,
                max_selected_cells=args.max_selected_cells,
                training_workers=args.training_workers,
                training_batches_per_worker=args.training_batches_per_worker,
                training_batch_size=args.training_batch_size,
                training_shuffle_window_shards=args.training_shuffle_window_shards,
                training_sampling_mode=args.training_sampling_mode,
                training_local_window_size=args.training_local_window_size,
                skip_online_benchmark=False,
                skip_training_benchmark=args.skip_training_benchmark,
                output_json=None,
                max_analysis_storage_amp=args.max_analysis_storage_amp,
                max_final_storage_amp=args.max_final_storage_amp,
                max_training_storage_amp=args.max_training_storage_amp,
                max_metadata_query_p95_ms=args.max_metadata_query_p95_ms,
                max_matrix_slice_p95_ms=args.max_matrix_slice_p95_ms,
                max_spatial_window_p95_ms=args.max_spatial_window_p95_ms,
                max_spatial_radius_p95_ms=args.max_spatial_radius_p95_ms,
                min_training_samples_per_second=args.min_training_samples_per_second,
                max_training_span_to_payload_ratio=args.max_training_span_to_payload_ratio,
                allow_training_risk_flags=args.allow_training_risk_flags,
            )
            report = _build_artifact_audit_report(audit_args)
            report["delivery_mode"] = "reuse_existing_artifact"
            report["storage_preflight"] = storage_preflight
            report["discovery"] = {
                "selected": selected,
                "filters": discovery.get("filters", {}),
                "roots": discovery.get("roots", []),
                "candidate_count": len(records),
            }
            report["roundtrip_export_path"] = str(roundtrip_export_path)
        except Exception as exc:
            report = {
                "status": "error",
                "delivery_mode": "reuse_existing_artifact",
                "discovery": discovery,
                "manifest_path": str(manifest_path),
                "storage_preflight": storage_preflight,
                "runtime_environment": _runtime_environment(),
                "error": f"{type(exc).__name__}: {exc}",
            }
            _emit_delivery_summaries(
                report,
                getattr(args, "summary_json", None),
                getattr(args, "summary_md", None),
            )
            _emit_json_report(report, args.output_json)
            return 1
        _emit_delivery_summaries(
            report,
            getattr(args, "summary_json", None),
            getattr(args, "summary_md", None),
        )
        _emit_json_report(report, args.output_json)
        return 0 if report.get("status") == "ok" else 1

    e2e_args = argparse.Namespace(
        source=source,
        output_dir=args.output_dir,
        dataset_id=dataset_id,
        delivery_profile=args.delivery_profile,
        row_group_size=args.row_group_size,
        metadata_index=args.metadata_index,
        online_iterations=args.online_iterations,
        online_warmup=args.online_warmup,
        online_filter_column=args.online_filter_column,
        feature_count=args.feature_count,
        max_selected_cells=args.max_selected_cells,
        shard_size=args.shard_size,
        n_length_bins=args.n_length_bins,
        metadata_columns=args.metadata_columns,
        split_columns=args.split_columns,
        val_fraction=args.val_fraction,
        test_fraction=args.test_fraction,
        split_seed=args.split_seed,
        training_workers=args.training_workers,
        training_batches_per_worker=args.training_batches_per_worker,
        training_batch_size=args.training_batch_size,
        training_shuffle_window_shards=args.training_shuffle_window_shards,
        training_sampling_mode=args.training_sampling_mode,
        training_local_window_size=args.training_local_window_size,
        skip_training_benchmark=args.skip_training_benchmark,
        roundtrip_export_path=roundtrip_export_path,
        output_json=args.output_json,
        max_analysis_storage_amp=args.max_analysis_storage_amp,
        max_final_storage_amp=args.max_final_storage_amp,
        max_training_storage_amp=args.max_training_storage_amp,
        max_metadata_query_p95_ms=args.max_metadata_query_p95_ms,
        max_matrix_slice_p95_ms=args.max_matrix_slice_p95_ms,
        max_spatial_window_p95_ms=args.max_spatial_window_p95_ms,
        max_spatial_radius_p95_ms=args.max_spatial_radius_p95_ms,
        min_training_samples_per_second=args.min_training_samples_per_second,
        max_training_span_to_payload_ratio=args.max_training_span_to_payload_ratio,
        allow_training_risk_flags=args.allow_training_risk_flags,
        delivery_mode="build_or_rebuild_artifact",
        storage_preflight=storage_preflight,
        summary_json=getattr(args, "summary_json", None),
        summary_md=getattr(args, "summary_md", None),
        discovery={
            "selected": selected,
            "filters": discovery.get("filters", {}),
            "roots": discovery.get("roots", []),
            "candidate_count": len(records),
        },
    )
    return _benchmark_e2e(e2e_args)


def _quick_h5ad_record(path: Path, *, include_sha256: bool = False) -> dict[str, object]:
    try:
        import h5py  # type: ignore
    except ModuleNotFoundError as exc:
        raise RuntimeError("h5py is required for h5ad discovery") from exc

    stat = path.stat()
    with h5py.File(path, "r") as handle:
        n_obs = _h5ad_axis_length(handle, "obs")
        n_vars = _h5ad_axis_length(handle, "var")
        x_shape = _h5ad_matrix_shape(handle, "X")
        raw_shape = _h5ad_matrix_shape(handle, "raw/X") if "raw" in handle else None
        record = {
            "path": str(path),
            "name": path.name,
            "size_bytes": stat.st_size,
            "modified_time_ns": stat.st_mtime_ns,
            "modified_time_utc": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "n_obs": n_obs,
            "n_vars": n_vars,
            "source_scale_class": _source_scale_class(n_obs),
            "source_provenance_kind": "local_h5ad",
            "x_shape": list(x_shape) if x_shape else None,
            "raw_x_shape": list(raw_shape) if raw_shape else None,
            "has_raw": "raw" in handle,
            "obsm_keys": sorted(handle["obsm"].keys()) if "obsm" in handle else [],
            "layer_keys": sorted(handle["layers"].keys()) if "layers" in handle else [],
            "uns_keys": sorted(handle["uns"].keys()) if "uns" in handle else [],
        }
    if include_sha256:
        record["sha256"] = _sha256_file(path)
    return record


def _delivery_storage_preflight(
    *,
    output_dir: Path,
    source_record: dict[str, object],
    min_free_bytes: int | None,
) -> dict[str, object]:
    if min_free_bytes is not None and min_free_bytes < 0:
        raise ValueError("min_free_bytes must be non-negative")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(output_dir)
    source_size = _int_or_none(source_record.get("size_bytes"))
    if min_free_bytes is None:
        status = "not_requested"
        reason = "min_free_bytes_not_set"
    elif usage.free >= min_free_bytes:
        status = "ok"
        reason = "free_space_meets_minimum"
    else:
        status = "low_space"
        reason = "free_space_below_minimum"
    return {
        "status": status,
        "reason": reason,
        "output_dir": str(output_dir),
        "filesystem_total_bytes": int(usage.total),
        "filesystem_free_bytes": int(usage.free),
        "filesystem_used_bytes": int(usage.used),
        "source_size_bytes": source_size,
        "min_free_bytes": min_free_bytes,
        "free_to_source_size_ratio": (float(usage.free) / source_size) if source_size else None,
    }


def _sha256_file(path: Path, *, chunk_size: int = 16 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _h5ad_axis_length(handle: object, axis: str) -> int:
    group = handle[axis]  # type: ignore[index]
    for key in ("_index", "index"):
        if key in group:
            return int(group[key].shape[0])
    for value in group.values():
        if hasattr(value, "shape") and value.shape:
            return int(value.shape[0])
    return 0


def _h5ad_matrix_shape(handle: object, key: str) -> tuple[int, int] | None:
    if key not in handle:  # type: ignore[operator]
        return None
    obj = handle[key]  # type: ignore[index]
    if hasattr(obj, "shape") and obj.shape:
        shape = tuple(int(value) for value in obj.shape)
        return shape[:2] if len(shape) >= 2 else None
    if "shape" in getattr(obj, "attrs", {}):
        values = obj.attrs["shape"]
        return (int(values[0]), int(values[1]))
    if "shape" in obj:
        values = obj["shape"][()]
        return (int(values[0]), int(values[1]))
    return None


def _plan_h5ad_summary(
    path: Path,
    *,
    emit_manifest: bool,
    dataset_version: str,
    created_at: str,
) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    summary = AnnDataLikeSummary(
        source_ref=str(data["source_ref"]),
        dataset_id=str(data["dataset_id"]),
        n_obs=int(data["n_obs"]),
        n_vars=int(data["n_vars"]),
        obs_names=tuple(data["obs_names"]),
        var_names=tuple(data["var_names"]),
        present_paths=tuple(data.get("present_paths", ())),
        unknown_paths=tuple(data.get("unknown_paths", ())),
        obs_columns=tuple(data.get("obs_columns", ())),
        var_columns=tuple(data.get("var_columns", ())),
        layer_keys=tuple(data.get("layer_keys", ())),
        obsm_keys=tuple(data.get("obsm_keys", ())),
        varm_keys=tuple(data.get("varm_keys", ())),
        obsp_keys=tuple(data.get("obsp_keys", ())),
        varp_keys=tuple(data.get("varp_keys", ())),
        uns_keys=tuple(data.get("uns_keys", ())),
    )
    plan = plan_h5ad_import(summary)
    gate = check_interop_plan(plan)
    if not gate.ok:
        print(json.dumps({"status": gate.status, "failures": gate.failures}, indent=2))
        return 1

    if emit_manifest:
        manifest = manifest_from_interop_plan(
            plan,
            dataset_id=summary.dataset_id,
            dataset_version=dataset_version,
            created_at=created_at,
        )
        validate_manifest(manifest)
        print(json.dumps(manifest, indent=2, sort_keys=True))
    else:
        print(json.dumps(plan.to_dict(), indent=2, sort_keys=True))
    return 0


def _readiness(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_manifest(data)
    report = check_benchmark_readiness(data, root=path.parent)
    print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    return 0 if report.status == "ready" else 1


def _status(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    manifest = validate_manifest(data)
    layouts = data.get("physical_layouts", [])
    lifecycle = data.get("lifecycle", {})
    derived_layouts = [layout for layout in layouts if layout.get("derived")]
    try:
        storage = storage_amplification_report(data, root=path.parent)
    except Exception:
        storage = {}
    print(
        json.dumps(
            {
                "status": "ok",
                "dataset_id": manifest.dataset_id,
                "dataset_version": manifest.dataset_version,
                "active_profile": lifecycle.get("active_profile"),
                "available_profiles": lifecycle.get("available_profiles", []),
                "lossless_export": lifecycle.get("lossless_export", False),
                "layout_count": len(layouts),
                "derived_layout_count": len(derived_layouts),
                "storage_amplification": storage.get("storage_amplification"),
                "analysis_storage_amplification": storage.get("analysis_storage_amplification"),
                "local_layout_total_size_bytes": storage.get("local_layout_total_size_bytes"),
                "source_total_size_bytes": storage.get("source_total_size_bytes"),
                "storage_by_profile": storage.get("by_profile", {}),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _inspect_dataset(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_manifest(data)
    layouts = []
    for layout in data.get("physical_layouts", []):
        layouts.append(
            {
                "layout_id": layout.get("layout_id"),
                "layout_type": layout.get("layout_type"),
                "profile": layout.get("profile", "minimal"),
                "derived": bool(layout.get("derived", False)),
                "matrix_format": layout.get("matrix_format"),
                "storage_refs": layout.get("storage_refs", []),
                "valid_for_workloads": layout.get("valid_for_workloads", []),
            }
        )
    artifacts = []
    for artifact in data.get("analysis_artifacts", []):
        artifacts.append(
            {
                "artifact_id": artifact.get("artifact_id"),
                "artifact_type": artifact.get("artifact_type"),
                "source_path": artifact.get("source_path"),
                "storage_ref": artifact.get("storage_ref")
                or artifact.get("matrix_storage_ref")
                or artifact.get("var_storage_ref"),
            }
        )
    print(
        json.dumps(
            {
                "dataset_id": data.get("dataset_id"),
                "lifecycle": data.get("lifecycle", {}),
                "metadata_model": data.get("metadata_model", {}),
                "layouts": layouts,
                "analysis_artifacts": artifacts,
                "source_map_count": len(data.get("source_maps", [])),
                "foreign_payload_count": len(data.get("foreign_payloads", [])),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _materialize_h5ad_analysis(
    source: Path,
    output_dir: Path,
    *,
    dataset_id: str | None,
    dataset_version: str,
    created_at: str,
    row_group_size: int,
    profile: str,
    metadata_index: str,
) -> int:
    try:
        result = materialize_h5ad_analysis(
            source,
            output_dir,
            dataset_id=dataset_id,
            dataset_version=dataset_version,
            created_at=created_at,
            row_group_size=row_group_size,
            profile=profile,
            metadata_index=metadata_index,
        )
    except Exception as exc:
        print(f"materialization failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _prepare_xenium_h5ad(args: argparse.Namespace) -> int:
    try:
        result = xenium_to_h5ad(
            args.xenium_dir,
            args.output_h5ad,
            matrix_path=args.matrix_path,
            cells_path=args.cells_path,
            dataset_id=args.dataset_id,
            compression=None if args.compression == "none" else args.compression,
        )
    except Exception as exc:
        print(f"Xenium h5ad preparation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _import_xenium(args: argparse.Namespace) -> int:
    tempdir: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.work_dir is None:
            tempdir = tempfile.TemporaryDirectory()
            work_dir = Path(tempdir.name)
        else:
            work_dir = args.work_dir
            work_dir.mkdir(parents=True, exist_ok=True)
        dataset_id = args.dataset_id or args.xenium_dir.name
        h5ad_path = work_dir / f"{dataset_id}.xenium.h5ad"
        conversion = xenium_to_h5ad(
            args.xenium_dir,
            h5ad_path,
            matrix_path=args.matrix_path,
            cells_path=args.cells_path,
            dataset_id=dataset_id,
        )
        materialized = materialize_h5ad_analysis(
            h5ad_path,
            args.output_dir,
            dataset_id=dataset_id,
            dataset_version=args.dataset_version,
            created_at=args.created_at,
            row_group_size=args.row_group_size,
            profile=args.profile,
            metadata_index=args.metadata_index,
        )
    except Exception as exc:
        print(f"Xenium import failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if tempdir is not None:
            tempdir.cleanup()
    print(
        json.dumps(
            {
                "conversion": conversion.to_dict(),
                "materialization": materialized.to_dict(),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _deliver_xenium(args: argparse.Namespace) -> int:
    source_record: dict[str, object] = {
        "path": str(args.xenium_dir),
        "name": args.xenium_dir.name,
        "source_format": "10x_xenium_output_bundle",
    }
    if not args.xenium_dir.exists():
        report = {
            "status": "no_candidate",
            "delivery_mode": "discovery_only",
            "discovery": {
                "candidate_count": 0,
                "selected": source_record,
                "message": "Xenium directory does not exist",
            },
            "runtime_environment": _runtime_environment(),
            "message": f"Xenium directory does not exist: {args.xenium_dir}",
        }
        _emit_delivery_summaries(report, args.summary_json, args.summary_md)
        _emit_json_report(report, args.output_json)
        return 0

    manifest_path = args.output_dir / "manifest.json"
    dataset_id = args.dataset_id or args.xenium_dir.name
    source_h5ad = args.source_h5ad
    conversion: dict[str, object] | None = None
    if not manifest_path.exists() or args.force_rebuild:
        tempdir: tempfile.TemporaryDirectory[str] | None = None
        try:
            if args.work_dir is None:
                tempdir = tempfile.TemporaryDirectory()
                work_dir = Path(tempdir.name)
            else:
                work_dir = args.work_dir
                work_dir.mkdir(parents=True, exist_ok=True)
            h5ad_path = source_h5ad or (work_dir / f"{dataset_id}.xenium.h5ad")
            converted = xenium_to_h5ad(
                args.xenium_dir,
                h5ad_path,
                matrix_path=args.matrix_path,
                cells_path=args.cells_path,
                dataset_id=dataset_id,
            )
            source_h5ad = converted.output_h5ad
            conversion = converted.to_dict()
            source_record.update(
                {
                    "n_obs": converted.n_obs,
                    "n_vars": converted.n_vars,
                    "x_shape": [converted.n_obs, converted.n_vars],
                    "spatial_key": converted.spatial_key,
                    "converted_h5ad": str(converted.output_h5ad),
                }
            )
            materialize_h5ad_analysis(
                converted.output_h5ad,
                args.output_dir,
                dataset_id=dataset_id,
                dataset_version=args.dataset_version,
                created_at=args.created_at,
                row_group_size=args.row_group_size,
                profile="analysis",
                metadata_index=args.metadata_index,
            )
            dataset = open_dataset(args.output_dir)
            if dataset.spatial.has_spatial() and not dataset.spatial.has_index():
                dataset.spatial.build_index()
            dataset.training.write_shards(
                shard_size=args.shard_size,
                length_binning=True,
                n_length_bins=args.n_length_bins,
                metadata_columns=_split_csv(args.metadata_columns),
                split_columns=_split_csv(args.split_columns),
                val_fraction=args.val_fraction,
                test_fraction=args.test_fraction,
                split_seed=args.split_seed,
            )
        except Exception as exc:
            report = {
                "status": "error",
                "delivery_mode": "build_or_rebuild_artifact",
                "discovery": {"candidate_count": 1, "selected": source_record},
                "manifest_path": str(manifest_path),
                "runtime_environment": _runtime_environment(),
                "error": f"{type(exc).__name__}: {exc}",
            }
            _emit_delivery_summaries(report, args.summary_json, args.summary_md)
            _emit_json_report(report, args.output_json)
            return 1
        finally:
            if tempdir is not None:
                tempdir.cleanup()

    audit_args = argparse.Namespace(
        manifest=manifest_path,
        source=None,
        exported=None,
        online_iterations=args.online_iterations,
        online_warmup=args.online_warmup,
        online_filter_column=args.online_filter_column,
        feature_count=args.feature_count,
        max_selected_cells=args.max_selected_cells,
        training_workers=args.training_workers,
        training_batches_per_worker=args.training_batches_per_worker,
        training_batch_size=args.training_batch_size,
        training_shuffle_window_shards=args.training_shuffle_window_shards,
        training_sampling_mode=args.training_sampling_mode,
        training_local_window_size=args.training_local_window_size,
        skip_online_benchmark=False,
        skip_training_benchmark=args.skip_training_benchmark,
        output_json=None,
        max_analysis_storage_amp=args.max_analysis_storage_amp,
        max_final_storage_amp=args.max_final_storage_amp,
        max_training_storage_amp=args.max_training_storage_amp,
        max_metadata_query_p95_ms=args.max_metadata_query_p95_ms,
        max_matrix_slice_p95_ms=args.max_matrix_slice_p95_ms,
        max_spatial_window_p95_ms=args.max_spatial_window_p95_ms,
        max_spatial_radius_p95_ms=args.max_spatial_radius_p95_ms,
        min_training_samples_per_second=args.min_training_samples_per_second,
        max_training_span_to_payload_ratio=args.max_training_span_to_payload_ratio,
        allow_training_risk_flags=args.allow_training_risk_flags,
    )
    report = _build_artifact_audit_report(audit_args)
    report["delivery_mode"] = "reuse_existing_artifact" if conversion is None and not args.force_rebuild else "build_or_rebuild_artifact"
    _enrich_xenium_source_record_from_audit(report, source_record)
    report["discovery"] = {"candidate_count": 1, "selected": source_record}
    if conversion is not None:
        report["conversion"] = conversion
    _emit_delivery_summaries(report, args.summary_json, args.summary_md)
    _emit_json_report(report, args.output_json)
    return 0 if report.get("status") == "ok" else 1


def _enrich_xenium_source_record_from_audit(report: dict[str, object], source_record: dict[str, object]) -> None:
    if source_record.get("x_shape") is not None:
        return
    steps = report.get("steps")
    if not isinstance(steps, dict):
        return
    storage = steps.get("storage_final")
    if not isinstance(storage, dict):
        return
    refs = storage.get("source_refs")
    if not isinstance(refs, list):
        return
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        path = Path(str(ref.get("resolved_path") or ref.get("ref") or ""))
        if path.suffix != ".h5ad" or not path.exists():
            continue
        try:
            record = _quick_h5ad_record(path)
        except Exception:
            continue
        source_record.update(
            {
                "h5ad_path": record.get("path"),
                "n_obs": record.get("n_obs"),
                "n_vars": record.get("n_vars"),
                "x_shape": record.get("x_shape"),
                "raw_x_shape": record.get("raw_x_shape"),
                "size_bytes": record.get("size_bytes"),
                "modified_time_utc": record.get("modified_time_utc"),
            }
        )
        return


def _fetch_cellxgene_census(args: argparse.Namespace) -> int:
    try:
        result = fetch_cellxgene_census_h5ad(
            args.output_h5ad,
            organism=args.organism,
            census_version=args.census_version,
            measurement_name=args.measurement_name,
            x_name=args.x_name,
            n_obs=args.n_obs,
            obs_value_filter=args.obs_value_filter,
            var_value_filter=args.var_value_filter,
            obs_columns=_split_csv(args.obs_columns),
            var_columns=_split_csv(args.var_columns),
            seed=args.seed,
            manifest_path=args.manifest_path,
            dry_run_obs_only=args.dry_run_obs_only,
            progress=args.progress,
            engine=args.engine,
            soma_block_size=args.soma_block_size,
        )
    except Exception as exc:
        print(f"CELLxGENE Census fetch failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _acquire_cellxgene_census(args: argparse.Namespace) -> int:
    try:
        result = acquire_cellxgene_census_chunks(
            args.output_dir,
            organism=args.organism,
            census_version=args.census_version,
            measurement_name=args.measurement_name,
            x_name=args.x_name,
            n_obs=args.n_obs,
            chunk_size=args.chunk_size,
            obs_value_filter=args.obs_value_filter,
            var_value_filter=args.var_value_filter,
            obs_columns=_split_csv(args.obs_columns),
            var_columns=_split_csv(args.var_columns),
            seed=args.seed,
            sampling_strategy=args.sampling_strategy,
            stratify_columns=_split_csv(args.stratify_columns),
            engine=args.engine,
            soma_block_size=args.soma_block_size,
            resume=not args.no_resume,
            max_retries=args.max_retries,
            dry_run_plan_only=args.dry_run_plan_only,
            min_free_bytes=args.min_free_bytes,
            progress=args.progress,
        )
    except Exception as exc:
        print(f"CELLxGENE Census acquisition failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status in {"ok", "planned"} else 1


def _summarize_cellxgene_acquisition(args: argparse.Namespace) -> int:
    try:
        result = summarize_cellxgene_acquisition(args.manifest)
    except Exception as exc:
        print(f"CELLxGENE acquisition summary failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _verify_roundtrip(args: argparse.Namespace) -> int:
    data = json.loads(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(data)
    tempdir: tempfile.TemporaryDirectory[str] | None = None
    try:
        source = args.source or _source_from_manifest(data, root=args.manifest.parent)
        if source is None:
            raise ValueError("source h5ad not found; pass --source explicitly")
        export_path = args.export_path
        if export_path is None:
            tempdir = tempfile.TemporaryDirectory()
            export_path = Path(tempdir.name) / "bioframe_roundtrip.h5ad"
        exported = export_h5ad_analysis(data, root=args.manifest.parent, output_path=export_path)
        comparison = _assert_export_matches_source(data, source=source, export_path=export_path)
    except Exception as exc:
        print(f"round-trip verification failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if "tempdir" in locals() and tempdir is not None:
            tempdir.cleanup()
    print(
        json.dumps(
            {
                "status": "ok",
                "source_path": str(source),
                "export_path": str(exported.output_path),
                "n_obs": exported.n_obs,
                "n_vars": exported.n_vars,
                "layers": list(exported.layers),
                "comparison": comparison,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _compare_h5ad_structure(args: argparse.Namespace) -> int:
    try:
        result = compare_h5ad_backed(args.source, args.exported)
    except Exception as exc:
        print(f"h5ad structure comparison failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("ok") else 1


def _optimize(args: argparse.Namespace) -> int:
    try:
        result = optimize_profile(
            args.manifest,
            profile=args.profile,
            row_group_size=args.row_group_size,
            metadata_index=args.metadata_index,
            shard_size=args.shard_size,
            length_binning=not args.no_length_binning,
            n_length_bins=args.n_length_bins,
            preload_nnz_limit=args.preload_nnz_limit,
            metadata_columns=_split_csv(args.metadata_columns),
            split_columns=_split_csv(args.split_columns),
            val_fraction=args.val_fraction,
            test_fraction=args.test_fraction,
            split_seed=args.split_seed,
        )
    except Exception as exc:
        print(f"optimization failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _evict(args: argparse.Namespace) -> int:
    try:
        result = evict_layouts(
            args.manifest,
            profile=args.profile,
            layout_ids=tuple(args.layout_id),
        )
    except Exception as exc:
        print(f"eviction failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _benchmark_analysis_smoke(path: Path, *, metadata_column: str | None) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_manifest(data)
    result = run_analysis_smoke_benchmark(data, root=path.parent, metadata_column=metadata_column)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _benchmark_analysis(args: argparse.Namespace) -> int:
    data = json.loads(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(data)
    result = run_analysis_microbenchmark(
        data,
        root=args.manifest.parent,
        iterations=args.iterations,
        warmup=args.warmup,
        row_batch_size=args.row_batch_size,
        feature_batch_size=args.feature_batch_size,
        point_lookup_size=args.point_lookup_size,
        seed=args.seed,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _benchmark_online_query(args: argparse.Namespace) -> int:
    data = json.loads(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(data)
    result = run_online_query_benchmark(
        data,
        root=args.manifest.parent,
        iterations=args.iterations,
        warmup=args.warmup,
        filter_column=args.filter_column,
        feature_count=args.feature_count,
        max_selected_cells=args.max_selected_cells,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _benchmark_spatial_query(args: argparse.Namespace) -> int:
    manifest_path = _resolve_manifest_path(args.manifest)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    validate_manifest(data)
    result = run_spatial_query_benchmark(
        data,
        root=manifest_path.parent,
        iterations=args.iterations,
        warmup=args.warmup,
        seed=args.seed,
        window_size=args.window_size,
        radius=args.radius,
        feature_count=args.feature_count,
        max_selected_cells=args.max_selected_cells,
        spatialdata_baseline=args.spatialdata_baseline,
    )
    payload = json.dumps(result, indent=2, sort_keys=True)
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


def _resolve_manifest_path(path: Path) -> Path:
    if path.is_dir():
        return path / "manifest.json"
    return path


def _benchmark_dataloader_sim(args: argparse.Namespace) -> int:
    data = json.loads(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(data)
    result = run_dataloader_simulation(
        data,
        root=args.manifest.parent,
        num_workers=args.num_workers,
        batches_per_worker=args.batches_per_worker,
        batch_size=args.batch_size,
        seed=args.seed,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if result["errors"] else 0


def _write_training_shards(args: argparse.Namespace) -> int:
    data = json.loads(args.analysis_manifest.read_text(encoding="utf-8"))
    validate_manifest(data)
    try:
        result = write_rna_training_shards(
            data,
            analysis_root=args.analysis_manifest.parent,
            output_dir=args.output_dir,
            shard_size=args.shard_size,
            length_binning=args.length_binning,
            n_length_bins=args.n_length_bins,
            preload_nnz_limit=args.preload_nnz_limit,
            metadata_columns=_split_csv(args.metadata_columns),
            split_columns=_split_csv(args.split_columns),
            val_fraction=args.val_fraction,
            test_fraction=args.test_fraction,
            split_seed=args.split_seed,
        )
    except Exception as exc:
        print(f"training shard write failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _split_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _source_from_manifest(manifest: dict[str, object], *, root: Path) -> Path | None:
    for operation in manifest.get("provenance", []):  # type: ignore[union-attr]
        if not isinstance(operation, dict):
            continue
        if operation.get("source_format") != "h5ad":
            continue
        source_ref = operation.get("source_ref")
        if source_ref is None:
            continue
        path = Path(str(source_ref))
        candidates = [path] if path.is_absolute() else [root / path, root.parent / path]
        for candidate in candidates:
            if candidate.exists():
                return candidate
    return None


def _audit_training_shards(args: argparse.Namespace) -> int:
    try:
        result = audit_training_shards(args.shard_manifest)
    except Exception as exc:
        print(f"training shard audit failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _export_h5ad(args: argparse.Namespace) -> int:
    data = json.loads(args.manifest.read_text(encoding="utf-8"))
    validate_manifest(data)
    try:
        result = export_h5ad_analysis(data, root=args.manifest.parent, output_path=args.output)
    except Exception as exc:
        print(f"h5ad export failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _roundtrip_h5ad(args: argparse.Namespace) -> int:
    tempdir: tempfile.TemporaryDirectory[str] | None = None
    try:
        materialized = materialize_h5ad_analysis(
            args.source,
            args.output_dir,
            dataset_id=args.dataset_id,
            dataset_version=args.dataset_version,
            created_at=args.created_at,
            row_group_size=args.row_group_size,
        )
        manifest = json.loads(materialized.manifest_path.read_text(encoding="utf-8"))
        export_path = args.export_path or (args.output_dir / "roundtrip_export.h5ad")
        exported = export_h5ad_analysis(manifest, root=args.output_dir, output_path=export_path)
        comparison = _assert_export_matches_source(manifest, source=args.source, export_path=export_path)
    except Exception as exc:
        print(f"h5ad round-trip failed: {exc}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "status": "ok",
                "source_path": str(args.source),
                "manifest_path": str(materialized.manifest_path),
                "export_path": str(exported.output_path),
                "n_obs": exported.n_obs,
                "n_vars": exported.n_vars,
                "layers": list(exported.layers),
                "comparison": comparison,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _assert_export_matches_source(
    manifest: dict[str, object],
    *,
    source: Path,
    export_path: Path,
) -> dict[str, object]:
    """Validate an exported h5ad without forcing large streaming datasets into RAM."""

    lifecycle = manifest.get("lifecycle", {})
    if isinstance(lifecycle, dict) and lifecycle.get("streaming_large_h5ad"):
        comparison = compare_h5ad_backed(source, export_path)
        if not comparison.get("ok"):
            raise AssertionError(f"backed h5ad comparison failed: {json.dumps(comparison, sort_keys=True)}")
        return {
            "mode": "backed_structural_sampled",
            "ok": True,
            "shape_source": comparison.get("shape_source"),
            "shape_exported": comparison.get("shape_exported"),
            "slice_checks": comparison.get("slice_checks", {}),
        }

    try:
        import anndata as ad
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional round-trip dependency: {exc.name}") from exc

    assert_anndata_equal(ad.read_h5ad(source), ad.read_h5ad(export_path))
    return {"mode": "full_anndata", "ok": True}


def _benchmark_training_shards(args: argparse.Namespace) -> int:
    try:
        result = benchmark_training_shards(
            args.shard_manifest,
            num_workers=args.num_workers,
            batches_per_worker=args.batches_per_worker,
            batch_size=args.batch_size,
            shuffle_window_shards=args.shuffle_window_shards,
            sampling_mode=args.sampling_mode,
            local_window_size=args.local_window_size,
            seed=args.seed,
            target_samples_per_second=args.target_samples_per_second,
            baseline_samples_per_second=args.baseline_samples_per_second,
            include_worker_summaries=args.include_worker_summaries,
        )
    except Exception as exc:
        print(f"training shard benchmark failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if result["errors"] else 0


def _benchmark_e2e(args: argparse.Namespace) -> int:
    report: dict[str, object] = {
        "source": str(args.source),
        "output_dir": str(args.output_dir),
        "dataset_id": args.dataset_id or args.source.stem,
        "status": "running",
        "runtime_environment": _runtime_environment(),
        "steps": {},
    }
    if hasattr(args, "discovery"):
        report["discovery"] = args.discovery
    if hasattr(args, "delivery_mode"):
        report["delivery_mode"] = args.delivery_mode
    if hasattr(args, "storage_preflight"):
        report["storage_preflight"] = args.storage_preflight
    steps = report["steps"]
    assert isinstance(steps, dict)
    try:
        delivery_profile = getattr(args, "delivery_profile", "full")
        analysis_enabled = delivery_profile in {"analysis", "full"}
        training_enabled = delivery_profile in {"training", "full"}
        steps["delivery_profile"] = {
            "profile": delivery_profile,
            "analysis_enabled": analysis_enabled,
            "training_enabled": training_enabled,
        }

        start = perf_counter()
        materialized = materialize_h5ad_analysis(
            args.source,
            args.output_dir,
            dataset_id=args.dataset_id,
            row_group_size=args.row_group_size,
            profile="minimal",
        )
        steps["import_minimal"] = {"seconds": perf_counter() - start, **materialized.to_dict()}
        manifest_path = materialized.manifest_path

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        steps["storage_minimal"] = storage_amplification_report(manifest, root=args.output_dir)

        if analysis_enabled:
            start = perf_counter()
            optimized = optimize_profile(
                manifest_path,
                profile="analysis",
                row_group_size=args.row_group_size,
                metadata_index=args.metadata_index,
            )
            steps["optimize_analysis"] = {"seconds": perf_counter() - start, **optimized.to_dict()}
        else:
            steps["optimize_analysis"] = {
                "status": "skip",
                "reason": f"delivery_profile={delivery_profile}",
            }

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        steps["storage_analysis"] = storage_amplification_report(manifest, root=args.output_dir)

        if analysis_enabled:
            dataset = open_dataset(args.output_dir)
            if dataset.spatial.has_spatial() and not dataset.spatial.has_index():
                start = perf_counter()
                spatial_index = dataset.spatial.build_index()
                steps["spatial_index"] = {"seconds": perf_counter() - start, **spatial_index}

            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            start = perf_counter()
            online = run_online_query_benchmark(
                manifest,
                root=args.output_dir,
                iterations=args.online_iterations,
                warmup=args.online_warmup,
                filter_column=args.online_filter_column,
                feature_count=args.feature_count,
                max_selected_cells=args.max_selected_cells,
            )
            steps["online_query"] = {"seconds": perf_counter() - start, **online}
        else:
            steps["online_query"] = {
                "status": "skip",
                "reason": f"delivery_profile={delivery_profile}",
            }

        if training_enabled:
            dataset = open_dataset(args.output_dir)
            start = perf_counter()
            shards = dataset.training.write_shards(
                shard_size=args.shard_size,
                length_binning=True,
                n_length_bins=args.n_length_bins,
                metadata_columns=_split_csv(args.metadata_columns),
                split_columns=_split_csv(args.split_columns),
                val_fraction=args.val_fraction,
                test_fraction=args.test_fraction,
                split_seed=args.split_seed,
            )
            steps["training_shards"] = {"seconds": perf_counter() - start, **shards.to_dict()}
            steps["training_audit"] = dataset.training.audit()

            if not args.skip_training_benchmark:
                start = perf_counter()
                try:
                    training_benchmark = dataset.training.benchmark(
                        num_workers=args.training_workers,
                        batches_per_worker=args.training_batches_per_worker,
                        batch_size=args.training_batch_size,
                        shuffle_window_shards=args.training_shuffle_window_shards,
                        sampling_mode=args.training_sampling_mode,
                        local_window_size=args.training_local_window_size,
                        target_samples_per_second=args.min_training_samples_per_second,
                    )
                    steps["training_benchmark"] = {
                        "seconds": perf_counter() - start,
                        **training_benchmark,
                    }
                except Exception as exc:
                    steps["training_benchmark"] = {
                        "seconds": perf_counter() - start,
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
        else:
            steps["training_shards"] = {
                "status": "skip",
                "reason": f"delivery_profile={delivery_profile}",
            }
            steps["training_audit"] = {
                "status": "skip",
                "reason": f"delivery_profile={delivery_profile}",
            }
            steps["training_benchmark"] = {
                "status": "skip",
                "reason": f"delivery_profile={delivery_profile}",
            }

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        steps["storage_final"] = storage_amplification_report(manifest, root=args.output_dir)

        if args.roundtrip_export_path is not None:
            start = perf_counter()
            exported = export_h5ad_analysis(
                manifest,
                root=args.output_dir,
                output_path=args.roundtrip_export_path,
            )
            steps["roundtrip_export"] = {
                "seconds": perf_counter() - start,
                **exported.to_dict(),
            }
            start = perf_counter()
            comparison = _assert_export_matches_source(
                manifest,
                source=args.source,
                export_path=args.roundtrip_export_path,
            )
            steps["roundtrip_compare"] = {
                "seconds": perf_counter() - start,
                **comparison,
            }

        report["summary"] = _e2e_summary(steps)
        report["quality_gates"] = _e2e_quality_gates(report["summary"], args)
        report["manifest_path"] = str(manifest_path)
        report["status"] = "ok" if report["quality_gates"]["status"] == "pass" else "failed_gates"
    except Exception as exc:
        report["status"] = "error"
        report["error"] = f"{type(exc).__name__}: {exc}"
        if hasattr(args, "summary_json") or hasattr(args, "summary_md"):
            _emit_delivery_summaries(
                report,
                getattr(args, "summary_json", None),
                getattr(args, "summary_md", None),
            )
        _emit_json_report(report, args.output_json)
        return 1

    _emit_json_report(report, args.output_json)
    if hasattr(args, "summary_json") or hasattr(args, "summary_md"):
        _emit_delivery_summaries(
            report,
            getattr(args, "summary_json", None),
            getattr(args, "summary_md", None),
        )
    return 0 if report["status"] == "ok" else 1


def _benchmark_artifact(args: argparse.Namespace) -> int:
    try:
        report = _build_artifact_audit_report(args)
    except Exception as exc:
        report = {
            "manifest_path": str(args.manifest),
            "root": str(args.manifest.parent),
            "status": "error",
            "runtime_environment": _runtime_environment(),
            "steps": {},
            "error": f"{type(exc).__name__}: {exc}",
        }
        _emit_json_report(report, args.output_json)
        return 1

    _emit_json_report(report, args.output_json)
    return 0 if report["status"] == "ok" else 1


def _build_artifact_audit_report(args: argparse.Namespace) -> dict[str, object]:
    manifest_path = args.manifest
    root = manifest_path.parent
    report: dict[str, object] = {
        "manifest_path": str(manifest_path),
        "root": str(root),
        "status": "running",
        "runtime_environment": _runtime_environment(),
        "steps": {},
    }
    steps = report["steps"]
    assert isinstance(steps, dict)
    try:
        delivery_profile = getattr(args, "delivery_profile", "full")
        analysis_enabled = delivery_profile in {"analysis", "full"}
        training_enabled = delivery_profile in {"training", "full"}
        steps["delivery_profile"] = {
            "profile": delivery_profile,
            "analysis_enabled": analysis_enabled,
            "training_enabled": training_enabled,
        }

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        validate_manifest(manifest)
        report["dataset_id"] = manifest.get("dataset_id")

        start = perf_counter()
        storage = storage_amplification_report(manifest, root=root)
        steps["storage_final"] = {"seconds": perf_counter() - start, **storage}

        if analysis_enabled and not args.skip_online_benchmark:
            start = perf_counter()
            online = run_online_query_benchmark(
                manifest,
                root=root,
                iterations=args.online_iterations,
                warmup=args.online_warmup,
                filter_column=args.online_filter_column,
                feature_count=args.feature_count,
                max_selected_cells=args.max_selected_cells,
            )
            steps["online_query"] = {"seconds": perf_counter() - start, **online}
        else:
            steps["online_query"] = {
                "status": "skip",
                "reason": f"delivery_profile={delivery_profile}" if not analysis_enabled else "skip_online_benchmark",
            }

        dataset = open_dataset(root)
        if training_enabled:
            try:
                start = perf_counter()
                training_audit = dataset.training.audit()
                steps["training_audit"] = {"seconds": perf_counter() - start, **training_audit}
            except Exception as exc:
                steps["training_audit"] = {
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "risk_flags": [f"training_audit_failed:{type(exc).__name__}"],
                }
        else:
            steps["training_audit"] = {
                "status": "skip",
                "reason": f"delivery_profile={delivery_profile}",
            }

        if training_enabled and not args.skip_training_benchmark:
            start = perf_counter()
            try:
                training_benchmark = dataset.training.benchmark(
                    num_workers=args.training_workers,
                    batches_per_worker=args.training_batches_per_worker,
                    batch_size=args.training_batch_size,
                    shuffle_window_shards=args.training_shuffle_window_shards,
                    sampling_mode=args.training_sampling_mode,
                    local_window_size=args.training_local_window_size,
                    target_samples_per_second=args.min_training_samples_per_second,
                )
                steps["training_benchmark"] = {"seconds": perf_counter() - start, **training_benchmark}
            except Exception as exc:
                steps["training_benchmark"] = {
                    "seconds": perf_counter() - start,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
        else:
            steps["training_benchmark"] = {
                "status": "skip",
                "reason": (
                    f"delivery_profile={delivery_profile}"
                    if not training_enabled
                    else "skip_training_benchmark"
                ),
            }

        if args.source is not None and args.exported is not None:
            start = perf_counter()
            comparison = compare_h5ad_backed(args.source, args.exported)
            steps["roundtrip_compare"] = {
                "seconds": perf_counter() - start,
                **comparison,
            }

        report["summary"] = _e2e_summary(steps)
        report["quality_gates"] = _artifact_quality_gates(report["summary"], steps, args)
        report["status"] = "ok" if report["quality_gates"]["status"] == "pass" else "failed_gates"
    except Exception as exc:
        report["status"] = "error"
        report["error"] = f"{type(exc).__name__}: {exc}"
    return report


def _e2e_summary(steps: dict[str, object]) -> dict[str, object]:
    profile_step = _step(steps, "delivery_profile")
    delivery_profile = str(profile_step.get("profile") or "full")
    analysis_enabled = profile_step.get("analysis_enabled")
    if analysis_enabled is None:
        analysis_enabled = True
    training_enabled = profile_step.get("training_enabled")
    if training_enabled is None:
        training_enabled = True
    online = _step(steps, "online_query")
    training = _step(steps, "training_benchmark")
    audit = _step(steps, "training_audit")
    roundtrip = _step(steps, "roundtrip_compare")
    training_errors = training.get("errors")
    if training_errors is None and training.get("error") is not None:
        training_errors = [training.get("error")]
    split_audit = audit.get("split_audit", {})
    split_leakage = []
    if isinstance(split_audit, dict) and isinstance(split_audit.get("leakage_violations"), list):
        split_leakage = list(split_audit.get("leakage_violations", []))
    storage_final = _step(steps, "storage_final")
    return {
        "delivery_profile": delivery_profile,
        "analysis_enabled": analysis_enabled,
        "training_enabled": training_enabled,
        "import_minimal_seconds": _number(_step(steps, "import_minimal").get("seconds")),
        "optimize_analysis_seconds": _number(_step(steps, "optimize_analysis").get("seconds")),
        "training_shard_write_seconds": _number(_step(steps, "training_shards").get("seconds")),
        "minimal_storage_amp": _number(_step(steps, "storage_minimal").get("storage_amplification")),
        "analysis_storage_amp": _number(_step(steps, "storage_analysis").get("storage_amplification")),
        "final_storage_amp": _number(storage_final.get("storage_amplification")),
        "delivery_profile_storage_amp": _delivery_profile_storage_amp(storage_final, delivery_profile),
        "delivery_profile_storage_bytes": _delivery_profile_storage_bytes(storage_final, delivery_profile),
        "final_storage_by_profile": storage_final.get("by_profile", {}),
        "final_storage_by_layout_type": storage_final.get("by_layout_type", {}),
        "final_minimal_storage_amp": _profile_storage_amp(storage_final, "minimal"),
        "final_analysis_profile_storage_amp": _profile_storage_amp(storage_final, "analysis"),
        "final_training_profile_storage_amp": _profile_storage_amp(storage_final, "training"),
        "metadata_query_p95_ms": _seconds_to_ms(_nested(online, "metadata_query_seconds", "p95")),
        "matrix_slice_p95_ms": _seconds_to_ms(_nested(online, "matrix_slice_seconds", "p95")),
        "anndata_view_p95_ms": _seconds_to_ms(_nested(online, "anndata_view_seconds", "p95")),
        "spatial_window_p95_ms": _seconds_to_ms(_nested(online, "spatial_window_seconds", "p95")),
        "spatial_radius_query_p95_ms": _seconds_to_ms(_nested(online, "spatial_radius_query_seconds", "p95")),
        "training_samples_per_second": _number(training.get("samples_per_second")),
        "training_span_to_payload_ratio": _number(training.get("span_to_payload_ratio")),
        "training_errors": list(training_errors) if isinstance(training_errors, list) else None,
        "training_audit_status": audit.get("status"),
        "training_risk_flags": list(audit.get("risk_flags", [])) if isinstance(audit.get("risk_flags"), list) else [],
        "training_split_leakage_violations": split_leakage,
        "roundtrip_ok": roundtrip.get("ok") if roundtrip else None,
    }


def _e2e_quality_gates(summary: dict[str, object], args: argparse.Namespace) -> dict[str, object]:
    delivery_profile = str(summary.get("delivery_profile") or "full")
    analysis_enabled = summary.get("analysis_enabled") is not False
    training_enabled = summary.get("training_enabled") is not False
    gates = [
        _max_gate("delivery_profile_storage_amp", summary, args.max_final_storage_amp),
        _max_gate("metadata_query_p95_ms", summary, args.max_metadata_query_p95_ms),
        _max_gate("matrix_slice_p95_ms", summary, args.max_matrix_slice_p95_ms),
        _max_gate("spatial_window_p95_ms", summary, args.max_spatial_window_p95_ms),
        _max_gate("spatial_radius_query_p95_ms", summary, args.max_spatial_radius_p95_ms),
        _max_gate("training_span_to_payload_ratio", summary, args.max_training_span_to_payload_ratio),
    ]
    if analysis_enabled:
        gates.append(_max_gate("final_analysis_profile_storage_amp", summary, args.max_analysis_storage_amp))
    else:
        gates.append(
            {
                "name": "final_analysis_profile_storage_amp",
                "status": "skip",
                "actual": summary.get("final_analysis_profile_storage_amp"),
                "max": args.max_analysis_storage_amp,
                "reason": f"delivery_profile={delivery_profile}",
            }
        )
    if training_enabled:
        gates.append(_max_gate("final_training_profile_storage_amp", summary, args.max_training_storage_amp))
    else:
        gates.append(
            {
                "name": "final_training_profile_storage_amp",
                "status": "skip",
                "actual": summary.get("final_training_profile_storage_amp"),
                "max": args.max_training_storage_amp,
                "reason": f"delivery_profile={delivery_profile}",
            }
        )
    if training_enabled and not args.skip_training_benchmark:
        gates.append(_min_gate("training_samples_per_second", summary, args.min_training_samples_per_second))
        errors = summary.get("training_errors")
        gates.append(
            {
                "name": "training_errors",
                "status": "pass" if errors == [] else "fail",
                "actual": errors,
                "expected": [],
            }
        )
    elif not training_enabled:
        gates.append(
            {
                "name": "training_samples_per_second",
                "status": "skip",
                "actual": summary.get("training_samples_per_second"),
                "min": args.min_training_samples_per_second,
                "reason": "training layout was not built",
            }
        )
    if summary.get("roundtrip_ok") is not None:
        gates.append(
            {
                "name": "roundtrip_ok",
                "status": "pass" if summary.get("roundtrip_ok") is True else "fail",
                "actual": summary.get("roundtrip_ok"),
                "expected": True,
            }
        )
    risk_flags = summary.get("training_risk_flags")
    split_leakage = summary.get("training_split_leakage_violations")
    if summary.get("training_audit_status") == "skip":
        gates.append(
            {
                "name": "training_split_leakage",
                "status": "skip",
                "actual": split_leakage,
                "expected": [],
                "reason": "training layout was not built",
            }
        )
        gates.append(
            {
                "name": "training_risk_flags",
                "status": "skip",
                "actual": risk_flags,
                "expected": [],
                "reason": "training layout was not built",
            }
        )
    else:
        gates.append(
            {
                "name": "training_split_leakage",
                "status": "pass" if split_leakage == [] else "fail",
                "actual": split_leakage,
                "expected": [],
            }
        )
        if args.allow_training_risk_flags:
            gates.append(
                {
                    "name": "training_risk_flags",
                    "status": "skip",
                    "actual": risk_flags,
                    "expected": [],
                    "reason": "allowed by --allow-training-risk-flags",
                }
            )
        else:
            gates.append(
                {
                    "name": "training_risk_flags",
                    "status": "pass" if risk_flags == [] else "fail",
                    "actual": risk_flags,
                    "expected": [],
                }
            )
    active = [gate for gate in gates if gate["status"] != "skip"]
    return {
        "status": "pass" if all(gate["status"] == "pass" for gate in active) else "fail",
        "gates": gates,
    }


def _artifact_quality_gates(
    summary: dict[str, object],
    steps: dict[str, object],
    args: argparse.Namespace,
) -> dict[str, object]:
    gates = _e2e_quality_gates(summary, args)["gates"]
    if args.source is not None or args.exported is not None:
        roundtrip = _step(steps, "roundtrip_compare")
        if not any(gate.get("name") == "roundtrip_ok" for gate in gates):
            gates.append(
                {
                    "name": "roundtrip_ok",
                    "status": "pass" if roundtrip.get("ok") is True else "fail",
                    "actual": roundtrip.get("ok"),
                    "expected": True,
                }
            )
    active = [gate for gate in gates if gate["status"] != "skip"]
    return {
        "status": "pass" if all(gate["status"] == "pass" for gate in active) else "fail",
        "gates": gates,
    }


def _max_gate(name: str, summary: dict[str, object], threshold: float) -> dict[str, object]:
    actual = summary.get(name)
    if actual is None:
        return {"name": name, "status": "skip", "actual": None, "max": threshold}
    return {
        "name": name,
        "status": "pass" if float(actual) <= float(threshold) else "fail",
        "actual": actual,
        "max": threshold,
    }


def _min_gate(name: str, summary: dict[str, object], threshold: float) -> dict[str, object]:
    actual = summary.get(name)
    if actual is None:
        return {"name": name, "status": "skip", "actual": None, "min": threshold}
    return {
        "name": name,
        "status": "pass" if float(actual) >= float(threshold) else "fail",
        "actual": actual,
        "min": threshold,
    }


def _summarize_deliveries(args: argparse.Namespace) -> int:
    dashboard = _build_delivery_dashboard(args.summaries)
    gate = _delivery_dashboard_gate(
        dashboard,
        require_ready=args.require_ready,
        require_no_warnings=args.require_no_warnings,
    )
    dashboard["gate"] = gate
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps(dashboard, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_dashboard_markdown(dashboard), encoding="utf-8")
    print(json.dumps(dashboard, indent=2, sort_keys=True))
    return 0 if gate["status"] in {"pass", "not_requested"} else 1


def _audit_delivery_drift(args: argparse.Namespace) -> int:
    baseline = json.loads(args.baseline_dashboard.read_text(encoding="utf-8"))
    current = json.loads(args.current_dashboard.read_text(encoding="utf-8"))
    report = _build_delivery_drift_report(
        baseline,
        current,
        max_latency_regression_ratio=args.max_latency_regression_ratio,
        max_storage_regression_ratio=args.max_storage_regression_ratio,
        min_throughput_ratio=args.min_throughput_ratio,
        require_same_runtime=args.require_same_runtime,
        baseline_path=args.baseline_dashboard,
        current_path=args.current_dashboard,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_drift_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _audit_delivery_baseline(args: argparse.Namespace) -> int:
    report = _build_delivery_baseline_drift_report(
        baseline_dir=args.baseline_dir,
        current_dashboard=args.current_dashboard,
        max_latency_regression_ratio=args.max_latency_regression_ratio,
        max_storage_regression_ratio=args.max_storage_regression_ratio,
        min_throughput_ratio=args.min_throughput_ratio,
        require_same_runtime=args.require_same_runtime,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_drift_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _build_delivery_baseline_drift_report(
    *,
    baseline_dir: Path,
    current_dashboard: Path,
    max_latency_regression_ratio: float,
    max_storage_regression_ratio: float,
    min_throughput_ratio: float,
    require_same_runtime: bool,
) -> dict[str, object]:
    baseline_check = _load_delivery_baseline(baseline_dir)
    if baseline_check["status"] != "pass":
        return {
            "schema_version": "bioframe.delivery_drift.v1",
            "status": "fail",
            "baseline_dir": str(baseline_dir),
            "current_path": str(current_dashboard),
            "baseline_manifest_status": baseline_check["status"],
            "baseline_manifest": baseline_check.get("manifest"),
            "failures": baseline_check["failures"],
            "warnings": baseline_check["warnings"],
            "datasets": [],
            "thresholds": {
                "max_latency_regression_ratio": max_latency_regression_ratio,
                "max_storage_regression_ratio": max_storage_regression_ratio,
                "min_throughput_ratio": min_throughput_ratio,
                "require_same_runtime": require_same_runtime,
            },
        }
    baseline_dashboard = baseline_check["dashboard"]
    current = json.loads(current_dashboard.read_text(encoding="utf-8"))
    report = _build_delivery_drift_report(
        baseline_dashboard,
        current,
        max_latency_regression_ratio=max_latency_regression_ratio,
        max_storage_regression_ratio=max_storage_regression_ratio,
        min_throughput_ratio=min_throughput_ratio,
        require_same_runtime=require_same_runtime,
        baseline_path=Path(str(baseline_check["dashboard_path"])),
        current_path=current_dashboard,
    )
    report["baseline_dir"] = str(baseline_dir)
    report["baseline_manifest_path"] = str(baseline_check["manifest_path"])
    report["baseline_manifest"] = baseline_check["manifest"]
    report["baseline_manifest_status"] = baseline_check["status"]
    report["baseline_manifest_warnings"] = baseline_check["warnings"]
    if baseline_check["warnings"]:
        report["warnings"] = list(dict.fromkeys([*report.get("warnings", []), *baseline_check["warnings"]]))
    return report


def _load_delivery_baseline(baseline_dir: Path) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    manifest_path = baseline_dir / "baseline_manifest.json"
    dashboard_path = baseline_dir / "delivery_dashboard.json"
    manifest: dict[str, object] = {}
    dashboard: dict[str, object] = {}
    if not baseline_dir.exists():
        failures.append("baseline_dir_missing")
    elif not baseline_dir.is_dir():
        failures.append("baseline_dir_not_directory")
    if not manifest_path.exists():
        failures.append("baseline_manifest_missing")
    else:
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                failures.append("baseline_manifest_not_object")
            else:
                manifest = loaded
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"baseline_manifest_read_error={exc}")
    if manifest and manifest.get("schema_version") != "bioframe.delivery_baseline.v1":
        failures.append(f"baseline_manifest_schema_version={manifest.get('schema_version')}")
    manifest_dashboard = manifest.get("dashboard") if manifest else None
    if manifest_dashboard:
        candidate = Path(str(manifest_dashboard))
        dashboard_path = candidate if candidate.is_absolute() else baseline_dir / candidate
    if not dashboard_path.exists():
        failures.append("baseline_dashboard_missing")
    else:
        observed_sha = _sha256_file(dashboard_path)
        expected_sha = manifest.get("dashboard_sha256") if manifest else None
        if expected_sha and str(expected_sha).lower() != observed_sha.lower():
            failures.append("baseline_dashboard_sha256_mismatch")
        elif not expected_sha:
            warnings.append("baseline_dashboard_sha256_missing")
        try:
            loaded_dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
            if not isinstance(loaded_dashboard, dict):
                failures.append("baseline_dashboard_not_object")
            else:
                dashboard = loaded_dashboard
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"baseline_dashboard_read_error={exc}")
    return {
        "schema_version": "bioframe.delivery_baseline_check.v1",
        "status": "pass" if not failures else "fail",
        "baseline_dir": str(baseline_dir),
        "manifest_path": str(manifest_path),
        "dashboard_path": str(dashboard_path),
        "manifest": manifest,
        "dashboard": dashboard,
        "failures": failures,
        "warnings": warnings,
    }


def _package_delivery_evidence(args: argparse.Namespace) -> int:
    evidence = _build_delivery_evidence_index(
        dashboard_path=args.dashboard,
        summary_paths=args.summary,
        source_audit_paths=getattr(args, "source_audit", []),
        discovery_report_paths=getattr(args, "discovery_report", []),
        drift_report_path=args.drift_report,
        release_id=args.release_id,
        bundle_dir=args.bundle_dir,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_evidence_markdown(evidence), encoding="utf-8")
    if args.bundle_dir is not None:
        _write_delivery_evidence_bundle_index(args.bundle_dir, evidence)
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0 if evidence["status"] == "pass" else 1


def _write_delivery_evidence_bundle_index(bundle_dir: Path, evidence: dict[str, object]) -> None:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "delivery_evidence.json").write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (bundle_dir / "delivery_evidence.md").write_text(
        _delivery_evidence_markdown(evidence),
        encoding="utf-8",
    )
    (bundle_dir / "README.md").write_text(
        _delivery_evidence_bundle_readme(evidence),
        encoding="utf-8",
    )
    (bundle_dir / "delivery_acceptance_spec.json").write_text(
        json.dumps(_delivery_bundle_acceptance_spec(evidence), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _delivery_evidence_bundle_readme(evidence: dict[str, object]) -> str:
    dashboard = evidence.get("dashboard", {})
    drift = evidence.get("drift", {})
    if not isinstance(dashboard, dict):
        dashboard = {}
    if not isinstance(drift, dict):
        drift = {}
    lines = [
        "# BioFrame Delivery Evidence Bundle",
        "",
        "This directory contains the small, portable evidence files for a BioFrame real-data delivery run.",
        "",
        "## Status",
        "",
        f"- Release ID: `{evidence.get('release_id') or 'NA'}`",
        f"- Evidence status: `{evidence.get('status') or 'NA'}`",
        f"- Dashboard gate: `{(dashboard.get('gate') or {}).get('status') if isinstance(dashboard.get('gate'), dict) else 'NA'}`",
        f"- Drift status: `{drift.get('status') or 'NA'}`",
        "",
        "## Files",
        "",
        "- `delivery_evidence.json`: machine-readable evidence index.",
        "- `delivery_evidence.md`: human-readable evidence index.",
        "- `delivery_acceptance_spec.json`: bundle-local acceptance spec for CI or receiver-side verification.",
        "- `artifacts/`: copied dashboard, drift report, per-dataset summaries, and optional source audits.",
        "",
        "## Verify",
        "",
        "Recommended receiver-side check:",
        "",
        "```bash",
        "bioframe verify-delivery-package . --require-no-warnings",
        "```",
        "",
        "Lower-level checks:",
        "",
        "```bash",
        "bioframe verify-delivery-evidence delivery_evidence.json --bundle-dir . --prefer-bundle",
        "```",
        "",
        "```bash",
        "bioframe accept-delivery-release-spec delivery_acceptance_spec.json",
        "```",
        "",
    ]
    return "\n".join(lines)


def _delivery_bundle_acceptance_spec(evidence: dict[str, object]) -> dict[str, object]:
    artifacts = evidence.get("bundle_artifacts", [])
    if not isinstance(artifacts, list):
        artifacts = []
    dashboard_path = None
    drift_path = None
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        kind = artifact.get("kind")
        relative = artifact.get("bundle_relative_path")
        if not relative:
            continue
        if kind == "delivery_dashboard":
            dashboard_path = str(relative)
        elif kind == "delivery_drift":
            drift_path = str(relative)
    spec_artifacts: dict[str, object] = {
        "dashboard": dashboard_path or "artifacts/delivery_dashboard.json",
        "evidence_json": "delivery_evidence.json",
        "bundle_dir": ".",
    }
    if drift_path is not None:
        spec_artifacts["drift_report"] = drift_path
    return {
        "schema_version": "bioframe.delivery_acceptance_spec.v1",
        "release_id": evidence.get("release_id"),
        "require_no_warnings": False,
        "artifacts": spec_artifacts,
    }


def _verify_delivery_evidence(args: argparse.Namespace) -> int:
    report = _build_delivery_evidence_verification(
        args.evidence_json,
        bundle_dir=args.bundle_dir,
        prefer_bundle=args.prefer_bundle,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_evidence_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _archive_delivery_evidence(args: argparse.Namespace) -> int:
    report = _build_delivery_evidence_archive(
        bundle_dir=args.bundle_dir,
        archive_path=args.archive_path,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_evidence_archive_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _verify_delivery_evidence_archive(args: argparse.Namespace) -> int:
    report = _build_delivery_evidence_archive_verification(
        archive_path=args.archive_path,
        expected_sha256=args.expected_sha256,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_evidence_archive_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _archive_delivery_baseline(args: argparse.Namespace) -> int:
    report = _build_delivery_baseline_archive(
        baseline_dir=args.baseline_dir,
        archive_path=args.archive_path,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_baseline_archive_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _verify_delivery_baseline_archive(args: argparse.Namespace) -> int:
    report = _build_delivery_baseline_archive_verification(
        archive_path=args.archive_path,
        expected_sha256=args.expected_sha256,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_baseline_archive_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _verify_delivery_package(args: argparse.Namespace) -> int:
    report = _build_delivery_package_verification(
        path=args.path,
        expected_sha256=args.expected_sha256,
        require_no_warnings=args.require_no_warnings,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_package_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _write_delivery_release_manifest(args: argparse.Namespace) -> int:
    manifest = _build_delivery_release_manifest(
        output_json=args.output_json,
        package_paths=args.package,
        release_id=args.release_id,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_manifest_markdown(manifest), encoding="utf-8")
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0 if manifest["status"] == "pass" else 1


def _verify_delivery_release_manifest(args: argparse.Namespace) -> int:
    report = _build_delivery_release_manifest_verification(
        manifest_json=args.manifest_json,
        require_no_warnings=args.require_no_warnings,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_manifest_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _package_delivery_release(args: argparse.Namespace) -> int:
    report = _build_delivery_release_handoff(
        output_dir=args.output_dir,
        package_paths=args.package,
        release_id=args.release_id,
        replace=args.replace,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_handoff_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _archive_delivery_release(args: argparse.Namespace) -> int:
    report = _build_delivery_release_archive(
        handoff_dir=args.handoff_dir,
        archive_path=args.archive_path,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_archive_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _verify_delivery_release_archive(args: argparse.Namespace) -> int:
    report = _build_delivery_release_archive_verification(
        archive_path=args.archive_path,
        expected_sha256=args.expected_sha256,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_archive_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _build_delivery_release_command(args: argparse.Namespace) -> int:
    report = _build_delivery_release_pipeline(
        output_dir=args.output_dir,
        summary_paths=args.summary,
        source_audit_paths=args.source_audit,
        discovery_report_paths=args.discovery_report,
        release_id=args.release_id,
        baseline_dashboard=args.baseline_dashboard,
        baseline_release_summary=args.baseline_release_summary,
        replace=args.replace,
        require_no_warnings=args.require_no_warnings,
        max_latency_regression_ratio=args.max_latency_regression_ratio,
        max_storage_regression_ratio=args.max_storage_regression_ratio,
        min_throughput_ratio=args.min_throughput_ratio,
        require_same_runtime=args.require_same_runtime,
    )
    report_json = args.output_json or (args.output_dir / "delivery_release_report.json")
    report_md = args.output_md or (args.output_dir / "delivery_release_report.md")
    report_json.parent.mkdir(parents=True, exist_ok=True)
    report_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report_md.parent.mkdir(parents=True, exist_ok=True)
    report_md.write_text(_delivery_release_pipeline_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _verify_delivery_release_index(args: argparse.Namespace) -> int:
    report = _build_delivery_release_index_verification(
        index_json=args.index_json,
        require_no_warnings=args.require_no_warnings,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_index_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _archive_delivery_release_dir(args: argparse.Namespace) -> int:
    report = _build_delivery_release_dir_archive(
        release_dir=args.release_dir,
        archive_path=args.archive_path,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_dir_archive_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _verify_delivery_release_dir_archive(args: argparse.Namespace) -> int:
    report = _build_delivery_release_dir_archive_verification(
        archive_path=args.archive_path,
        expected_sha256=args.expected_sha256,
        require_no_warnings=args.require_no_warnings,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_dir_archive_verification_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _summarize_delivery_release(args: argparse.Namespace) -> int:
    report = _build_delivery_release_summary(
        package=args.package,
        expected_sha256=args.expected_sha256,
        require_no_warnings=args.require_no_warnings,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_summary_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _compare_delivery_release_summaries(args: argparse.Namespace) -> int:
    baseline = json.loads(args.baseline_summary.read_text(encoding="utf-8"))
    current = json.loads(args.current_summary.read_text(encoding="utf-8"))
    report = _build_delivery_release_summary_comparison(
        baseline,
        current,
        baseline_path=args.baseline_summary,
        current_path=args.current_summary,
        max_latency_regression_ratio=args.max_latency_regression_ratio,
        max_storage_regression_ratio=args.max_storage_regression_ratio,
        min_throughput_ratio=args.min_throughput_ratio,
        require_same_datasets=args.require_same_datasets,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_release_summary_comparison_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _build_delivery_release_pipeline(
    *,
    output_dir: Path,
    summary_paths: list[Path],
    source_audit_paths: list[Path] | None,
    discovery_report_paths: list[Path] | None = None,
    release_id: str | None,
    baseline_dashboard: Path | None,
    baseline_release_summary: Path | None,
    replace: bool,
    require_no_warnings: bool,
    max_latency_regression_ratio: float,
    max_storage_regression_ratio: float,
    min_throughput_ratio: float,
    require_same_runtime: bool,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    source_audit_paths = source_audit_paths or []
    discovery_report_paths = discovery_report_paths or []
    if output_dir.exists() and any(output_dir.iterdir()) and not replace:
        failures.append("output_dir_exists_without_replace")
        return _delivery_release_pipeline_report(
            output_dir=output_dir,
            release_id=release_id,
            failures=failures,
            warnings=warnings,
            steps=[],
            artifacts={},
        )
    if output_dir.exists() and replace:
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    artifacts: dict[str, object] = {}
    steps: list[dict[str, object]] = []

    dashboard_json = output_dir / "delivery_dashboard.json"
    dashboard_md = output_dir / "delivery_dashboard.md"
    dashboard = _build_delivery_dashboard(summary_paths)
    dashboard["gate"] = _delivery_dashboard_gate(
        dashboard,
        require_ready=True,
        require_no_warnings=require_no_warnings,
    )
    _write_json_and_md(dashboard_json, dashboard_md, dashboard, _delivery_dashboard_markdown)
    _record_pipeline_step(steps, "dashboard", dashboard["gate"].get("status"), dashboard_json, dashboard["gate"].get("failures"), dashboard["gate"].get("warnings"))
    if dashboard["gate"].get("status") != "pass":
        failures.append(f"dashboard_gate={dashboard['gate'].get('status')}")
    artifacts["dashboard"] = str(dashboard_json)

    baseline_for_drift = baseline_dashboard
    baseline_data = dashboard
    if baseline_for_drift is not None:
        baseline_data = json.loads(baseline_for_drift.read_text(encoding="utf-8"))
    drift_json = output_dir / "delivery_drift.json"
    drift_md = output_dir / "delivery_drift.md"
    drift = _build_delivery_drift_report(
        baseline_data,
        dashboard,
        max_latency_regression_ratio=max_latency_regression_ratio,
        max_storage_regression_ratio=max_storage_regression_ratio,
        min_throughput_ratio=min_throughput_ratio,
        require_same_runtime=require_same_runtime,
        baseline_path=baseline_for_drift or dashboard_json,
        current_path=dashboard_json,
    )
    _write_json_and_md(drift_json, drift_md, drift, _delivery_drift_markdown)
    _record_pipeline_step(steps, "drift", drift.get("status"), drift_json, drift.get("failures"), drift.get("warnings"))
    if drift.get("status") != "pass":
        failures.append(f"drift_status={drift.get('status')}")
    artifacts["drift_report"] = str(drift_json)

    evidence_json = output_dir / "delivery_evidence.json"
    evidence_md = output_dir / "delivery_evidence.md"
    evidence_bundle = output_dir / "delivery_evidence_bundle"
    evidence = _build_delivery_evidence_index(
        dashboard_path=dashboard_json,
        summary_paths=summary_paths,
        drift_report_path=drift_json,
        source_audit_paths=source_audit_paths,
        discovery_report_paths=discovery_report_paths,
        release_id=release_id,
        bundle_dir=evidence_bundle,
    )
    evidence_json.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    evidence_md.write_text(_delivery_evidence_markdown(evidence), encoding="utf-8")
    _write_delivery_evidence_bundle_index(evidence_bundle, evidence)
    _record_pipeline_step(steps, "evidence_bundle", evidence.get("status"), evidence_json, evidence.get("failures"), None)
    if evidence.get("status") != "pass":
        failures.append(f"evidence_status={evidence.get('status')}")
    artifacts["evidence_json"] = str(evidence_json)
    artifacts["evidence_bundle"] = str(evidence_bundle)

    evidence_archive_json = output_dir / "delivery_evidence_archive.json"
    evidence_archive_md = output_dir / "delivery_evidence_archive.md"
    evidence_archive_path = output_dir / "delivery_evidence_bundle.tar.gz"
    evidence_archive = _build_delivery_evidence_archive(bundle_dir=evidence_bundle, archive_path=evidence_archive_path)
    _write_json_and_md(evidence_archive_json, evidence_archive_md, evidence_archive, _delivery_evidence_archive_markdown)
    _record_pipeline_step(steps, "evidence_archive", evidence_archive.get("status"), evidence_archive_json, evidence_archive.get("failures"), None)
    if evidence_archive.get("status") != "pass":
        failures.append(f"evidence_archive_status={evidence_archive.get('status')}")
    evidence_archive_sha = _archive_sha(evidence_archive)
    artifacts["evidence_archive"] = str(evidence_archive_path)
    artifacts["evidence_archive_report"] = str(evidence_archive_json)
    artifacts["evidence_archive_sha256"] = evidence_archive_sha

    baseline_dir = output_dir / "baseline"
    baseline_json = output_dir / "baseline_promotion.json"
    baseline_md = output_dir / "baseline_promotion.md"
    baseline = _build_delivery_baseline_promotion(
        dashboard_path=dashboard_json,
        baseline_dir=baseline_dir,
        acceptance_spec=evidence_bundle / "delivery_acceptance_spec.json",
        release_id=release_id,
        replace=True,
        require_no_warnings=require_no_warnings,
    )
    _write_json_and_md(baseline_json, baseline_md, baseline, _delivery_baseline_promotion_markdown)
    _record_pipeline_step(steps, "baseline", baseline.get("status"), baseline_json, baseline.get("failures"), baseline.get("warnings"))
    if baseline.get("status") != "pass":
        failures.append(f"baseline_status={baseline.get('status')}")
    artifacts["baseline_dir"] = str(baseline_dir)

    baseline_archive_json = output_dir / "baseline_archive.json"
    baseline_archive_md = output_dir / "baseline_archive.md"
    baseline_archive_path = output_dir / "baseline.tar.gz"
    baseline_archive = _build_delivery_baseline_archive(baseline_dir=baseline_dir, archive_path=baseline_archive_path)
    _write_json_and_md(baseline_archive_json, baseline_archive_md, baseline_archive, _delivery_baseline_archive_markdown)
    _record_pipeline_step(steps, "baseline_archive", baseline_archive.get("status"), baseline_archive_json, baseline_archive.get("failures"), None)
    if baseline_archive.get("status") != "pass":
        failures.append(f"baseline_archive_status={baseline_archive.get('status')}")
    artifacts["baseline_archive"] = str(baseline_archive_path)
    artifacts["baseline_archive_report"] = str(baseline_archive_json)
    artifacts["baseline_archive_sha256"] = _archive_sha(baseline_archive)

    handoff_dir = output_dir / "delivery_handoff"
    handoff_json = output_dir / "delivery_handoff_report.json"
    handoff_md = output_dir / "delivery_handoff_report.md"
    handoff = _build_delivery_release_handoff(
        output_dir=handoff_dir,
        package_paths=[evidence_archive_path, baseline_archive_path],
        release_id=release_id,
        replace=True,
    )
    _write_json_and_md(handoff_json, handoff_md, handoff, _delivery_release_handoff_markdown)
    _record_pipeline_step(steps, "handoff", handoff.get("status"), handoff_json, handoff.get("failures"), None)
    if handoff.get("status") != "pass":
        failures.append(f"handoff_status={handoff.get('status')}")
    artifacts["handoff_dir"] = str(handoff_dir)

    handoff_archive_json = output_dir / "delivery_handoff_archive.json"
    handoff_archive_md = output_dir / "delivery_handoff_archive.md"
    handoff_archive_path = output_dir / "delivery_handoff.tar.gz"
    handoff_archive = _build_delivery_release_archive(handoff_dir=handoff_dir, archive_path=handoff_archive_path)
    _write_json_and_md(handoff_archive_json, handoff_archive_md, handoff_archive, _delivery_release_archive_markdown)
    _record_pipeline_step(steps, "handoff_archive", handoff_archive.get("status"), handoff_archive_json, handoff_archive.get("failures"), None)
    if handoff_archive.get("status") != "pass":
        failures.append(f"handoff_archive_status={handoff_archive.get('status')}")
    handoff_archive_sha = _archive_sha(handoff_archive)
    artifacts["handoff_archive"] = str(handoff_archive_path)
    artifacts["handoff_archive_report"] = str(handoff_archive_json)
    artifacts["handoff_archive_sha256"] = handoff_archive_sha

    acceptance_spec_json = output_dir / "delivery_acceptance_spec.json"
    acceptance_spec = _build_delivery_acceptance_spec(
        output_json=acceptance_spec_json,
        dashboard_path=dashboard_json,
        drift_report_path=drift_json,
        evidence_json=evidence_bundle / "delivery_evidence.json",
        bundle_dir=evidence_bundle,
        archive_path=evidence_archive_path,
        archive_report=evidence_archive_json,
        expected_archive_sha256=evidence_archive_sha,
        handoff_package=handoff_archive_path,
        handoff_report=handoff_archive_json,
        expected_handoff_sha256=handoff_archive_sha,
        release_id=release_id,
        require_no_warnings=require_no_warnings,
    )
    acceptance_spec_json.write_text(json.dumps(acceptance_spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    artifacts["acceptance_spec"] = str(acceptance_spec_json)

    acceptance_spec_audit_json = output_dir / "delivery_acceptance_spec_audit.json"
    acceptance_spec_audit_md = output_dir / "delivery_acceptance_spec_audit.md"
    acceptance_spec_audit = _build_delivery_acceptance_spec_audit(acceptance_spec_json)
    _write_json_and_md(acceptance_spec_audit_json, acceptance_spec_audit_md, acceptance_spec_audit, _delivery_acceptance_spec_audit_markdown)
    _record_pipeline_step(steps, "acceptance_spec_audit", acceptance_spec_audit.get("status"), acceptance_spec_audit_json, acceptance_spec_audit.get("failures"), acceptance_spec_audit.get("warnings"))
    if acceptance_spec_audit.get("status") != "pass":
        failures.append(f"acceptance_spec_audit_status={acceptance_spec_audit.get('status')}")

    acceptance_json = output_dir / "delivery_acceptance.json"
    acceptance_md = output_dir / "delivery_acceptance.md"
    acceptance = _build_delivery_acceptance_report_from_spec(acceptance_spec_json)
    _write_json_and_md(acceptance_json, acceptance_md, acceptance, _delivery_acceptance_markdown)
    _record_pipeline_step(steps, "acceptance", acceptance.get("status"), acceptance_json, acceptance.get("failures"), acceptance.get("warnings"))
    if acceptance.get("status") != "pass":
        failures.append(f"acceptance_status={acceptance.get('status')}")
    artifacts["acceptance"] = str(acceptance_json)

    for step in steps:
        for warning in step.get("warnings") or []:
            warnings.append(f"{step.get('name')}:{warning}")
    failures = list(dict.fromkeys(failures))
    warnings = list(dict.fromkeys(warnings))
    report = _delivery_release_pipeline_report(
        output_dir=output_dir,
        release_id=release_id,
        failures=failures,
        warnings=warnings,
        steps=steps,
        artifacts=artifacts,
    )
    index_json = output_dir / "delivery_release_index.json"
    index_md = output_dir / "delivery_release_index.md"
    readme = output_dir / "README.md"
    index = _delivery_release_pipeline_index(report)
    index_json.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    index_md.write_text(_delivery_release_pipeline_index_markdown(index), encoding="utf-8")
    readme.write_text(_delivery_release_pipeline_readme(report, index), encoding="utf-8")
    artifacts["release_index"] = str(index_json)
    artifacts["readme"] = str(readme)
    release_summary_json = output_dir / "delivery_release_summary.json"
    release_summary_md = output_dir / "delivery_release_summary.md"
    release_summary = _build_delivery_release_summary(
        package=output_dir,
        expected_sha256=None,
        require_no_warnings=False,
    )
    _write_json_and_md(release_summary_json, release_summary_md, release_summary, _delivery_release_summary_markdown)
    artifacts["release_summary"] = str(release_summary_json)
    if baseline_release_summary is not None:
        release_summary_comparison_json = output_dir / "delivery_release_summary_comparison.json"
        release_summary_comparison_md = output_dir / "delivery_release_summary_comparison.md"
        baseline_release_summary_data = json.loads(baseline_release_summary.read_text(encoding="utf-8"))
        release_summary_comparison = _build_delivery_release_summary_comparison(
            baseline_release_summary_data,
            release_summary,
            baseline_path=baseline_release_summary,
            current_path=release_summary_json,
            max_latency_regression_ratio=max_latency_regression_ratio,
            max_storage_regression_ratio=max_storage_regression_ratio,
            min_throughput_ratio=min_throughput_ratio,
            require_same_datasets=True,
        )
        _write_json_and_md(
            release_summary_comparison_json,
            release_summary_comparison_md,
            release_summary_comparison,
            _delivery_release_summary_comparison_markdown,
        )
        _record_pipeline_step(
            steps,
            "release_summary_comparison",
            release_summary_comparison.get("status"),
            release_summary_comparison_json,
            release_summary_comparison.get("failures"),
            release_summary_comparison.get("warnings"),
        )
        if release_summary_comparison.get("status") != "pass":
            failures.append(f"release_summary_comparison_status={release_summary_comparison.get('status')}")
        artifacts["release_summary_comparison"] = str(release_summary_comparison_json)
    report = _delivery_release_pipeline_report(
        output_dir=output_dir,
        release_id=release_id,
        failures=failures,
        warnings=warnings,
        steps=steps,
        artifacts=artifacts,
    )
    return report


def _archive_sha(report: dict[str, object]) -> str | None:
    archive = report.get("archive")
    if isinstance(archive, dict) and archive.get("sha256"):
        return str(archive.get("sha256"))
    return None


def _write_json_and_md(
    json_path: Path,
    md_path: Path,
    report: dict[str, object],
    markdown_fn: Callable[[dict[str, object]], str],
) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(markdown_fn(report), encoding="utf-8")


def _record_pipeline_step(
    steps: list[dict[str, object]],
    name: str,
    status: object,
    path: Path,
    failures: object,
    warnings: object,
) -> None:
    steps.append(
        {
            "name": name,
            "status": status,
            "path": str(path),
            "failures": failures or [],
            "warnings": warnings or [],
        }
    )


def _delivery_release_pipeline_report(
    *,
    output_dir: Path,
    release_id: str | None,
    failures: list[str],
    warnings: list[str],
    steps: list[dict[str, object]],
    artifacts: dict[str, object],
) -> dict[str, object]:
    return {
        "schema_version": "bioframe.delivery_release_pipeline.v1",
        "status": "pass" if not failures else "fail",
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "release_id": release_id,
        "output_dir": str(output_dir),
        "failures": failures,
        "warnings": warnings,
        "steps": steps,
        "artifacts": artifacts,
    }


def _delivery_release_pipeline_markdown(report: dict[str, object]) -> str:
    steps = report.get("steps", [])
    if not isinstance(steps, list):
        steps = []
    artifacts = report.get("artifacts", {})
    if not isinstance(artifacts, dict):
        artifacts = {}
    lines = [
        "# BioFrame Delivery Release Pipeline",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| output dir | {_md_value(report.get('output_dir'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
        "## Steps",
        "",
        "| Step | Status | Path | Failures | Warnings |",
        "|---|---|---|---|---|",
    ]
    for step in steps:
        if not isinstance(step, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(step.get("name")),
                    _md_value(step.get("status")),
                    _md_value(step.get("path")),
                    _md_value(step.get("failures")),
                    _md_value(step.get("warnings")),
                ]
            )
            + " |"
        )
    lines.extend(["", "## Artifacts", "", "| Name | Value |", "|---|---|"])
    for key, value in artifacts.items():
        lines.append(f"| {_md_value(key)} | {_md_value(value)} |")
    return "\n".join(lines) + "\n"


def _delivery_release_pipeline_index(report: dict[str, object]) -> dict[str, object]:
    artifacts = report.get("artifacts", {})
    if not isinstance(artifacts, dict):
        artifacts = {}
    file_keys = [
        "dashboard",
        "drift_report",
        "evidence_json",
        "evidence_archive",
        "baseline_archive",
        "handoff_archive",
        "acceptance_spec",
        "acceptance",
    ]
    files = []
    for key in file_keys:
        value = artifacts.get(key)
        if not value:
            continue
        path = Path(str(value))
        if path.exists() and path.is_file():
            record = _evidence_file_record(path, key)
            try:
                record["release_relative_path"] = path.resolve().relative_to(Path(str(report.get("output_dir"))).resolve()).as_posix()
            except ValueError:
                record["release_relative_path"] = str(path)
            files.append(record)
    return {
        "schema_version": "bioframe.delivery_release_index.v1",
        "status": report.get("status"),
        "release_id": report.get("release_id"),
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "output_dir": report.get("output_dir"),
        "failures": report.get("failures") or [],
        "warnings": report.get("warnings") or [],
        "steps": report.get("steps") or [],
        "artifacts": artifacts,
        "files": files,
        "recommended_receiver_checks": [
            "bioframe verify-delivery-package delivery_handoff.tar.gz --expected-sha256 <handoff_sha256>",
            "bioframe accept-delivery-release-spec delivery_acceptance_spec.json",
        ],
    }


def _delivery_release_pipeline_index_markdown(index: dict[str, object]) -> str:
    files = index.get("files", [])
    if not isinstance(files, list):
        files = []
    lines = [
        "# BioFrame Delivery Release Index",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(index.get('status'))} |",
        f"| release id | {_md_value(index.get('release_id'))} |",
        f"| output dir | {_md_value(index.get('output_dir'))} |",
        f"| failures | {_md_value(index.get('failures'))} |",
        f"| warnings | {_md_value(index.get('warnings'))} |",
        "",
        "## Files",
        "",
        "| Kind | Relative Path | Size Bytes | SHA256 |",
        "|---|---|---:|---|",
    ]
    for item in files:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("kind")),
                    _md_value(item.get("release_relative_path")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    lines.extend(["", "## Receiver Checks", "", "```bash"])
    for command in index.get("recommended_receiver_checks") or []:
        lines.append(str(command))
    lines.extend(["```", ""])
    return "\n".join(lines)


def _delivery_release_pipeline_readme(report: dict[str, object], index: dict[str, object]) -> str:
    handoff_sha = None
    for item in index.get("files") or []:
        if isinstance(item, dict) and item.get("kind") == "handoff_archive":
            handoff_sha = item.get("sha256")
            break
    verify_command = "bioframe verify-delivery-package delivery_handoff.tar.gz"
    if handoff_sha:
        verify_command += f" --expected-sha256 {handoff_sha}"
    return "\n".join(
        [
            "# BioFrame Delivery Release",
            "",
            "This directory is a complete BioFrame delivery release package.",
            "",
            "## Status",
            "",
            f"- Release ID: `{report.get('release_id') or 'NA'}`",
            f"- Status: `{report.get('status') or 'NA'}`",
            f"- Failures: `{report.get('failures') or []}`",
            f"- Warnings: `{report.get('warnings') or []}`",
            "",
            "## Receiver Verification",
            "",
            "Verify the portable handoff archive:",
            "",
            "```bash",
            verify_command,
            "```",
            "",
            "Verify the pinned acceptance contract:",
            "",
            "```bash",
            "bioframe accept-delivery-release-spec delivery_acceptance_spec.json",
            "```",
            "",
            "## Key Files",
            "",
            "- `delivery_release_index.json`: machine-readable release file index with sha256 digests.",
            "- `delivery_release_report.json`: machine-readable pipeline report.",
            "- `delivery_acceptance.json`: final acceptance report.",
            "- `delivery_acceptance_spec.json`: pinned acceptance contract.",
            "- `delivery_handoff.tar.gz`: portable receiver handoff archive.",
            "- `delivery_handoff/`: unpacked handoff directory.",
            "- `delivery_evidence_bundle.tar.gz`: portable evidence archive.",
            "- `baseline.tar.gz`: portable drift baseline archive.",
            "",
        ]
    )


def _build_delivery_release_index_verification(
    *,
    index_json: Path,
    require_no_warnings: bool = False,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    file_checks: list[dict[str, object]] = []
    semantic_checks: list[dict[str, object]] = []
    index: dict[str, object] = {}
    try:
        loaded = json.loads(index_json.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            failures.append("index_not_object")
        else:
            index = loaded
    except (OSError, json.JSONDecodeError) as exc:
        failures.append(f"index_read_error={exc}")

    if index and index.get("schema_version") != "bioframe.delivery_release_index.v1":
        failures.append(f"schema_version={index.get('schema_version')}")
    if index.get("status") != "pass":
        failures.append(f"index_status={index.get('status')}")
    index_warnings = index.get("warnings") if isinstance(index.get("warnings"), list) else []
    if index_warnings:
        warnings.extend(str(warning) for warning in index_warnings)
        if require_no_warnings:
            failures.append(f"index_warning_count={len(index_warnings)}")

    base_dir = index_json.parent
    files = index.get("files", []) if isinstance(index.get("files"), list) else []
    by_kind: dict[str, dict[str, object]] = {}
    for record in files:
        if not isinstance(record, dict):
            failures.append("file_record_not_object")
            continue
        kind = str(record.get("kind") or "unknown")
        by_kind[kind] = record
        path = _resolve_release_index_file(record, base_dir=base_dir)
        check = _verify_release_index_file(record, path)
        file_checks.append(check)
        if check.get("status") != "pass":
            failures.append(f"{kind}:{check.get('reason')}")

    handoff_record = by_kind.get("handoff_archive")
    if handoff_record is not None:
        handoff_path = _resolve_release_index_file(handoff_record, base_dir=base_dir)
        expected_sha = handoff_record.get("sha256")
        package_report = _build_delivery_package_verification(
            path=handoff_path,
            expected_sha256=str(expected_sha) if expected_sha else None,
            require_no_warnings=require_no_warnings,
        )
        semantic_checks.append(
            {
                "name": "handoff_package",
                "path": str(handoff_path),
                "status": package_report.get("status"),
                "package_kind": package_report.get("package_kind"),
                "failures": package_report.get("failures"),
                "warnings": package_report.get("warnings"),
            }
        )
        if package_report.get("status") != "pass":
            failures.append(f"handoff_package_status={package_report.get('status')}")
    else:
        failures.append("handoff_archive_missing_from_index")

    spec_record = by_kind.get("acceptance_spec")
    if spec_record is not None:
        spec_path = _resolve_release_index_file(spec_record, base_dir=base_dir)
        try:
            audit = _build_delivery_acceptance_spec_audit(spec_path)
            acceptance = _build_delivery_acceptance_report_from_spec(spec_path) if audit.get("status") == "pass" else None
            status = "pass" if audit.get("status") == "pass" and isinstance(acceptance, dict) and acceptance.get("status") == "pass" else "fail"
            spec_warnings = []
            spec_failures = list(audit.get("failures") or [])
            if isinstance(acceptance, dict):
                spec_warnings = list(acceptance.get("warnings") or [])
                spec_failures.extend(acceptance.get("failures") or [])
            semantic_checks.append(
                {
                    "name": "acceptance_spec",
                    "path": str(spec_path),
                    "status": status,
                    "audit_status": audit.get("status"),
                    "acceptance_status": acceptance.get("status") if isinstance(acceptance, dict) else None,
                    "failures": spec_failures,
                    "warnings": [*(audit.get("warnings") or []), *spec_warnings],
                }
            )
            if status != "pass":
                failures.append("acceptance_spec_status=fail")
            if spec_warnings:
                warnings.extend(f"acceptance_spec:{warning}" for warning in spec_warnings)
                if require_no_warnings:
                    failures.append(f"acceptance_spec_warning_count={len(spec_warnings)}")
        except Exception as exc:
            semantic_checks.append({"name": "acceptance_spec", "path": str(spec_path), "status": "fail", "failures": [str(exc)], "warnings": []})
            failures.append(f"acceptance_spec_error={exc}")
    else:
        failures.append("acceptance_spec_missing_from_index")

    failures = list(dict.fromkeys(failures))
    warnings = list(dict.fromkeys(warnings))
    return {
        "schema_version": "bioframe.delivery_release_index_verification.v1",
        "status": "pass" if not failures else "fail",
        "index_json": str(index_json),
        "release_id": index.get("release_id"),
        "require_no_warnings": require_no_warnings,
        "failures": failures,
        "warnings": warnings,
        "file_checks": file_checks,
        "semantic_checks": semantic_checks,
    }


def _resolve_release_index_file(record: dict[str, object], *, base_dir: Path) -> Path:
    relative = record.get("release_relative_path")
    if relative:
        return base_dir / str(relative)
    path = Path(str(record.get("path")))
    return path if path.is_absolute() else base_dir / path


def _verify_release_index_file(record: dict[str, object], path: Path) -> dict[str, object]:
    expected_size = record.get("size_bytes")
    expected_sha = record.get("sha256")
    kind = record.get("kind")
    if not path.exists():
        return {
            "kind": kind,
            "path": str(path),
            "status": "fail",
            "reason": "missing",
            "expected_size_bytes": expected_size,
            "observed_size_bytes": None,
            "expected_sha256": expected_sha,
            "observed_sha256": None,
        }
    observed_size = path.stat().st_size
    observed_sha = _sha256_file(path)
    reasons = []
    if expected_size is not None and int(expected_size) != observed_size:
        reasons.append("size_mismatch")
    if expected_sha and str(expected_sha).lower() != observed_sha.lower():
        reasons.append("sha256_mismatch")
    return {
        "kind": kind,
        "path": str(path),
        "status": "fail" if reasons else "pass",
        "reason": ",".join(reasons) if reasons else "ok",
        "expected_size_bytes": expected_size,
        "observed_size_bytes": observed_size,
        "expected_sha256": expected_sha,
        "observed_sha256": observed_sha,
    }


def _delivery_release_index_verification_markdown(report: dict[str, object]) -> str:
    file_checks = report.get("file_checks", [])
    semantic_checks = report.get("semantic_checks", [])
    if not isinstance(file_checks, list):
        file_checks = []
    if not isinstance(semantic_checks, list):
        semantic_checks = []
    lines = [
        "# BioFrame Delivery Release Index Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| index | {_md_value(report.get('index_json'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
        "## Files",
        "",
        "| Kind | Status | Path | Reason | Observed SHA256 |",
        "|---|---|---|---|---|",
    ]
    for check in file_checks:
        if not isinstance(check, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(check.get("kind")),
                    _md_value(check.get("status")),
                    _md_value(check.get("path")),
                    _md_value(check.get("reason")),
                    _md_value(check.get("observed_sha256")),
                ]
            )
            + " |"
        )
    lines.extend(["", "## Semantic Checks", "", "| Check | Status | Path | Failures | Warnings |", "|---|---|---|---|---|"])
    for check in semantic_checks:
        if not isinstance(check, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(check.get("name")),
                    _md_value(check.get("status")),
                    _md_value(check.get("path")),
                    _md_value(check.get("failures")),
                    _md_value(check.get("warnings")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_release_dir_archive(*, release_dir: Path, archive_path: Path) -> dict[str, object]:
    failures: list[str] = []
    index_verification: dict[str, object] | None = None
    if not release_dir.exists() or not release_dir.is_dir():
        failures.append("release_dir_missing")
        files: list[dict[str, object]] = []
    else:
        files = _delivery_release_dir_file_records(release_dir)
        index_path = release_dir / "delivery_release_index.json"
        if not index_path.exists():
            failures.append("delivery_release_index_missing")
        else:
            index_verification = _build_delivery_release_index_verification(
                index_json=index_path,
                require_no_warnings=False,
            )
            if index_verification.get("status") != "pass":
                failures.append(f"release_index_status={index_verification.get('status')}")
    if not files:
        failures.append("release_dir_empty")
    archive_record = None
    if not failures:
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        _write_delivery_release_dir_tarball(release_dir, archive_path, files)
        archive_record = _evidence_file_record(archive_path, "delivery_release_dir_archive")
    return {
        "schema_version": "bioframe.delivery_release_dir_archive.v1",
        "status": "pass" if not failures else "fail",
        "release_dir": str(release_dir),
        "archive": archive_record,
        "archive_path": str(archive_path),
        "file_count": len(files),
        "total_uncompressed_bytes": sum(int(item.get("size_bytes") or 0) for item in files),
        "files": files,
        "release_index_status": index_verification.get("status") if isinstance(index_verification, dict) else None,
        "release_index_failures": index_verification.get("failures") if isinstance(index_verification, dict) else None,
        "failures": failures,
    }


def _build_delivery_release_dir_archive_verification(
    *,
    archive_path: Path,
    expected_sha256: str | None,
    require_no_warnings: bool = False,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    archive_record = None
    observed_sha = None
    extracted_release_dir = None
    index_verification: dict[str, object] | None = None
    members: list[dict[str, object]] = []
    if not archive_path.exists():
        failures.append("archive_missing")
    elif not archive_path.is_file():
        failures.append("archive_not_file")
    else:
        archive_record = _evidence_file_record(archive_path, "delivery_release_dir_archive")
        observed_sha = str(archive_record.get("sha256"))
        if expected_sha256 and observed_sha.lower() != expected_sha256.lower():
            failures.append("archive_sha256_mismatch")
        with tempfile.TemporaryDirectory() as tmpdir:
            extract_root = Path(tmpdir) / "extract"
            extract_root.mkdir(parents=True, exist_ok=True)
            try:
                with tarfile.open(archive_path, "r:gz") as tar:
                    members = _safe_extract_tarball(tar, extract_root)
            except (tarfile.TarError, OSError) as exc:
                failures.append(f"archive_read_error={exc}")
            if members:
                root_names = sorted({(extract_root / str(item["name"])).parts[len(extract_root.parts)] for item in members if item.get("name")})
                if len(root_names) != 1:
                    failures.append("archive_release_root_ambiguous")
                else:
                    extracted_release_dir = extract_root / root_names[0]
                    index_path = extracted_release_dir / "delivery_release_index.json"
                    if not index_path.exists():
                        failures.append("delivery_release_index_missing")
                    else:
                        index_verification = _build_delivery_release_index_verification(
                            index_json=index_path,
                            require_no_warnings=require_no_warnings,
                        )
                        if index_verification.get("status") != "pass":
                            failures.append(f"release_index_status={index_verification.get('status')}")
                        index_warnings = index_verification.get("warnings", []) if isinstance(index_verification, dict) else []
                        if isinstance(index_warnings, list):
                            warnings.extend(str(warning) for warning in index_warnings)
    if require_no_warnings and warnings:
        failures.extend(f"warning={warning}" for warning in warnings)
    failures = list(dict.fromkeys(failures))
    warnings = list(dict.fromkeys(warnings))
    return {
        "schema_version": "bioframe.delivery_release_dir_archive_verification.v1",
        "status": "pass" if not failures else "fail",
        "archive_path": str(archive_path),
        "archive": archive_record,
        "expected_sha256": expected_sha256,
        "observed_sha256": observed_sha,
        "extracted_release_dir": str(extracted_release_dir) if extracted_release_dir is not None else None,
        "member_count": len(members),
        "members": members,
        "release_index_status": index_verification.get("status") if isinstance(index_verification, dict) else None,
        "release_index_failures": index_verification.get("failures") if isinstance(index_verification, dict) else None,
        "release_index_warnings": index_verification.get("warnings") if isinstance(index_verification, dict) else None,
        "release_index_report": index_verification,
        "failures": failures,
        "warnings": warnings,
    }


def _delivery_release_dir_file_records(release_dir: Path) -> list[dict[str, object]]:
    records = []
    for path in sorted((item for item in release_dir.rglob("*") if item.is_file()), key=lambda item: item.relative_to(release_dir).as_posix()):
        record = _evidence_file_record(path, "delivery_release_dir_file")
        record["release_relative_path"] = path.relative_to(release_dir).as_posix()
        records.append(record)
    return records


def _write_delivery_release_dir_tarball(release_dir: Path, archive_path: Path, files: list[dict[str, object]]) -> None:
    with tarfile.open(archive_path, "w:gz") as tar:
        for record in files:
            relative = str(record.get("release_relative_path"))
            if not relative or relative.startswith("..") or Path(relative).is_absolute():
                continue
            tar.add(release_dir / relative, arcname=Path(release_dir.name) / relative, recursive=False)


def _delivery_release_dir_archive_markdown(report: dict[str, object]) -> str:
    archive = report.get("archive", {})
    files = report.get("files", [])
    if not isinstance(archive, dict):
        archive = {}
    if not isinstance(files, list):
        files = []
    lines = [
        "# BioFrame Delivery Release Directory Archive",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| release dir | {_md_value(report.get('release_dir'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| archive sha256 | {_md_value(archive.get('sha256'))} |",
        f"| release index status | {_md_value(report.get('release_index_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        "",
        "## Files",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in files:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("release_relative_path")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _delivery_release_dir_archive_verification_markdown(report: dict[str, object]) -> str:
    members = report.get("members", [])
    if not isinstance(members, list):
        members = []
    lines = [
        "# BioFrame Delivery Release Directory Archive Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| expected sha256 | {_md_value(report.get('expected_sha256'))} |",
        f"| observed sha256 | {_md_value(report.get('observed_sha256'))} |",
        f"| release index status | {_md_value(report.get('release_index_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
        "## Members",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in members:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("name")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_release_handoff(
    *,
    output_dir: Path,
    package_paths: list[Path],
    release_id: str | None,
    replace: bool,
) -> dict[str, object]:
    failures: list[str] = []
    copied_packages: list[Path] = []
    if output_dir.exists() and any(output_dir.iterdir()) and not replace:
        failures.append("output_dir_exists_without_replace")
    if not package_paths:
        failures.append("no_packages")
    if failures:
        return {
            "schema_version": "bioframe.delivery_release_handoff.v1",
            "status": "fail",
            "release_id": release_id,
            "output_dir": str(output_dir),
            "failures": failures,
            "copied_packages": [],
            "manifest": None,
            "verification": None,
        }
    if output_dir.exists() and replace:
        shutil.rmtree(output_dir)
    packages_dir = output_dir / "packages"
    packages_dir.mkdir(parents=True, exist_ok=True)
    seen_names: set[str] = set()
    for package in package_paths:
        if not package.exists():
            failures.append(f"{package}:missing")
            continue
        target_name = package.name
        if target_name in seen_names:
            failures.append(f"{package}:duplicate_package_name={target_name}")
            continue
        seen_names.add(target_name)
        target = packages_dir / target_name
        if package.is_dir():
            shutil.copytree(package, target)
        else:
            shutil.copy2(package, target)
        copied_packages.append(target)
    manifest_path = output_dir / "delivery_release_manifest.json"
    manifest_md = output_dir / "delivery_release_manifest.md"
    manifest = _build_delivery_release_manifest(
        output_json=manifest_path,
        package_paths=copied_packages,
        release_id=release_id,
    )
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest_md.write_text(_delivery_release_manifest_markdown(manifest), encoding="utf-8")
    (output_dir / "README.md").write_text(_delivery_release_handoff_readme(manifest), encoding="utf-8")
    verification = _build_delivery_package_verification(
        path=manifest_path,
        expected_sha256=None,
        require_no_warnings=False,
    )
    if manifest.get("status") != "pass":
        failures.append(f"manifest_status={manifest.get('status')}")
    if verification.get("status") != "pass":
        failures.append(f"verification_status={verification.get('status')}")
    failures = list(dict.fromkeys(failures))
    return {
        "schema_version": "bioframe.delivery_release_handoff.v1",
        "status": "pass" if not failures else "fail",
        "release_id": release_id,
        "output_dir": str(output_dir),
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "manifest_path": str(manifest_path),
        "manifest_markdown": str(manifest_md),
        "readme": str(output_dir / "README.md"),
        "copied_packages": [str(path) for path in copied_packages],
        "manifest": manifest,
        "verification": verification,
        "failures": failures,
    }


def _delivery_release_handoff_readme(manifest: dict[str, object]) -> str:
    return "\n".join(
        [
            "# BioFrame Delivery Release Handoff",
            "",
            "This directory is a self-contained BioFrame delivery handoff package.",
            "",
            "## Status",
            "",
            f"- Release ID: `{manifest.get('release_id') or 'NA'}`",
            f"- Manifest status: `{manifest.get('status') or 'NA'}`",
            f"- Package count: `{manifest.get('package_count') or 0}`",
            "",
            "## Verify",
            "",
            "```bash",
            "bioframe verify-delivery-package .",
            "```",
            "",
            "Equivalent explicit manifest check:",
            "",
            "```bash",
            "bioframe verify-delivery-package delivery_release_manifest.json",
            "```",
            "",
            "## Files",
            "",
            "- `delivery_release_manifest.json`: machine-readable package index.",
            "- `delivery_release_manifest.md`: human-readable package index.",
            "- `packages/`: copied delivery packages referenced by the manifest.",
            "",
        ]
    )


def _delivery_release_handoff_markdown(report: dict[str, object]) -> str:
    lines = [
        "# BioFrame Delivery Release Handoff",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| output dir | {_md_value(report.get('output_dir'))} |",
        f"| manifest | {_md_value(report.get('manifest_path'))} |",
        f"| readme | {_md_value(report.get('readme'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        "",
        "## Packages",
        "",
        "| Path |",
        "|---|",
    ]
    for path in report.get("copied_packages", []):
        lines.append(f"| {_md_value(path)} |")
    return "\n".join(lines) + "\n"


def _build_delivery_release_archive(*, handoff_dir: Path, archive_path: Path) -> dict[str, object]:
    failures: list[str] = []
    verification: dict[str, object] | None = None
    if not handoff_dir.exists() or not handoff_dir.is_dir():
        failures.append("handoff_dir_missing")
        files: list[dict[str, object]] = []
    else:
        files = _delivery_release_handoff_file_records(handoff_dir)
        verification = _build_delivery_package_verification(
            path=handoff_dir,
            expected_sha256=None,
            require_no_warnings=False,
        )
        if verification.get("status") != "pass":
            failures.append(f"handoff_status={verification.get('status')}")
    if not files:
        failures.append("handoff_empty")
    archive_record = None
    if not failures:
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        _write_delivery_release_handoff_tarball(handoff_dir, archive_path, files)
        archive_record = _evidence_file_record(archive_path, "delivery_release_archive")
    return {
        "schema_version": "bioframe.delivery_release_archive.v1",
        "status": "pass" if not failures else "fail",
        "handoff_dir": str(handoff_dir),
        "archive": archive_record,
        "archive_path": str(archive_path),
        "file_count": len(files),
        "total_uncompressed_bytes": sum(int(item.get("size_bytes") or 0) for item in files),
        "files": files,
        "handoff_status": verification.get("status") if isinstance(verification, dict) else None,
        "handoff_failures": verification.get("failures") if isinstance(verification, dict) else None,
        "failures": failures,
    }


def _build_delivery_release_archive_verification(
    *,
    archive_path: Path,
    expected_sha256: str | None,
) -> dict[str, object]:
    failures: list[str] = []
    archive_record = None
    observed_sha = None
    extracted_handoff_dir = None
    handoff_verification: dict[str, object] | None = None
    members: list[dict[str, object]] = []
    if not archive_path.exists():
        failures.append("archive_missing")
    elif not archive_path.is_file():
        failures.append("archive_not_file")
    else:
        archive_record = _evidence_file_record(archive_path, "delivery_release_archive")
        observed_sha = str(archive_record.get("sha256"))
        if expected_sha256 and observed_sha.lower() != expected_sha256.lower():
            failures.append("archive_sha256_mismatch")
        with tempfile.TemporaryDirectory() as tmpdir:
            extract_root = Path(tmpdir) / "extract"
            extract_root.mkdir(parents=True, exist_ok=True)
            try:
                with tarfile.open(archive_path, "r:gz") as tar:
                    members = _safe_extract_tarball(tar, extract_root)
            except (tarfile.TarError, OSError) as exc:
                failures.append(f"archive_read_error={exc}")
            if members:
                root_names = sorted({(extract_root / str(item["name"])).parts[len(extract_root.parts)] for item in members if item.get("name")})
                if len(root_names) != 1:
                    failures.append("archive_handoff_root_ambiguous")
                else:
                    extracted_handoff_dir = extract_root / root_names[0]
                    handoff_verification = _build_delivery_package_verification(
                        path=extracted_handoff_dir,
                        expected_sha256=None,
                        require_no_warnings=False,
                    )
                    if handoff_verification.get("status") != "pass":
                        failures.append(f"handoff_status={handoff_verification.get('status')}")
    return {
        "schema_version": "bioframe.delivery_release_archive_verification.v1",
        "status": "pass" if not failures else "fail",
        "archive_path": str(archive_path),
        "archive": archive_record,
        "expected_sha256": expected_sha256,
        "observed_sha256": observed_sha,
        "extracted_handoff_dir": str(extracted_handoff_dir) if extracted_handoff_dir is not None else None,
        "member_count": len(members),
        "members": members,
        "handoff_status": handoff_verification.get("status") if isinstance(handoff_verification, dict) else None,
        "handoff_failures": handoff_verification.get("failures") if isinstance(handoff_verification, dict) else None,
        "handoff_report": handoff_verification.get("report") if isinstance(handoff_verification, dict) else None,
        "failures": failures,
    }


def _delivery_release_handoff_file_records(handoff_dir: Path) -> list[dict[str, object]]:
    records = []
    for path in sorted((item for item in handoff_dir.rglob("*") if item.is_file()), key=lambda item: item.relative_to(handoff_dir).as_posix()):
        record = _evidence_file_record(path, "delivery_release_handoff_file")
        record["handoff_relative_path"] = path.relative_to(handoff_dir).as_posix()
        records.append(record)
    return records


def _write_delivery_release_handoff_tarball(handoff_dir: Path, archive_path: Path, files: list[dict[str, object]]) -> None:
    with tarfile.open(archive_path, "w:gz") as tar:
        for record in files:
            relative = str(record.get("handoff_relative_path"))
            if not relative or relative.startswith("..") or Path(relative).is_absolute():
                continue
            tar.add(handoff_dir / relative, arcname=Path(handoff_dir.name) / relative, recursive=False)


def _delivery_release_archive_markdown(report: dict[str, object]) -> str:
    archive = report.get("archive", {})
    files = report.get("files", [])
    if not isinstance(archive, dict):
        archive = {}
    if not isinstance(files, list):
        files = []
    lines = [
        "# BioFrame Delivery Release Archive",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| handoff dir | {_md_value(report.get('handoff_dir'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| archive sha256 | {_md_value(archive.get('sha256'))} |",
        f"| handoff status | {_md_value(report.get('handoff_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        "",
        "## Files",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in files:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("handoff_relative_path")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _delivery_release_archive_verification_markdown(report: dict[str, object]) -> str:
    archive = report.get("archive", {})
    members = report.get("members", [])
    if not isinstance(archive, dict):
        archive = {}
    if not isinstance(members, list):
        members = []
    lines = [
        "# BioFrame Delivery Release Archive Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| expected sha256 | {_md_value(report.get('expected_sha256'))} |",
        f"| observed sha256 | {_md_value(report.get('observed_sha256'))} |",
        f"| handoff status | {_md_value(report.get('handoff_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        "",
        "## Members",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in members:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("name")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_release_manifest(
    *,
    output_json: Path,
    package_paths: list[Path],
    release_id: str | None,
) -> dict[str, object]:
    failures: list[str] = []
    packages: list[dict[str, object]] = []
    base_dir = output_json.parent
    seen: set[str] = set()
    for path in package_paths:
        package_kind = _detect_delivery_package_kind(path)
        if package_kind in {"missing", "unsupported_dir", "unsupported_json", "unsupported_file"}:
            failures.append(f"{path}:package_kind={package_kind}")
        key = str(path)
        if key in seen:
            failures.append(f"{path}:duplicate_package")
        seen.add(key)
        record: dict[str, object] = {
            "path": _path_for_spec(path, base_dir=base_dir),
            "package_kind": package_kind,
            "exists": path.exists(),
        }
        if path.exists() and path.is_file():
            record["size_bytes"] = path.stat().st_size
            record["sha256"] = _sha256_file(path)
        packages.append(record)
    if not packages:
        failures.append("no_packages")
    return {
        "schema_version": "bioframe.delivery_release_manifest.v1",
        "status": "pass" if not failures else "fail",
        "release_id": release_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "package_count": len(packages),
        "packages": packages,
        "failures": failures,
    }


def _build_delivery_release_manifest_verification(
    *,
    manifest_json: Path,
    require_no_warnings: bool,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    try:
        manifest = json.loads(manifest_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "schema_version": "bioframe.delivery_release_manifest_verification.v1",
            "status": "fail",
            "manifest_json": str(manifest_json),
            "failures": [f"manifest_read_error={exc}"],
            "warnings": [],
            "package_checks": [],
        }
    if not isinstance(manifest, dict):
        manifest = {}
        failures.append("manifest_not_object")
    if manifest.get("schema_version") != "bioframe.delivery_release_manifest.v1":
        failures.append(f"schema_version={manifest.get('schema_version')}")
    package_records = manifest.get("packages", [])
    if not isinstance(package_records, list):
        package_records = []
        failures.append("packages_not_list")
    checks: list[dict[str, object]] = []
    base_dir = manifest_json.parent
    for record in package_records:
        if not isinstance(record, dict):
            failures.append("package_record_not_object")
            continue
        package_path = _resolve_spec_path(record.get("path"), base_dir=base_dir, required=True)
        expected_sha = record.get("sha256")
        expected_sha_text = str(expected_sha) if expected_sha else None
        verification = _build_delivery_package_verification(
            path=package_path,
            expected_sha256=expected_sha_text,
            require_no_warnings=require_no_warnings,
        )
        check = {
            "path": str(package_path),
            "declared_package_kind": record.get("package_kind"),
            "observed_package_kind": verification.get("package_kind"),
            "expected_sha256": expected_sha_text,
            "status": verification.get("status"),
            "failures": verification.get("failures"),
            "warnings": verification.get("warnings"),
        }
        checks.append(check)
        if verification.get("status") != "pass":
            failures.append(f"{package_path}:verification_status={verification.get('status')}")
        if record.get("package_kind") and verification.get("package_kind") != record.get("package_kind"):
            failures.append(f"{package_path}:package_kind_mismatch")
        package_warnings = verification.get("warnings", [])
        if isinstance(package_warnings, list):
            warnings.extend(f"{package_path}:warning={warning}" for warning in package_warnings)
    failures = list(dict.fromkeys(failures))
    warnings = list(dict.fromkeys(warnings))
    return {
        "schema_version": "bioframe.delivery_release_manifest_verification.v1",
        "status": "pass" if not failures else "fail",
        "manifest_json": str(manifest_json),
        "release_id": manifest.get("release_id") if isinstance(manifest, dict) else None,
        "require_no_warnings": require_no_warnings,
        "package_count": len(checks),
        "failures": failures,
        "warnings": warnings,
        "package_checks": checks,
    }


def _delivery_release_manifest_markdown(manifest: dict[str, object]) -> str:
    packages = manifest.get("packages", [])
    if not isinstance(packages, list):
        packages = []
    lines = [
        "# BioFrame Delivery Release Manifest",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(manifest.get('status'))} |",
        f"| release id | {_md_value(manifest.get('release_id'))} |",
        f"| package count | {_md_value(manifest.get('package_count'))} |",
        f"| failures | {_md_value(manifest.get('failures'))} |",
        "",
        "## Packages",
        "",
        "| Path | Kind | Size | SHA256 |",
        "|---|---|---:|---|",
    ]
    for package in packages:
        if not isinstance(package, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(package.get("path")),
                    _md_value(package.get("package_kind")),
                    _md_value(package.get("size_bytes")),
                    _md_value(package.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _delivery_release_manifest_verification_markdown(report: dict[str, object]) -> str:
    checks = report.get("package_checks", [])
    if not isinstance(checks, list):
        checks = []
    lines = [
        "# BioFrame Delivery Release Manifest Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| manifest | {_md_value(report.get('manifest_json'))} |",
        f"| package count | {_md_value(report.get('package_count'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
        "## Package Checks",
        "",
        "| Path | Declared Kind | Observed Kind | Status | Failures | Warnings |",
        "|---|---|---|---|---|---|",
    ]
    for check in checks:
        if not isinstance(check, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(check.get("path")),
                    _md_value(check.get("declared_package_kind")),
                    _md_value(check.get("observed_package_kind")),
                    _md_value(check.get("status")),
                    _md_value(check.get("failures")),
                    _md_value(check.get("warnings")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_package_verification(
    *,
    path: Path,
    expected_sha256: str | None,
    require_no_warnings: bool = False,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    package_kind = _detect_delivery_package_kind(path)
    report: dict[str, object] | None = None
    if package_kind == "missing":
        failures.append("path_missing")
    elif package_kind == "bundle_dir":
        report = _build_delivery_evidence_verification(
            path / "delivery_evidence.json",
            bundle_dir=path,
            prefer_bundle=True,
        )
        if report.get("status") != "pass":
            failures.append(f"bundle_status={report.get('status')}")
    elif package_kind == "baseline_dir":
        report = _load_delivery_baseline(path)
        if report.get("status") != "pass":
            failures.append(f"baseline_status={report.get('status')}")
    elif package_kind == "archive":
        if not expected_sha256:
            warnings.append("archive_without_expected_sha256")
        report = _build_delivery_evidence_archive_verification(
            archive_path=path,
            expected_sha256=expected_sha256,
        )
        if report.get("status") != "pass":
            failures.append(f"archive_status={report.get('status')}")
    elif package_kind == "baseline_archive":
        if not expected_sha256:
            warnings.append("archive_without_expected_sha256")
        report = _build_delivery_baseline_archive_verification(
            archive_path=path,
            expected_sha256=expected_sha256,
        )
        if report.get("status") != "pass":
            failures.append(f"baseline_archive_status={report.get('status')}")
    elif package_kind == "release_handoff_archive":
        if not expected_sha256:
            warnings.append("archive_without_expected_sha256")
        report = _build_delivery_release_archive_verification(
            archive_path=path,
            expected_sha256=expected_sha256,
        )
        if report.get("status") != "pass":
            failures.append(f"release_handoff_archive_status={report.get('status')}")
    elif package_kind == "release_dir_archive":
        if not expected_sha256:
            warnings.append("archive_without_expected_sha256")
        report = _build_delivery_release_dir_archive_verification(
            archive_path=path,
            expected_sha256=expected_sha256,
            require_no_warnings=require_no_warnings,
        )
        if report.get("status") != "pass":
            failures.append(f"release_dir_archive_status={report.get('status')}")
    elif package_kind == "release_index":
        report = _build_delivery_release_index_verification(
            index_json=path,
            require_no_warnings=require_no_warnings,
        )
        if report.get("status") != "pass":
            failures.append(f"release_index_status={report.get('status')}")
    elif package_kind == "release_dir":
        report = _build_delivery_release_index_verification(
            index_json=path / "delivery_release_index.json",
            require_no_warnings=require_no_warnings,
        )
        if report.get("status") != "pass":
            failures.append(f"release_dir_status={report.get('status')}")
    elif package_kind == "acceptance_spec":
        audit = _build_delivery_acceptance_spec_audit(path)
        acceptance = _build_delivery_acceptance_report_from_spec(path) if audit.get("status") == "pass" else None
        report = {"audit": audit, "acceptance": acceptance}
        if audit.get("status") != "pass":
            failures.append(f"spec_audit_status={audit.get('status')}")
        elif isinstance(acceptance, dict) and acceptance.get("status") != "pass":
            failures.append(f"acceptance_status={acceptance.get('status')}")
    elif package_kind == "evidence_json":
        report = _build_delivery_evidence_verification(
            path,
            bundle_dir=path.parent,
            prefer_bundle=True,
        )
        if report.get("status") != "pass":
            failures.append(f"evidence_status={report.get('status')}")
    elif package_kind == "release_manifest":
        report = _build_delivery_release_manifest_verification(
            manifest_json=path,
            require_no_warnings=require_no_warnings,
        )
        if report.get("status") != "pass":
            failures.append(f"release_manifest_status={report.get('status')}")
    elif package_kind == "release_handoff_dir":
        report = _build_delivery_release_manifest_verification(
            manifest_json=path / "delivery_release_manifest.json",
            require_no_warnings=require_no_warnings,
        )
        if report.get("status") != "pass":
            failures.append(f"release_handoff_status={report.get('status')}")
    else:
        failures.append("unsupported_package")
    if require_no_warnings and warnings:
        failures.extend(f"warning={warning}" for warning in warnings)
    return {
        "schema_version": "bioframe.delivery_package_verification.v1",
        "status": "pass" if not failures else "fail",
        "path": str(path),
        "package_kind": package_kind,
        "expected_sha256": expected_sha256,
        "require_no_warnings": require_no_warnings,
        "failures": failures,
        "warnings": warnings,
        "report": report,
    }


def _detect_delivery_package_kind(path: Path) -> str:
    if not path.exists():
        return "missing"
    if path.is_dir():
        if (path / "delivery_release_index.json").exists():
            return "release_dir"
        if (path / "delivery_evidence.json").exists():
            return "bundle_dir"
        if (path / "baseline_manifest.json").exists() and (path / "delivery_dashboard.json").exists():
            return "baseline_dir"
        if (path / "delivery_release_manifest.json").exists():
            return "release_handoff_dir"
        return "unsupported_dir"
    if path.name.endswith(".tar.gz") or path.suffix == ".tgz":
        archive_kind = _detect_delivery_archive_kind(path)
        return archive_kind or "archive"
    if path.suffix == ".json":
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return "unsupported_json"
        if isinstance(payload, dict):
            schema = payload.get("schema_version")
            if schema == "bioframe.delivery_acceptance_spec.v1":
                return "acceptance_spec"
            if schema == "bioframe.delivery_evidence.v1":
                return "evidence_json"
            if schema == "bioframe.delivery_release_manifest.v1":
                return "release_manifest"
            if schema == "bioframe.delivery_release_index.v1":
                return "release_index"
        return "unsupported_json"
    return "unsupported_file"


def _detect_delivery_archive_kind(path: Path) -> str | None:
    try:
        with tarfile.open(path, "r:gz") as tar:
            names = [member.name for member in tar.getmembers() if member.isfile()]
    except (tarfile.TarError, OSError):
        return None
    basenames = {Path(name).name for name in names}
    if "delivery_release_index.json" in basenames:
        return "release_dir_archive"
    if "delivery_evidence.json" in basenames:
        return "archive"
    if "baseline_manifest.json" in basenames and "delivery_dashboard.json" in basenames:
        return "baseline_archive"
    if "delivery_release_manifest.json" in basenames:
        return "release_handoff_archive"
    return None


def _delivery_package_verification_markdown(report: dict[str, object]) -> str:
    detail_rows = _delivery_package_detail_rows(report)
    lines = [
        "# BioFrame Delivery Package Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| package kind | {_md_value(report.get('package_kind'))} |",
        f"| path | {_md_value(report.get('path'))} |",
        f"| expected sha256 | {_md_value(report.get('expected_sha256'))} |",
        f"| require no warnings | {_md_value(report.get('require_no_warnings'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
    ]
    if detail_rows:
        lines.extend(
            [
                "## Verification Details",
                "",
                "| Field | Value |",
                "|---|---|",
            ]
        )
        for key, value in detail_rows:
            lines.append(f"| {_md_value(key)} | {_md_value(value)} |")
        lines.append("")
    return "\n".join(lines) + "\n"


def _build_delivery_release_summary(
    *,
    package: Path,
    expected_sha256: str | None,
    require_no_warnings: bool = False,
) -> dict[str, object]:
    package_report = _build_delivery_package_verification(
        path=package,
        expected_sha256=expected_sha256,
        require_no_warnings=require_no_warnings,
    )
    package_kind = str(package_report.get("package_kind") or "unknown")
    release_dir: Path | None = None
    extracted = False
    summary: dict[str, object]

    if package_kind == "release_index":
        release_dir = package.parent
        summary = _build_delivery_release_summary_from_dir(
            release_dir=release_dir,
            package=package,
            package_report=package_report,
            extracted=False,
        )
    elif package_kind == "release_dir":
        release_dir = package
        summary = _build_delivery_release_summary_from_dir(
            release_dir=release_dir,
            package=package,
            package_report=package_report,
            extracted=False,
        )
    elif package_kind == "release_dir_archive" and package.exists():
        with tempfile.TemporaryDirectory() as tmpdir:
            extract_root = Path(tmpdir) / "extract"
            extract_root.mkdir(parents=True, exist_ok=True)
            try:
                with tarfile.open(package, "r:gz") as tar:
                    members = _safe_extract_tarball(tar, extract_root)
                root_names = sorted({Path(str(item.get("name") or "")).parts[0] for item in members if item.get("name")})
                if len(root_names) == 1:
                    release_dir = extract_root / root_names[0]
            except (tarfile.TarError, OSError, IndexError):
                release_dir = None
            if release_dir is not None:
                extracted = True
                summary = _build_delivery_release_summary_from_dir(
                    release_dir=release_dir,
                    package=package,
                    package_report=package_report,
                    extracted=extracted,
                )
            else:
                summary = _minimal_delivery_release_summary(package=package, package_report=package_report)
    else:
        summary = _minimal_delivery_release_summary(package=package, package_report=package_report)

    summary["status"] = "pass" if package_report.get("status") == "pass" and not summary.get("failures") else "fail"
    if require_no_warnings and summary.get("warnings"):
        summary["status"] = "fail"
        summary.setdefault("failures", []).append(f"warning_count={len(summary.get('warnings') or [])}")
    return summary


def _build_delivery_release_summary_from_dir(
    *,
    release_dir: Path,
    package: Path,
    package_report: dict[str, object],
    extracted: bool,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    index = _read_json_object(release_dir / "delivery_release_index.json", failures, "release_index")
    dashboard = _read_json_object(release_dir / "delivery_dashboard.json", failures, "dashboard")
    acceptance = _read_json_object(release_dir / "delivery_acceptance.json", failures, "acceptance")
    evidence = _read_json_object(release_dir / "delivery_evidence.json", [], "evidence")
    pipeline = _read_json_object(release_dir / "delivery_release_report.json", [], "pipeline")

    warnings.extend(str(item) for item in index.get("warnings", []) if isinstance(index.get("warnings"), list))
    warnings.extend(str(item) for item in acceptance.get("warnings", []) if isinstance(acceptance.get("warnings"), list))
    warnings = list(dict.fromkeys(warnings))

    package_archive = _release_summary_package_archive(package_report)
    archive_member_count = _release_summary_archive_member_count(package_report)
    datasets = _release_summary_datasets(dashboard)
    files = index.get("files", []) if isinstance(index.get("files"), list) else []
    artifact_records = _release_summary_artifacts(files)
    source_audits = _release_summary_source_audits(evidence)
    discovery_reports = _release_summary_discovery_reports(evidence)
    gate = dashboard.get("gate", {}) if isinstance(dashboard.get("gate"), dict) else {}
    semantic_checks = []
    nested = package_report.get("report")
    if isinstance(nested, dict):
        index_report = nested.get("release_index_report") if package_report.get("package_kind") == "release_dir_archive" else nested
        if isinstance(index_report, dict) and isinstance(index_report.get("semantic_checks"), list):
            semantic_checks = _release_summary_semantic_checks(index_report.get("semantic_checks") or [])

    return {
        "schema_version": "bioframe.delivery_release_summary.v1",
        "status": "pass" if package_report.get("status") == "pass" and not failures else "fail",
        "package": str(package),
        "package_kind": package_report.get("package_kind"),
        "expected_sha256": package_report.get("expected_sha256"),
        "observed_sha256": package_archive.get("sha256"),
        "package_size_bytes": package_archive.get("size_bytes"),
        "release_dir": None if extracted else str(release_dir),
        "release_dir_extracted": extracted,
        "release_id": index.get("release_id") or pipeline.get("release_id"),
        "created_at_utc": index.get("created_at_utc") or pipeline.get("created_at_utc"),
        "release_status": index.get("status") or pipeline.get("status"),
        "dashboard_gate_status": gate.get("status"),
        "acceptance_status": acceptance.get("status"),
        "dataset_count": dashboard.get("dataset_count"),
        "ready_count": dashboard.get("ready_count"),
        "warning_count": dashboard.get("warning_count"),
        "failure_count": dashboard.get("failure_count"),
        "file_count": len(files),
        "indexed_file_count": len(files),
        "artifact_count": len(artifact_records),
        "indexed_artifact_count": len(artifact_records),
        "archive_member_count": archive_member_count,
        "datasets": datasets,
        "source_audits": source_audits,
        "discovery_reports": discovery_reports,
        "artifacts": artifact_records,
        "semantic_checks": semantic_checks,
        "package_verification": {
            "status": package_report.get("status"),
            "package_kind": package_report.get("package_kind"),
            "failures": package_report.get("failures") or [],
            "warnings": package_report.get("warnings") or [],
        },
        "failures": list(dict.fromkeys(failures + [str(item) for item in package_report.get("failures", [])])),
        "warnings": warnings,
    }


def _minimal_delivery_release_summary(*, package: Path, package_report: dict[str, object]) -> dict[str, object]:
    archive = _release_summary_package_archive(package_report)
    archive_member_count = _release_summary_archive_member_count(package_report)
    return {
        "schema_version": "bioframe.delivery_release_summary.v1",
        "status": "pass" if package_report.get("status") == "pass" else "fail",
        "package": str(package),
        "package_kind": package_report.get("package_kind"),
        "expected_sha256": package_report.get("expected_sha256"),
        "observed_sha256": archive.get("sha256"),
        "package_size_bytes": archive.get("size_bytes"),
        "release_id": _release_summary_release_id(package_report),
        "release_status": None,
        "dashboard_gate_status": None,
        "acceptance_status": None,
        "dataset_count": None,
        "ready_count": None,
        "warning_count": None,
        "failure_count": None,
        "file_count": None,
        "indexed_file_count": None,
        "artifact_count": None,
        "indexed_artifact_count": None,
        "archive_member_count": archive_member_count,
        "datasets": [],
        "source_audits": [],
        "discovery_reports": [],
        "artifacts": [],
        "semantic_checks": [],
        "package_verification": {
            "status": package_report.get("status"),
            "package_kind": package_report.get("package_kind"),
            "failures": package_report.get("failures") or [],
            "warnings": package_report.get("warnings") or [],
        },
        "failures": package_report.get("failures") or [],
        "warnings": package_report.get("warnings") or [],
    }


def _read_json_object(path: Path, failures: list[str], label: str) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        failures.append(f"{label}_read_error={exc}")
        return {}
    if not isinstance(payload, dict):
        failures.append(f"{label}_not_object")
        return {}
    return payload


def _release_summary_package_archive(package_report: dict[str, object]) -> dict[str, object]:
    nested = package_report.get("report")
    if isinstance(nested, dict):
        archive = nested.get("archive")
        if isinstance(archive, dict):
            return archive
    return {}


def _release_summary_archive_member_count(package_report: dict[str, object]) -> object:
    nested = package_report.get("report")
    if isinstance(nested, dict) and nested.get("member_count") is not None:
        return nested.get("member_count")
    return None


def _release_summary_release_id(package_report: dict[str, object]) -> object:
    nested = package_report.get("report")
    if not isinstance(nested, dict):
        return None
    if nested.get("release_id"):
        return nested.get("release_id")
    index_report = nested.get("release_index_report")
    if isinstance(index_report, dict):
        return index_report.get("release_id")
    handoff_report = nested.get("handoff_report")
    if isinstance(handoff_report, dict):
        return handoff_report.get("release_id")
    return None


def _release_summary_datasets(dashboard: dict[str, object]) -> list[dict[str, object]]:
    datasets = dashboard.get("datasets", []) if isinstance(dashboard.get("datasets"), list) else []
    rows: list[dict[str, object]] = []
    metric_keys = [
        "metadata_query_p95_ms",
        "matrix_slice_p95_ms",
        "spatial_window_p95_ms",
        "spatial_radius_query_p95_ms",
        "training_samples_per_second",
        "training_span_to_payload_ratio",
        "delivery_profile_storage_amp",
        "final_storage_amp",
        "final_analysis_profile_storage_amp",
        "final_training_profile_storage_amp",
    ]
    for row in datasets:
        if not isinstance(row, dict):
            continue
        metrics = {key: row.get(key) for key in metric_keys if row.get(key) is not None}
        rows.append(
            {
                "dataset_id": row.get("dataset_id") or row.get("source_name"),
                "status": row.get("status"),
                "quality_status": row.get("quality_status"),
                "source_shape": row.get("source_shape"),
                "source_n_obs": row.get("source_n_obs"),
                "source_n_vars": row.get("source_n_vars"),
                "source_scale_class": row.get("source_scale_class"),
                "source_provenance_kind": row.get("source_provenance_kind"),
                "roundtrip_ok": row.get("roundtrip_ok"),
                "failed_gates": row.get("failed_gates") or [],
                "skipped_gates": row.get("skipped_gates") or [],
                "training_risk_flags": row.get("training_risk_flags") or [],
                "metrics": metrics,
            }
        )
    return rows


def _release_summary_artifacts(files: list[object]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "kind": item.get("kind"),
                "release_relative_path": item.get("release_relative_path"),
                "size_bytes": item.get("size_bytes"),
                "sha256": item.get("sha256"),
            }
        )
    return rows


def _release_summary_source_audits(evidence: dict[str, object]) -> list[dict[str, object]]:
    audits = evidence.get("source_audits", []) if isinstance(evidence.get("source_audits"), list) else []
    rows: list[dict[str, object]] = []
    for item in audits:
        if not isinstance(item, dict):
            continue
        artifact = item.get("artifact", {})
        if not isinstance(artifact, dict):
            artifact = {}
        rows.append(
            {
                "dataset_id": item.get("dataset_id"),
                "status": item.get("status"),
                "include_sha256": item.get("include_sha256"),
                "source_path": _source_audit_source_value(item, "path"),
                "source_name": _source_audit_source_value(item, "name"),
                "source_shape": _shape_list(_source_audit_source_dict(item)),
                "source_n_obs": _source_audit_source_value(item, "n_obs"),
                "source_n_vars": _source_audit_source_value(item, "n_vars"),
                "source_scale_class": _source_scale_class(_source_audit_source_value(item, "n_obs")),
                "failures": item.get("failures") or [],
                "warnings": item.get("warnings") or [],
                "artifact_size_bytes": artifact.get("size_bytes"),
                "artifact_sha256": artifact.get("sha256"),
            }
        )
    return rows


def _release_summary_discovery_reports(evidence: dict[str, object]) -> list[dict[str, object]]:
    reports = evidence.get("discovery_reports", []) if isinstance(evidence.get("discovery_reports"), list) else []
    rows: list[dict[str, object]] = []
    for item in reports:
        if not isinstance(item, dict):
            continue
        artifact = item.get("artifact", {})
        if not isinstance(artifact, dict):
            artifact = {}
        filters = item.get("filters", {})
        if not isinstance(filters, dict):
            filters = {}
        rows.append(
            {
                "count": item.get("count"),
                "target_miss_count": item.get("target_miss_count"),
                "target_obs": filters.get("target_obs"),
                "target_tolerance": filters.get("target_tolerance"),
                "min_obs": filters.get("min_obs"),
                "min_vars": filters.get("min_vars"),
                "top_records": item.get("top_records") or [],
                "top_target_misses": item.get("top_target_misses") or [],
                "artifact_size_bytes": artifact.get("size_bytes"),
                "artifact_sha256": artifact.get("sha256"),
            }
        )
    return rows


def _source_audit_source_dict(audit: dict[str, object]) -> dict[str, object]:
    observed = audit.get("observed_source")
    if isinstance(observed, dict) and observed:
        return observed
    expected = audit.get("expected_source")
    if isinstance(expected, dict):
        return expected
    return {}


def _source_audit_source_value(audit: dict[str, object], key: str) -> object:
    return _source_audit_source_dict(audit).get(key)


def _release_summary_dataset_identity_comparisons(
    dataset_id: str,
    baseline: dict[str, object],
    current: dict[str, object],
) -> list[dict[str, object]]:
    comparisons = []
    for field in ("source_shape", "source_scale_class", "source_provenance_kind"):
        comparisons.append(_identity_field_comparison(dataset_id, field, baseline.get(field), current.get(field)))
    return comparisons


def _identity_field_comparison(dataset_id: str, field: str, baseline: object, current: object) -> dict[str, object]:
    if baseline is None and current is None:
        return {
            "field": field,
            "status": "skip",
            "baseline": baseline,
            "current": current,
            "reason": "both_missing",
        }
    if baseline is None or current is None:
        return {
            "field": field,
            "status": "warn",
            "baseline": baseline,
            "current": current,
            "reason": f"{dataset_id}:{field}:missing_value",
        }
    if baseline == current:
        return {
            "field": field,
            "status": "pass",
            "baseline": baseline,
            "current": current,
            "reason": "ok",
        }
    return {
        "field": field,
        "status": "fail",
        "baseline": baseline,
        "current": current,
        "reason": f"{dataset_id}:{field}:mismatch",
    }


def _release_summary_semantic_checks(checks: list[object]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in checks:
        if not isinstance(item, dict):
            continue
        row = {
            "name": item.get("name"),
            "status": item.get("status"),
            "failures": item.get("failures") or [],
            "warnings": item.get("warnings") or [],
        }
        if item.get("package_kind") is not None:
            row["package_kind"] = item.get("package_kind")
        if item.get("acceptance_status") is not None:
            row["acceptance_status"] = item.get("acceptance_status")
        if item.get("audit_status") is not None:
            row["audit_status"] = item.get("audit_status")
        rows.append(row)
    return rows


def _delivery_release_summary_markdown(report: dict[str, object]) -> str:
    datasets = report.get("datasets", [])
    if not isinstance(datasets, list):
        datasets = []
    artifacts = report.get("artifacts", [])
    if not isinstance(artifacts, list):
        artifacts = []
    source_audits = report.get("source_audits", [])
    if not isinstance(source_audits, list):
        source_audits = []
    discovery_reports = report.get("discovery_reports", [])
    if not isinstance(discovery_reports, list):
        discovery_reports = []
    lines = [
        "# BioFrame Delivery Release Summary",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| package kind | {_md_value(report.get('package_kind'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| package | {_md_value(report.get('package'))} |",
        f"| observed sha256 | {_md_value(report.get('observed_sha256'))} |",
        f"| release status | {_md_value(report.get('release_status'))} |",
        f"| dashboard gate | {_md_value(report.get('dashboard_gate_status'))} |",
        f"| acceptance | {_md_value(report.get('acceptance_status'))} |",
        f"| datasets | {_md_value(report.get('dataset_count'))} |",
        f"| ready | {_md_value(report.get('ready_count'))} |",
        f"| source audits | {_md_value(len(source_audits))} |",
        f"| discovery reports | {_md_value(len(discovery_reports))} |",
        f"| indexed files | {_md_value(report.get('indexed_file_count'))} |",
        f"| archive members | {_md_value(report.get('archive_member_count'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        "",
        "## Datasets",
        "",
        "| Dataset | Status | Quality | Shape | Scale | Provenance | Roundtrip | Metadata p95 ms | Matrix p95 ms | Training samples/s | Storage amp | Warnings |",
        "|---|---|---|---|---|---|---|---:|---:|---:|---:|---|",
    ]
    for row in datasets:
        if not isinstance(row, dict):
            continue
        metrics = row.get("metrics", {})
        if not isinstance(metrics, dict):
            metrics = {}
        warnings = []
        if row.get("skipped_gates"):
            warnings.append(f"skipped={row.get('skipped_gates')}")
        if row.get("training_risk_flags"):
            warnings.append(f"risk={row.get('training_risk_flags')}")
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(row.get("dataset_id")),
                    _md_value(row.get("status")),
                    _md_value(row.get("quality_status")),
                    _md_value(row.get("source_shape")),
                    _md_value(row.get("source_scale_class")),
                    _md_value(row.get("source_provenance_kind")),
                    _md_value(row.get("roundtrip_ok")),
                    _md_value(metrics.get("metadata_query_p95_ms")),
                    _md_value(metrics.get("matrix_slice_p95_ms")),
                    _md_value(metrics.get("training_samples_per_second")),
                    _md_value(metrics.get("final_storage_amp")),
                    _md_value(warnings),
                ]
            )
            + " |"
        )
    if discovery_reports:
        lines.extend(
            [
                "",
                "## Discovery Reports",
                "",
                "| Target Obs | Tolerance | Count | Target Misses | Top Target Miss | Artifact Size Bytes | Artifact SHA256 |",
                "|---:|---:|---:|---:|---|---:|---|",
            ]
        )
        for item in discovery_reports:
            if not isinstance(item, dict):
                continue
            misses = item.get("top_target_misses")
            top_miss = misses[0] if isinstance(misses, list) and misses and isinstance(misses[0], dict) else {}
            top_text = None
            if top_miss:
                top_text = (
                    f"{top_miss.get('name')} "
                    f"{top_miss.get('n_obs')}x{top_miss.get('n_vars')} "
                    f"delta={top_miss.get('target_delta_obs')}"
                )
            lines.append(
                "| "
                + " | ".join(
                    [
                        _md_value(item.get("target_obs")),
                        _md_value(item.get("target_tolerance")),
                        _md_value(item.get("count")),
                        _md_value(item.get("target_miss_count")),
                        _md_value(top_text),
                        _md_value(item.get("artifact_size_bytes")),
                        _md_value(item.get("artifact_sha256")),
                    ]
                )
                + " |"
            )
    lines.extend(
        [
            "",
            "## Source Audits",
            "",
            "| Dataset | Status | Shape | Scale | SHA256 Included | Artifact Size Bytes | Artifact SHA256 | Failures | Warnings |",
            "|---|---|---|---|---|---:|---|---|---|",
        ]
    )
    for item in source_audits:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("dataset_id")),
                    _md_value(item.get("status")),
                    _md_value(item.get("source_shape")),
                    _md_value(item.get("source_scale_class")),
                    _md_value(item.get("include_sha256")),
                    _md_value(item.get("artifact_size_bytes")),
                    _md_value(item.get("artifact_sha256")),
                    _md_value(item.get("failures")),
                    _md_value(item.get("warnings")),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## Artifacts",
            "",
            "| Kind | Path | Size Bytes | SHA256 |",
            "|---|---|---:|---|",
        ]
    )
    for item in artifacts:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("kind")),
                    _md_value(item.get("release_relative_path")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_release_summary_comparison(
    baseline: dict[str, object],
    current: dict[str, object],
    *,
    baseline_path: Path | None,
    current_path: Path | None,
    max_latency_regression_ratio: float,
    max_storage_regression_ratio: float,
    min_throughput_ratio: float,
    require_same_datasets: bool,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    baseline_schema = baseline.get("schema_version")
    current_schema = current.get("schema_version")
    if baseline_schema != "bioframe.delivery_release_summary.v1":
        failures.append(f"baseline_schema_version={baseline_schema}")
    if current_schema != "bioframe.delivery_release_summary.v1":
        failures.append(f"current_schema_version={current_schema}")
    baseline_rows = _release_summary_rows_by_dataset(baseline)
    current_rows = _release_summary_rows_by_dataset(current)
    baseline_source_audits = _release_summary_source_audits_by_dataset(baseline)
    current_source_audits = _release_summary_source_audits_by_dataset(current)
    baseline_discovery_reports = _release_summary_discovery_reports_by_key(baseline)
    current_discovery_reports = _release_summary_discovery_reports_by_key(current)
    baseline_ids = set(baseline_rows)
    current_ids = set(current_rows)
    if require_same_datasets:
        for dataset_id in sorted(baseline_ids - current_ids):
            failures.append(f"{dataset_id}:missing_in_current")
        for dataset_id in sorted(current_ids - baseline_ids):
            failures.append(f"{dataset_id}:missing_in_baseline")
        dataset_ids = sorted(baseline_ids | current_ids)
    else:
        for dataset_id in sorted(baseline_ids - current_ids):
            failures.append(f"{dataset_id}:missing_in_current")
        for dataset_id in sorted(current_ids - baseline_ids):
            warnings.append(f"{dataset_id}:missing_in_baseline")
        dataset_ids = sorted(baseline_ids | current_ids)

    datasets: list[dict[str, object]] = []
    for dataset_id in dataset_ids:
        base = baseline_rows.get(dataset_id)
        cur = current_rows.get(dataset_id)
        if base is None or cur is None:
            continue
        base_metrics = base.get("metrics", {})
        cur_metrics = cur.get("metrics", {})
        if not isinstance(base_metrics, dict):
            base_metrics = {}
        if not isinstance(cur_metrics, dict):
            cur_metrics = {}
        metric_comparisons: list[dict[str, object]] = []
        for metric in (
            "metadata_query_p95_ms",
            "matrix_slice_p95_ms",
            "spatial_window_p95_ms",
            "spatial_radius_query_p95_ms",
        ):
            comparison = _ratio_comparison(
                dataset_id,
                metric,
                base_metrics.get(metric),
                cur_metrics.get(metric),
                direction="max",
                threshold=max_latency_regression_ratio,
            )
            metric_comparisons.append(comparison)
            if comparison["status"] == "fail":
                failures.append(comparison["reason"])
        for metric in (
            "training_span_to_payload_ratio",
            "delivery_profile_storage_amp",
            "final_storage_amp",
            "final_analysis_profile_storage_amp",
            "final_training_profile_storage_amp",
        ):
            comparison = _ratio_comparison(
                dataset_id,
                metric,
                base_metrics.get(metric),
                cur_metrics.get(metric),
                direction="max",
                threshold=max_storage_regression_ratio,
            )
            metric_comparisons.append(comparison)
            if comparison["status"] == "fail":
                failures.append(comparison["reason"])
        comparison = _ratio_comparison(
            dataset_id,
            "training_samples_per_second",
            base_metrics.get("training_samples_per_second"),
            cur_metrics.get("training_samples_per_second"),
            direction="min",
            threshold=min_throughput_ratio,
        )
        metric_comparisons.append(comparison)
        if comparison["status"] == "fail":
            failures.append(comparison["reason"])
        identity_comparisons = _release_summary_dataset_identity_comparisons(dataset_id, base, cur)
        for identity_comparison in identity_comparisons:
            if identity_comparison["status"] == "fail":
                failures.append(str(identity_comparison["reason"]))
            elif identity_comparison["status"] == "warn":
                warnings.append(str(identity_comparison["reason"]))
        datasets.append(
            {
                "dataset_id": dataset_id,
                "baseline_status": base.get("status"),
                "current_status": cur.get("status"),
                "baseline_quality_status": base.get("quality_status"),
                "current_quality_status": cur.get("quality_status"),
                "identity_comparisons": identity_comparisons,
                "metric_comparisons": metric_comparisons,
            }
        )
    source_audit_comparisons = _release_summary_source_audit_comparisons(
        baseline_source_audits,
        current_source_audits,
        failures,
        warnings,
    )
    discovery_report_comparisons = _release_summary_discovery_report_comparisons(
        baseline_discovery_reports,
        current_discovery_reports,
        failures,
        warnings,
    )
    return {
        "schema_version": "bioframe.delivery_release_summary_comparison.v1",
        "status": "pass" if not failures else "fail",
        "baseline_path": str(baseline_path) if baseline_path is not None else None,
        "current_path": str(current_path) if current_path is not None else None,
        "baseline_release_id": baseline.get("release_id"),
        "current_release_id": current.get("release_id"),
        "baseline_package_sha256": baseline.get("observed_sha256"),
        "current_package_sha256": current.get("observed_sha256"),
        "thresholds": {
            "max_latency_regression_ratio": max_latency_regression_ratio,
            "max_storage_regression_ratio": max_storage_regression_ratio,
            "min_throughput_ratio": min_throughput_ratio,
            "require_same_datasets": require_same_datasets,
        },
        "failures": list(dict.fromkeys(failures)),
        "warnings": list(dict.fromkeys(warnings)),
        "datasets": datasets,
        "source_audit_comparisons": source_audit_comparisons,
        "discovery_report_comparisons": discovery_report_comparisons,
    }


def _release_summary_source_audit_comparisons(
    baseline_audits: dict[str, dict[str, object]],
    current_audits: dict[str, dict[str, object]],
    failures: list[str],
    warnings: list[str],
) -> list[dict[str, object]]:
    comparisons: list[dict[str, object]] = []
    for dataset_id in sorted(set(baseline_audits) | set(current_audits)):
        base = baseline_audits.get(dataset_id)
        cur = current_audits.get(dataset_id)
        if base is None:
            warnings.append(f"{dataset_id}:source_audit_missing_in_baseline")
            comparisons.append(
                {
                    "dataset_id": dataset_id,
                    "status": "warn",
                    "baseline_status": None,
                    "current_status": cur.get("status") if isinstance(cur, dict) else None,
                    "reason": "missing_in_baseline",
                }
            )
            continue
        if cur is None:
            failures.append(f"{dataset_id}:source_audit_missing_in_current")
            comparisons.append(
                {
                    "dataset_id": dataset_id,
                    "status": "fail",
                    "baseline_status": base.get("status"),
                    "current_status": None,
                    "reason": "missing_in_current",
                }
            )
            continue
        baseline_status = base.get("status")
        current_status = cur.get("status")
        status = "pass"
        reason = "ok"
        if baseline_status == "pass" and current_status != "pass":
            status = "fail"
            reason = f"current_status={current_status}"
            failures.append(f"{dataset_id}:source_audit_status={current_status}")
        elif baseline_status != current_status:
            status = "warn"
            reason = f"status_changed:{baseline_status}->{current_status}"
            warnings.append(f"{dataset_id}:source_audit_status_changed")
        comparisons.append(
            {
                "dataset_id": dataset_id,
                "status": status,
                "baseline_status": baseline_status,
                "current_status": current_status,
                "baseline_include_sha256": base.get("include_sha256"),
                "current_include_sha256": cur.get("include_sha256"),
                "baseline_artifact_sha256": base.get("artifact_sha256"),
                "current_artifact_sha256": cur.get("artifact_sha256"),
                "reason": reason,
            }
        )
    return comparisons


def _release_summary_discovery_report_comparisons(
    baseline_reports: dict[str, dict[str, object]],
    current_reports: dict[str, dict[str, object]],
    failures: list[str],
    warnings: list[str],
) -> list[dict[str, object]]:
    comparisons: list[dict[str, object]] = []
    for key in sorted(set(baseline_reports) | set(current_reports)):
        base = baseline_reports.get(key)
        cur = current_reports.get(key)
        if base is None:
            warnings.append(f"{key}:discovery_report_missing_in_baseline")
            comparisons.append(
                {
                    "key": key,
                    "status": "warn",
                    "reason": "missing_in_baseline",
                    "baseline": None,
                    "current": _discovery_comparison_payload(cur),
                }
            )
            continue
        if cur is None:
            failures.append(f"{key}:discovery_report_missing_in_current")
            comparisons.append(
                {
                    "key": key,
                    "status": "fail",
                    "reason": "missing_in_current",
                    "baseline": _discovery_comparison_payload(base),
                    "current": None,
                }
            )
            continue
        field_comparisons = []
        status = "pass"
        reason = "ok"
        for field in ("target_obs", "target_tolerance", "min_obs", "min_vars", "count", "target_miss_count"):
            comparison = _identity_field_comparison(key, field, base.get(field), cur.get(field))
            field_comparisons.append(comparison)
            if comparison["status"] == "fail":
                status = "fail"
                reason = str(comparison["reason"])
                failures.append(str(comparison["reason"]))
        top_base = _top_discovery_target_miss_signature(base)
        top_cur = _top_discovery_target_miss_signature(cur)
        top_comparison = _identity_field_comparison(key, "top_target_miss", top_base, top_cur)
        field_comparisons.append(top_comparison)
        if top_comparison["status"] == "fail":
            status = "fail"
            reason = str(top_comparison["reason"])
            failures.append(str(top_comparison["reason"]))
        comparisons.append(
            {
                "key": key,
                "status": status,
                "reason": reason,
                "baseline": _discovery_comparison_payload(base),
                "current": _discovery_comparison_payload(cur),
                "field_comparisons": field_comparisons,
            }
        )
    return comparisons


def _release_summary_discovery_reports_by_key(summary: dict[str, object]) -> dict[str, dict[str, object]]:
    reports = summary.get("discovery_reports", [])
    result: dict[str, dict[str, object]] = {}
    if not isinstance(reports, list):
        return result
    for index, report in enumerate(reports):
        if not isinstance(report, dict):
            continue
        key = _release_summary_discovery_report_key(report, index)
        result[key] = report
    return result


def _release_summary_discovery_report_key(report: dict[str, object], index: int) -> str:
    return (
        f"discovery:{report.get('target_obs')}:"
        f"tol={report.get('target_tolerance')}:"
        f"min_obs={report.get('min_obs')}:"
        f"min_vars={report.get('min_vars')}:"
        f"idx={index}"
    )


def _discovery_comparison_payload(report: dict[str, object] | None) -> dict[str, object] | None:
    if not isinstance(report, dict):
        return None
    return {
        "target_obs": report.get("target_obs"),
        "target_tolerance": report.get("target_tolerance"),
        "min_obs": report.get("min_obs"),
        "min_vars": report.get("min_vars"),
        "count": report.get("count"),
        "target_miss_count": report.get("target_miss_count"),
        "top_target_miss": _top_discovery_target_miss_signature(report),
        "artifact_sha256": report.get("artifact_sha256"),
    }


def _top_discovery_target_miss_signature(report: dict[str, object]) -> dict[str, object] | None:
    misses = report.get("top_target_misses")
    if not isinstance(misses, list) or not misses or not isinstance(misses[0], dict):
        return None
    miss = misses[0]
    return {
        "name": miss.get("name"),
        "n_obs": miss.get("n_obs"),
        "n_vars": miss.get("n_vars"),
        "x_shape": miss.get("x_shape"),
        "target_delta_obs": miss.get("target_delta_obs"),
        "source_scale_class": miss.get("source_scale_class"),
        "source_provenance_kind": miss.get("source_provenance_kind"),
    }


def _release_summary_source_audits_by_dataset(summary: dict[str, object]) -> dict[str, dict[str, object]]:
    audits = summary.get("source_audits", [])
    result: dict[str, dict[str, object]] = {}
    if not isinstance(audits, list):
        return result
    for audit in audits:
        if not isinstance(audit, dict):
            continue
        dataset_id = audit.get("dataset_id")
        if dataset_id is not None:
            result[str(dataset_id)] = audit
    return result


def _release_summary_rows_by_dataset(summary: dict[str, object]) -> dict[str, dict[str, object]]:
    rows = summary.get("datasets", [])
    result: dict[str, dict[str, object]] = {}
    if not isinstance(rows, list):
        return result
    for row in rows:
        if not isinstance(row, dict):
            continue
        dataset_id = row.get("dataset_id")
        if dataset_id is not None:
            result[str(dataset_id)] = row
    return result


def _delivery_release_summary_comparison_markdown(report: dict[str, object]) -> str:
    thresholds = report.get("thresholds", {})
    if not isinstance(thresholds, dict):
        thresholds = {}
    lines = [
        "# BioFrame Delivery Release Summary Comparison",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        f"| baseline | {_md_value(report.get('baseline_path'))} |",
        f"| current | {_md_value(report.get('current_path'))} |",
        f"| baseline release | {_md_value(report.get('baseline_release_id'))} |",
        f"| current release | {_md_value(report.get('current_release_id'))} |",
        "",
        "## Thresholds",
        "",
        "| Field | Value |",
        "|---|---:|",
        f"| max latency regression ratio | {_md_value(thresholds.get('max_latency_regression_ratio'))} |",
        f"| max storage regression ratio | {_md_value(thresholds.get('max_storage_regression_ratio'))} |",
        f"| min throughput ratio | {_md_value(thresholds.get('min_throughput_ratio'))} |",
        f"| require same datasets | {_md_value(thresholds.get('require_same_datasets'))} |",
        "",
        "## Metrics",
        "",
        "| Dataset | Metric | Baseline | Current | Ratio | Status |",
        "|---|---|---:|---:|---:|---|",
    ]
    for dataset in report.get("datasets", []):
        if not isinstance(dataset, dict):
            continue
        for comparison in dataset.get("metric_comparisons", []):
            if not isinstance(comparison, dict):
                continue
            lines.append(
                "| "
                + " | ".join(
                    [
                        _md_value(dataset.get("dataset_id")),
                        _md_value(comparison.get("metric")),
                        _md_value(comparison.get("baseline")),
                        _md_value(comparison.get("current")),
                        _md_value(comparison.get("ratio")),
                        _md_value(comparison.get("status")),
                    ]
            )
                + " |"
            )
        identity = dataset.get("identity_comparisons", [])
        if isinstance(identity, list) and identity:
            if not any(line == "## Source Identity" for line in lines):
                lines.extend(
                    [
                        "",
                        "## Source Identity",
                        "",
                        "| Dataset | Field | Baseline | Current | Status | Reason |",
                        "|---|---|---|---|---|---|",
                    ]
                )
            for comparison in identity:
                if not isinstance(comparison, dict):
                    continue
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            _md_value(dataset.get("dataset_id")),
                            _md_value(comparison.get("field")),
                            _md_value(comparison.get("baseline")),
                            _md_value(comparison.get("current")),
                            _md_value(comparison.get("status")),
                            _md_value(comparison.get("reason")),
                        ]
                    )
                    + " |"
            )
    source_audits = report.get("source_audit_comparisons", [])
    if isinstance(source_audits, list) and source_audits:
        lines.extend(
            [
                "",
                "## Source Audit Coverage",
                "",
                "| Dataset | Baseline Status | Current Status | Status | Reason |",
                "|---|---|---|---|---|",
            ]
        )
        for comparison in source_audits:
            if not isinstance(comparison, dict):
                continue
            lines.append(
                "| "
                + " | ".join(
                    [
                        _md_value(comparison.get("dataset_id")),
                        _md_value(comparison.get("baseline_status")),
                        _md_value(comparison.get("current_status")),
                        _md_value(comparison.get("status")),
                        _md_value(comparison.get("reason")),
                    ]
                )
                + " |"
            )
    discovery_reports = report.get("discovery_report_comparisons", [])
    if isinstance(discovery_reports, list) and discovery_reports:
        lines.extend(
            [
                "",
                "## Discovery Report Coverage",
                "",
                "| Key | Baseline Count | Current Count | Baseline Misses | Current Misses | Status | Reason |",
                "|---|---:|---:|---:|---:|---|---|",
            ]
        )
        for comparison in discovery_reports:
            if not isinstance(comparison, dict):
                continue
            baseline = comparison.get("baseline")
            current = comparison.get("current")
            if not isinstance(baseline, dict):
                baseline = {}
            if not isinstance(current, dict):
                current = {}
            lines.append(
                "| "
                + " | ".join(
                    [
                        _md_value(comparison.get("key")),
                        _md_value(baseline.get("count")),
                        _md_value(current.get("count")),
                        _md_value(baseline.get("target_miss_count")),
                        _md_value(current.get("target_miss_count")),
                        _md_value(comparison.get("status")),
                        _md_value(comparison.get("reason")),
                    ]
                )
                + " |"
            )
    return "\n".join(lines) + "\n"


def _delivery_package_detail_rows(report: dict[str, object]) -> list[tuple[str, object]]:
    package_kind = report.get("package_kind")
    nested = report.get("report")
    rows: list[tuple[str, object]] = []
    if package_kind in {"archive", "baseline_archive", "release_handoff_archive", "release_dir_archive"} and isinstance(nested, dict):
        archive = nested.get("archive", {})
        if not isinstance(archive, dict):
            archive = {}
        rows.extend(
            [
                ("observed sha256", nested.get("observed_sha256") or archive.get("sha256")),
                ("archive size bytes", archive.get("size_bytes")),
                ("member count", nested.get("member_count")),
            ]
        )
        if package_kind == "archive":
            rows.extend(
                [
                    ("bundle verification", nested.get("bundle_verification_status")),
                    ("bundle acceptance", nested.get("bundle_acceptance_status")),
                    ("bundle acceptance warnings", nested.get("bundle_acceptance_warnings")),
                ]
            )
        elif package_kind == "baseline_archive":
            manifest = nested.get("baseline_manifest", {})
            if not isinstance(manifest, dict):
                manifest = {}
            rows.extend(
                [
                    ("baseline status", nested.get("baseline_status")),
                    ("release id", manifest.get("release_id")),
                    ("dataset ids", manifest.get("dataset_ids")),
                    ("dashboard sha256", manifest.get("dashboard_sha256")),
                ]
            )
        elif package_kind == "release_handoff_archive":
            handoff_report = nested.get("handoff_report", {})
            if not isinstance(handoff_report, dict):
                handoff_report = {}
            rows.extend(
                [
                    ("handoff status", nested.get("handoff_status")),
                    ("release id", handoff_report.get("release_id")),
                    ("package count", handoff_report.get("package_count")),
                ]
            )
        else:
            rows.extend(
                [
                    ("release index status", nested.get("release_index_status")),
                    ("release index warnings", nested.get("release_index_warnings")),
                ]
            )
    elif package_kind in {"bundle_dir", "evidence_json"} and isinstance(nested, dict):
        checks = nested.get("artifact_checks", [])
        rows.extend(
            [
                ("release id", nested.get("release_id")),
                ("artifact checks", len(checks) if isinstance(checks, list) else None),
                ("bundle acceptance", nested.get("bundle_acceptance_status")),
                ("bundle acceptance warnings", nested.get("bundle_acceptance_warnings")),
            ]
        )
    elif package_kind == "acceptance_spec" and isinstance(nested, dict):
        audit = nested.get("audit", {})
        acceptance = nested.get("acceptance", {})
        if not isinstance(audit, dict):
            audit = {}
        if not isinstance(acceptance, dict):
            acceptance = {}
        rows.extend(
            [
                ("spec audit", audit.get("status")),
                ("acceptance", acceptance.get("status")),
                ("acceptance warnings", acceptance.get("warnings")),
            ]
        )
    elif package_kind == "baseline_dir" and isinstance(nested, dict):
        manifest = nested.get("manifest", {})
        if not isinstance(manifest, dict):
            manifest = {}
        rows.extend(
            [
                ("baseline status", nested.get("status")),
                ("release id", manifest.get("release_id")),
                ("dashboard sha256", manifest.get("dashboard_sha256")),
                ("dataset ids", manifest.get("dataset_ids")),
                ("gate status", manifest.get("gate_status")),
                ("acceptance status", manifest.get("acceptance_status")),
            ]
        )
    elif package_kind == "release_manifest" and isinstance(nested, dict):
        rows.extend(
            [
                ("release id", nested.get("release_id")),
                ("package count", nested.get("package_count")),
                ("package checks", len(nested.get("package_checks", [])) if isinstance(nested.get("package_checks"), list) else None),
            ]
        )
    elif package_kind == "release_handoff_dir" and isinstance(nested, dict):
        rows.extend(
            [
                ("release id", nested.get("release_id")),
                ("package count", nested.get("package_count")),
                ("package checks", len(nested.get("package_checks", [])) if isinstance(nested.get("package_checks"), list) else None),
            ]
        )
    elif package_kind == "release_index" and isinstance(nested, dict):
        rows.extend(
            [
                ("release id", nested.get("release_id")),
                ("file checks", len(nested.get("file_checks", [])) if isinstance(nested.get("file_checks"), list) else None),
                ("semantic checks", len(nested.get("semantic_checks", [])) if isinstance(nested.get("semantic_checks"), list) else None),
            ]
        )
    return [(key, value) for key, value in rows if value is not None]


def _accept_delivery_release(args: argparse.Namespace) -> int:
    report = _build_delivery_acceptance_report(
        dashboard_path=args.dashboard,
        drift_report_path=args.drift_report,
        evidence_json=args.evidence_json,
        bundle_dir=args.bundle_dir,
        archive_path=args.archive_path,
        expected_archive_sha256=args.expected_archive_sha256,
        handoff_package=args.handoff_package,
        expected_handoff_sha256=args.expected_handoff_sha256,
        require_no_warnings=args.require_no_warnings,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_acceptance_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _write_delivery_acceptance_spec(args: argparse.Namespace) -> int:
    spec = _build_delivery_acceptance_spec(
        output_json=args.output_json,
        dashboard_path=args.dashboard,
        drift_report_path=args.drift_report,
        evidence_json=args.evidence_json,
        bundle_dir=args.bundle_dir,
        archive_path=args.archive_path,
        archive_report=args.archive_report,
        expected_archive_sha256=args.expected_archive_sha256,
        handoff_package=args.handoff_package,
        handoff_report=args.handoff_report,
        expected_handoff_sha256=args.expected_handoff_sha256,
        release_id=args.release_id,
        require_no_warnings=args.require_no_warnings,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(spec, indent=2, sort_keys=True))
    return 0


def _audit_delivery_acceptance_spec(args: argparse.Namespace) -> int:
    report = _build_delivery_acceptance_spec_audit(args.spec_json)
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_acceptance_spec_audit_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _build_delivery_acceptance_spec(
    *,
    output_json: Path,
    dashboard_path: Path,
    drift_report_path: Path | None,
    evidence_json: Path | None,
    bundle_dir: Path | None,
    archive_path: Path | None,
    archive_report: Path | None,
    expected_archive_sha256: str | None,
    handoff_package: Path | None,
    handoff_report: Path | None,
    expected_handoff_sha256: str | None,
    release_id: str | None,
    require_no_warnings: bool,
) -> dict[str, object]:
    resolved_sha = expected_archive_sha256
    if not resolved_sha and archive_report is not None:
        archive_report_data = json.loads(archive_report.read_text(encoding="utf-8"))
        archive = archive_report_data.get("archive", {}) if isinstance(archive_report_data, dict) else {}
        if isinstance(archive, dict) and archive.get("sha256"):
            resolved_sha = str(archive.get("sha256"))
    resolved_handoff_sha = expected_handoff_sha256
    if not resolved_handoff_sha and handoff_report is not None:
        handoff_report_data = json.loads(handoff_report.read_text(encoding="utf-8"))
        archive = handoff_report_data.get("archive", {}) if isinstance(handoff_report_data, dict) else {}
        if isinstance(archive, dict) and archive.get("sha256"):
            resolved_handoff_sha = str(archive.get("sha256"))
    artifacts: dict[str, object] = {
        "dashboard": _path_for_spec(dashboard_path, base_dir=output_json.parent),
    }
    optional_paths = [
        ("drift_report", drift_report_path),
        ("evidence_json", evidence_json),
        ("bundle_dir", bundle_dir),
        ("archive_path", archive_path),
        ("handoff_package", handoff_package),
    ]
    for key, path in optional_paths:
        if path is not None:
            artifacts[key] = _path_for_spec(path, base_dir=output_json.parent)
    if resolved_sha:
        artifacts["expected_archive_sha256"] = resolved_sha
    if resolved_handoff_sha:
        artifacts["expected_handoff_sha256"] = resolved_handoff_sha
    if archive_report is not None:
        artifacts["archive_report"] = _path_for_spec(archive_report, base_dir=output_json.parent)
    if handoff_report is not None:
        artifacts["handoff_report"] = _path_for_spec(handoff_report, base_dir=output_json.parent)
    return {
        "schema_version": "bioframe.delivery_acceptance_spec.v1",
        "release_id": release_id,
        "require_no_warnings": require_no_warnings,
        "artifacts": artifacts,
    }


def _build_delivery_acceptance_spec_audit(spec_json: Path) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, object]] = []
    spec: dict[str, object] = {}
    try:
        loaded = json.loads(spec_json.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            failures.append("spec_not_object")
        else:
            spec = loaded
    except (OSError, json.JSONDecodeError) as exc:
        failures.append(f"spec_read_error={exc}")
    base_dir = spec_json.parent
    artifacts = spec.get("artifacts", {}) if isinstance(spec.get("artifacts"), dict) else {}
    if spec.get("schema_version") != "bioframe.delivery_acceptance_spec.v1":
        failures.append(f"schema_version={spec.get('schema_version')}")
    if not isinstance(spec.get("artifacts"), dict):
        failures.append("artifacts_not_object")
    required_paths = ["dashboard"]
    optional_paths = [
        "drift_report",
        "evidence_json",
        "bundle_dir",
        "archive_path",
        "archive_report",
        "handoff_package",
        "handoff_report",
    ]
    resolved: dict[str, Path | None] = {}
    for key in required_paths + optional_paths:
        raw_value = artifacts.get(key, spec.get(key))
        path = _resolve_spec_path(raw_value, base_dir=base_dir, required=False)
        resolved[key] = path
        required = key in required_paths
        if path is None:
            status = "fail" if required else "skip"
            if required:
                failures.append(f"{key}_missing")
            checks.append({"name": key, "status": status, "path": None, "reason": "missing" if required else "not_provided"})
            continue
        exists = path.exists()
        status = "pass" if exists else "fail"
        if not exists:
            failures.append(f"{key}_not_found")
        checks.append({"name": key, "status": status, "path": str(path), "reason": "ok" if exists else "not_found"})

    expected_sha = spec.get("expected_archive_sha256") or artifacts.get("expected_archive_sha256")
    if expected_sha is not None:
        expected_sha = str(expected_sha)
        if not _is_sha256_hex(expected_sha):
            failures.append("expected_archive_sha256_invalid")
            checks.append({"name": "expected_archive_sha256", "status": "fail", "path": None, "reason": "invalid_sha256"})
        else:
            checks.append({"name": "expected_archive_sha256", "status": "pass", "path": None, "reason": "ok"})
    elif resolved.get("archive_path") is not None:
        warnings.append("archive_path_without_expected_sha256")
        checks.append({"name": "expected_archive_sha256", "status": "warn", "path": None, "reason": "missing"})

    expected_handoff_sha = spec.get("expected_handoff_sha256") or artifacts.get("expected_handoff_sha256")
    if expected_handoff_sha is not None:
        expected_handoff_sha = str(expected_handoff_sha)
        if not _is_sha256_hex(expected_handoff_sha):
            failures.append("expected_handoff_sha256_invalid")
            checks.append({"name": "expected_handoff_sha256", "status": "fail", "path": None, "reason": "invalid_sha256"})
        else:
            checks.append({"name": "expected_handoff_sha256", "status": "pass", "path": None, "reason": "ok"})
    elif resolved.get("handoff_package") is not None:
        warnings.append("handoff_package_without_expected_sha256")
        checks.append({"name": "expected_handoff_sha256", "status": "warn", "path": None, "reason": "missing"})

    archive_report = resolved.get("archive_report")
    if archive_report is not None and archive_report.exists():
        try:
            archive_report_data = json.loads(archive_report.read_text(encoding="utf-8"))
            archive = archive_report_data.get("archive", {}) if isinstance(archive_report_data, dict) else {}
            reported_sha = archive.get("sha256") if isinstance(archive, dict) else None
            if expected_sha and reported_sha and str(reported_sha).lower() != str(expected_sha).lower():
                failures.append("archive_report_sha256_mismatch")
                checks.append({"name": "archive_report_sha256", "status": "fail", "path": str(archive_report), "reason": "mismatch"})
            elif reported_sha:
                checks.append({"name": "archive_report_sha256", "status": "pass", "path": str(archive_report), "reason": "ok"})
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"archive_report_read_error={exc}")
    handoff_report = resolved.get("handoff_report")
    if handoff_report is not None and handoff_report.exists():
        try:
            handoff_report_data = json.loads(handoff_report.read_text(encoding="utf-8"))
            archive = handoff_report_data.get("archive", {}) if isinstance(handoff_report_data, dict) else {}
            reported_sha = archive.get("sha256") if isinstance(archive, dict) else None
            if expected_handoff_sha and reported_sha and str(reported_sha).lower() != str(expected_handoff_sha).lower():
                failures.append("handoff_report_sha256_mismatch")
                checks.append({"name": "handoff_report_sha256", "status": "fail", "path": str(handoff_report), "reason": "mismatch"})
            elif reported_sha:
                checks.append({"name": "handoff_report_sha256", "status": "pass", "path": str(handoff_report), "reason": "ok"})
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"handoff_report_read_error={exc}")
    return {
        "schema_version": "bioframe.delivery_acceptance_spec_audit.v1",
        "status": "pass" if not failures else "fail",
        "spec_json": str(spec_json),
        "base_dir": str(base_dir),
        "release_id": spec.get("release_id"),
        "failures": failures,
        "warnings": warnings,
        "checks": checks,
    }


def _is_sha256_hex(value: str) -> bool:
    if len(value) != 64:
        return False
    return all(char in "0123456789abcdefABCDEF" for char in value)


def _delivery_acceptance_spec_audit_markdown(report: dict[str, object]) -> str:
    checks = report.get("checks", [])
    if not isinstance(checks, list):
        checks = []
    lines = [
        "# BioFrame Delivery Acceptance Spec Audit",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| spec | {_md_value(report.get('spec_json'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
        "## Checks",
        "",
        "| Check | Status | Path | Reason |",
        "|---|---|---|---|",
    ]
    for check in checks:
        if not isinstance(check, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(check.get("name")),
                    _md_value(check.get("status")),
                    _md_value(check.get("path")),
                    _md_value(check.get("reason")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _path_for_spec(path: Path, *, base_dir: Path) -> str:
    try:
        return path.resolve().relative_to(base_dir.resolve()).as_posix()
    except ValueError:
        return str(path)


def _accept_delivery_release_spec(args: argparse.Namespace) -> int:
    report = _build_delivery_acceptance_report_from_spec(args.spec_json)
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_acceptance_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _promote_delivery_baseline(args: argparse.Namespace) -> int:
    report = _build_delivery_baseline_promotion(
        dashboard_path=args.dashboard,
        baseline_dir=args.baseline_dir,
        acceptance_spec=args.acceptance_spec,
        release_id=args.release_id,
        replace=args.replace,
        require_no_warnings=args.require_no_warnings,
    )
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(_delivery_baseline_promotion_markdown(report), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


def _build_delivery_baseline_promotion(
    *,
    dashboard_path: Path,
    baseline_dir: Path,
    acceptance_spec: Path | None,
    release_id: str | None,
    replace: bool,
    require_no_warnings: bool,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    dashboard: dict[str, object] = {}
    acceptance_audit: dict[str, object] | None = None
    acceptance_report: dict[str, object] | None = None
    try:
        loaded = json.loads(dashboard_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            failures.append("dashboard_not_object")
        else:
            dashboard = loaded
    except (OSError, json.JSONDecodeError) as exc:
        failures.append(f"dashboard_read_error={exc}")

    gate = dashboard.get("gate", {}) if isinstance(dashboard.get("gate"), dict) else {}
    gate_status = gate.get("status")
    warning_count = int(dashboard.get("warning_count") or 0) if isinstance(dashboard, dict) else 0
    failure_count = int(dashboard.get("failure_count") or 0) if isinstance(dashboard, dict) else 0
    if dashboard and gate_status != "pass":
        failures.append(f"dashboard_gate={gate_status}")
    if dashboard and failure_count > 0:
        failures.append(f"dashboard_failure_count={failure_count}")
    if dashboard and warning_count > 0:
        warnings.append(f"dashboard_warning_count={warning_count}")
        if require_no_warnings:
            failures.append(f"dashboard_warning_count={warning_count}")

    if acceptance_spec is not None:
        acceptance_audit = _build_delivery_acceptance_spec_audit(acceptance_spec)
        if acceptance_audit.get("status") != "pass":
            failures.append(f"acceptance_spec_audit={acceptance_audit.get('status')}")
        else:
            acceptance_report = _build_delivery_acceptance_report_from_spec(acceptance_spec)
            if acceptance_report.get("status") != "pass":
                failures.append(f"acceptance_status={acceptance_report.get('status')}")
            acceptance_warnings = acceptance_report.get("warnings", []) if isinstance(acceptance_report, dict) else []
            if acceptance_warnings:
                for warning in acceptance_warnings:
                    if warning not in warnings:
                        warnings.append(f"acceptance_warning={warning}")
                    if require_no_warnings and warning not in failures:
                        failures.append(f"acceptance_warning={warning}")

    if baseline_dir.exists() and not baseline_dir.is_dir():
        failures.append("baseline_dir_is_file")
    manifest_path = baseline_dir / "baseline_manifest.json"
    baseline_dashboard_path = baseline_dir / "delivery_dashboard.json"
    if manifest_path.exists() and not replace:
        failures.append("baseline_exists_without_replace")

    promoted = False
    manifest: dict[str, object] | None = None
    if not failures:
        baseline_dir.mkdir(parents=True, exist_ok=True)
        if dashboard_path.resolve() != baseline_dashboard_path.resolve():
            shutil.copy2(dashboard_path, baseline_dashboard_path)
        manifest = _delivery_baseline_manifest(
            dashboard=dashboard,
            source_dashboard=dashboard_path,
            baseline_dashboard=baseline_dashboard_path,
            acceptance_spec=acceptance_spec,
            acceptance_report=acceptance_report,
            release_id=release_id,
            require_no_warnings=require_no_warnings,
        )
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        promoted = True

    failures = list(dict.fromkeys(failures))
    warnings = list(dict.fromkeys(warnings))
    report = {
        "schema_version": "bioframe.delivery_baseline_promotion.v1",
        "status": "pass" if not failures else "fail",
        "promoted": promoted,
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "dashboard": str(dashboard_path),
        "baseline_dir": str(baseline_dir),
        "baseline_dashboard": str(baseline_dashboard_path),
        "baseline_manifest": str(manifest_path),
        "release_id": release_id or dashboard.get("release_id") or (acceptance_report or {}).get("release_id"),
        "replace": replace,
        "require_no_warnings": require_no_warnings,
        "failures": failures,
        "warnings": warnings,
        "dashboard_gate_status": gate_status,
        "dataset_count": dashboard.get("dataset_count"),
        "ready_count": dashboard.get("ready_count"),
        "warning_count": warning_count,
        "failure_count": failure_count,
        "acceptance_spec": str(acceptance_spec) if acceptance_spec is not None else None,
        "acceptance_audit_status": acceptance_audit.get("status") if isinstance(acceptance_audit, dict) else None,
        "acceptance_status": acceptance_report.get("status") if isinstance(acceptance_report, dict) else None,
        "manifest": manifest,
    }
    return report


def _delivery_baseline_manifest(
    *,
    dashboard: dict[str, object],
    source_dashboard: Path,
    baseline_dashboard: Path,
    acceptance_spec: Path | None,
    acceptance_report: dict[str, object] | None,
    release_id: str | None,
    require_no_warnings: bool,
) -> dict[str, object]:
    datasets = dashboard.get("datasets", [])
    if not isinstance(datasets, list):
        datasets = []
    dataset_ids = [
        str(dataset.get("dataset_id"))
        for dataset in datasets
        if isinstance(dataset, dict) and dataset.get("dataset_id") is not None
    ]
    gate = dashboard.get("gate", {}) if isinstance(dashboard.get("gate"), dict) else {}
    return {
        "schema_version": "bioframe.delivery_baseline.v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "release_id": release_id or dashboard.get("release_id") or (acceptance_report or {}).get("release_id"),
        "source_dashboard": str(source_dashboard),
        "dashboard": str(baseline_dashboard),
        "dashboard_sha256": _sha256_file(baseline_dashboard),
        "gate_status": gate.get("status"),
        "dataset_count": dashboard.get("dataset_count"),
        "ready_count": dashboard.get("ready_count"),
        "warning_count": dashboard.get("warning_count"),
        "failure_count": dashboard.get("failure_count"),
        "dataset_ids": dataset_ids,
        "require_no_warnings": require_no_warnings,
        "acceptance_spec": str(acceptance_spec) if acceptance_spec is not None else None,
        "acceptance_status": acceptance_report.get("status") if isinstance(acceptance_report, dict) else None,
        "acceptance_warnings": acceptance_report.get("warnings") if isinstance(acceptance_report, dict) else None,
    }


def _delivery_baseline_promotion_markdown(report: dict[str, object]) -> str:
    lines = [
        "# BioFrame Delivery Baseline Promotion",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| promoted | {_md_value(report.get('promoted'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| dashboard gate | {_md_value(report.get('dashboard_gate_status'))} |",
        f"| acceptance status | {_md_value(report.get('acceptance_status'))} |",
        f"| baseline dir | {_md_value(report.get('baseline_dir'))} |",
        f"| baseline dashboard | {_md_value(report.get('baseline_dashboard'))} |",
        f"| baseline manifest | {_md_value(report.get('baseline_manifest'))} |",
        f"| dataset count | {_md_value(report.get('dataset_count'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
    ]
    return "\n".join(lines)


def _build_delivery_acceptance_report_from_spec(spec_json: Path) -> dict[str, object]:
    spec = json.loads(spec_json.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise ValueError("delivery acceptance spec must be a JSON object")
    base_dir = spec_json.parent
    artifacts = spec.get("artifacts", {})
    if not isinstance(artifacts, dict):
        artifacts = {}
    dashboard_path = _resolve_spec_path(_spec_value(spec, artifacts, "dashboard"), base_dir=base_dir, required=True)
    drift_report_path = _resolve_spec_path(_spec_value(spec, artifacts, "drift_report"), base_dir=base_dir, required=False)
    evidence_json = _resolve_spec_path(_spec_value(spec, artifacts, "evidence_json"), base_dir=base_dir, required=False)
    bundle_dir = _resolve_spec_path(_spec_value(spec, artifacts, "bundle_dir"), base_dir=base_dir, required=False)
    archive_path = _resolve_spec_path(_spec_value(spec, artifacts, "archive_path"), base_dir=base_dir, required=False)
    handoff_package = _resolve_spec_path(_spec_value(spec, artifacts, "handoff_package"), base_dir=base_dir, required=False)
    expected_sha = spec.get("expected_archive_sha256") or artifacts.get("expected_archive_sha256")
    expected_handoff_sha = spec.get("expected_handoff_sha256") or artifacts.get("expected_handoff_sha256")
    require_no_warnings = bool(spec.get("require_no_warnings", False))
    report = _build_delivery_acceptance_report(
        dashboard_path=dashboard_path,
        drift_report_path=drift_report_path,
        evidence_json=evidence_json,
        bundle_dir=bundle_dir,
        archive_path=archive_path,
        expected_archive_sha256=str(expected_sha) if expected_sha else None,
        handoff_package=handoff_package,
        expected_handoff_sha256=str(expected_handoff_sha) if expected_handoff_sha else None,
        require_no_warnings=require_no_warnings,
    )
    report["spec"] = {
        "path": str(spec_json),
        "schema_version": spec.get("schema_version"),
        "release_id": spec.get("release_id"),
        "base_dir": str(base_dir),
        "require_no_warnings": require_no_warnings,
        "artifacts": {
            "dashboard": str(dashboard_path),
            "drift_report": str(drift_report_path) if drift_report_path is not None else None,
            "evidence_json": str(evidence_json) if evidence_json is not None else None,
            "bundle_dir": str(bundle_dir) if bundle_dir is not None else None,
            "archive_path": str(archive_path) if archive_path is not None else None,
            "expected_archive_sha256": str(expected_sha) if expected_sha else None,
            "handoff_package": str(handoff_package) if handoff_package is not None else None,
            "expected_handoff_sha256": str(expected_handoff_sha) if expected_handoff_sha else None,
        },
    }
    return report


def _spec_value(spec: dict[str, object], artifacts: dict[str, object], key: str) -> object:
    return artifacts.get(key) if key in artifacts else spec.get(key)


def _resolve_spec_path(value: object, *, base_dir: Path, required: bool) -> Path | None:
    if value is None or value == "":
        if required:
            raise ValueError("delivery acceptance spec is missing a required path")
        return None
    path = Path(str(value))
    return path if path.is_absolute() else base_dir / path


def _build_delivery_acceptance_report(
    *,
    dashboard_path: Path,
    drift_report_path: Path | None,
    evidence_json: Path | None,
    bundle_dir: Path | None,
    archive_path: Path | None,
    expected_archive_sha256: str | None,
    handoff_package: Path | None,
    expected_handoff_sha256: str | None,
    require_no_warnings: bool,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[str] = []
    dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
    dashboard_gate = dashboard.get("gate", {}) if isinstance(dashboard.get("gate"), dict) else {}
    dashboard_gate_status = dashboard_gate.get("status")
    if dashboard_gate_status != "pass":
        failures.append(f"dashboard_gate={dashboard_gate_status}")
    warning_count = int(dashboard.get("warning_count") or 0)
    if warning_count > 0:
        warnings.append(f"dashboard_warning_count={warning_count}")
        if require_no_warnings:
            failures.append(f"dashboard_warning_count={warning_count}")
    failure_count = int(dashboard.get("failure_count") or 0)
    if failure_count > 0:
        failures.append(f"dashboard_failure_count={failure_count}")

    drift_status = None
    drift = None
    if drift_report_path is not None:
        drift = json.loads(drift_report_path.read_text(encoding="utf-8"))
        drift_status = drift.get("status") if isinstance(drift, dict) else None
        if drift_status != "pass":
            failures.append(f"drift_status={drift_status}")

    evidence_verification = None
    if evidence_json is not None:
        evidence_verification = _build_delivery_evidence_verification(
            evidence_json,
            bundle_dir=bundle_dir,
            prefer_bundle=bundle_dir is not None,
            run_bundle_acceptance=False,
        )
        if evidence_verification.get("status") != "pass":
            failures.append(f"evidence_verification_status={evidence_verification.get('status')}")

    archive_verification = None
    if archive_path is not None:
        archive_verification = _build_delivery_evidence_archive_verification(
            archive_path=archive_path,
            expected_sha256=expected_archive_sha256,
        )
        if archive_verification.get("status") != "pass":
            failures.append(f"archive_verification_status={archive_verification.get('status')}")

    handoff_verification = None
    if handoff_package is not None:
        handoff_verification = _build_delivery_package_verification(
            path=handoff_package,
            expected_sha256=expected_handoff_sha256,
            require_no_warnings=require_no_warnings,
        )
        if handoff_verification.get("status") != "pass":
            failures.append(f"handoff_package_status={handoff_verification.get('status')}")

    checks = [
        {
            "name": "dashboard",
            "status": "pass" if dashboard_gate_status == "pass" and failure_count == 0 and (warning_count == 0 or not require_no_warnings) else "fail",
            "path": str(dashboard_path),
            "details": {
                "gate_status": dashboard_gate_status,
                "dataset_count": dashboard.get("dataset_count"),
                "ready_count": dashboard.get("ready_count"),
                "warning_count": warning_count,
                "failure_count": failure_count,
                "require_no_warnings": require_no_warnings,
            },
        }
    ]
    if drift_report_path is not None:
        checks.append(
            {
                "name": "drift",
                "status": "pass" if drift_status == "pass" else "fail",
                "path": str(drift_report_path),
                "details": {
                    "status": drift_status,
                    "failures": drift.get("failures") if isinstance(drift, dict) else None,
                    "warnings": drift.get("warnings") if isinstance(drift, dict) else None,
                },
            }
        )
    if evidence_json is not None:
        checks.append(
            {
                "name": "evidence_bundle",
                "status": evidence_verification.get("status") if isinstance(evidence_verification, dict) else "fail",
                "path": str(evidence_json),
                "details": {
                    "bundle_dir": str(bundle_dir) if bundle_dir is not None else None,
                    "failures": evidence_verification.get("failures") if isinstance(evidence_verification, dict) else None,
                    "artifact_count": len(evidence_verification.get("artifact_checks", [])) if isinstance(evidence_verification, dict) else None,
                },
            }
        )
    if archive_path is not None:
        checks.append(
            {
                "name": "evidence_archive",
                "status": archive_verification.get("status") if isinstance(archive_verification, dict) else "fail",
                "path": str(archive_path),
                "details": {
                    "expected_sha256": expected_archive_sha256,
                    "observed_sha256": archive_verification.get("observed_sha256") if isinstance(archive_verification, dict) else None,
                    "bundle_verification_status": archive_verification.get("bundle_verification_status") if isinstance(archive_verification, dict) else None,
                    "bundle_acceptance_status": archive_verification.get("bundle_acceptance_status") if isinstance(archive_verification, dict) else None,
                    "failures": archive_verification.get("failures") if isinstance(archive_verification, dict) else None,
                    "member_count": archive_verification.get("member_count") if isinstance(archive_verification, dict) else None,
                },
            }
        )
    if handoff_package is not None:
        nested = handoff_verification.get("report") if isinstance(handoff_verification, dict) else None
        if not isinstance(nested, dict):
            nested = {}
        observed_handoff_sha = handoff_verification.get("observed_sha256") if isinstance(handoff_verification, dict) else None
        if observed_handoff_sha is None:
            observed_handoff_sha = nested.get("observed_sha256")
        checks.append(
            {
                "name": "handoff_package",
                "status": handoff_verification.get("status") if isinstance(handoff_verification, dict) else "fail",
                "path": str(handoff_package),
                "details": {
                    "package_kind": handoff_verification.get("package_kind") if isinstance(handoff_verification, dict) else None,
                    "expected_sha256": expected_handoff_sha256,
                    "observed_sha256": observed_handoff_sha,
                    "handoff_status": nested.get("handoff_status"),
                    "failures": handoff_verification.get("failures") if isinstance(handoff_verification, dict) else None,
                    "warnings": handoff_verification.get("warnings") if isinstance(handoff_verification, dict) else None,
                },
            }
        )
    return {
        "schema_version": "bioframe.delivery_acceptance.v1",
        "status": "pass" if not failures else "fail",
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "failures": failures,
        "warnings": warnings,
        "checks": checks,
        "dashboard": {
            "path": str(dashboard_path),
            "gate_status": dashboard_gate_status,
            "dataset_count": dashboard.get("dataset_count"),
            "ready_count": dashboard.get("ready_count"),
            "warning_count": warning_count,
            "failure_count": failure_count,
        },
    }


def _delivery_acceptance_markdown(report: dict[str, object]) -> str:
    checks = report.get("checks", [])
    if not isinstance(checks, list):
        checks = []
    lines = [
        "# BioFrame Delivery Acceptance",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| created UTC | {_md_value(report.get('created_at_utc'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        "",
        "## Checks",
        "",
        "| Check | Status | Path | Details |",
        "|---|---|---|---|",
    ]
    for check in checks:
        if not isinstance(check, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(check.get("name")),
                    _md_value(check.get("status")),
                    _md_value(check.get("path")),
                    _md_value(check.get("details")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_evidence_archive(*, bundle_dir: Path, archive_path: Path) -> dict[str, object]:
    evidence_json = bundle_dir / "delivery_evidence.json"
    failures: list[str] = []
    verification: dict[str, object] | None = None
    if not bundle_dir.exists() or not bundle_dir.is_dir():
        failures.append("bundle_dir_missing")
        files: list[dict[str, object]] = []
    else:
        files = _delivery_evidence_bundle_file_records(bundle_dir)
    if not evidence_json.exists():
        failures.append("delivery_evidence_json_missing")
    else:
        verification = _build_delivery_evidence_verification(
            evidence_json,
            bundle_dir=bundle_dir,
            prefer_bundle=True,
        )
        if verification.get("status") != "pass":
            failures.append(f"verification_status={verification.get('status')}")
    if not files:
        failures.append("bundle_empty")
    archive_record = None
    if not failures:
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        _write_delivery_evidence_tarball(bundle_dir, archive_path, files)
        archive_record = _evidence_file_record(archive_path, "delivery_evidence_archive")
    return {
        "schema_version": "bioframe.delivery_evidence_archive.v1",
        "status": "pass" if not failures else "fail",
        "bundle_dir": str(bundle_dir),
        "archive": archive_record,
        "archive_path": str(archive_path),
        "file_count": len(files),
        "total_uncompressed_bytes": sum(int(item.get("size_bytes") or 0) for item in files),
        "files": files,
        "verification_status": verification.get("status") if isinstance(verification, dict) else None,
        "verification_failures": verification.get("failures") if isinstance(verification, dict) else None,
        "failures": failures,
    }


def _build_delivery_evidence_archive_verification(
    *,
    archive_path: Path,
    expected_sha256: str | None,
) -> dict[str, object]:
    failures: list[str] = []
    archive_record = None
    observed_sha = None
    extracted_bundle_dir = None
    bundle_verification: dict[str, object] | None = None
    acceptance_verification: dict[str, object] | None = None
    acceptance_spec_path = None
    members: list[dict[str, object]] = []
    if not archive_path.exists():
        failures.append("archive_missing")
    elif not archive_path.is_file():
        failures.append("archive_not_file")
    else:
        archive_record = _evidence_file_record(archive_path, "delivery_evidence_archive")
        observed_sha = str(archive_record.get("sha256"))
        if expected_sha256 and observed_sha.lower() != expected_sha256.lower():
            failures.append("archive_sha256_mismatch")
        with tempfile.TemporaryDirectory() as tmpdir:
            extract_root = Path(tmpdir) / "extract"
            extract_root.mkdir(parents=True, exist_ok=True)
            try:
                with tarfile.open(archive_path, "r:gz") as tar:
                    members = _safe_extract_tarball(tar, extract_root)
            except (tarfile.TarError, OSError) as exc:
                failures.append(f"archive_read_error={exc}")
            if members:
                bundle_candidates = sorted({(extract_root / str(item["name"])).parts[len(extract_root.parts)] for item in members if item.get("name")})
                if len(bundle_candidates) != 1:
                    failures.append("archive_bundle_root_ambiguous")
                else:
                    extracted_bundle_dir = extract_root / bundle_candidates[0]
                    evidence_json = extracted_bundle_dir / "delivery_evidence.json"
                    if not evidence_json.exists():
                        failures.append("delivery_evidence_json_missing")
                    else:
                        bundle_verification = _build_delivery_evidence_verification(
                            evidence_json,
                            bundle_dir=extracted_bundle_dir,
                            prefer_bundle=True,
                        )
                        if bundle_verification.get("status") != "pass":
                            failures.append(f"bundle_verification_status={bundle_verification.get('status')}")
                    candidate_spec = extracted_bundle_dir / "delivery_acceptance_spec.json"
                    if candidate_spec.exists():
                        acceptance_spec_path = candidate_spec
                        acceptance_verification = _build_delivery_acceptance_report_from_spec(candidate_spec)
                        if acceptance_verification.get("status") != "pass":
                            failures.append(f"bundle_acceptance_status={acceptance_verification.get('status')}")
    return {
        "schema_version": "bioframe.delivery_evidence_archive_verification.v1",
        "status": "pass" if not failures else "fail",
        "archive_path": str(archive_path),
        "archive": archive_record,
        "expected_sha256": expected_sha256,
        "observed_sha256": observed_sha,
        "extracted_bundle_dir": str(extracted_bundle_dir) if extracted_bundle_dir is not None else None,
        "member_count": len(members),
        "members": members,
        "bundle_verification_status": bundle_verification.get("status") if isinstance(bundle_verification, dict) else None,
        "bundle_verification_failures": bundle_verification.get("failures") if isinstance(bundle_verification, dict) else None,
        "bundle_acceptance_spec": str(acceptance_spec_path) if acceptance_spec_path is not None else None,
        "bundle_acceptance_status": acceptance_verification.get("status") if isinstance(acceptance_verification, dict) else "skip",
        "bundle_acceptance_failures": acceptance_verification.get("failures") if isinstance(acceptance_verification, dict) else None,
        "bundle_acceptance_warnings": acceptance_verification.get("warnings") if isinstance(acceptance_verification, dict) else None,
        "failures": failures,
    }


def _build_delivery_baseline_archive(*, baseline_dir: Path, archive_path: Path) -> dict[str, object]:
    failures: list[str] = []
    baseline_check: dict[str, object] | None = None
    if not baseline_dir.exists() or not baseline_dir.is_dir():
        failures.append("baseline_dir_missing")
        files: list[dict[str, object]] = []
    else:
        files = _delivery_baseline_file_records(baseline_dir)
        baseline_check = _load_delivery_baseline(baseline_dir)
        if baseline_check.get("status") != "pass":
            failures.append(f"baseline_status={baseline_check.get('status')}")
    if not files:
        failures.append("baseline_empty")
    archive_record = None
    if not failures:
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        _write_delivery_baseline_tarball(baseline_dir, archive_path, files)
        archive_record = _evidence_file_record(archive_path, "delivery_baseline_archive")
    return {
        "schema_version": "bioframe.delivery_baseline_archive.v1",
        "status": "pass" if not failures else "fail",
        "baseline_dir": str(baseline_dir),
        "archive": archive_record,
        "archive_path": str(archive_path),
        "file_count": len(files),
        "total_uncompressed_bytes": sum(int(item.get("size_bytes") or 0) for item in files),
        "files": files,
        "baseline_status": baseline_check.get("status") if isinstance(baseline_check, dict) else None,
        "baseline_failures": baseline_check.get("failures") if isinstance(baseline_check, dict) else None,
        "failures": failures,
    }


def _build_delivery_baseline_archive_verification(
    *,
    archive_path: Path,
    expected_sha256: str | None,
) -> dict[str, object]:
    failures: list[str] = []
    archive_record = None
    observed_sha = None
    extracted_baseline_dir = None
    baseline_check: dict[str, object] | None = None
    members: list[dict[str, object]] = []
    if not archive_path.exists():
        failures.append("archive_missing")
    elif not archive_path.is_file():
        failures.append("archive_not_file")
    else:
        archive_record = _evidence_file_record(archive_path, "delivery_baseline_archive")
        observed_sha = str(archive_record.get("sha256"))
        if expected_sha256 and observed_sha.lower() != expected_sha256.lower():
            failures.append("archive_sha256_mismatch")
        with tempfile.TemporaryDirectory() as tmpdir:
            extract_root = Path(tmpdir) / "extract"
            extract_root.mkdir(parents=True, exist_ok=True)
            try:
                with tarfile.open(archive_path, "r:gz") as tar:
                    members = _safe_extract_tarball(tar, extract_root)
            except (tarfile.TarError, OSError) as exc:
                failures.append(f"archive_read_error={exc}")
            if members:
                root_names = sorted({(extract_root / str(item["name"])).parts[len(extract_root.parts)] for item in members if item.get("name")})
                if len(root_names) != 1:
                    failures.append("archive_baseline_root_ambiguous")
                else:
                    extracted_baseline_dir = extract_root / root_names[0]
                    baseline_check = _load_delivery_baseline(extracted_baseline_dir)
                    if baseline_check.get("status") != "pass":
                        failures.append(f"baseline_status={baseline_check.get('status')}")
    return {
        "schema_version": "bioframe.delivery_baseline_archive_verification.v1",
        "status": "pass" if not failures else "fail",
        "archive_path": str(archive_path),
        "archive": archive_record,
        "expected_sha256": expected_sha256,
        "observed_sha256": observed_sha,
        "extracted_baseline_dir": str(extracted_baseline_dir) if extracted_baseline_dir is not None else None,
        "member_count": len(members),
        "members": members,
        "baseline_status": baseline_check.get("status") if isinstance(baseline_check, dict) else None,
        "baseline_failures": baseline_check.get("failures") if isinstance(baseline_check, dict) else None,
        "baseline_manifest": baseline_check.get("manifest") if isinstance(baseline_check, dict) else None,
        "failures": failures,
    }


def _safe_extract_tarball(tar: tarfile.TarFile, extract_root: Path) -> list[dict[str, object]]:
    records = []
    root_resolved = extract_root.resolve()
    for member in tar.getmembers():
        if not member.isfile():
            continue
        member_path = extract_root / member.name
        try:
            target_resolved = member_path.resolve()
        except OSError as exc:
            raise tarfile.TarError(f"invalid member path {member.name}: {exc}") from exc
        if root_resolved not in (target_resolved, *target_resolved.parents):
            raise tarfile.TarError(f"unsafe member path {member.name}")
        member_path.parent.mkdir(parents=True, exist_ok=True)
        source = tar.extractfile(member)
        if source is None:
            raise tarfile.TarError(f"unable to read member {member.name}")
        with source, member_path.open("wb") as output:
            shutil.copyfileobj(source, output)
        records.append(
            {
                "name": member.name,
                "size_bytes": member.size,
                "sha256": _sha256_file(member_path),
            }
        )
    return records


def _delivery_evidence_bundle_file_records(bundle_dir: Path) -> list[dict[str, object]]:
    records = []
    for path in sorted((item for item in bundle_dir.rglob("*") if item.is_file()), key=lambda item: item.relative_to(bundle_dir).as_posix()):
        record = _evidence_file_record(path, "delivery_evidence_bundle_file")
        record["bundle_relative_path"] = path.relative_to(bundle_dir).as_posix()
        records.append(record)
    return records


def _write_delivery_evidence_tarball(bundle_dir: Path, archive_path: Path, files: list[dict[str, object]]) -> None:
    with tarfile.open(archive_path, "w:gz") as tar:
        for record in files:
            relative = str(record.get("bundle_relative_path"))
            if not relative or relative.startswith("..") or Path(relative).is_absolute():
                continue
            tar.add(bundle_dir / relative, arcname=Path(bundle_dir.name) / relative, recursive=False)


def _delivery_baseline_file_records(baseline_dir: Path) -> list[dict[str, object]]:
    records = []
    for path in sorted((item for item in baseline_dir.rglob("*") if item.is_file()), key=lambda item: item.relative_to(baseline_dir).as_posix()):
        record = _evidence_file_record(path, "delivery_baseline_file")
        record["baseline_relative_path"] = path.relative_to(baseline_dir).as_posix()
        records.append(record)
    return records


def _write_delivery_baseline_tarball(baseline_dir: Path, archive_path: Path, files: list[dict[str, object]]) -> None:
    with tarfile.open(archive_path, "w:gz") as tar:
        for record in files:
            relative = str(record.get("baseline_relative_path"))
            if not relative or relative.startswith("..") or Path(relative).is_absolute():
                continue
            tar.add(baseline_dir / relative, arcname=Path(baseline_dir.name) / relative, recursive=False)


def _delivery_evidence_archive_markdown(report: dict[str, object]) -> str:
    archive = report.get("archive", {})
    files = report.get("files", [])
    if not isinstance(archive, dict):
        archive = {}
    if not isinstance(files, list):
        files = []
    lines = [
        "# BioFrame Delivery Evidence Archive",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| bundle dir | {_md_value(report.get('bundle_dir'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| archive size | {_md_value(archive.get('size_bytes'))} |",
        f"| archive sha256 | {_md_value(archive.get('sha256'))} |",
        f"| verification status | {_md_value(report.get('verification_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| file count | {_md_value(report.get('file_count'))} |",
        f"| total uncompressed bytes | {_md_value(report.get('total_uncompressed_bytes'))} |",
        "",
        "## Bundle Files",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in files:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("bundle_relative_path")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _delivery_evidence_archive_verification_markdown(report: dict[str, object]) -> str:
    archive = report.get("archive", {})
    members = report.get("members", [])
    if not isinstance(archive, dict):
        archive = {}
    if not isinstance(members, list):
        members = []
    lines = [
        "# BioFrame Delivery Evidence Archive Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| archive size | {_md_value(archive.get('size_bytes'))} |",
        f"| expected sha256 | {_md_value(report.get('expected_sha256'))} |",
        f"| observed sha256 | {_md_value(report.get('observed_sha256'))} |",
        f"| bundle verification | {_md_value(report.get('bundle_verification_status'))} |",
        f"| bundle acceptance | {_md_value(report.get('bundle_acceptance_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| member count | {_md_value(report.get('member_count'))} |",
        "",
        "## Archive Members",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in members:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("name")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _delivery_baseline_archive_markdown(report: dict[str, object]) -> str:
    archive = report.get("archive", {})
    files = report.get("files", [])
    if not isinstance(archive, dict):
        archive = {}
    if not isinstance(files, list):
        files = []
    lines = [
        "# BioFrame Delivery Baseline Archive",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| baseline dir | {_md_value(report.get('baseline_dir'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| archive size | {_md_value(archive.get('size_bytes'))} |",
        f"| archive sha256 | {_md_value(archive.get('sha256'))} |",
        f"| baseline status | {_md_value(report.get('baseline_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| file count | {_md_value(report.get('file_count'))} |",
        f"| total uncompressed bytes | {_md_value(report.get('total_uncompressed_bytes'))} |",
        "",
        "## Baseline Files",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in files:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("baseline_relative_path")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _delivery_baseline_archive_verification_markdown(report: dict[str, object]) -> str:
    archive = report.get("archive", {})
    members = report.get("members", [])
    if not isinstance(archive, dict):
        archive = {}
    if not isinstance(members, list):
        members = []
    lines = [
        "# BioFrame Delivery Baseline Archive Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| archive path | {_md_value(report.get('archive_path'))} |",
        f"| archive size | {_md_value(archive.get('size_bytes'))} |",
        f"| expected sha256 | {_md_value(report.get('expected_sha256'))} |",
        f"| observed sha256 | {_md_value(report.get('observed_sha256'))} |",
        f"| baseline status | {_md_value(report.get('baseline_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| member count | {_md_value(report.get('member_count'))} |",
        "",
        "## Archive Members",
        "",
        "| Path | Size | SHA256 |",
        "|---|---:|---|",
    ]
    for item in members:
        if not isinstance(item, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(item.get("name")),
                    _md_value(item.get("size_bytes")),
                    _md_value(item.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_evidence_verification(
    evidence_json: Path,
    *,
    bundle_dir: Path | None,
    prefer_bundle: bool,
    run_bundle_acceptance: bool = True,
) -> dict[str, object]:
    evidence = json.loads(evidence_json.read_text(encoding="utf-8"))
    checks = []
    failures = []
    bundle_acceptance: dict[str, object] | None = None
    bundle_acceptance_spec = None
    if evidence.get("status") != "pass":
        failures.append(f"evidence_status={evidence.get('status')}")
    artifact_records = evidence.get("bundle_artifacts") if prefer_bundle else evidence.get("artifacts")
    if prefer_bundle and not artifact_records:
        artifact_records = evidence.get("artifacts")
    if not isinstance(artifact_records, list):
        artifact_records = []
    resolved_bundle_dir = bundle_dir
    if resolved_bundle_dir is None and evidence.get("bundle_dir"):
        resolved_bundle_dir = Path(str(evidence.get("bundle_dir")))
    for artifact in artifact_records:
        if not isinstance(artifact, dict):
            continue
        path = _resolve_evidence_artifact_path(artifact, bundle_dir=resolved_bundle_dir, prefer_bundle=prefer_bundle)
        check = _verify_evidence_artifact(artifact, path)
        checks.append(check)
        if check["status"] != "pass":
            failures.append(str(check["reason"]))
    if run_bundle_acceptance and resolved_bundle_dir is not None:
        candidate_spec = resolved_bundle_dir / "delivery_acceptance_spec.json"
        if candidate_spec.exists():
            bundle_acceptance_spec = candidate_spec
            bundle_acceptance = _build_delivery_acceptance_report_from_spec(candidate_spec)
            if bundle_acceptance.get("status") != "pass":
                failures.append(f"bundle_acceptance_status={bundle_acceptance.get('status')}")
    return {
        "schema_version": "bioframe.delivery_evidence_verification.v1",
        "status": "pass" if not failures else "fail",
        "evidence_json": str(evidence_json),
        "bundle_dir": str(resolved_bundle_dir) if resolved_bundle_dir is not None else None,
        "prefer_bundle": prefer_bundle,
        "release_id": evidence.get("release_id"),
        "failures": failures,
        "artifact_checks": checks,
        "bundle_acceptance_spec": str(bundle_acceptance_spec) if bundle_acceptance_spec is not None else None,
        "bundle_acceptance_status": bundle_acceptance.get("status") if isinstance(bundle_acceptance, dict) else "skip",
        "bundle_acceptance_failures": bundle_acceptance.get("failures") if isinstance(bundle_acceptance, dict) else None,
        "bundle_acceptance_warnings": bundle_acceptance.get("warnings") if isinstance(bundle_acceptance, dict) else None,
    }


def _resolve_evidence_artifact_path(
    artifact: dict[str, object],
    *,
    bundle_dir: Path | None,
    prefer_bundle: bool,
) -> Path:
    relative = artifact.get("bundle_relative_path")
    if prefer_bundle and bundle_dir is not None and relative:
        return bundle_dir / str(relative)
    return Path(str(artifact.get("path")))


def _verify_evidence_artifact(artifact: dict[str, object], path: Path) -> dict[str, object]:
    expected_size = artifact.get("size_bytes")
    expected_sha = artifact.get("sha256")
    if not path.exists():
        return {
            "kind": artifact.get("kind"),
            "path": str(path),
            "status": "fail",
            "reason": "missing",
            "expected_size_bytes": expected_size,
            "observed_size_bytes": None,
            "expected_sha256": expected_sha,
            "observed_sha256": None,
        }
    observed_size = path.stat().st_size
    observed_sha = _sha256_file(path)
    status = "pass"
    reasons = []
    if expected_size is not None and int(expected_size) != observed_size:
        status = "fail"
        reasons.append("size_mismatch")
    if expected_sha and str(expected_sha).lower() != observed_sha.lower():
        status = "fail"
        reasons.append("sha256_mismatch")
    return {
        "kind": artifact.get("kind"),
        "path": str(path),
        "status": status,
        "reason": ",".join(reasons) if reasons else "ok",
        "expected_size_bytes": expected_size,
        "observed_size_bytes": observed_size,
        "expected_sha256": expected_sha,
        "observed_sha256": observed_sha,
    }


def _delivery_evidence_verification_markdown(report: dict[str, object]) -> str:
    checks = report.get("artifact_checks", [])
    if not isinstance(checks, list):
        checks = []
    lines = [
        "# BioFrame Delivery Evidence Verification",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| release id | {_md_value(report.get('release_id'))} |",
        f"| evidence | {_md_value(report.get('evidence_json'))} |",
        f"| bundle dir | {_md_value(report.get('bundle_dir'))} |",
        f"| prefer bundle | {_md_value(report.get('prefer_bundle'))} |",
        f"| bundle acceptance | {_md_value(report.get('bundle_acceptance_status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        "",
        "## Artifact Checks",
        "",
        "| Kind | Path | Status | Reason | Size | SHA256 |",
        "|---|---|---|---|---:|---|",
    ]
    for check in checks:
        if not isinstance(check, dict):
            continue
        sha_ok = check.get("expected_sha256") == check.get("observed_sha256")
        size_text = f"{check.get('observed_size_bytes')}/{check.get('expected_size_bytes')}"
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(check.get("kind")),
                    _md_value(check.get("path")),
                    _md_value(check.get("status")),
                    _md_value(check.get("reason")),
                    _md_value(size_text),
                    _md_value("match" if sha_ok else "mismatch"),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_evidence_index(
    *,
    dashboard_path: Path,
    summary_paths: list[Path],
    drift_report_path: Path | None,
    source_audit_paths: list[Path] | None = None,
    discovery_report_paths: list[Path] | None = None,
    release_id: str | None,
    bundle_dir: Path | None = None,
) -> dict[str, object]:
    source_audit_paths = source_audit_paths or []
    discovery_report_paths = discovery_report_paths or []
    bundle_records = _bundle_delivery_evidence_files(
        dashboard_path=dashboard_path,
        summary_paths=summary_paths,
        source_audit_paths=source_audit_paths,
        discovery_report_paths=discovery_report_paths,
        drift_report_path=drift_report_path,
        bundle_dir=bundle_dir,
    )
    dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
    drift = json.loads(drift_report_path.read_text(encoding="utf-8")) if drift_report_path is not None else None
    summaries = []
    for path in summary_paths:
        summary = json.loads(path.read_text(encoding="utf-8"))
        summaries.append(
            {
                "artifact": _evidence_file_record(path, "delivery_summary"),
                "dataset_id": summary.get("dataset_id"),
                "status": summary.get("status"),
                "quality_status": summary.get("quality_status"),
                "source_shape": _shape_list(summary.get("source", {}) if isinstance(summary.get("source"), dict) else {}),
                "failed_gates": summary.get("failed_gates") or [],
                "skipped_gates": summary.get("skipped_gates") or [],
            }
        )
    source_audits = []
    for path in source_audit_paths:
        audit = json.loads(path.read_text(encoding="utf-8"))
        source_audits.append(
            {
                "artifact": _evidence_file_record(path, "delivery_source_audit"),
                "dataset_id": audit.get("dataset_id"),
                "status": audit.get("status"),
                "failures": audit.get("failures") or [],
                "warnings": audit.get("warnings") or [],
                "include_sha256": audit.get("include_sha256"),
                "expected_source": audit.get("expected_source") if isinstance(audit.get("expected_source"), dict) else {},
                "observed_source": audit.get("observed_source") if isinstance(audit.get("observed_source"), dict) else {},
            }
        )
    discovery_reports = []
    for path in discovery_report_paths:
        discovery = json.loads(path.read_text(encoding="utf-8"))
        filters = discovery.get("filters") if isinstance(discovery.get("filters"), dict) else {}
        discovery_reports.append(
            {
                "artifact": _evidence_file_record(path, "delivery_discovery_report"),
                "roots": discovery.get("roots") if isinstance(discovery.get("roots"), list) else [],
                "filters": filters,
                "target_obs": filters.get("target_obs"),
                "target_tolerance": filters.get("target_tolerance"),
                "count": discovery.get("count"),
                "target_miss_count": discovery.get("target_miss_count"),
                "errors": discovery.get("errors") if isinstance(discovery.get("errors"), list) else [],
                "top_records": _discovery_record_summaries(discovery.get("records")),
                "top_target_misses": _discovery_record_summaries(discovery.get("target_misses")),
            }
        )
    dashboard_gate = dashboard.get("gate", {}) if isinstance(dashboard.get("gate"), dict) else {}
    drift_status = drift.get("status") if isinstance(drift, dict) else None
    failures = []
    if dashboard_gate.get("status") not in {"pass", "not_requested"}:
        failures.append(f"dashboard_gate={dashboard_gate.get('status')}")
    if drift is not None and drift_status != "pass":
        failures.append(f"drift_status={drift_status}")
    for summary in summaries:
        if summary.get("status") != "ok" or summary.get("quality_status") != "pass":
            failures.append(f"{summary.get('dataset_id')}:summary_status={summary.get('status')}/{summary.get('quality_status')}")
    for audit in source_audits:
        if audit.get("status") != "pass":
            failures.append(f"{audit.get('dataset_id')}:source_audit_status={audit.get('status')}")
    artifacts = [_evidence_file_record(dashboard_path, "delivery_dashboard")]
    if drift_report_path is not None:
        artifacts.append(_evidence_file_record(drift_report_path, "delivery_drift"))
    return {
        "schema_version": "bioframe.delivery_evidence.v1",
        "release_id": release_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "status": "pass" if not failures else "fail",
        "failures": failures,
        "bundle_dir": str(bundle_dir) if bundle_dir is not None else None,
        "bundle_artifacts": bundle_records,
        "dashboard": {
            "artifact": artifacts[0],
            "dataset_count": dashboard.get("dataset_count"),
            "ready_count": dashboard.get("ready_count"),
            "warning_count": dashboard.get("warning_count"),
            "failure_count": dashboard.get("failure_count"),
            "gate": dashboard_gate,
        },
        "drift": {
            "artifact": artifacts[1] if drift_report_path is not None else None,
            "status": drift_status,
            "failures": drift.get("failures") if isinstance(drift, dict) else None,
            "warnings": drift.get("warnings") if isinstance(drift, dict) else None,
        },
        "summaries": summaries,
        "source_audits": source_audits,
        "discovery_reports": discovery_reports,
        "artifacts": artifacts
        + [summary["artifact"] for summary in summaries if isinstance(summary.get("artifact"), dict)]
        + [audit["artifact"] for audit in source_audits if isinstance(audit.get("artifact"), dict)]
        + [report["artifact"] for report in discovery_reports if isinstance(report.get("artifact"), dict)],
    }


def _evidence_file_record(path: Path, kind: str) -> dict[str, object]:
    stat = path.stat()
    return {
        "kind": kind,
        "path": str(path),
        "size_bytes": stat.st_size,
        "modified_time_utc": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
        "sha256": _sha256_file(path),
    }


def _discovery_record_summaries(records: object, *, limit: int = 5) -> list[dict[str, object]]:
    if not isinstance(records, list):
        return []
    rows: list[dict[str, object]] = []
    for record in records[:limit]:
        if not isinstance(record, dict):
            continue
        rows.append(
            {
                "path": record.get("path"),
                "name": record.get("name"),
                "n_obs": record.get("n_obs"),
                "n_vars": record.get("n_vars"),
                "x_shape": record.get("x_shape"),
                "source_scale_class": record.get("source_scale_class"),
                "source_provenance_kind": record.get("source_provenance_kind"),
                "target_obs": record.get("target_obs"),
                "target_delta_obs": record.get("target_delta_obs"),
                "target_abs_delta_obs": record.get("target_abs_delta_obs"),
                "target_delta_fraction": record.get("target_delta_fraction"),
            }
        )
    return rows


def _bundle_delivery_evidence_files(
    *,
    dashboard_path: Path,
    summary_paths: list[Path],
    source_audit_paths: list[Path] | None = None,
    discovery_report_paths: list[Path] | None = None,
    drift_report_path: Path | None,
    bundle_dir: Path | None,
) -> list[dict[str, object]]:
    if bundle_dir is None:
        return []
    artifacts_dir = bundle_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    inputs: list[tuple[Path, str]] = [(dashboard_path, "delivery_dashboard")]
    if drift_report_path is not None:
        inputs.append((drift_report_path, "delivery_drift"))
    inputs.extend((path, "delivery_summary") for path in summary_paths)
    inputs.extend((path, "delivery_source_audit") for path in (source_audit_paths or []))
    inputs.extend((path, "delivery_discovery_report") for path in (discovery_report_paths or []))
    records = []
    used_names: set[str] = set()
    for source, kind in inputs:
        target_name = _bundle_artifact_name(source, used_names)
        target = artifacts_dir / target_name
        shutil.copy2(source, target)
        record = _evidence_file_record(target, kind)
        record["source_path"] = str(source)
        record["bundle_relative_path"] = str(target.relative_to(bundle_dir))
        records.append(record)
    return records


def _bundle_artifact_name(path: Path, used_names: set[str]) -> str:
    name = path.name
    if name not in used_names:
        used_names.add(name)
        return name
    stem = path.stem
    suffix = path.suffix
    index = 2
    while True:
        candidate = f"{stem}_{index}{suffix}"
        if candidate not in used_names:
            used_names.add(candidate)
            return candidate
        index += 1


def _delivery_evidence_markdown(evidence: dict[str, object]) -> str:
    dashboard = evidence.get("dashboard", {})
    drift = evidence.get("drift", {})
    summaries = evidence.get("summaries", [])
    discovery_reports = evidence.get("discovery_reports", [])
    artifacts = evidence.get("artifacts", [])
    bundle_artifacts = evidence.get("bundle_artifacts", [])
    if not isinstance(dashboard, dict):
        dashboard = {}
    if not isinstance(drift, dict):
        drift = {}
    if not isinstance(summaries, list):
        summaries = []
    if not isinstance(discovery_reports, list):
        discovery_reports = []
    if not isinstance(artifacts, list):
        artifacts = []
    if not isinstance(bundle_artifacts, list):
        bundle_artifacts = []
    lines = [
        "# BioFrame Delivery Evidence Index",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| release id | {_md_value(evidence.get('release_id'))} |",
        f"| status | {_md_value(evidence.get('status'))} |",
        f"| created UTC | {_md_value(evidence.get('created_at_utc'))} |",
        f"| bundle dir | {_md_value(evidence.get('bundle_dir'))} |",
        f"| failures | {_md_value(evidence.get('failures'))} |",
        f"| dashboard gate | {_md_value((dashboard.get('gate') or {}).get('status') if isinstance(dashboard.get('gate'), dict) else None)} |",
        f"| drift status | {_md_value(drift.get('status'))} |",
        "",
        "## Datasets",
        "",
        "| Dataset | Shape | Status | Quality | Failed Gates | Skipped Gates |",
        "|---|---:|---|---|---|---|",
    ]
    for summary in summaries:
        if not isinstance(summary, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(summary.get("dataset_id")),
                    _md_shape(summary.get("source_shape"), None, None),
                    _md_value(summary.get("status")),
                    _md_value(summary.get("quality_status")),
                    _md_value(summary.get("failed_gates")),
                    _md_value(summary.get("skipped_gates")),
                ]
            )
            + " |"
        )
    if discovery_reports:
        lines.extend(
            [
                "",
                "## Discovery Reports",
                "",
                "| Target Obs | Tolerance | Count | Target Misses | Top Target Miss | Artifact |",
                "|---:|---:|---:|---:|---|---|",
            ]
        )
        for report in discovery_reports:
            if not isinstance(report, dict):
                continue
            filters = report.get("filters", {})
            if not isinstance(filters, dict):
                filters = {}
            artifact = report.get("artifact", {})
            if not isinstance(artifact, dict):
                artifact = {}
            misses = report.get("top_target_misses")
            top_miss = misses[0] if isinstance(misses, list) and misses and isinstance(misses[0], dict) else {}
            top_text = None
            if top_miss:
                top_text = (
                    f"{top_miss.get('name')} "
                    f"{top_miss.get('n_obs')}x{top_miss.get('n_vars')} "
                    f"delta={top_miss.get('target_delta_obs')}"
                )
            lines.append(
                "| "
                + " | ".join(
                    [
                        _md_value(filters.get("target_obs")),
                        _md_value(filters.get("target_tolerance")),
                        _md_value(report.get("count")),
                        _md_value(report.get("target_miss_count")),
                        _md_value(top_text),
                        _md_value(artifact.get("path")),
                    ]
                )
                + " |"
            )
    if bundle_artifacts:
        lines.extend(["", "## Bundle Artifacts", "", "| Kind | Relative Path | Size Bytes | SHA256 | Source |", "|---|---|---:|---|---|"])
        for artifact in bundle_artifacts:
            if not isinstance(artifact, dict):
                continue
            lines.append(
                "| "
                + " | ".join(
                    [
                        _md_value(artifact.get("kind")),
                        _md_value(artifact.get("bundle_relative_path")),
                        _md_value(artifact.get("size_bytes")),
                        _md_value(artifact.get("sha256")),
                        _md_value(artifact.get("source_path")),
                    ]
                )
                + " |"
            )
    lines.extend(["", "## Artifacts", "", "| Kind | Path | Size Bytes | SHA256 |", "|---|---|---:|---|"])
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(artifact.get("kind")),
                    _md_value(artifact.get("path")),
                    _md_value(artifact.get("size_bytes")),
                    _md_value(artifact.get("sha256")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _build_delivery_drift_report(
    baseline: dict[str, object],
    current: dict[str, object],
    *,
    max_latency_regression_ratio: float,
    max_storage_regression_ratio: float,
    min_throughput_ratio: float,
    require_same_runtime: bool,
    baseline_path: Path | None = None,
    current_path: Path | None = None,
) -> dict[str, object]:
    baseline_rows = _dashboard_rows_by_dataset(baseline)
    current_rows = _dashboard_rows_by_dataset(current)
    comparisons = []
    failures = []
    warnings = []
    for dataset_id in sorted(set(baseline_rows) | set(current_rows)):
        base = baseline_rows.get(dataset_id)
        cur = current_rows.get(dataset_id)
        if base is None:
            warnings.append(f"{dataset_id}:missing_in_baseline")
            continue
        if cur is None:
            failures.append(f"{dataset_id}:missing_in_current")
            continue
        dataset = {
            "dataset_id": dataset_id,
            "metric_comparisons": [],
            "runtime_comparable": _runtime_comparable(base.get("runtime_environment"), cur.get("runtime_environment")),
        }
        if not dataset["runtime_comparable"]:
            message = f"{dataset_id}:runtime_changed"
            if require_same_runtime:
                failures.append(message)
            else:
                warnings.append(message)
        for metric in (
            "metadata_query_p95_ms",
            "matrix_slice_p95_ms",
            "anndata_view_p95_ms",
            "spatial_window_p95_ms",
            "spatial_radius_query_p95_ms",
        ):
            comparison = _ratio_comparison(
                dataset_id,
                metric,
                base.get(metric),
                cur.get(metric),
                direction="max",
                threshold=max_latency_regression_ratio,
            )
            dataset["metric_comparisons"].append(comparison)
            if comparison["status"] == "fail":
                failures.append(comparison["reason"])
        for metric in (
            "final_storage_amp",
            "delivery_profile_storage_amp",
            "final_analysis_profile_storage_amp",
            "final_training_profile_storage_amp",
        ):
            comparison = _ratio_comparison(
                dataset_id,
                metric,
                base.get(metric),
                cur.get(metric),
                direction="max",
                threshold=max_storage_regression_ratio,
            )
            dataset["metric_comparisons"].append(comparison)
            if comparison["status"] == "fail":
                failures.append(comparison["reason"])
        comparison = _ratio_comparison(
            dataset_id,
            "training_samples_per_second",
            base.get("training_samples_per_second"),
            cur.get("training_samples_per_second"),
            direction="min",
            threshold=min_throughput_ratio,
        )
        dataset["metric_comparisons"].append(comparison)
        if comparison["status"] == "fail":
            failures.append(comparison["reason"])
        comparisons.append(dataset)
    return {
        "schema_version": "bioframe.delivery_drift.v1",
        "status": "pass" if not failures else "fail",
        "baseline_path": str(baseline_path) if baseline_path is not None else None,
        "current_path": str(current_path) if current_path is not None else None,
        "thresholds": {
            "max_latency_regression_ratio": max_latency_regression_ratio,
            "max_storage_regression_ratio": max_storage_regression_ratio,
            "min_throughput_ratio": min_throughput_ratio,
            "require_same_runtime": require_same_runtime,
        },
        "failures": failures,
        "warnings": warnings,
        "datasets": comparisons,
    }


def _dashboard_rows_by_dataset(dashboard: dict[str, object]) -> dict[str, dict[str, object]]:
    rows = dashboard.get("datasets", [])
    result: dict[str, dict[str, object]] = {}
    if not isinstance(rows, list):
        return result
    for row in rows:
        if not isinstance(row, dict):
            continue
        dataset_id = row.get("dataset_id") or row.get("source_name")
        if dataset_id is not None:
            result[str(dataset_id)] = row
    return result


def _ratio_comparison(
    dataset_id: str,
    metric: str,
    baseline: object,
    current: object,
    *,
    direction: str,
    threshold: float,
) -> dict[str, object]:
    if baseline is None and current is None:
        return {
            "metric": metric,
            "status": "skip",
            "baseline": baseline,
            "current": current,
            "ratio": None,
            "reason": "both_missing",
        }
    if baseline is None or current is None:
        status = "skip"
        return {
            "metric": metric,
            "status": status,
            "baseline": baseline,
            "current": current,
            "ratio": None,
            "reason": "missing_value",
        }
    baseline_value = float(baseline)
    current_value = float(current)
    if baseline_value == 0:
        ratio = None
        status = "pass" if current_value == 0 else "fail"
    else:
        ratio = current_value / baseline_value
        status = "pass"
        if direction == "max" and ratio > threshold:
            status = "fail"
        if direction == "min" and ratio < threshold:
            status = "fail"
    reason = (
        f"{dataset_id}:{metric}:ratio={ratio:.4g}"
        if isinstance(ratio, float)
        else f"{dataset_id}:{metric}:baseline_zero"
    )
    return {
        "metric": metric,
        "status": status,
        "baseline": baseline_value,
        "current": current_value,
        "ratio": ratio,
        "direction": direction,
        "threshold": threshold,
        "reason": reason,
    }


def _runtime_comparable(baseline: object, current: object) -> bool:
    if not isinstance(baseline, dict) or not isinstance(current, dict):
        return baseline == current
    keys = ("python_version", "platform", "cpu_count")
    if any(baseline.get(key) != current.get(key) for key in keys):
        return False
    base_packages = baseline.get("packages")
    current_packages = current.get("packages")
    if not isinstance(base_packages, dict) or not isinstance(current_packages, dict):
        return base_packages == current_packages
    for package in ("anndata", "numpy", "pandas", "pyarrow", "scipy", "zarr"):
        if base_packages.get(package) != current_packages.get(package):
            return False
    return True


def _delivery_drift_markdown(report: dict[str, object]) -> str:
    thresholds = report.get("thresholds", {})
    if not isinstance(thresholds, dict):
        thresholds = {}
    rows = []
    for dataset in report.get("datasets", []):
        if not isinstance(dataset, dict):
            continue
        for comparison in dataset.get("metric_comparisons", []):
            if not isinstance(comparison, dict):
                continue
            rows.append((dataset.get("dataset_id"), comparison))
    lines = [
        "# BioFrame Delivery Drift Audit",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(report.get('status'))} |",
        f"| failures | {_md_value(report.get('failures'))} |",
        f"| warnings | {_md_value(report.get('warnings'))} |",
        f"| baseline | {_md_value(report.get('baseline_path'))} |",
        f"| current | {_md_value(report.get('current_path'))} |",
        "",
        "## Thresholds",
        "",
        "| Field | Value |",
        "|---|---:|",
        f"| max latency regression ratio | {_md_value(thresholds.get('max_latency_regression_ratio'))} |",
        f"| max storage regression ratio | {_md_value(thresholds.get('max_storage_regression_ratio'))} |",
        f"| min throughput ratio | {_md_value(thresholds.get('min_throughput_ratio'))} |",
        "",
        "## Metrics",
        "",
        "| Dataset | Metric | Baseline | Current | Ratio | Status |",
        "|---|---|---:|---:|---:|---|",
    ]
    for dataset_id, comparison in rows:
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(dataset_id),
                    _md_value(comparison.get("metric")),
                    _md_value(comparison.get("baseline")),
                    _md_value(comparison.get("current")),
                    _md_value(comparison.get("ratio")),
                    _md_value(comparison.get("status")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _runtime_environment() -> dict[str, object]:
    packages = {}
    for package in ("anndata", "numpy", "pandas", "pyarrow", "scipy", "zarr"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    return {
        "captured_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "python_version": platform_module.python_version(),
        "python_executable": sys.executable,
        "platform": platform_module.platform(),
        "system": platform_module.system(),
        "release": platform_module.release(),
        "machine": platform_module.machine(),
        "processor": platform_module.processor(),
        "cpu_count": os.cpu_count(),
        "filesystem_encoding": sys.getfilesystemencoding(),
        "packages": packages,
    }


def _build_delivery_dashboard(summary_paths: list[Path]) -> dict[str, object]:
    rows = []
    status_counts: dict[str, int] = {}
    quality_counts: dict[str, int] = {}
    for path in summary_paths:
        summary = json.loads(path.read_text(encoding="utf-8"))
        row = _delivery_dashboard_row(summary, path)
        rows.append(row)
        status = str(row.get("status") or "unknown")
        quality = str(row.get("quality_status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
        quality_counts[quality] = quality_counts.get(quality, 0) + 1
    ready_count = sum(
        1
        for row in rows
        if row.get("status") == "ok"
        and row.get("quality_status") == "pass"
        and not row.get("failed_gates")
    )
    warning_count = sum(1 for row in rows if row.get("skipped_gates") or row.get("training_risk_flags"))
    failure_count = sum(1 for row in rows if row.get("failed_gates") or row.get("status") not in ("ok", None))
    return {
        "schema_version": "bioframe.delivery_dashboard.v1",
        "dataset_count": len(rows),
        "ready_count": ready_count,
        "warning_count": warning_count,
        "failure_count": failure_count,
        "status_counts": status_counts,
        "quality_status_counts": quality_counts,
        "datasets": rows,
    }


def _delivery_dashboard_row(summary: dict[str, object], path: Path) -> dict[str, object]:
    source = summary.get("source", {})
    metrics = summary.get("metrics", {})
    if not isinstance(source, dict):
        source = {}
    if not isinstance(metrics, dict):
        metrics = {}
    source_shape = _shape_list(source)
    source_n_obs = source.get("n_obs")
    source_n_vars = source.get("n_vars")
    if (source_n_obs is None or source_n_vars is None) and source_shape is not None:
        source_n_obs, source_n_vars = source_shape
    return {
        "summary_path": str(path),
        "dataset_id": summary.get("dataset_id"),
        "status": summary.get("status"),
        "delivery_mode": summary.get("delivery_mode"),
        "quality_status": summary.get("quality_status"),
        "source_path": source.get("path"),
        "source_name": source.get("name"),
        "source_shape": source_shape,
        "source_n_obs": source_n_obs,
        "source_n_vars": source_n_vars,
        "source_scale_class": _source_scale_class(source_n_obs),
        "source_provenance_kind": summary.get("source_provenance_kind")
        or _infer_source_provenance_kind(summary.get("dataset_id"), source),
        "source_size_bytes": source.get("size_bytes"),
        "runtime_environment": summary.get("runtime_environment"),
        "final_minimal_storage_amp": metrics.get("final_minimal_storage_amp"),
        "final_analysis_profile_storage_amp": metrics.get("final_analysis_profile_storage_amp"),
        "final_training_profile_storage_amp": metrics.get("final_training_profile_storage_amp"),
        "delivery_profile": summary.get("delivery_profile") or metrics.get("delivery_profile"),
        "delivery_profile_storage_amp": metrics.get("delivery_profile_storage_amp"),
        "final_storage_amp": metrics.get("final_storage_amp"),
        "metadata_query_p95_ms": metrics.get("metadata_query_p95_ms"),
        "matrix_slice_p95_ms": metrics.get("matrix_slice_p95_ms"),
        "anndata_view_p95_ms": metrics.get("anndata_view_p95_ms"),
        "spatial_window_p95_ms": metrics.get("spatial_window_p95_ms"),
        "spatial_radius_query_p95_ms": metrics.get("spatial_radius_query_p95_ms"),
        "training_samples_per_second": metrics.get("training_samples_per_second"),
        "training_span_to_payload_ratio": metrics.get("training_span_to_payload_ratio"),
        "roundtrip_ok": metrics.get("roundtrip_ok"),
        "failed_gates": summary.get("failed_gates") or [],
        "skipped_gates": summary.get("skipped_gates") or [],
        "training_risk_flags": metrics.get("training_risk_flags") or [],
        "training_errors": metrics.get("training_errors") or [],
        "split_leakage_violations": metrics.get("training_split_leakage_violations") or [],
        "manifest_path": summary.get("manifest_path"),
        "root": summary.get("root"),
        "roundtrip_export_path": summary.get("roundtrip_export_path"),
        "error": summary.get("error"),
    }


def _delivery_dashboard_gate(
    dashboard: dict[str, object],
    *,
    require_ready: bool,
    require_no_warnings: bool,
) -> dict[str, object]:
    if not require_ready:
        return {
            "status": "not_requested",
            "require_ready": False,
            "require_no_warnings": bool(require_no_warnings),
            "failures": [],
            "warnings": [],
        }
    rows = dashboard.get("datasets", [])
    if not isinstance(rows, list):
        rows = []
    failures = []
    warnings = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        label = str(row.get("dataset_id") or row.get("source_name") or row.get("summary_path") or "unknown")
        if row.get("status") != "ok":
            failures.append(f"{label}:status={row.get('status')}")
        if row.get("quality_status") != "pass":
            failures.append(f"{label}:quality={row.get('quality_status')}")
        for gate in row.get("failed_gates") or []:
            failures.append(f"{label}:failed_gate={gate}")
        if row.get("error") is not None:
            failures.append(f"{label}:error={row.get('error')}")
        for gate in row.get("skipped_gates") or []:
            warnings.append(f"{label}:skipped_gate={gate}")
        for flag in row.get("training_risk_flags") or []:
            warnings.append(f"{label}:training_risk={flag}")
    status = "fail" if failures or (require_no_warnings and warnings) else "pass"
    return {
        "status": status,
        "require_ready": True,
        "require_no_warnings": bool(require_no_warnings),
        "failures": failures,
        "warnings": warnings,
    }


def _shape_list(source: dict[str, object]) -> list[object] | None:
    shape = source.get("x_shape")
    if isinstance(shape, list) and len(shape) == 2:
        return shape
    n_obs = source.get("n_obs")
    n_vars = source.get("n_vars")
    if n_obs is not None and n_vars is not None:
        return [n_obs, n_vars]
    return None


def _source_scale_class(n_obs: object) -> str | None:
    if n_obs is None:
        return None
    try:
        value = int(n_obs)
    except (TypeError, ValueError):
        return None
    if value >= 1_000_000:
        return "million_scale"
    if value >= 500_000:
        return "large_500k_plus"
    if value >= 100_000:
        return "mid_100k_plus"
    if value >= 10_000:
        return "small_10k_plus"
    return "toy_under_10k"


def _infer_source_provenance_kind(dataset_id: object, source: dict[str, object]) -> str | None:
    dataset_text = str(dataset_id or "").lower()
    if "replicated" in dataset_text:
        return "replicated_physical_stress"
    path_text = str(source.get("path") or "").lower()
    name_text = str(source.get("name") or "").lower()
    if path_text.endswith(".h5ad") or name_text.endswith(".h5ad"):
        return "local_h5ad"
    if path_text:
        return "local_source"
    return None


def _delivery_dashboard_markdown(dashboard: dict[str, object]) -> str:
    rows = dashboard.get("datasets", [])
    if not isinstance(rows, list):
        rows = []
    gate = dashboard.get("gate", {})
    if not isinstance(gate, dict):
        gate = {}
    lines = [
        "# BioFrame Delivery Dashboard",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---:|",
        f"| datasets | {_md_value(dashboard.get('dataset_count'))} |",
        f"| ready | {_md_value(dashboard.get('ready_count'))} |",
        f"| warnings | {_md_value(dashboard.get('warning_count'))} |",
        f"| failures | {_md_value(dashboard.get('failure_count'))} |",
        f"| gate | {_md_value(gate.get('status'))} |",
        "",
        "## Datasets",
        "",
        "| Dataset | Shape | Status | Quality | Metadata p95 ms | Matrix p95 ms | Spatial window p95 ms | Training samples/s | Roundtrip | Final storage amp |",
        "|---|---:|---|---|---:|---:|---:|---:|---|---:|",
    ]
    for row in rows:
        if not isinstance(row, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(row.get("dataset_id") or row.get("source_name")),
                    _md_shape(row.get("source_shape"), None, None),
                    _md_value(row.get("status")),
                    _md_value(row.get("quality_status")),
                    _md_value(row.get("metadata_query_p95_ms")),
                    _md_value(row.get("matrix_slice_p95_ms")),
                    _md_value(row.get("spatial_window_p95_ms")),
                    _md_value(row.get("training_samples_per_second")),
                    _md_value(row.get("roundtrip_ok")),
                    _md_value(row.get("final_storage_amp")),
                ]
            )
            + " |"
        )
    lines.extend(["", "## Release Gate", "", "| Field | Value |", "|---|---|"])
    for key in ("status", "require_ready", "require_no_warnings", "failures", "warnings"):
        lines.append(f"| {key} | {_md_value(gate.get(key))} |")
    lines.extend(["", "## Runtime", "", "| Dataset | Python | Platform | CPU count | Key packages |", "|---|---|---|---:|---|"])
    for row in rows:
        if not isinstance(row, dict):
            continue
        env = row.get("runtime_environment")
        if not isinstance(env, dict):
            env = {}
        packages = env.get("packages")
        package_text = "NA"
        if isinstance(packages, dict):
            package_text = ", ".join(
                f"{name}={packages.get(name) or 'NA'}"
                for name in ("anndata", "numpy", "pandas", "pyarrow", "scipy", "zarr")
            )
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(row.get("dataset_id") or row.get("source_name")),
                    _md_value(env.get("python_version")),
                    _md_value(env.get("platform")),
                    _md_value(env.get("cpu_count")),
                    _md_value(package_text),
                ]
            )
            + " |"
        )
    lines.extend(["", "## Gates", "", "| Dataset | Failed | Skipped | Training risk flags |", "|---|---|---|---|"])
    for row in rows:
        if not isinstance(row, dict):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    _md_value(row.get("dataset_id") or row.get("source_name")),
                    _md_value(row.get("failed_gates")),
                    _md_value(row.get("skipped_gates")),
                    _md_value(row.get("training_risk_flags")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _emit_delivery_summaries(
    report: dict[str, object],
    summary_json: Path | None,
    summary_md: Path | None,
) -> None:
    if summary_json is None and summary_md is None:
        return
    summary = _delivery_summary(report)
    if summary_json is not None:
        summary_json.parent.mkdir(parents=True, exist_ok=True)
        summary_json.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if summary_md is not None:
        summary_md.parent.mkdir(parents=True, exist_ok=True)
        summary_md.write_text(_delivery_summary_markdown(summary), encoding="utf-8")


def _delivery_summary(report: dict[str, object]) -> dict[str, object]:
    discovery = report.get("discovery", {})
    selected: dict[str, object] = {}
    candidate_count = None
    if isinstance(discovery, dict):
        candidate_count = discovery.get("candidate_count", discovery.get("count"))
        raw_selected = discovery.get("selected")
        if isinstance(raw_selected, dict):
            selected = raw_selected
        else:
            records = discovery.get("records")
            if isinstance(records, list) and records and isinstance(records[0], dict):
                selected = records[0]
    quality = report.get("quality_gates", {})
    gates = quality.get("gates", []) if isinstance(quality, dict) else []
    failed_gates = [
        str(gate.get("name"))
        for gate in gates
        if isinstance(gate, dict) and gate.get("status") == "fail"
    ]
    skipped_gates = [
        str(gate.get("name"))
        for gate in gates
        if isinstance(gate, dict) and gate.get("status") == "skip"
    ]
    metrics = report.get("summary", {})
    if not isinstance(metrics, dict):
        metrics = {}
    return {
        "status": report.get("status"),
        "delivery_mode": report.get("delivery_mode"),
        "dataset_id": report.get("dataset_id"),
        "delivery_profile": metrics.get("delivery_profile"),
        "manifest_path": report.get("manifest_path"),
        "root": report.get("root"),
        "roundtrip_export_path": report.get("roundtrip_export_path"),
        "candidate_count": candidate_count,
        "runtime_environment": report.get("runtime_environment"),
        "storage_preflight": report.get("storage_preflight"),
        "source": {
            "path": selected.get("path"),
            "name": selected.get("name"),
            "size_bytes": selected.get("size_bytes"),
            "modified_time_utc": selected.get("modified_time_utc"),
            "n_obs": selected.get("n_obs"),
            "n_vars": selected.get("n_vars"),
            "x_shape": selected.get("x_shape"),
            "raw_x_shape": selected.get("raw_x_shape"),
            "sha256": selected.get("sha256"),
        },
        "quality_status": quality.get("status") if isinstance(quality, dict) else None,
        "failed_gates": failed_gates,
        "skipped_gates": skipped_gates,
        "metrics": {
            "final_minimal_storage_amp": metrics.get("final_minimal_storage_amp"),
            "delivery_profile": metrics.get("delivery_profile"),
            "analysis_enabled": metrics.get("analysis_enabled"),
            "training_enabled": metrics.get("training_enabled"),
            "delivery_profile_storage_amp": metrics.get("delivery_profile_storage_amp"),
            "delivery_profile_storage_bytes": metrics.get("delivery_profile_storage_bytes"),
            "final_analysis_profile_storage_amp": metrics.get("final_analysis_profile_storage_amp"),
            "final_training_profile_storage_amp": metrics.get("final_training_profile_storage_amp"),
            "final_storage_amp": metrics.get("final_storage_amp"),
            "metadata_query_p95_ms": metrics.get("metadata_query_p95_ms"),
            "matrix_slice_p95_ms": metrics.get("matrix_slice_p95_ms"),
            "anndata_view_p95_ms": metrics.get("anndata_view_p95_ms"),
            "spatial_window_p95_ms": metrics.get("spatial_window_p95_ms"),
            "spatial_radius_query_p95_ms": metrics.get("spatial_radius_query_p95_ms"),
            "training_samples_per_second": metrics.get("training_samples_per_second"),
            "training_span_to_payload_ratio": metrics.get("training_span_to_payload_ratio"),
            "roundtrip_ok": metrics.get("roundtrip_ok"),
            "training_errors": metrics.get("training_errors"),
            "training_risk_flags": metrics.get("training_risk_flags"),
            "training_split_leakage_violations": metrics.get("training_split_leakage_violations"),
        },
        "error": report.get("error"),
    }


def _delivery_summary_markdown(summary: dict[str, object]) -> str:
    source = summary.get("source", {})
    metrics = summary.get("metrics", {})
    runtime = summary.get("runtime_environment", {})
    if not isinstance(source, dict):
        source = {}
    if not isinstance(metrics, dict):
        metrics = {}
    if not isinstance(runtime, dict):
        runtime = {}
    packages = runtime.get("packages")
    if isinstance(packages, dict):
        package_text = ", ".join(
            f"{name}={packages.get(name) or 'NA'}"
            for name in ("anndata", "numpy", "pandas", "pyarrow", "scipy", "zarr")
        )
    else:
        package_text = None
    lines = [
        "# BioFrame Delivery Summary",
        "",
        "## Status",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| status | {_md_value(summary.get('status'))} |",
        f"| delivery mode | {_md_value(summary.get('delivery_mode'))} |",
        f"| delivery profile | {_md_value(summary.get('delivery_profile'))} |",
        f"| quality gates | {_md_value(summary.get('quality_status'))} |",
        f"| dataset id | {_md_value(summary.get('dataset_id'))} |",
        f"| candidate count | {_md_value(summary.get('candidate_count'))} |",
        "",
        "## Source",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| path | {_md_value(source.get('path'))} |",
        f"| shape | {_md_shape(source.get('x_shape'), source.get('n_obs'), source.get('n_vars'))} |",
        f"| raw shape | {_md_value(source.get('raw_x_shape'))} |",
        f"| size bytes | {_md_value(source.get('size_bytes'))} |",
        f"| modified UTC | {_md_value(source.get('modified_time_utc'))} |",
        f"| sha256 | {_md_value(source.get('sha256'))} |",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]
    for key in (
        "final_minimal_storage_amp",
        "final_analysis_profile_storage_amp",
        "final_training_profile_storage_amp",
        "delivery_profile_storage_amp",
        "delivery_profile_storage_bytes",
        "final_storage_amp",
        "metadata_query_p95_ms",
        "matrix_slice_p95_ms",
        "anndata_view_p95_ms",
        "spatial_window_p95_ms",
        "spatial_radius_query_p95_ms",
        "training_samples_per_second",
        "training_span_to_payload_ratio",
        "roundtrip_ok",
    ):
        lines.append(f"| {key} | {_md_value(metrics.get(key))} |")
    lines.extend(
        [
            "",
            "## Gates",
            "",
            "| Field | Value |",
            "|---|---|",
            f"| failed gates | {_md_value(summary.get('failed_gates'))} |",
            f"| skipped gates | {_md_value(summary.get('skipped_gates'))} |",
            f"| training errors | {_md_value(metrics.get('training_errors'))} |",
            f"| training risk flags | {_md_value(metrics.get('training_risk_flags'))} |",
            f"| split leakage | {_md_value(metrics.get('training_split_leakage_violations'))} |",
            "",
            "## Runtime",
            "",
            "| Field | Value |",
            "|---|---|",
            f"| captured UTC | {_md_value(runtime.get('captured_at_utc'))} |",
            f"| python | {_md_value(runtime.get('python_version'))} |",
            f"| executable | {_md_value(runtime.get('python_executable'))} |",
            f"| platform | {_md_value(runtime.get('platform'))} |",
            f"| cpu count | {_md_value(runtime.get('cpu_count'))} |",
            f"| packages | {_md_value(package_text)} |",
            "",
            "## Artifacts",
            "",
            "| Field | Value |",
            "|---|---|",
            f"| manifest | {_md_value(summary.get('manifest_path'))} |",
            f"| root | {_md_value(summary.get('root'))} |",
            f"| roundtrip export | {_md_value(summary.get('roundtrip_export_path'))} |",
        ]
    )
    if summary.get("error") is not None:
        lines.extend(["", "## Error", "", str(summary.get("error"))])
    return "\n".join(lines) + "\n"


def _md_shape(shape: object, n_obs: object, n_vars: object) -> str:
    if isinstance(shape, list) and len(shape) == 2:
        return f"{shape[0]} x {shape[1]}"
    if n_obs is not None and n_vars is not None:
        return f"{n_obs} x {n_vars}"
    return "NA"


def _md_value(value: object) -> str:
    if value is None:
        return "NA"
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, list):
        if not value:
            return "none"
        return ", ".join(str(item) for item in value)
    return str(value).replace("|", "\\|")


def _emit_json_report(report: dict[str, object], output_json: Path | None) -> None:
    text = json.dumps(report, indent=2, sort_keys=True)
    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(text + "\n", encoding="utf-8")
    print(text)


def _step(steps: dict[str, object], name: str) -> dict[str, object]:
    value = steps.get(name, {})
    return value if isinstance(value, dict) else {}


def _nested(data: dict[str, object], key: str, subkey: str) -> object | None:
    value = data.get(key)
    if not isinstance(value, dict):
        return None
    return value.get(subkey)


def _profile_storage_amp(storage: dict[str, object], profile: str) -> float | None:
    by_profile = storage.get("by_profile")
    if not isinstance(by_profile, dict):
        return None
    value = by_profile.get(profile)
    if not isinstance(value, dict):
        return None
    return _number(value.get("storage_amplification"))


def _profile_storage_bytes(storage: dict[str, object], profile: str) -> int | None:
    by_profile = storage.get("by_profile")
    if not isinstance(by_profile, dict):
        return None
    value = by_profile.get(profile)
    if not isinstance(value, dict):
        return None
    bytes_value = value.get("local_layout_total_size_bytes")
    if isinstance(bytes_value, bool):
        return None
    if isinstance(bytes_value, int):
        return bytes_value
    if isinstance(bytes_value, float):
        return int(bytes_value)
    return None


def _delivery_profile_storage_bytes(storage: dict[str, object], profile: str) -> int | None:
    if profile == "full":
        total = storage.get("local_layout_total_size_bytes")
        if isinstance(total, bool):
            return None
        if isinstance(total, int):
            return total
        if isinstance(total, float):
            return int(total)
        return None
    required = ["minimal"] if profile == "minimal" else ["minimal", profile]
    values = [_profile_storage_bytes(storage, item) for item in required]
    if any(value is None for value in values):
        return None
    return sum(int(value) for value in values if value is not None)


def _delivery_profile_storage_amp(storage: dict[str, object], profile: str) -> float | None:
    if profile == "full":
        return _number(storage.get("storage_amplification"))
    bytes_value = _delivery_profile_storage_bytes(storage, profile)
    source_total = storage.get("source_total_size_bytes")
    if bytes_value is None or not isinstance(source_total, (int, float)) or source_total <= 0:
        return None
    return float(bytes_value) / float(source_total)


def _number(value: object | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: object | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _seconds_to_ms(value: object | None) -> float | None:
    number = _number(value)
    return None if number is None else number * 1000.0


def _storage_report(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_manifest(data)
    result = storage_amplification_report(data, root=path.parent)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _generate_synthetic_h5ad(args: argparse.Namespace) -> int:
    try:
        result = generate_synthetic_h5ad(
            args.path,
            n_obs=args.n_obs,
            n_vars=args.n_vars,
            density=args.density,
            n_batches=args.n_batches,
            n_cell_types=args.n_cell_types,
            seed=args.seed,
        )
    except Exception as exc:
        print(f"synthetic generation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_init(args: argparse.Namespace) -> int:
    try:
        result = init_datasetops(args.root)
    except Exception as exc:
        print(f"datasetops init failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_build_catalog(args: argparse.Namespace) -> int:
    try:
        result = build_source_catalog(list(args.inputs), args.output)
    except Exception as exc:
        print(f"datasetops catalog build failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_build_layered_catalog(args: argparse.Namespace) -> int:
    try:
        result = build_layered_catalog(
            collections_path=args.collections,
            datasets_path=args.datasets,
            samples_path=args.samples,
            assets_path=args.assets,
            output=args.output,
        )
    except Exception as exc:
        print(f"datasetops layered catalog build failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_layered_to_sources(args: argparse.Namespace) -> int:
    try:
        result = layered_catalog_to_source_catalog(args.layered_catalog, args.output)
    except Exception as exc:
        print(f"datasetops layered catalog projection failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_merge_layered_catalogs(args: argparse.Namespace) -> int:
    try:
        result = merge_layered_catalogs(list(args.inputs), args.output, review_dir=args.review_dir)
    except Exception as exc:
        print(f"datasetops layered catalog merge failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status in {"ok", "review_required"} else 1


def _datasetops_assemble_monthly(args: argparse.Namespace) -> int:
    try:
        result = assemble_monthly_layered_catalog(
            args.root,
            month=args.month,
            layered_catalogs=list(args.layered_catalog),
        )
    except Exception as exc:
        print(f"datasetops monthly assembly failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status in {"ready", "review_required"} else 1


def _datasetops_build_release_candidate(args: argparse.Namespace) -> int:
    try:
        result = build_release_candidate(args.root, month=args.month, version=args.version)
    except Exception as exc:
        print(f"datasetops release candidate build failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status in {"ready", "review_required"} else 1


def _datasetops_materialize_monthly(args: argparse.Namespace) -> int:
    try:
        result = materialize_monthly_assembly(
            args.root,
            month=args.month,
            max_download_bytes=args.max_download_bytes,
        )
    except Exception as exc:
        print(f"datasetops monthly materialization failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status in {"ok", "review_required"} else 1


def _datasetops_resolve_review(args: argparse.Namespace) -> int:
    try:
        result = resolve_monthly_review(
            args.root,
            month=args.month,
            allow_reason=list(args.allow_reason),
            reviewer=args.reviewer,
            notes=args.notes,
        )
    except Exception as exc:
        print(f"datasetops review resolution failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status in {"ready", "review_required"} else 1


def _datasetops_promote_release_candidate(args: argparse.Namespace) -> int:
    try:
        result = promote_release_candidate(args.root, version=args.version)
    except Exception as exc:
        print(f"datasetops release candidate promotion failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "released" else 1


def _datasetops_validate_layered_catalog(args: argparse.Namespace) -> int:
    try:
        result = validate_layered_catalog_file(args.layered_catalog)
    except Exception as exc:
        print(f"datasetops layered catalog validation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "ok" else 1


def _datasetops_watch_htan(args: argparse.Namespace) -> int:
    try:
        result = watch_htan_offline(
            args.output_dir,
            biospecimens_path=args.biospecimens,
            portal_bundle_path=args.portal_bundle,
            component_index_path=args.component_index,
            file_manifest_paths=args.file_manifest,
            metadata_dirs=args.metadata_dir,
            atlas_id=args.atlas_id,
            atlas_name=args.atlas_name,
        )
    except Exception as exc:
        print(f"datasetops HTAN watcher failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_watch_geo(args: argparse.Namespace) -> int:
    try:
        result = watch_geo_offline(args.output_dir, manifest_paths=args.manifest)
    except Exception as exc:
        print(f"datasetops GEO watcher failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_export_geo_series_manifest(args: argparse.Namespace) -> int:
    try:
        result = export_geo_series_manifest(
            args.output,
            accessions=_geo_export_accessions(args.accession, args.accession_manifest),
            geo_text_url_template=args.geo_text_url_template,
        )
    except Exception as exc:
        print(f"datasetops GEO export failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _geo_export_accessions(accessions: list[str], manifests: list[Path]) -> list[str]:
    values = [str(accession).strip() for accession in accessions if str(accession).strip()]
    for manifest in manifests:
        delimiter = "\t" if manifest.suffix.lower() in {".tsv", ".tab"} else ","
        with manifest.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=delimiter)
            for row in reader:
                for key in ("series_accession", "accession", "GSE", "gse"):
                    value = str(row.get(key) or "").strip()
                    if value:
                        values.append(value)
                        break
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        normalized = value.upper()
        if normalized not in seen:
            seen.add(normalized)
            unique.append(normalized)
    return unique


def _datasetops_search_geo_series_manifest(args: argparse.Namespace) -> int:
    try:
        result = export_geo_search_manifest(
            args.output,
            query=args.query,
            limit=args.limit,
            esearch_url=args.esearch_url,
            esummary_url=args.esummary_url,
            email=args.email,
            api_key=args.api_key,
        )
    except Exception as exc:
        print(f"datasetops GEO search failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _datasetops_watch_cellxgene(args: argparse.Namespace) -> int:
    try:
        result = watch_cellxgene_offline(args.output_dir, manifest_paths=args.manifest)
    except Exception as exc:
        print(f"datasetops CELLxGENE watcher failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_export_cellxgene_discover_manifest(args: argparse.Namespace) -> int:
    try:
        result = export_cellxgene_discover_api_manifest(
            args.output,
            api_url=args.api_url,
            collection_ids=args.collection_id,
            limit_collections=args.limit_collections,
            limit_datasets=args.limit_datasets,
            max_asset_bytes=args.max_asset_bytes,
            redistributable=args.redistributable,
            license_id=args.license,
        )
    except Exception as exc:
        print(f"datasetops CELLxGENE Discover export failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _datasetops_export_zenodo_records_manifest(args: argparse.Namespace) -> int:
    try:
        result = export_zenodo_records_manifest(
            args.output,
            record_ids=args.record_id,
            api_url_template=args.api_url_template,
            include_file_patterns=args.include_file_pattern,
            max_asset_bytes=args.max_asset_bytes,
        )
    except Exception as exc:
        print(f"datasetops Zenodo export failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _datasetops_search_zenodo_records_manifest(args: argparse.Namespace) -> int:
    try:
        result = export_zenodo_search_manifest(
            args.output,
            query=args.query,
            search_url=args.search_url,
            size=args.size,
            sort=args.sort,
            include_file_patterns=args.include_file_pattern,
            max_asset_bytes=args.max_asset_bytes,
            require_redistributable=not args.allow_non_redistributable,
            require_complete_asset_metadata=not args.allow_incomplete_asset_metadata,
        )
    except Exception as exc:
        print(f"datasetops Zenodo search failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _datasetops_watch_curated_assets(args: argparse.Namespace) -> int:
    try:
        result = watch_curated_assets_offline(
            args.output_dir,
            manifest_paths=args.manifest,
            default_collection_id=args.default_collection_id,
            default_collection_title=args.default_collection_title,
        )
    except Exception as exc:
        print(f"datasetops curated asset watcher failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_audit_curated_assets(args: argparse.Namespace) -> int:
    try:
        result = audit_curated_asset_manifests(
            list(args.manifest),
            report_path=args.report,
            require_materializable=not args.allow_empty_materializable,
        )
    except Exception as exc:
        print(f"datasetops curated asset audit failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "ok" else 1


def _datasetops_triage_curated_assets(args: argparse.Namespace) -> int:
    try:
        result = triage_curated_asset_manifests(
            args.manifest,
            report_path=args.report,
            max_recommended_bytes=args.max_recommended_bytes,
            top_n=args.top_n,
        )
    except Exception as exc:
        print(f"datasetops curated asset triage failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_enrich_curated_assets(args: argparse.Namespace) -> int:
    try:
        result = enrich_curated_asset_manifest(
            args.input,
            args.output,
            overwrite=args.overwrite,
            download_sources=args.download_sources,
            download_dir=args.download_dir,
            max_download_bytes=args.max_download_bytes,
        )
    except Exception as exc:
        print(f"datasetops curated asset enrichment failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "ok" else 1


def _datasetops_run_curated_assets_monthly_release(args: argparse.Namespace) -> int:
    try:
        result = run_curated_assets_monthly_release(
            args.root,
            month=args.month,
            manifest_paths=list(args.manifest),
            watcher_output_dir=args.watcher_output_dir,
            additional_layered_catalogs=list(args.layered_catalog),
            version=args.version,
            allow_review_reason=list(args.allow_review_reason),
            reviewer=args.reviewer,
            notes=args.notes,
            max_download_bytes=args.max_download_bytes,
            min_materialized=args.min_materialized,
            min_spatial_materialized=args.min_spatial_materialized,
            min_single_cell_records=args.min_single_cell_records,
            min_spatial_records=args.min_spatial_records,
            require_recipe=args.require_recipe,
        )
    except Exception as exc:
        print(f"datasetops curated asset monthly release failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "released" else 1


def _datasetops_run_curated_assets_config(args: argparse.Namespace) -> int:
    try:
        result = run_curated_assets_monthly_release_config(args.config)
    except Exception as exc:
        print(f"datasetops curated asset config run failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "released" else 1


def _datasetops_discover(args: argparse.Namespace) -> int:
    try:
        result = discover_sources(args.root, args.source_catalog, month=args.month)
    except Exception as exc:
        print(f"datasetops discover failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_triage(args: argparse.Namespace) -> int:
    try:
        result = triage_candidates(args.root, month=args.month)
    except Exception as exc:
        print(f"datasetops triage failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_ingest(args: argparse.Namespace) -> int:
    try:
        result = ingest_month(args.root, month=args.month, max_download_bytes=args.max_download_bytes)
    except Exception as exc:
        print(f"datasetops ingest failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_convert(args: argparse.Namespace) -> int:
    try:
        result = convert_month(args.root, month=args.month)
    except Exception as exc:
        print(f"datasetops convert failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_validate(args: argparse.Namespace) -> int:
    try:
        result = validate_month(args.root, month=args.month)
    except Exception as exc:
        print(f"datasetops validate failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_review(args: argparse.Namespace) -> int:
    try:
        result = write_review_queue(args.root, month=args.month)
    except Exception as exc:
        print(f"datasetops review failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_release(args: argparse.Namespace) -> int:
    try:
        result = release_month(args.root, month=args.month, version=args.version)
    except Exception as exc:
        print(f"datasetops release failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_diff(args: argparse.Namespace) -> int:
    try:
        result = diff_release(args.root, version=args.version)
    except Exception as exc:
        print(f"datasetops diff failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _datasetops_audit_release(args: argparse.Namespace) -> int:
    try:
        result = audit_release(
            args.root,
            version=args.version,
            min_materialized=args.min_materialized,
            min_spatial_materialized=args.min_spatial_materialized,
            min_single_cell_records=args.min_single_cell_records,
            min_spatial_records=args.min_spatial_records,
            require_recipe=args.require_recipe,
            require_license_evidence=not args.no_license_evidence,
            require_checksums=not args.no_checksums,
        )
    except Exception as exc:
        print(f"datasetops release audit failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "ok" else 1


def _datasetops_update_release_index(args: argparse.Namespace) -> int:
    try:
        result = update_release_index(args.root)
    except Exception as exc:
        print(f"datasetops release index update failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "ok" else 1


def _datasetops_verify_release_bundle(args: argparse.Namespace) -> int:
    try:
        result = verify_release_bundle(args.root, version=args.version)
    except Exception as exc:
        print(f"datasetops release bundle verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "ok" else 1


def _datasetops_run_layered_monthly_release(args: argparse.Namespace) -> int:
    try:
        result = run_layered_monthly_release(
            args.root,
            month=args.month,
            layered_catalogs=list(args.layered_catalog),
            version=args.version,
            allow_review_reason=list(args.allow_review_reason),
            reviewer=args.reviewer,
            notes=args.notes,
            max_download_bytes=args.max_download_bytes,
            min_materialized=args.min_materialized,
            min_spatial_materialized=args.min_spatial_materialized,
            require_recipe=args.require_recipe,
        )
    except Exception as exc:
        print(f"datasetops layered monthly release run failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.status == "released" else 1


def _datasetops_run_monthly(args: argparse.Namespace) -> int:
    try:
        result = run_monthly(
            args.root,
            args.source_catalog,
            month=args.month,
            version=args.version,
        )
    except Exception as exc:
        print(f"datasetops monthly run failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
