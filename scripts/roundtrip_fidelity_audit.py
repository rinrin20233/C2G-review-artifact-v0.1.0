#!/usr/bin/env python3
"""Chunked h5ad round-trip fidelity audit with a perturbation positive control."""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from bioframe.export_h5ad import export_h5ad_analysis
from bioframe.materialize import materialize_h5ad_analysis


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_h5ad", type=Path)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--dataset-id", default="roundtrip_fidelity_audit")
    parser.add_argument("--chunk-rows", type=int, default=512)
    parser.add_argument("--profile", choices=["minimal", "analysis"], default="minimal")
    parser.add_argument(
        "--matrix-keys",
        default="X",
        help="Comma-separated matrix keys to compare fully. Supported: X,raw/X. Default: X.",
    )
    parser.add_argument("--positive-control", action="store_true")
    parser.add_argument(
        "--reuse-existing",
        action="store_true",
        help="Reuse work_dir/dataset.bioframe/manifest.json and work_dir/roundtrip_export.h5ad if present.",
    )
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
    return 0 if result["status"] == "complete" else 1


def run(args: argparse.Namespace) -> dict[str, Any]:
    args.work_dir.mkdir(parents=True, exist_ok=True)
    bf_dir = args.work_dir / "dataset.bioframe"
    exported = args.work_dir / "roundtrip_export.h5ad"
    timings: dict[str, float] = {}
    manifest_path = bf_dir / "manifest.json"
    reused = bool(args.reuse_existing and manifest_path.exists() and exported.exists())
    if reused:
        timings["materialize_seconds"] = 0.0
        timings["export_seconds"] = 0.0
    else:
        start = time.perf_counter()
        materialized = materialize_h5ad_analysis(args.source_h5ad, bf_dir, dataset_id=args.dataset_id, profile=args.profile)
        timings["materialize_seconds"] = time.perf_counter() - start
        manifest_path = materialized.manifest_path
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        start = time.perf_counter()
        export_h5ad_analysis(manifest, root=bf_dir, output_path=exported)
        timings["export_seconds"] = time.perf_counter() - start
    matrix_keys = [item.strip() for item in args.matrix_keys.split(",") if item.strip()]
    start = time.perf_counter()
    fidelity = compare_h5ad_full(args.source_h5ad, exported, chunk_rows=args.chunk_rows, matrix_keys=matrix_keys)
    timings["compare_seconds"] = time.perf_counter() - start
    result: dict[str, Any] = {
        "status": "complete",
        "source_h5ad": str(args.source_h5ad),
        "bioframe_manifest": str(manifest_path),
        "exported_h5ad": str(exported),
        "reused_existing_materialization_and_export": reused,
        "chunk_rows": int(args.chunk_rows),
        "materialization_profile": args.profile,
        "scope": {
            "full_matrix_value_checks": matrix_keys,
            "object_checks": {
                "obs_index": "full identity",
                "var_index": "full identity",
                "obs_columns": "ordered key/presence",
                "var_columns": "ordered key/presence",
                "layers": "key and shape/presence only unless explicitly listed in matrix_keys",
                "obsm": "key and shape/presence only",
                "uns": "key/type/presence only",
                "raw": "presence plus full raw/X only if raw/X is listed in matrix_keys",
            },
        },
        "timings": timings,
        "fidelity": fidelity,
    }
    if args.positive_control:
        perturbed = args.work_dir / "roundtrip_export_perturbed.h5ad"
        shutil.copy2(exported, perturbed)
        perturbation = perturb_h5ad_value(perturbed)
        result["positive_control"] = {
            "perturbed_h5ad": str(perturbed),
            "perturbation": perturbation,
            "fidelity": compare_h5ad_full(args.source_h5ad, perturbed, chunk_rows=args.chunk_rows, matrix_keys=matrix_keys),
        }
    return result


def compare_h5ad_full(source_path: Path, exported_path: Path, *, chunk_rows: int, matrix_keys: list[str]) -> dict[str, Any]:
    import anndata as ad

    source = ad.read_h5ad(source_path, backed="r")
    exported = ad.read_h5ad(exported_path, backed="r")
    try:
        matrix_checks: dict[str, dict[str, Any]] = {}
        if "X" in matrix_keys:
            matrix_checks["X"] = compare_h5ad_matrix_direct(source_path, exported_path, "X", chunk_rows=chunk_rows)
        if "raw/X" in matrix_keys:
            matrix_checks["raw/X"] = (
                compare_h5ad_matrix_direct(source_path, exported_path, "raw/X", chunk_rows=chunk_rows)
                if source.raw is not None and exported.raw is not None
                else {"pass": False, "reason": "raw presence mismatch"}
            )
        report = {
            "shape_source": [int(source.n_obs), int(source.n_vars)],
            "shape_exported": [int(exported.n_obs), int(exported.n_vars)],
            "object_checks": object_checks(source, exported),
            "matrix_checks": matrix_checks,
        }
        report["pass"] = bool(
            report["shape_source"] == report["shape_exported"]
            and all(item.get("pass") for item in report["object_checks"].values())
            and all(item.get("pass") for item in report["matrix_checks"].values())
        )
        return report
    finally:
        source.file.close()
        exported.file.close()


