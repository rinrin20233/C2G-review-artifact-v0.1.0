"""Chunked matrix storage backends."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def matrix_nnz_statistics(matrix: Any, *, sparse: Any, np: Any, orientation: str) -> dict[str, Any]:
    """Compute sparse nnz distribution statistics for chunk policy decisions."""

    sparse_matrix = matrix if sparse.issparse(matrix) else sparse.csr_matrix(np.asarray(matrix))
    if orientation == "csr":
        counts = np.diff(sparse_matrix.tocsr().indptr)
        axis = "row"
    elif orientation == "csc":
        counts = np.diff(sparse_matrix.tocsc().indptr)
        axis = "column"
    else:
        raise ValueError(f"unknown orientation: {orientation}")
    if counts.size == 0:
        counts = np.asarray([0])
    return {
        "axis": axis,
        "count": int(counts.size),
        "nnz_total": int(counts.sum()),
        "nnz_min": int(counts.min()),
        "nnz_p50": float(np.percentile(counts, 50)),
        "nnz_p95": float(np.percentile(counts, 95)),
        "nnz_p99": float(np.percentile(counts, 99)),
        "nnz_max": int(counts.max()),
    }


def choose_chunk_policy(stats: dict[str, Any], *, target_nnz_per_chunk: int = 1_000_000) -> dict[str, Any]:
    """Choose a basic nnz-aware chunk policy from observed distribution."""

    p95 = max(1.0, float(stats["nnz_p95"]))
    target_units = max(1, int(target_nnz_per_chunk / p95))
    return {
        "mode": "nnz_targeted_v1",
        "target_nnz_per_chunk": int(target_nnz_per_chunk),
        "target_units_per_indptr_chunk": target_units,
        "observed_distribution": stats,
    }


def write_csr_zarr(
    matrix: Any,
    path: Path,
    *,
    sparse: Any,
    np: Any,
    chunk_nnz: int = 1_000_000,
    chunk_rows: int | None = None,
) -> None:
    """Write a scipy CSR matrix as chunked Zarr arrays."""

    import zarr

    csr = matrix.tocsr() if sparse.issparse(matrix) else sparse.csr_matrix(np.asarray(matrix))
    stats = matrix_nnz_statistics(csr, sparse=sparse, np=np, orientation="csr")
    chunk_policy = choose_chunk_policy(stats, target_nnz_per_chunk=chunk_nnz)
    effective_chunk_rows = chunk_rows or int(chunk_policy["target_units_per_indptr_chunk"])
    group = zarr.open_group(str(path), mode="w")
    group.attrs.update(
        {
            "bioframe_matrix_format": "csr_zarr_v2",
            "shape": [int(csr.shape[0]), int(csr.shape[1])],
            "nnz": int(csr.nnz),
            "chunk_policy": chunk_policy,
        }
    )
    group.create_array(
        "data",
        data=csr.data,
        chunks=(min(max(1, int(chunk_nnz)), max(1, csr.data.shape[0])),),
        overwrite=True,
    )
    group.create_array(
        "indices",
        data=csr.indices,
        chunks=(min(max(1, int(chunk_nnz)), max(1, csr.indices.shape[0])),),
        overwrite=True,
    )
    group.create_array(
        "indptr",
        data=csr.indptr,
        chunks=(min(max(1, int(effective_chunk_rows)), max(1, csr.indptr.shape[0])),),
        overwrite=True,
    )


def write_h5ad_csr_zarr(
    source_path: Path,
    path: Path,
    *,
    matrix_key: str = "X",
    chunk_nnz: int = 1_000_000,
    copy_chunk_nnz: int = 8_000_000,
    index_dtype: str = "int32",
) -> None:
    """Stream an h5ad CSR group into BioFrame CSR Zarr without materializing scipy CSR."""

    import h5py
    import numpy as np
    import zarr

    with h5py.File(source_path, "r") as handle:
        source = handle[matrix_key]
        if not hasattr(source, "keys") or not {"data", "indices", "indptr"}.issubset(source.keys()):
            raise ValueError(f"h5ad matrix {matrix_key!r} is not a CSR/CSC sparse group")
        shape = tuple(int(value) for value in source.attrs["shape"])
        data_source = source["data"]
        indices_source = source["indices"]
        indptr_source = source["indptr"]
        indptr = np.asarray(indptr_source[:], dtype=np.int64)
        nnz = int(data_source.shape[0])
        if nnz != int(indptr[-1]):
            raise ValueError(f"h5ad matrix {matrix_key!r} has inconsistent nnz metadata")
        counts = np.diff(indptr)
        if counts.size == 0:
            counts = np.asarray([0], dtype=np.int64)
        stats = {
            "axis": "row",
            "count": int(counts.size),
            "nnz_total": int(counts.sum()),
            "nnz_min": int(counts.min()),
            "nnz_p50": float(np.percentile(counts, 50)),
            "nnz_p95": float(np.percentile(counts, 95)),
            "nnz_p99": float(np.percentile(counts, 99)),
            "nnz_max": int(counts.max()),
        }
        chunk_policy = choose_chunk_policy(stats, target_nnz_per_chunk=chunk_nnz)
        effective_chunk_rows = int(chunk_policy["target_units_per_indptr_chunk"])
        group = zarr.open_group(str(path), mode="w")
        group.attrs.update(
            {
                "bioframe_matrix_format": "csr_zarr_v2",
                "shape": [int(shape[0]), int(shape[1])],
                "nnz": nnz,
                "chunk_policy": chunk_policy,
                "streamed_from": "h5ad_csr_group",
            }
        )
        data_target = group.create_array(
            "data",
            shape=(nnz,),
            dtype=data_source.dtype,
            chunks=(min(max(1, int(chunk_nnz)), max(1, nnz)),),
            overwrite=True,
        )
        indices_target = group.create_array(
            "indices",
            shape=(nnz,),
            dtype=np.dtype(index_dtype),
            chunks=(min(max(1, int(chunk_nnz)), max(1, nnz)),),
            overwrite=True,
        )
        group.create_array(
            "indptr",
            data=indptr,
            chunks=(min(max(1, effective_chunk_rows), max(1, indptr.shape[0])),),
            overwrite=True,
        )
        for start in range(0, nnz, int(copy_chunk_nnz)):
            stop = min(nnz, start + int(copy_chunk_nnz))
            data_target[start:stop] = data_source[start:stop]
            indices_target[start:stop] = np.asarray(indices_source[start:stop], dtype=np.dtype(index_dtype))


def write_csc_zarr(
    matrix: Any,
    path: Path,
    *,
    sparse: Any,
    np: Any,
    chunk_nnz: int = 1_000_000,
    chunk_cols: int | None = None,
) -> None:
    """Write a scipy CSC matrix as chunked Zarr arrays."""

    import zarr

    csc = matrix.tocsc() if sparse.issparse(matrix) else sparse.csc_matrix(np.asarray(matrix))
    stats = matrix_nnz_statistics(csc, sparse=sparse, np=np, orientation="csc")
    chunk_policy = choose_chunk_policy(stats, target_nnz_per_chunk=chunk_nnz)
    effective_chunk_cols = chunk_cols or int(chunk_policy["target_units_per_indptr_chunk"])
    group = zarr.open_group(str(path), mode="w")
    group.attrs.update(
        {
            "bioframe_matrix_format": "csc_zarr_v2",
            "shape": [int(csc.shape[0]), int(csc.shape[1])],
            "nnz": int(csc.nnz),
            "chunk_policy": chunk_policy,
        }
    )
    group.create_array(
        "data",
        data=csc.data,
        chunks=(min(max(1, int(chunk_nnz)), max(1, csc.data.shape[0])),),
        overwrite=True,
    )
    group.create_array(
        "indices",
        data=csc.indices,
        chunks=(min(max(1, int(chunk_nnz)), max(1, csc.indices.shape[0])),),
        overwrite=True,
    )
    group.create_array(
        "indptr",
        data=csc.indptr,
        chunks=(min(max(1, int(effective_chunk_cols)), max(1, csc.indptr.shape[0])),),
        overwrite=True,
    )


def write_csc_zarr_from_csr_zarr(
    csr_path: Path,
    csc_path: Path,
    *,
    temp_dir: Path | None = None,
    n_col_partitions: int = 256,
    row_chunk_nnz: int = 16_000_000,
    chunk_nnz: int = 1_000_000,
    index_dtype: str = "int32",
    cleanup: bool = True,
) -> dict[str, Any]:
    """Build a CSC Zarr store from CSR Zarr using bounded-memory partitions.

    This is the production path for feature-major analysis layouts on matrices
    too large for an in-memory scipy CSR->CSC conversion.
    """

    import shutil
    import tempfile

    import numpy as np
    import zarr

    csr = zarr.open_group(str(csr_path), mode="r")
    n_rows, n_cols = [int(value) for value in csr.attrs["shape"]]
    nnz = int(csr.attrs["nnz"])
    if n_rows > np.iinfo(np.dtype(index_dtype)).max:
        raise ValueError(f"row count {n_rows} exceeds {index_dtype} capacity")
    n_partitions = max(1, min(int(n_col_partitions), max(1, n_cols)))
    indptr = np.asarray(csr["indptr"][:], dtype=np.int64)
    if int(indptr[-1]) != nnz:
        raise ValueError(f"CSR store has inconsistent nnz: attrs={nnz}, indptr={int(indptr[-1])}")

    created_temp_root = False
    if temp_dir is None:
        temp_root = Path(tempfile.mkdtemp(prefix="bioframe_csc_partitions_"))
        created_temp_root = True
    else:
        temp_root = Path(temp_dir)
        temp_root.mkdir(parents=True, exist_ok=True)
    partition_dir = temp_root / "partitions"
    if partition_dir.exists():
        shutil.rmtree(partition_dir)
    partition_dir.mkdir(parents=True, exist_ok=True)

    data_dtype = np.dtype(csr["data"].dtype)
    row_dtype = np.dtype(index_dtype)
    col_dtype = np.dtype(index_dtype)
    record_dtype = np.dtype([("row", row_dtype), ("col", col_dtype), ("value", data_dtype)])
    counts = np.zeros(n_cols, dtype=np.int64)
    row_chunks = 0

    try:
        for row_start, row_stop in _csr_row_ranges_for_target_nnz(indptr, int(row_chunk_nnz)):
            data_start = int(indptr[row_start])
            data_stop = int(indptr[row_stop])
            if data_stop == data_start:
                continue
            cols = np.asarray(csr["indices"][data_start:data_stop], dtype=col_dtype)
            values = np.asarray(csr["data"][data_start:data_stop], dtype=data_dtype)
            row_counts = np.diff(indptr[row_start : row_stop + 1]).astype(np.int64, copy=False)
            rows = np.repeat(np.arange(row_start, row_stop, dtype=row_dtype), row_counts)
            counts += np.bincount(cols.astype(np.int64, copy=False), minlength=n_cols)
            partition_ids = _column_partition_ids(cols, n_cols=n_cols, n_partitions=n_partitions)
            order = np.argsort(partition_ids, kind="stable")
            sorted_partitions = partition_ids[order]
            starts = np.flatnonzero(np.r_[True, sorted_partitions[1:] != sorted_partitions[:-1]])
            stops = np.r_[starts[1:], sorted_partitions.size]
            for start, stop in zip(starts.tolist(), stops.tolist()):
                partition_id = int(sorted_partitions[start])
                local_order = order[start:stop]
                records = np.empty(local_order.size, dtype=record_dtype)
                records["row"] = rows[local_order]
                records["col"] = cols[local_order]
                records["value"] = values[local_order]
                with (partition_dir / f"part_{partition_id:05d}.bin").open("ab") as handle:
                    records.tofile(handle)
            row_chunks += 1

        csc_indptr = np.zeros(n_cols + 1, dtype=np.int64)
        csc_indptr[1:] = np.cumsum(counts, dtype=np.int64)
        if int(csc_indptr[-1]) != nnz:
            raise ValueError(f"partition counts do not match nnz: counts={int(csc_indptr[-1])}, nnz={nnz}")
        stats = {
            "axis": "column",
            "count": int(counts.size),
            "nnz_total": int(counts.sum()),
            "nnz_min": int(counts.min()) if counts.size else 0,
            "nnz_p50": float(np.percentile(counts, 50)) if counts.size else 0.0,
            "nnz_p95": float(np.percentile(counts, 95)) if counts.size else 0.0,
            "nnz_p99": float(np.percentile(counts, 99)) if counts.size else 0.0,
            "nnz_max": int(counts.max()) if counts.size else 0,
        }
        chunk_policy = choose_chunk_policy(stats, target_nnz_per_chunk=chunk_nnz)
        effective_chunk_cols = int(chunk_policy["target_units_per_indptr_chunk"])
        csc = zarr.open_group(str(csc_path), mode="w")
        csc.attrs.update(
            {
                "bioframe_matrix_format": "csc_zarr_v2",
                "shape": [n_rows, n_cols],
                "nnz": nnz,
                "chunk_policy": chunk_policy,
                "streamed_from": "csr_zarr_partitions",
                "n_col_partitions": n_partitions,
                "row_chunk_nnz": int(row_chunk_nnz),
            }
        )
        data_target = csc.create_array(
            "data",
            shape=(nnz,),
            dtype=data_dtype,
            chunks=(min(max(1, int(chunk_nnz)), max(1, nnz)),),
            overwrite=True,
        )
        indices_target = csc.create_array(
            "indices",
            shape=(nnz,),
            dtype=row_dtype,
            chunks=(min(max(1, int(chunk_nnz)), max(1, nnz)),),
            overwrite=True,
        )
        csc.create_array(
            "indptr",
            data=csc_indptr,
            chunks=(min(max(1, effective_chunk_cols), max(1, csc_indptr.shape[0])),),
            overwrite=True,
        )

        for partition_id in range(n_partitions):
            part_path = partition_dir / f"part_{partition_id:05d}.bin"
            if not part_path.exists() or part_path.stat().st_size == 0:
                continue
            records = np.fromfile(part_path, dtype=record_dtype)
            order = np.lexsort((records["row"], records["col"]))
            records = records[order]
            col_min = int(records["col"][0])
            col_max = int(records["col"][-1])
            write_start = int(csc_indptr[col_min])
            write_stop = int(csc_indptr[col_max + 1])
            if write_stop - write_start != records.size:
                raise ValueError(
                    f"partition {partition_id} is not column-contiguous: "
                    f"span={write_stop - write_start}, records={records.size}"
                )
            data_target[write_start:write_stop] = records["value"]
            indices_target[write_start:write_stop] = records["row"]

        return {
            "shape": [n_rows, n_cols],
            "nnz": nnz,
            "n_col_partitions": n_partitions,
            "row_chunks": row_chunks,
            "temp_dir": str(temp_root),
            "chunk_policy": chunk_policy,
        }
    finally:
        if cleanup:
            if created_temp_root:
                shutil.rmtree(temp_root, ignore_errors=True)
            else:
                shutil.rmtree(partition_dir, ignore_errors=True)


def _csr_row_ranges_for_target_nnz(indptr: Any, target_nnz: int) -> Any:
    target = max(1, int(target_nnz))
    n_rows = len(indptr) - 1
    row_start = 0
    while row_start < n_rows:
        target_stop_nnz = int(indptr[row_start]) + target
        row_stop = int(indptr.searchsorted(target_stop_nnz, side="right") - 1)
        if row_stop <= row_start:
            row_stop = row_start + 1
        if row_stop > n_rows:
            row_stop = n_rows
        yield row_start, row_stop
        row_start = row_stop


def _column_partition_ids(cols: Any, *, n_cols: int, n_partitions: int) -> Any:
    return (cols.astype("int64", copy=False) * int(n_partitions) // max(1, int(n_cols))).astype("int32")


def read_matrix_zarr_attrs(path: Path) -> dict[str, Any]:
    import zarr

    group = zarr.open_group(str(path), mode="r")
    return dict(group.attrs)


def read_csr_zarr_matrix(path: Path) -> Any:
    """Read a full CSR Zarr store into a scipy sparse matrix."""

    import zarr
    from scipy import sparse

    group = zarr.open_group(str(path), mode="r")
    shape = tuple(int(value) for value in group.attrs["shape"])
    return sparse.csr_matrix(
        (group["data"][:], group["indices"][:], group["indptr"][:]),
        shape=shape,
    )


def read_csr_zarr_cell_slice(path: Path, row_start: int, row_stop: int) -> Any:
    """Read a row slice from a CSR Zarr store without loading the full matrix."""

    import numpy as np
    import zarr
    from scipy import sparse

    group = zarr.open_group(str(path), mode="r")
    shape = tuple(group.attrs["shape"])
    row_start = max(0, int(row_start))
    row_stop = min(int(row_stop), int(shape[0]))
    if row_stop < row_start:
        row_stop = row_start

    global_indptr = group["indptr"][row_start : row_stop + 1]
    data_start = int(global_indptr[0])
    data_stop = int(global_indptr[-1])
    local_indptr = np.asarray(global_indptr - data_start)
    data = group["data"][data_start:data_stop]
    indices = group["indices"][data_start:data_stop]
    return sparse.csr_matrix((data, indices, local_indptr), shape=(row_stop - row_start, shape[1]))


def read_csr_zarr_feature_slice(path: Path, col_start: int, col_stop: int) -> Any:
    """Read a column slice from CSR Zarr.

    This is not the final high-performance path. It loads CSR arrays and slices
    them with scipy, so benchmark reports can expose the need for a CSC companion
    layout on feature-heavy workloads.
    """

    import zarr
    from scipy import sparse

    group = zarr.open_group(str(path), mode="r")
    shape = tuple(group.attrs["shape"])
    col_start = max(0, int(col_start))
    col_stop = min(int(col_stop), int(shape[1]))
    matrix = sparse.csr_matrix(
        (group["data"][:], group["indices"][:], group["indptr"][:]),
        shape=shape,
    )
    return matrix[:, col_start:col_stop]


def read_csc_zarr_feature_slice(path: Path, col_start: int, col_stop: int) -> Any:
    """Read a column slice from a CSC Zarr store without loading the full matrix."""

    import numpy as np
    import zarr
    from scipy import sparse

    group = zarr.open_group(str(path), mode="r")
    shape = tuple(group.attrs["shape"])
    col_start = max(0, int(col_start))
    col_stop = min(int(col_stop), int(shape[1]))
    if col_stop < col_start:
        col_stop = col_start

    global_indptr = group["indptr"][col_start : col_stop + 1]
    data_start = int(global_indptr[0])
    data_stop = int(global_indptr[-1])
    local_indptr = np.asarray(global_indptr - data_start)
    data = group["data"][data_start:data_stop]
    indices = group["indices"][data_start:data_stop]
    return sparse.csc_matrix((data, indices, local_indptr), shape=(shape[0], col_stop - col_start))
