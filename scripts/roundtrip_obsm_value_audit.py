#!/usr/bin/env python3
"""Audit full-value round-trip fidelity for AnnData obsm arrays."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import h5py
import numpy as np


def compare_obsm(source_h5ad: Path, exported_h5ad: Path, output_json: Path, output_md: Path) -> dict:
    started = time.perf_counter()
    result: dict = {
        "source_h5ad": str(source_h5ad),
        "exported_h5ad": str(exported_h5ad),
        "status": "complete",
        "scope": "full value comparison for all obsm arrays present in source and export",
        "checks": {},
    }

    passed = True
    total_values = 0
    compared: list[str] = []
    with h5py.File(source_h5ad, "r") as source, h5py.File(exported_h5ad, "r") as exported:
        source_obsm = source["obsm"]
        exported_obsm = exported["obsm"]
        result["source_keys"] = sorted(source_obsm.keys())
        result["exported_keys"] = sorted(exported_obsm.keys())
        keys = sorted(set(source_obsm.keys()) | set(exported_obsm.keys()))

        for key in keys:
            check: dict = {
                "present_source": key in source_obsm,
                "present_exported": key in exported_obsm,
            }
            if not check["present_source"] or not check["present_exported"]:
                check["pass"] = False
                result["checks"][key] = check
                passed = False
                continue

            left = source_obsm[key]
            right = exported_obsm[key]
            check.update(
                {
                    "shape_source": list(left.shape),
                    "shape_exported": list(right.shape),
                    "dtype_source": str(left.dtype),
                    "dtype_exported": str(right.dtype),
                }
            )
            if left.shape != right.shape:
                check["pass"] = False
                result["checks"][key] = check
                passed = False
                continue

            max_abs_error = 0.0
            mismatched_values = 0
            values_compared = 0
            chunk_rows = 8192
            for start in range(0, left.shape[0], chunk_rows):
                left_chunk = left[start : start + chunk_rows]
                right_chunk = right[start : start + chunk_rows]
                diff = np.abs(left_chunk - right_chunk)
                if diff.size:
                    max_abs_error = max(max_abs_error, float(diff.max()))
                mismatched_values += int(np.count_nonzero(left_chunk != right_chunk))
                values_compared += int(left_chunk.size)

            check.update(
                {
                    "values_compared": values_compared,
                    "max_abs_error": max_abs_error,
                    "mismatched_values": mismatched_values,
                    "pass": mismatched_values == 0 and max_abs_error == 0.0,
                }
            )
            if not check["pass"]:
                passed = False
            compared.append(key)
            total_values += values_compared
            result["checks"][key] = check

    result["pass"] = passed
    result["arrays_compared"] = compared
    result["total_values_compared"] = total_values
    result["elapsed_seconds"] = time.perf_counter() - started

    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# Round-Trip obsm Value Audit",
        "",
        f"- source: `{source_h5ad}`",
        f"- exported: `{exported_h5ad}`",
        f"- arrays compared: {', '.join(compared)}",
        f"- total values compared: {total_values}",
        f"- pass: {passed}",
        "",
    ]
    for key, check in result["checks"].items():
        lines.append(
            "- {key}: pass={passed}, shape={shape}, max_abs_error={max_abs}, "
            "mismatched_values={mismatched}".format(
                key=key,
                passed=check.get("pass"),
                shape=check.get("shape_source"),
                max_abs=check.get("max_abs_error"),
                mismatched=check.get("mismatched_values"),
            )
        )
    output_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_h5ad", type=Path)
    parser.add_argument("exported_h5ad", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path, required=True)
    args = parser.parse_args()
    result = compare_obsm(args.source_h5ad, args.exported_h5ad, args.output_json, args.output_md)
    print(json.dumps({k: result[k] for k in ("pass", "arrays_compared", "total_values_compared", "elapsed_seconds")}, indent=2))


if __name__ == "__main__":
    main()