def compare_h5ad_matrix_direct(source_path: Path, exported_path: Path, matrix_key: str, *, chunk_rows: int) -> dict[str, Any]:
    """Compare h5ad CSR arrays directly instead of slow AnnData row slicing."""
    import h5py

    with h5py.File(source_path, "r") as left_handle, h5py.File(exported_path, "r") as right_handle:
        left = _h5_matrix_group(left_handle, matrix_key)
        right = _h5_matrix_group(right_handle, matrix_key)
        if not all(name in left and name in right for name in ("data", "indices", "indptr")):
            return {
                "pass": False,
                "reason": "direct comparator currently expects CSR/CSC h5ad groups with data, indices, indptr",
            }
        shape_left = [int(item) for item in left.attrs.get("shape", [])]
        shape_right = [int(item) for item in right.attrs.get("shape", [])]
        data_check = compare_h5_dataset(left["data"], right["data"], chunk_items=max(1, int(chunk_rows)) * 4096, numeric=True)
        indices_check = compare_h5_dataset(left["indices"], right["indices"], chunk_items=max(1, int(chunk_rows)) * 4096, numeric=False)
        indptr_check = compare_h5_dataset(left["indptr"], right["indptr"], chunk_items=max(1, int(chunk_rows)), numeric=False)
        mismatched_values = (
            data_check["mismatched_items"]
            + indices_check["mismatched_items"]
            + indptr_check["mismatched_items"]
        )
        left_nnz = int(left["data"].shape[0])
        right_nnz = int(right["data"].shape[0])
        mismatched_nonzeros = abs(left_nnz - right_nnz)
        return {
            "pass": (
                shape_left == shape_right
                and data_check["pass"]
                and indices_check["pass"]
                and indptr_check["pass"]
                and mismatched_nonzeros == 0
            ),
            "comparison_mode": "direct_h5ad_sparse_arrays",
            "shape_left": shape_left,
            "shape_right": shape_right,
            "max_abs_error": data_check["max_abs_error"],
            "mismatched_values": int(mismatched_values),
            "mismatched_nonzeros": int(mismatched_nonzeros),
            "left_nnz": left_nnz,
            "right_nnz": right_nnz,
            "components": {
                "data": data_check,
                "indices": indices_check,
                "indptr": indptr_check,
            },
        }


def _h5_matrix_group(handle: Any, matrix_key: str) -> Any:
    group: Any = handle
    for part in matrix_key.split("/"):
        group = group[part]
    return group


def compare_h5_dataset(left: Any, right: Any, *, chunk_items: int, numeric: bool) -> dict[str, Any]:
    import numpy as np

    if left.shape != right.shape:
        return {"pass": False, "shape_left": list(left.shape), "shape_right": list(right.shape), "mismatched_items": -1}
    mismatched = 0
    max_abs_error = 0.0
    n_items = int(left.shape[0])
    for start in range(0, n_items, max(1, int(chunk_items))):
        stop = min(n_items, start + max(1, int(chunk_items)))
        a = left[start:stop]
        b = right[start:stop]
        if numeric:
            diff = a - b
            mask = diff != 0
            mismatched += int(mask.sum())
            if mask.any():
                max_abs_error = max(max_abs_error, float(np.max(np.abs(diff[mask]))))
        else:
            mask = a != b
            mismatched += int(mask.sum())
    return {
        "pass": mismatched == 0 and max_abs_error == 0.0,
        "shape": [int(item) for item in left.shape],
        "dtype_left": str(left.dtype),
        "dtype_right": str(right.dtype),
        "mismatched_items": int(mismatched),
        "max_abs_error": float(max_abs_error),
    }


