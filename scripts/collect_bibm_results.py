#!/usr/bin/env python3
"""Collect BIBM 2026 experiment artifacts into one JSON/Markdown summary."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


DEFAULT_ARTIFACTS = {
    "e1_coverage_audit": "/private/tmp/bioframe_bibm2026_experiment_audit.json",
    "e2_bioframe_spatial_query": "/private/tmp/bioframe_xenium_kidney_e2_spatial_query_benchmark_router3.json",
    "e2_spatialdata_full": "/Volumes/little bean/bioframe_bibm2026_results/spatialdata_xenium_full.json",
    "e3_bioframe_online_815k": "/private/tmp/bioframe_bibm2026_results/e3_cellxgene_815k_online_smoke.json",
    "e3_unified_online_815k": "/private/tmp/bioframe_bibm2026_results/e3_unified_815k_online.json",
    "e3_plain_stack_815k": "/private/tmp/bioframe_bibm2026_results/e3_plain_stack_815k_smoke.json",
    "e3_tiledbsoma_full_815k": "/Volumes/bioframe_scratch/results/soma_cellxgene_815k_full.json",
    "e4_training_shards_815k": "/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_benchmark.json",
    "e4_training_audit_815k": "/Volumes/bioframe_scratch/results/e4_cellxgene_815k_training_audit.json",
    "e4_training_baselines_smoke": "/private/tmp/bioframe_bibm2026_results/e4_training_baselines_smoke.json",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", action="append", default=[], help="name=path override or extra artifact")
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args(argv)

    artifacts = dict(DEFAULT_ARTIFACTS)
    for item in args.artifact:
        if "=" not in item:
            raise SystemExit(f"--artifact must be name=path, got: {item}")
        name, path = item.split("=", 1)
        artifacts[name] = path

    result = collect(artifacts)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md) if args.output_md else None}, indent=2))
    return 0


def collect(artifacts: dict[str, str]) -> dict[str, Any]:
    loaded: dict[str, dict[str, Any]] = {}
    for name, path_text in artifacts.items():
        path = Path(path_text)
        if not path.exists():
            loaded[name] = {"status": "missing", "path": str(path)}
            continue
        try:
            loaded[name] = {"status": "available", "path": str(path), "data": json.loads(path.read_text(encoding="utf-8"))}
        except Exception as exc:
            loaded[name] = {"status": "error", "path": str(path), "error": f"{type(exc).__name__}: {exc}"}
    return {
        "status": "complete",
        "artifacts": {name: {key: value for key, value in record.items() if key != "data"} for name, record in loaded.items()},
        "tables": {
            "e2_spatial": _e2_table(loaded),
            "e3_online": _e3_table(loaded),
            "e4_training": _e4_table(loaded),
        },
    }


def _e2_table(loaded: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    bioframe = _data(loaded, "e2_bioframe_spatial_query")
    if bioframe:
        methods = bioframe.get("methods", {})
        for method_name, method in methods.items():
            for query_name, query in method.get("queries", {}).items():
                lat = query.get("latency_seconds", {})
                rows.append(
                    {
                        "experiment": "E2",
                        "method": method_name,
                        "query": query_name,
                        "p50_ms": _ms(lat.get("p50")),
                        "p95_ms": _ms(lat.get("p95")),
                        "status": method.get("status", "available"),
                    }
                )
    spatialdata = _data(loaded, "e2_spatialdata_full")
    if spatialdata:
        for query_name, query in spatialdata.get("queries", {}).items():
            lat = query.get("latency_seconds", {})
            rows.append(
                {
                    "experiment": "E2",
                    "method": "spatialdata_zarr_full",
                    "query": query_name,
                    "p50_ms": _ms(lat.get("p50")),
                    "p95_ms": _ms(lat.get("p95")),
                    "status": spatialdata.get("status"),
                }
            )
    return rows


def _e3_table(loaded: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    unified = _data(loaded, "e3_unified_online_815k")
    if unified:
        for method_name, method in unified.get("methods", {}).items():
            for workload_name, workload in method.get("workloads", {}).items():
                lat = workload.get("latency_seconds", {})
                rows.append(
                    {
                        "experiment": "E3",
                        "method": method_name,
                        "query": workload_name,
                        "p50_ms": _ms(lat.get("p50")),
                        "p95_ms": _ms(lat.get("p95")),
                        "status": method.get("status"),
                        "count": workload.get("count", {}).get("median"),
                        "scope": "unified_815k",
                    }
                )
        return rows
    for name in ("e3_bioframe_online_815k", "e3_plain_stack_815k"):
        data = _data(loaded, name)
        if not data:
            continue
        if name == "e3_bioframe_online_815k":
            rows.extend(_bioframe_online_rows(data))
            continue
        rows.extend(_flatten_query_artifact("E3", name, data))
    soma = _data(loaded, "e3_tiledbsoma_full_815k")
    if soma:
        for query_name, query in soma.get("queries", {}).items():
            lat = query.get("latency_seconds", {})
            rows.append(
                {
                    "experiment": "E3",
                    "method": "tiledbsoma_full_815k",
                    "query": query_name,
                    "p50_ms": _ms(lat.get("p50")),
                    "p95_ms": _ms(lat.get("p95")),
                    "status": soma.get("status"),
                    "size_bytes": soma.get("soma_size_bytes"),
                    "write_seconds": soma.get("write_seconds"),
                }
            )
    return rows


def _e4_table(loaded: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    bench = _data(loaded, "e4_training_shards_815k")
    if bench:
        lat = bench.get("batch_latency_seconds", {})
        rows.append(
            {
                "experiment": "E4",
                "method": "bioframe_training_shards_815k",
                "samples_per_second": bench.get("samples_per_second"),
                "batch_p50_ms": _ms(lat.get("p50")),
                "batch_p95_ms": _ms(lat.get("p95")),
                "span_to_payload_ratio": bench.get("span_to_payload_ratio"),
                "errors": len(bench.get("errors", [])),
            }
        )
    audit = _data(loaded, "e4_training_audit_815k")
    if audit:
        split = audit.get("split_audit", {})
        rows.append(
            {
                "experiment": "E4",
                "method": "bioframe_split_audit_815k",
                "n_shards": audit.get("n_shards"),
                "n_samples": audit.get("n_samples"),
                "leakage_violations": split.get("leakage_violations"),
                "risk_flags": ", ".join(audit.get("risk_flags", [])),
            }
        )
    baselines = _data(loaded, "e4_training_baselines_smoke")
    if baselines:
        for name, method in baselines.get("methods", {}).items():
            lat = method.get("batch_latency_seconds", {})
            rows.append(
                {
                    "experiment": "E4",
                    "method": name,
                    "samples_per_second": method.get("samples_per_second"),
                    "batch_p50_ms": _ms(lat.get("p50")),
                    "batch_p95_ms": _ms(lat.get("p95")),
                    "span_to_payload_ratio": method.get("span_to_payload_ratio"),
                    "scope": "smoke",
                }
            )
    return rows


def _flatten_query_artifact(experiment: str, method: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for section in ("queries", "workloads", "methods"):
        value = data.get(section)
        if not isinstance(value, dict):
            continue
        for query_name, query in value.items():
            if not isinstance(query, dict):
                continue
            lat = query.get("latency_seconds") or query.get("latency") or {}
            rows.append(
                {
                    "experiment": experiment,
                    "method": method,
                    "query": query_name,
                    "p50_ms": _ms(lat.get("p50") if isinstance(lat, dict) else None),
                    "p95_ms": _ms(lat.get("p95") if isinstance(lat, dict) else None),
                    "status": query.get("status", data.get("status")),
                }
            )
    return rows


def _bioframe_online_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    online = data.get("steps", {}).get("online_query", {})
    if not isinstance(online, dict):
        return []
    rows: list[dict[str, Any]] = []
    for query_name, key in (
        ("open_dataset", "dataset_open_seconds"),
        ("metadata_query", "metadata_query_seconds"),
        ("matrix_slice", "matrix_slice_seconds"),
        ("embedding_read", "embedding_read_seconds"),
        ("anndata_view", "anndata_view_seconds"),
    ):
        lat = online.get(key)
        if not isinstance(lat, dict):
            continue
        rows.append(
            {
                "experiment": "E3",
                "method": "bioframe_online_815k",
                "query": query_name,
                "p50_ms": _ms(lat.get("p50")),
                "p95_ms": _ms(lat.get("p95")),
                "status": data.get("status"),
                "selected_cells": online.get("selected_cells"),
                "selected_features": online.get("selected_features"),
            }
        )
    return rows


def render_markdown(result: dict[str, Any]) -> str:
    lines = ["# BIBM 2026 Result Collection", ""]
    lines.extend(["## Artifacts", "", "| name | status | path |", "|---|---|---|"])
    for name, record in result["artifacts"].items():
        lines.append(f"| `{name}` | {record.get('status')} | `{record.get('path')}` |")
    for table_name, rows in result["tables"].items():
        lines.extend(["", f"## {table_name}", ""])
        if not rows:
            lines.append("_No rows._")
            continue
        columns = list(dict.fromkeys(key for row in rows for key in row.keys()))
        lines.append("| " + " | ".join(columns) + " |")
        lines.append("|" + "|".join("---" for _ in columns) + "|")
        for row in rows:
            lines.append("| " + " | ".join(_cell(row.get(column)) for column in columns) + " |")
    return "\n".join(lines) + "\n"


def _data(loaded: dict[str, dict[str, Any]], name: str) -> dict[str, Any] | None:
    record = loaded.get(name, {})
    if record.get("status") != "available":
        return None
    data = record.get("data")
    return data if isinstance(data, dict) else None


def _ms(value: Any) -> float | None:
    return None if value is None else float(value) * 1000.0


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value).replace("\n", " ")


if __name__ == "__main__":
    raise SystemExit(main())
