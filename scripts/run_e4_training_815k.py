#!/usr/bin/env python3
"""Run E4 BioFrame training shard benchmark on the CELLxGENE 815k artifact."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter
from typing import Any

from bioframe.manifest import validate_manifest
from bioframe.training_shards import audit_training_shards, benchmark_training_shards, write_rna_training_shards


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis_manifest", type=Path)
    parser.add_argument("output_shards", type=Path)
    parser.add_argument("--metadata-columns", default="donor_id,sample_id,cell_type,disease")
    parser.add_argument("--split-columns", default="donor_id")
    parser.add_argument("--val-fraction", type=float, default=0.1)
    parser.add_argument("--test-fraction", type=float, default=0.0)
    parser.add_argument("--split-seed", type=int, default=1)
    parser.add_argument("--shard-size", type=int, default=8192)
    parser.add_argument("--length-binning", action="store_true")
    parser.add_argument("--num-workers", type=int, default=8)
    parser.add_argument("--batches-per-worker", type=int, default=200)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--shuffle-window-shards", type=int, default=4)
    parser.add_argument("--sampling-mode", choices=["span", "random"], default="span")
    parser.add_argument("--local-window-size", type=int, default=256)
    parser.add_argument("--target-samples-per-second", type=float, default=50_000.0)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args(argv)

    result = run(args)
    prefix = args.output_prefix
    prefix.parent.mkdir(parents=True, exist_ok=True)
    paths = {
        "write": prefix.with_name(prefix.name + "_write.json"),
        "audit": prefix.with_name(prefix.name + "_audit.json"),
        "benchmark": prefix.with_name(prefix.name + "_benchmark.json"),
        "summary": prefix.with_name(prefix.name + "_summary.json"),
        "markdown": prefix.with_name(prefix.name + "_summary.md"),
    }
    paths["write"].write_text(json.dumps(result["write"], indent=2, sort_keys=True) + "\n", encoding="utf-8")
    paths["audit"].write_text(json.dumps(result["audit"], indent=2, sort_keys=True) + "\n", encoding="utf-8")
    paths["benchmark"].write_text(json.dumps(result["benchmark"], indent=2, sort_keys=True) + "\n", encoding="utf-8")
    paths["summary"].write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    paths["markdown"].write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({name: str(path) for name, path in paths.items()}, indent=2, sort_keys=True))
    return 0 if not result["benchmark"].get("errors") else 1


def run(args: argparse.Namespace) -> dict[str, Any]:
    manifest = json.loads(args.analysis_manifest.read_text(encoding="utf-8"))
    validate_manifest(manifest)
    metadata_columns = _split_csv(args.metadata_columns)
    split_columns = _split_csv(args.split_columns)

    started = perf_counter()
    write_result = write_rna_training_shards(
        manifest,
        analysis_root=args.analysis_manifest.parent,
        output_dir=args.output_shards,
        shard_size=args.shard_size,
        length_binning=args.length_binning,
        metadata_columns=metadata_columns,
        split_columns=split_columns,
        val_fraction=args.val_fraction,
        test_fraction=args.test_fraction,
        split_seed=args.split_seed,
    )
    write_seconds = perf_counter() - started
    audit = audit_training_shards(write_result.manifest_path)
    benchmark = benchmark_training_shards(
        write_result.manifest_path,
        num_workers=args.num_workers,
        batches_per_worker=args.batches_per_worker,
        batch_size=args.batch_size,
        shuffle_window_shards=args.shuffle_window_shards,
        sampling_mode=args.sampling_mode,
        local_window_size=args.local_window_size,
        target_samples_per_second=args.target_samples_per_second,
    )
    write = write_result.to_dict()
    write["write_seconds"] = write_seconds
    write["shard_size_bytes"] = _path_size(args.output_shards)
    return {
        "status": "complete",
        "analysis_manifest": str(args.analysis_manifest),
        "output_shards": str(args.output_shards),
        "parameters": {
            "metadata_columns": list(metadata_columns),
            "split_columns": list(split_columns),
            "val_fraction": args.val_fraction,
            "test_fraction": args.test_fraction,
            "split_seed": args.split_seed,
            "shard_size": args.shard_size,
            "length_binning": bool(args.length_binning),
            "num_workers": args.num_workers,
            "batches_per_worker": args.batches_per_worker,
            "batch_size": args.batch_size,
            "shuffle_window_shards": args.shuffle_window_shards,
            "sampling_mode": args.sampling_mode,
            "local_window_size": args.local_window_size,
        },
        "write": write,
        "audit": audit,
        "benchmark": benchmark,
    }


def render_markdown(result: dict[str, Any]) -> str:
    write = result["write"]
    audit = result["audit"]
    benchmark = result["benchmark"]
    split = audit.get("split_audit", {})
    lat = benchmark.get("batch_latency_seconds", {})
    return "\n".join(
        [
            "# E4 CELLxGENE 815k Training Shards",
            "",
            f"- status: `{result['status']}`",
            f"- source: `{result['analysis_manifest']}`",
            f"- shards: `{result['output_shards']}`",
            f"- samples: {write.get('n_samples')}",
            f"- features: {write.get('n_features')}",
            f"- shards: {write.get('n_shards')}",
            f"- nnz: {write.get('nnz')}",
            f"- write seconds: {_fmt(write.get('write_seconds'))}",
            f"- shard size bytes: {write.get('shard_size_bytes')}",
            f"- samples/s: {_fmt(benchmark.get('samples_per_second'))}",
            f"- batch p50 ms: {_fmt_ms(lat.get('p50'))}",
            f"- batch p95 ms: {_fmt_ms(lat.get('p95'))}",
            f"- span/payload ratio: {_fmt(benchmark.get('span_to_payload_ratio'))}",
            f"- split leakage violations: {split.get('leakage_violations')}",
            f"- audit risk flags: {', '.join(audit.get('risk_flags', [])) if audit.get('risk_flags') else 'none'}",
            f"- benchmark errors: {len(benchmark.get('errors', []))}",
            "",
        ]
    )


def _split_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _path_size(path: Path) -> int:
    return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())


def _fmt(value: Any) -> str:
    return "" if value is None else f"{float(value):.3f}"


def _fmt_ms(value: Any) -> str:
    return "" if value is None else f"{float(value) * 1000:.3f}"


if __name__ == "__main__":
    raise SystemExit(main())