def compare_matrix_chunked(left: Any, right: Any, *, chunk_rows: int) -> dict[str, Any]:
    import numpy as np
    from scipy import sparse

    if left.shape != right.shape:
        return {"pass": False, "shape_left": list(left.shape), "shape_right": list(right.shape)}
    max_abs_error = 0.0
    mismatched_values = 0
    mismatched_nonzeros = 0
    left_nnz_total = 0
    right_nnz_total = 0
    n_obs = int(left.shape[0])
    for row_start in range(0, n_obs, max(1, int(chunk_rows))):
        row_stop = min(n_obs, row_start + max(1, int(chunk_rows)))
        a = left[row_start:row_stop, :]
        b = right[row_start:row_stop, :]
        if sparse.issparse(a) or sparse.issparse(b):
            a = a.tocsr() if sparse.issparse(a) else sparse.csr_matrix(np.asarray(a))
            b = b.tocsr() if sparse.issparse(b) else sparse.csr_matrix(np.asarray(b))
            diff = (a - b).tocsr()
            mismatched_values += int(diff.nnz)
            max_abs_error = max(max_abs_error, float(np.max(np.abs(diff.data))) if diff.nnz else 0.0)
            left_nnz_total += int(a.nnz)
            right_nnz_total += int(b.nnz)
        else:
            a_arr = np.asarray(a)
            b_arr = np.asarray(b)
            mask = ~np.isclose(a_arr, b_arr, equal_nan=True)
            mismatched_values += int(mask.sum())
            max_abs_error = max(max_abs_error, float(np.nanmax(np.abs(a_arr - b_arr))) if mask.any() else 0.0)
            left_nnz_total += int(np.count_nonzero(a_arr))
            right_nnz_total += int(np.count_nonzero(b_arr))
    mismatched_nonzeros = abs(left_nnz_total - right_nnz_total)
    return {
        "pass": mismatched_values == 0 and mismatched_nonzeros == 0 and max_abs_error == 0.0,
        "max_abs_error": max_abs_error,
        "mismatched_values": mismatched_values,
        "mismatched_nonzeros": mismatched_nonzeros,
        "left_nnz": left_nnz_total,
        "right_nnz": right_nnz_total,
    }


def object_checks(source: Any, exported: Any) -> dict[str, dict[str, Any]]:
    def mapping_shapes(mapping: Any) -> dict[str, list[int] | str]:
        shapes: dict[str, list[int] | str] = {}
        for key in mapping.keys():
            value = mapping[key]
            shape = getattr(value, "shape", None)
            shapes[str(key)] = [int(item) for item in shape] if shape is not None else type(value).__name__
        return shapes

    source_uns = {str(key): type(source.uns[key]).__name__ for key in source.uns.keys()}
    exported_uns = {str(key): type(exported.uns[key]).__name__ for key in exported.uns.keys()}
    return {
        "obs_index": {"pass": list(source.obs_names) == list(exported.obs_names)},
        "var_index": {"pass": list(source.var_names) == list(exported.var_names)},
        "obs_columns": {"pass": list(source.obs.columns) == list(exported.obs.columns)},
        "var_columns": {"pass": list(source.var.columns) == list(exported.var.columns)},
        "obsm_shapes": {
            "pass": mapping_shapes(source.obsm) == mapping_shapes(exported.obsm),
            "source": mapping_shapes(source.obsm),
            "exported": mapping_shapes(exported.obsm),
        },
        "layers_shapes": {
            "pass": mapping_shapes(source.layers) == mapping_shapes(exported.layers),
            "source": mapping_shapes(source.layers),
            "exported": mapping_shapes(exported.layers),
        },
        "uns_types": {
            "pass": source_uns == exported_uns,
            "source": source_uns,
            "exported": exported_uns,
        },
        "raw_presence": {"pass": (source.raw is None) == (exported.raw is None)},
    }


def perturb_h5ad_value(path: Path) -> dict[str, Any]:
    import h5py

    with h5py.File(path, "r+") as handle:
        x = handle["X"]
        if "data" in x:
            old = float(x["data"][0])
            x["data"][0] = old + 1.0
            return {"target": "X/data[0]", "old": old, "new": float(x["data"][0])}
        old = float(x[0, 0])
        x[0, 0] = old + 1.0
        return {"target": "X[0,0]", "old": old, "new": float(x[0, 0])}


def render_markdown(result: dict[str, Any]) -> str:
    lines = ["# Round-Trip Fidelity Audit", "", f"- source: `{result['source_h5ad']}`", f"- exported: `{result['exported_h5ad']}`"]
    lines.append(f"- profile: `{result.get('materialization_profile')}`")
    lines.append(f"- full matrix value checks: `{', '.join(result.get('scope', {}).get('full_matrix_value_checks', []))}`")
    timings = result.get("timings", {})
    if timings:
        lines.append(f"- materialize seconds: {timings.get('materialize_seconds'):.3f}")
        lines.append(f"- export seconds: {timings.get('export_seconds'):.3f}")
        lines.append(f"- compare seconds: {timings.get('compare_seconds'):.3f}")
    fidelity = result["fidelity"]
    lines.append(f"- pass: {fidelity['pass']}")
    for name, check in fidelity["matrix_checks"].items():
        lines.append(f"- {name}: pass={check.get('pass')}, max_abs_error={check.get('max_abs_error')}, mismatched_values={check.get('mismatched_values')}, mismatched_nonzeros={check.get('mismatched_nonzeros')}")
    if "positive_control" in result:
        pc = result["positive_control"]["fidelity"]
        lines.append("")
        lines.append("## Positive Control")
        lines.append(f"- detector pass after perturbation: {pc['pass']}")
        for name, check in pc["matrix_checks"].items():
            lines.append(f"- {name}: pass={check.get('pass')}, max_abs_error={check.get('max_abs_error')}, mismatched_values={check.get('mismatched_values')}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
