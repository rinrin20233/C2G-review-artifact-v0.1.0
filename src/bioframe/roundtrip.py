"""Round-trip quality gates for interop plans."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any

from bioframe.interop import InteropPlan, LOSS_POLICIES


@dataclass(frozen=True)
class RoundTripGateResult:
    status: str
    failures: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def check_interop_plan(plan: InteropPlan) -> RoundTripGateResult:
    """Check that an import plan does not contain implicit lossy behavior."""

    failures: list[str] = []
    if plan.is_blocked:
        failures.extend(f"blocked: {reason}" for reason in plan.blocked_reasons)

    for index, entry in enumerate(plan.source_map):
        if entry.loss_policy not in LOSS_POLICIES:
            failures.append(f"source_map[{index}] has unknown loss_policy {entry.loss_policy!r}")
        if entry.loss_policy == "lossy_explicit":
            failures.append(f"source_map[{index}] is explicitly lossy: {entry.source_path}")
        if not entry.roundtrip_policy:
            failures.append(f"source_map[{index}] missing roundtrip_policy")

    payload_ids = {payload.payload_id for payload in plan.foreign_payloads}
    mapped_payload_ids = {
        entry.bioframe_object_id
        for entry in plan.source_map
        if entry.bioframe_object_type == "foreign_payload"
    }
    missing_maps = payload_ids - mapped_payload_ids
    if missing_maps:
        failures.append(f"foreign payloads missing source-map entries: {sorted(missing_maps)}")

    return RoundTripGateResult(
        status="failed" if failures else "ok",
        failures=tuple(failures),
    )


def assert_anndata_equal(left: object, right: object) -> None:
    """Assert equality for the h5ad structures BioFrame promises to preserve."""

    try:
        import numpy as np
        import pandas as pd
        from scipy import sparse
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional round-trip dependency: {exc.name}") from exc

    if getattr(left, "shape") != getattr(right, "shape"):
        raise AssertionError(f"shape mismatch: {getattr(left, 'shape')} != {getattr(right, 'shape')}")

    _assert_matrix_equal(left.X, right.X, sparse=sparse, np=np, label="X")
    _assert_frame_equal(left.obs, right.obs, pd=pd, label="obs")
    _assert_frame_equal(left.var, right.var, pd=pd, label="var")

    for key in sorted(set(left.layers.keys()) | set(right.layers.keys())):
        if key not in left.layers or key not in right.layers:
            raise AssertionError(f"layer key mismatch: {key}")
        _assert_matrix_equal(left.layers[key], right.layers[key], sparse=sparse, np=np, label=f"layers/{key}")

    for attr_name in ("obsm", "varm", "obsp", "varp"):
        left_mapping = getattr(left, attr_name)
        right_mapping = getattr(right, attr_name)
        for key in sorted(set(left_mapping.keys()) | set(right_mapping.keys())):
            if key not in left_mapping or key not in right_mapping:
                raise AssertionError(f"{attr_name} key mismatch: {key}")
            _assert_matrix_equal(
                left_mapping[key],
                right_mapping[key],
                sparse=sparse,
                np=np,
                label=f"{attr_name}/{key}",
            )

    if (left.raw is None) != (right.raw is None):
        raise AssertionError("raw presence mismatch")
    if left.raw is not None and right.raw is not None:
        _assert_matrix_equal(left.raw.X, right.raw.X, sparse=sparse, np=np, label="raw/X")
        _assert_frame_equal(left.raw.var, right.raw.var, pd=pd, label="raw/var")

    _assert_uns_equal(left.uns, right.uns, sparse=sparse, np=np, label="uns")


def _assert_frame_equal(left: object, right: object, *, pd: object, label: str) -> None:
    if not left.index.equals(right.index):
        raise AssertionError(f"{label} index mismatch")
    if list(left.columns) != list(right.columns):
        raise AssertionError(f"{label} columns mismatch")
    for column in left.columns:
        left_dtype = left[column].dtype
        right_dtype = right[column].dtype
        if str(left_dtype) != str(right_dtype):
            raise AssertionError(f"{label}/{column} dtype mismatch: {left_dtype} != {right_dtype}")
        if str(left_dtype).startswith("category"):
            if list(left[column].cat.categories) != list(right[column].cat.categories):
                raise AssertionError(f"{label}/{column} category order mismatch")
            if bool(left[column].cat.ordered) != bool(right[column].cat.ordered):
                raise AssertionError(f"{label}/{column} category ordered flag mismatch")
    pd.testing.assert_frame_equal(left, right, check_categorical=True, check_dtype=True)


def _assert_matrix_equal(left: object, right: object, *, sparse: object, np: object, label: str) -> None:
    if sparse.issparse(left) or sparse.issparse(right):
        left_csr = left.tocsr() if sparse.issparse(left) else sparse.csr_matrix(np.asarray(left))
        right_csr = right.tocsr() if sparse.issparse(right) else sparse.csr_matrix(np.asarray(right))
        if left_csr.shape != right_csr.shape:
            raise AssertionError(f"{label} shape mismatch: {left_csr.shape} != {right_csr.shape}")
        if (left_csr != right_csr).nnz:
            raise AssertionError(f"{label} values mismatch")
        return
    if not np.array_equal(np.asarray(left), np.asarray(right), equal_nan=True):
        raise AssertionError(f"{label} values mismatch")


def _assert_uns_equal(left: object, right: object, *, sparse: object, np: object, label: str) -> None:
    if set(left.keys()) != set(right.keys()):
        raise AssertionError(f"{label} keys mismatch: {sorted(left.keys())} != {sorted(right.keys())}")
    for key in left.keys():
        _assert_value_equal(left[key], right[key], sparse=sparse, np=np, label=f"{label}/{key}")


def _assert_value_equal(left: object, right: object, *, sparse: object, np: object, label: str) -> None:
    if isinstance(left, dict) or isinstance(right, dict):
        if not isinstance(left, dict) or not isinstance(right, dict):
            raise AssertionError(f"{label} type mismatch")
        _assert_uns_equal(left, right, sparse=sparse, np=np, label=label)
        return
    if sparse.issparse(left) or sparse.issparse(right):
        _assert_matrix_equal(left, right, sparse=sparse, np=np, label=label)
        return
    if hasattr(left, "dtype") or hasattr(right, "dtype"):
        if not np.array_equal(np.asarray(left), np.asarray(right), equal_nan=True):
            raise AssertionError(f"{label} values mismatch")
        return
    if left != right:
        raise AssertionError(f"{label} value mismatch: {left!r} != {right!r}")


def compare_h5ad_backed(
    source_path: Path,
    exported_path: Path,
    *,
    sample_slices: tuple[tuple[slice, slice], ...] | None = None,
) -> dict[str, Any]:
    """Compare large h5ad files without loading full matrices into memory."""

    try:
        import anndata as ad
        import numpy as np
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional backed h5ad comparison dependency: {exc.name}") from exc

    source = ad.read_h5ad(source_path, backed="r")
    exported = ad.read_h5ad(exported_path, backed="r")
    slices = sample_slices or (
        (slice(0, min(8, source.n_obs)), slice(0, min(16, source.n_vars))),
        (
            slice(min(1234, max(0, source.n_obs - 8)), min(1242, source.n_obs)),
            slice(min(100, max(0, source.n_vars - 16)), min(116, source.n_vars)),
        ),
        (
            slice(max(0, source.n_obs - 16), max(0, source.n_obs - 8)),
            slice(max(0, source.n_vars - 32), max(0, source.n_vars - 16)),
        ),
    )
    report: dict[str, Any] = {
        "source_path": str(source_path),
        "exported_path": str(exported_path),
        "shape_equal": [source.n_obs, source.n_vars] == [exported.n_obs, exported.n_vars],
        "shape_source": [source.n_obs, source.n_vars],
        "shape_exported": [exported.n_obs, exported.n_vars],
        "raw_present_equal": (source.raw is not None) == (exported.raw is not None),
        "raw_shape_equal": (
            [source.raw.n_obs, source.raw.n_vars] == [exported.raw.n_obs, exported.raw.n_vars]
            if source.raw is not None and exported.raw is not None
            else source.raw is None and exported.raw is None
        ),
        "obs_columns_equal": list(source.obs.columns) == list(exported.obs.columns),
        "var_columns_equal": list(source.var.columns) == list(exported.var.columns),
        "obsm_keys_equal": sorted(source.obsm.keys()) == sorted(exported.obsm.keys()),
        "uns_keys_equal": sorted(source.uns.keys()) == sorted(exported.uns.keys()),
        "obs_index_digest_equal": _digest_values(source.obs_names) == _digest_values(exported.obs_names),
        "var_index_digest_equal": _digest_values(source.var_names) == _digest_values(exported.var_names),
        "category_mismatches": [],
        "dtype_mismatches": [],
        "slice_checks": {},
    }
    if source.raw is not None and exported.raw is not None:
        report["raw_var_index_digest_equal"] = _digest_values(source.raw.var_names) == _digest_values(exported.raw.var_names)
    _compare_frame_schema("obs", source.obs, exported.obs, report)
    _compare_frame_schema("var", source.var, exported.var, report)
    if source.raw is not None and exported.raw is not None:
        _compare_frame_schema("raw/var", source.raw.var, exported.raw.var, report)
    for index, (row_slice, col_slice) in enumerate(slices):
        _compare_sparse_slice(f"X_{index}", source.X[row_slice, col_slice], exported.X[row_slice, col_slice], report)
        if source.raw is not None and exported.raw is not None:
            _compare_sparse_slice(
                f"raw_X_{index}",
                source.raw.X[row_slice, col_slice],
                exported.raw.X[row_slice, col_slice],
                report,
            )
    for key in sorted(source.obsm.keys()):
        left = np.asarray(source.obsm[key][: min(5, source.n_obs)])
        right = np.asarray(exported.obsm[key][: min(5, exported.n_obs)])
        report["slice_checks"][f"obsm_{key}"] = {
            "shape_equal": left.shape == right.shape,
            "allclose": bool(np.allclose(left, right)),
        }
    report["ok"] = _backed_report_ok(report)
    return report


def _compare_frame_schema(label: str, left: Any, right: Any, report: dict[str, Any]) -> None:
    if list(left.columns) != list(right.columns):
        return
    for column in left.columns:
        left_dtype = left[column].dtype
        right_dtype = right[column].dtype
        if str(left_dtype) != str(right_dtype):
            report["dtype_mismatches"].append(
                {"axis": label, "column": str(column), "source": str(left_dtype), "exported": str(right_dtype)}
            )
        if str(left_dtype).startswith("category") and str(right_dtype).startswith("category"):
            left_categories = left[column].cat.categories
            right_categories = right[column].cat.categories
            if (
                list(left_categories) != list(right_categories)
                or str(left_categories.dtype) != str(right_categories.dtype)
                or bool(left[column].cat.ordered) != bool(right[column].cat.ordered)
            ):
                report["category_mismatches"].append(
                    {
                        "axis": label,
                        "column": str(column),
                        "source_categories_dtype": str(left_categories.dtype),
                        "exported_categories_dtype": str(right_categories.dtype),
                    }
                )


def _compare_sparse_slice(label: str, left: Any, right: Any, report: dict[str, Any]) -> None:
    import numpy as np

    left_nnz = int(left.nnz) if hasattr(left, "nnz") else int(np.count_nonzero(left))
    right_nnz = int(right.nnz) if hasattr(right, "nnz") else int(np.count_nonzero(right))
    report["slice_checks"][label] = {
        "shape_equal": left.shape == right.shape,
        "nnz_equal": left_nnz == right_nnz,
        "sum_equal": float(left.sum()) == float(right.sum()),
        "sum_source": float(left.sum()),
        "sum_exported": float(right.sum()),
    }


def _digest_values(values: Any) -> str:
    digest = hashlib.sha256()
    for value in values:
        digest.update(str(value).encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _backed_report_ok(report: dict[str, Any]) -> bool:
    top_level = [
        "shape_equal",
        "raw_present_equal",
        "raw_shape_equal",
        "obs_columns_equal",
        "var_columns_equal",
        "obsm_keys_equal",
        "uns_keys_equal",
        "obs_index_digest_equal",
        "var_index_digest_equal",
    ]
    if "raw_var_index_digest_equal" in report:
        top_level.append("raw_var_index_digest_equal")
    if not all(bool(report.get(key)) for key in top_level):
        return False
    if report.get("category_mismatches") or report.get("dtype_mismatches"):
        return False
    for check in report.get("slice_checks", {}).values():
        if not all(bool(value) for key, value in check.items() if key.endswith("_equal") or key == "allclose"):
            return False
    return True
