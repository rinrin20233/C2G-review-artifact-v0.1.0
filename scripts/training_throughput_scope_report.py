#!/usr/bin/env python3
"""Document what the training-throughput benchmark includes and excludes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmark_json", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args(argv)

    benchmark = json.loads(args.benchmark_json.read_text(encoding="utf-8"))
    result = {
        "status": "complete",
        "benchmark_json": str(args.benchmark_json),
        "reported_metric_name": "shard_read_and_ragged_batch_assembly_samples_per_second",
        "samples_per_second": benchmark.get("samples_per_second"),
        "batch_latency_seconds": benchmark.get("batch_latency_seconds"),
        "included_steps": [
            "multiprocessing worker scheduling",
            "memory-mapped shard file open/cache",
            "ragged sparse-token offset lookup",
            "bounded span read from gene_ids and values arrays",
            "ragged batch assembly pressure",
        ],
        "excluded_steps": [
            "PyTorch pinned-memory allocation",
            "GPU host-to-device transfer",
            "model forward/backward pass",
            "optimizer step",
            "token masking/augmentation beyond shard sampling",
            "distributed training communication",
        ],
        "recommended_paper_phrase": (
            "BioFrame reaches X samples/s for shard read and ragged sparse-token "
            "batch assembly; this is a data-loader substrate benchmark, not an "
            "end-to-end model training throughput measurement."
        ),
        "notes": benchmark.get("notes", []),
    }
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md) if args.output_md else None}, indent=2))
    return 0


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Training Throughput Scope Report",
        "",
        f"- benchmark: `{result['benchmark_json']}`",
        f"- metric: `{result['reported_metric_name']}`",
        f"- samples/s: {result['samples_per_second']}",
        "",
        "## Included Steps",
        "",
    ]
    lines.extend(f"- {item}" for item in result["included_steps"])
    lines.extend(["", "## Excluded Steps", ""])
    lines.extend(f"- {item}" for item in result["excluded_steps"])
    lines.extend(["", "## Paper Phrase", "", result["recommended_paper_phrase"], ""])
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
