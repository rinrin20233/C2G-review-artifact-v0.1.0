"""CELLxGENE Census acquisition helpers."""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any


@dataclass(frozen=True)
class CellxgeneFetchResult:
    output_h5ad: Path
    manifest_path: Path | None
    organism: str
    census_version: str
    measurement_name: str
    x_name: str
    engine: str
    soma_block_size: int | None
    requested_n_obs: int
    matched_n_obs: int | None
    selected_n_obs: int
    exported_n_obs: int
    exported_n_vars: int
    obs_value_filter: str | None
    var_value_filter: str | None
    status: str = "ok"
    timings_seconds: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_h5ad": str(self.output_h5ad),
            "manifest_path": str(self.manifest_path) if self.manifest_path is not None else None,
            "organism": self.organism,
            "census_version": self.census_version,
            "measurement_name": self.measurement_name,
            "x_name": self.x_name,
            "engine": self.engine,
            "soma_block_size": self.soma_block_size,
            "requested_n_obs": self.requested_n_obs,
            "matched_n_obs": self.matched_n_obs,
            "selected_n_obs": self.selected_n_obs,
            "exported_n_obs": self.exported_n_obs,
            "exported_n_vars": self.exported_n_vars,
            "obs_value_filter": self.obs_value_filter,
            "var_value_filter": self.var_value_filter,
            "status": self.status,
            "timings_seconds": self.timings_seconds or {},
        }


@dataclass(frozen=True)
class CellxgeneAcquisitionChunk:
    chunk_index: int
    output_h5ad: Path
    manifest_path: Path
    n_obs: int
    first_soma_joinid: int | None
    last_soma_joinid: int | None
    status: str
    error: str | None = None
    fetch_result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_index": self.chunk_index,
            "output_h5ad": str(self.output_h5ad),
            "manifest_path": str(self.manifest_path),
            "n_obs": self.n_obs,
            "first_soma_joinid": self.first_soma_joinid,
            "last_soma_joinid": self.last_soma_joinid,
            "status": self.status,
            "error": self.error,
            "fetch_result": self.fetch_result,
        }


@dataclass(frozen=True)
class CellxgeneAcquisitionResult:
    output_dir: Path
    manifest_path: Path
    organism: str
    census_version: str
    requested_n_obs: int
    matched_n_obs: int
    selected_n_obs: int
    chunk_size: int
    sampling_strategy: str
    status: str
    chunks: tuple[CellxgeneAcquisitionChunk, ...]
    timings_seconds: dict[str, float]
    storage_preflight: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_dir": str(self.output_dir),
            "manifest_path": str(self.manifest_path),
            "organism": self.organism,
            "census_version": self.census_version,
            "requested_n_obs": self.requested_n_obs,
            "matched_n_obs": self.matched_n_obs,
            "selected_n_obs": self.selected_n_obs,
            "chunk_size": self.chunk_size,
            "sampling_strategy": self.sampling_strategy,
            "status": self.status,
            "chunks": [chunk.to_dict() for chunk in self.chunks],
            "timings_seconds": self.timings_seconds,
            "storage_preflight": self.storage_preflight or {},
        }


@dataclass(frozen=True)
class CellxgeneAcquisitionSummary:
    manifest_path: Path
    status: str
    requested_n_obs: int
    selected_n_obs: int
    chunk_size: int
    total_chunks: int
    completed_chunks: int
    failed_chunks: int
    completed_n_obs: int
    mean_x_export_seconds: float | None
    mean_x_export_seconds_per_cell: float | None
    mean_chunk_total_seconds: float | None
    estimated_seconds_for_1m_by_chunk_mean: float | None
    estimated_seconds_for_1m_by_per_cell_mean: float | None
    storage_preflight: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_path": str(self.manifest_path),
            "status": self.status,
            "requested_n_obs": self.requested_n_obs,
            "selected_n_obs": self.selected_n_obs,
            "chunk_size": self.chunk_size,
            "total_chunks": self.total_chunks,
            "completed_chunks": self.completed_chunks,
            "failed_chunks": self.failed_chunks,
            "completed_n_obs": self.completed_n_obs,
            "mean_x_export_seconds": self.mean_x_export_seconds,
            "mean_x_export_seconds_per_cell": self.mean_x_export_seconds_per_cell,
            "mean_chunk_total_seconds": self.mean_chunk_total_seconds,
            "estimated_seconds_for_1m_by_chunk_mean": self.estimated_seconds_for_1m_by_chunk_mean,
            "estimated_seconds_for_1m_by_per_cell_mean": self.estimated_seconds_for_1m_by_per_cell_mean,
            "storage_preflight": self.storage_preflight or {},
        }


def fetch_cellxgene_census_h5ad(
    output_h5ad: Path,
    *,
    organism: str = "Homo sapiens",
    census_version: str = "stable",
    measurement_name: str = "RNA",
    x_name: str = "raw",
    n_obs: int = 1_000_000,
    obs_value_filter: str | None = None,
    var_value_filter: str | None = None,
    obs_columns: tuple[str, ...] = (),
    var_columns: tuple[str, ...] = (),
    seed: int = 1,
    manifest_path: Path | None = None,
    dry_run_obs_only: bool = False,
    progress: bool = False,
    engine: str = "anndata",
    soma_block_size: int = 1024,
    obs_coords: Any | None = None,
    matched_n_obs_override: int | None = None,
) -> CellxgeneFetchResult:
    """Export a bounded AnnData sample from CELLxGENE Census.

    The function first queries only observation IDs, samples at most ``n_obs``
    cells locally, and then fetches AnnData for those coordinates. This keeps
    the acquisition path bounded even when the filter matches tens of millions
    of cells.
    """

    try:
        import cellxgene_census
        import numpy as np
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "missing optional CELLxGENE dependency. Install with "
            "`python -m pip install cellxgene-census tiledbsoma`."
        ) from exc

    if n_obs <= 0:
        raise ValueError("n_obs must be positive")
    if engine not in {"anndata", "soma-blockwise"}:
        raise ValueError(f"unknown CELLxGENE fetch engine: {engine}")
    if soma_block_size <= 0:
        raise ValueError("soma_block_size must be positive")

    output_h5ad = Path(output_h5ad)
    output_h5ad.parent.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    overall_start = perf_counter()

    effective_obs_columns = _with_required_columns(obs_columns, ("soma_joinid",))
    effective_var_columns = _with_required_columns(var_columns, ("soma_joinid", "feature_id", "feature_name"))

    explicit_obs_coords = obs_coords is not None
    if explicit_obs_coords:
        selected = np.asarray(obs_coords)
        matched_n_obs = int(matched_n_obs_override) if matched_n_obs_override is not None else int(len(selected))
        timings["obs_query"] = 0.0
        timings["obs_sampling"] = 0.0
    with cellxgene_census.open_soma(census_version=census_version) as census:
        if not explicit_obs_coords:
            _progress(progress, "querying CELLxGENE obs coordinates")
            start = perf_counter()
            obs_result = cellxgene_census.get_obs(
                census,
                organism,
                value_filter=obs_value_filter,
                column_names=list(effective_obs_columns),
            )
            obs = _to_pandas(obs_result)
            timings["obs_query"] = perf_counter() - start
            if "soma_joinid" not in obs.columns:
                raise ValueError("CELLxGENE obs query did not return soma_joinid")
            matched_n_obs = int(len(obs))
            _progress(progress, f"matched {matched_n_obs} cells; sampling {min(matched_n_obs, n_obs)}")
            start = perf_counter()
            selected = _sample_joinids(obs["soma_joinid"].to_numpy(), n_obs=n_obs, seed=seed, np=np)
            timings["obs_sampling"] = perf_counter() - start
        if dry_run_obs_only:
            result = CellxgeneFetchResult(
                output_h5ad=output_h5ad,
                manifest_path=Path(manifest_path) if manifest_path is not None else None,
                organism=organism,
                census_version=census_version,
                measurement_name=measurement_name,
                x_name=x_name,
                engine=engine,
                soma_block_size=soma_block_size if engine == "soma-blockwise" else None,
                requested_n_obs=int(n_obs),
                matched_n_obs=matched_n_obs,
                selected_n_obs=int(len(selected)),
                exported_n_obs=0,
                exported_n_vars=0,
                obs_value_filter=obs_value_filter,
                var_value_filter=var_value_filter,
                status="dry_run_obs_only",
                timings_seconds={**timings, "total": perf_counter() - overall_start},
            )
            _write_fetch_manifest(result, manifest_path)
            return result
        _progress(progress, f"exporting AnnData matrix from CELLxGENE using {engine}")
        start = perf_counter()
        if engine == "anndata":
            adata = cellxgene_census.get_anndata(
                census,
                organism=organism,
                measurement_name=measurement_name,
                X_name=x_name,
                obs_coords=selected.tolist(),
                obs_column_names=list(effective_obs_columns),
                var_value_filter=var_value_filter,
                var_column_names=list(effective_var_columns),
            )
        else:
            adata = _get_anndata_blockwise(
                census,
                organism=organism,
                measurement_name=measurement_name,
                x_name=x_name,
                obs_coords=selected,
                var_value_filter=var_value_filter,
                obs_column_names=effective_obs_columns,
                var_column_names=effective_var_columns,
                block_size=soma_block_size,
                progress=progress,
            )
        timings["anndata_export"] = perf_counter() - start

    adata.uns["bioframe_cellxgene_import"] = {
        "source": "CELLxGENE Census",
        "census_version": census_version,
        "organism": organism,
        "measurement_name": measurement_name,
        "x_name": x_name,
        "engine": engine,
        "soma_block_size": soma_block_size,
        "obs_value_filter": obs_value_filter,
        "var_value_filter": var_value_filter,
        "requested_n_obs": int(n_obs),
        "matched_n_obs": matched_n_obs,
        "exported_n_obs": int(adata.n_obs),
        "exported_n_vars": int(adata.n_vars),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _progress(progress, f"writing h5ad: {output_h5ad}")
    start = perf_counter()
    adata.write_h5ad(output_h5ad)
    timings["h5ad_write"] = perf_counter() - start
    timings["total"] = perf_counter() - overall_start

    result = CellxgeneFetchResult(
        output_h5ad=output_h5ad,
        manifest_path=Path(manifest_path) if manifest_path is not None else None,
        organism=organism,
        census_version=census_version,
        measurement_name=measurement_name,
        x_name=x_name,
        engine=engine,
        soma_block_size=soma_block_size if engine == "soma-blockwise" else None,
        requested_n_obs=int(n_obs),
        matched_n_obs=matched_n_obs,
        selected_n_obs=int(len(selected)),
        exported_n_obs=int(adata.n_obs),
        exported_n_vars=int(adata.n_vars),
        obs_value_filter=obs_value_filter,
        var_value_filter=var_value_filter,
        timings_seconds=timings,
    )
    _write_fetch_manifest(result, manifest_path)
    return result


def acquire_cellxgene_census_chunks(
    output_dir: Path,
    *,
    organism: str = "Homo sapiens",
    census_version: str = "stable",
    measurement_name: str = "RNA",
    x_name: str = "raw",
    n_obs: int = 1_000_000,
    chunk_size: int = 10_000,
    obs_value_filter: str | None = None,
    var_value_filter: str | None = None,
    obs_columns: tuple[str, ...] = (),
    var_columns: tuple[str, ...] = (),
    seed: int = 1,
    sampling_strategy: str = "contiguous",
    stratify_columns: tuple[str, ...] = (),
    engine: str = "anndata",
    soma_block_size: int = 1024,
    resume: bool = True,
    max_retries: int = 2,
    dry_run_plan_only: bool = False,
    min_free_bytes: int | None = None,
    progress: bool = False,
) -> CellxgeneAcquisitionResult:
    """Plan and optionally execute a resumable CELLxGENE acquisition run."""

    try:
        import cellxgene_census
        import numpy as np
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "missing optional CELLxGENE dependency. Install with "
            "`python -m pip install cellxgene-census tiledbsoma`."
        ) from exc

    if n_obs <= 0:
        raise ValueError("n_obs must be positive")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if sampling_strategy not in {"contiguous", "random", "stratified"}:
        raise ValueError(f"unknown CELLxGENE sampling strategy: {sampling_strategy}")
    if max_retries < 0:
        raise ValueError("max_retries must be non-negative")
    if min_free_bytes is not None and min_free_bytes < 0:
        raise ValueError("min_free_bytes must be non-negative")

    output_dir = Path(output_dir)
    chunks_dir = output_dir / "chunks"
    manifests_dir = output_dir / "chunk_manifests"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    manifests_dir.mkdir(parents=True, exist_ok=True)
    run_manifest_path = output_dir / "acquisition_manifest.json"
    timings: dict[str, float] = {}
    overall_start = perf_counter()
    effective_obs_columns = _with_required_columns(obs_columns + stratify_columns, ("soma_joinid",))
    effective_var_columns = _with_required_columns(var_columns, ("soma_joinid", "feature_id", "feature_name"))

    _progress(progress, "planning acquisition: querying CELLxGENE obs coordinates once")
    start = perf_counter()
    with cellxgene_census.open_soma(census_version=census_version) as census:
        obs_result = cellxgene_census.get_obs(
            census,
            organism,
            value_filter=obs_value_filter,
            column_names=list(effective_obs_columns),
        )
    obs = _to_pandas(obs_result)
    timings["obs_query"] = perf_counter() - start
    if "soma_joinid" not in obs.columns:
        raise ValueError("CELLxGENE obs query did not return soma_joinid")
    matched_n_obs = int(len(obs))
    _progress(progress, f"matched {matched_n_obs} cells; selecting {min(matched_n_obs, n_obs)}")

    start = perf_counter()
    selected = _select_joinids_for_acquisition(
        obs,
        n_obs=n_obs,
        seed=seed,
        strategy=sampling_strategy,
        stratify_columns=stratify_columns,
        np=np,
    )
    timings["obs_selection"] = perf_counter() - start
    chunk_arrays = _chunk_joinids(selected, chunk_size=chunk_size)
    _progress(progress, f"planned {len(chunk_arrays)} chunks")

    chunks: list[CellxgeneAcquisitionChunk] = []
    initial_storage_preflight = _cellxgene_storage_preflight(
        output_dir=output_dir,
        selected_n_obs=int(len(selected)),
        chunks=chunks,
        min_free_bytes=min_free_bytes,
    )
    if dry_run_plan_only:
        for chunk_index, joinids in enumerate(chunk_arrays):
            chunks.append(
                _planned_chunk_record(
                    chunk_index,
                    joinids,
                    chunks_dir=chunks_dir,
                    manifests_dir=manifests_dir,
                    status="planned",
                )
            )
        initial_storage_preflight = _cellxgene_storage_preflight(
            output_dir=output_dir,
            selected_n_obs=int(len(selected)),
            chunks=chunks,
            min_free_bytes=min_free_bytes,
        )
        result = CellxgeneAcquisitionResult(
            output_dir=output_dir,
            manifest_path=run_manifest_path,
            organism=organism,
            census_version=census_version,
            requested_n_obs=int(n_obs),
            matched_n_obs=matched_n_obs,
            selected_n_obs=int(len(selected)),
            chunk_size=int(chunk_size),
            sampling_strategy=sampling_strategy,
            status="planned",
            chunks=tuple(chunks),
            timings_seconds={**timings, "total": perf_counter() - overall_start},
            storage_preflight=initial_storage_preflight,
        )
        _write_acquisition_manifest(result)
        return result

    if initial_storage_preflight.get("status") == "low_space":
        result = CellxgeneAcquisitionResult(
            output_dir=output_dir,
            manifest_path=run_manifest_path,
            organism=organism,
            census_version=census_version,
            requested_n_obs=int(n_obs),
            matched_n_obs=matched_n_obs,
            selected_n_obs=int(len(selected)),
            chunk_size=int(chunk_size),
            sampling_strategy=sampling_strategy,
            status="blocked_storage_preflight",
            chunks=tuple(chunks),
            timings_seconds={**timings, "total": perf_counter() - overall_start},
            storage_preflight=initial_storage_preflight,
        )
        _write_acquisition_manifest(result)
        _raise_if_storage_preflight_blocks(initial_storage_preflight)

    for chunk_index, joinids in enumerate(chunk_arrays):
        chunk_record = _planned_chunk_record(
            chunk_index,
            joinids,
            chunks_dir=chunks_dir,
            manifests_dir=manifests_dir,
            status="pending",
        )
        if resume and _chunk_is_complete(chunk_record.output_h5ad, chunk_record.manifest_path):
            _progress(progress, f"skipping complete chunk {chunk_index}")
            chunk_data = json.loads(chunk_record.manifest_path.read_text(encoding="utf-8"))
            chunks.append(
                CellxgeneAcquisitionChunk(
                    chunk_index=chunk_index,
                    output_h5ad=chunk_record.output_h5ad,
                    manifest_path=chunk_record.manifest_path,
                    n_obs=chunk_record.n_obs,
                    first_soma_joinid=chunk_record.first_soma_joinid,
                    last_soma_joinid=chunk_record.last_soma_joinid,
                    status="skipped",
                    fetch_result=chunk_data,
                )
            )
            continue
        _progress(progress, f"fetching chunk {chunk_index + 1}/{len(chunk_arrays)} n_obs={len(joinids)}")
        try:
            fetch_result = _fetch_chunk_with_retries(
                output_h5ad=chunk_record.output_h5ad,
                organism=organism,
                census_version=census_version,
                measurement_name=measurement_name,
                x_name=x_name,
                n_obs=int(len(joinids)),
                obs_value_filter=obs_value_filter,
                var_value_filter=var_value_filter,
                obs_columns=effective_obs_columns,
                var_columns=effective_var_columns,
                seed=seed,
                manifest_path=chunk_record.manifest_path,
                progress=progress,
                engine=engine,
                soma_block_size=soma_block_size,
                obs_coords=joinids,
                matched_n_obs=matched_n_obs,
                max_retries=max_retries,
            )
            chunks.append(
                CellxgeneAcquisitionChunk(
                    chunk_index=chunk_index,
                    output_h5ad=chunk_record.output_h5ad,
                    manifest_path=chunk_record.manifest_path,
                    n_obs=int(len(joinids)),
                    first_soma_joinid=_first_joinid(joinids),
                    last_soma_joinid=_last_joinid(joinids),
                    status="ok",
                    fetch_result=fetch_result.to_dict(),
                )
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            error_record = CellxgeneAcquisitionChunk(
                chunk_index=chunk_index,
                output_h5ad=chunk_record.output_h5ad,
                manifest_path=chunk_record.manifest_path,
                n_obs=int(len(joinids)),
                first_soma_joinid=_first_joinid(joinids),
                last_soma_joinid=_last_joinid(joinids),
                status="error",
                error=error,
            )
            chunks.append(error_record)
            error_record.manifest_path.write_text(
                json.dumps(error_record.to_dict(), indent=2, sort_keys=True),
                encoding="utf-8",
            )
            break

    timings["total"] = perf_counter() - overall_start
    status = "ok" if all(chunk.status in {"ok", "skipped"} for chunk in chunks) else "error"
    result = CellxgeneAcquisitionResult(
        output_dir=output_dir,
        manifest_path=run_manifest_path,
        organism=organism,
        census_version=census_version,
        requested_n_obs=int(n_obs),
        matched_n_obs=matched_n_obs,
        selected_n_obs=int(len(selected)),
        chunk_size=int(chunk_size),
        sampling_strategy=sampling_strategy,
        status=status,
        chunks=tuple(chunks),
        timings_seconds=timings,
        storage_preflight=_cellxgene_storage_preflight(
            output_dir=output_dir,
            selected_n_obs=int(len(selected)),
            chunks=chunks,
            min_free_bytes=min_free_bytes,
        ),
    )
    _write_acquisition_manifest(result)
    return result


def summarize_cellxgene_acquisition(manifest_path: Path) -> CellxgeneAcquisitionSummary:
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    chunks = list(data.get("chunks", []))
    completed = [
        chunk
        for chunk in chunks
        if chunk.get("status") in {"ok", "skipped"}
        and isinstance(chunk.get("fetch_result"), dict)
        and chunk["fetch_result"].get("status") == "ok"
    ]
    failed = [chunk for chunk in chunks if chunk.get("status") == "error"]
    x_export_seconds = [
        float(chunk["fetch_result"]["timings_seconds"]["anndata_export"])
        for chunk in completed
        if "anndata_export" in chunk["fetch_result"].get("timings_seconds", {})
    ]
    chunk_total_seconds = [
        float(chunk["fetch_result"]["timings_seconds"]["total"])
        for chunk in completed
        if "total" in chunk["fetch_result"].get("timings_seconds", {})
    ]
    completed_n_obs = sum(int(chunk.get("n_obs", 0)) for chunk in completed)
    mean_x = _mean_or_none(x_export_seconds)
    mean_total = _mean_or_none(chunk_total_seconds)
    per_cell = (sum(x_export_seconds) / completed_n_obs) if completed_n_obs and x_export_seconds else None
    chunk_size = int(data.get("chunk_size", 0))
    estimated_by_chunk = None
    if mean_x is not None and chunk_size > 0:
        import math

        estimated_by_chunk = float(math.ceil(1_000_000 / chunk_size) * mean_x)
    estimated_by_cell = float(per_cell * 1_000_000) if per_cell is not None else None
    storage_preflight = _cellxgene_storage_preflight_from_manifest(data, manifest_path=Path(manifest_path))
    return CellxgeneAcquisitionSummary(
        manifest_path=Path(manifest_path),
        status=str(data.get("status", "unknown")),
        requested_n_obs=int(data.get("requested_n_obs", 0)),
        selected_n_obs=int(data.get("selected_n_obs", 0)),
        chunk_size=chunk_size,
        total_chunks=len(chunks),
        completed_chunks=len(completed),
        failed_chunks=len(failed),
        completed_n_obs=completed_n_obs,
        mean_x_export_seconds=mean_x,
        mean_x_export_seconds_per_cell=per_cell,
        mean_chunk_total_seconds=mean_total,
        estimated_seconds_for_1m_by_chunk_mean=estimated_by_chunk,
        estimated_seconds_for_1m_by_per_cell_mean=estimated_by_cell,
        storage_preflight=storage_preflight,
    )


def _cellxgene_storage_preflight(
    *,
    output_dir: Path,
    selected_n_obs: int,
    chunks: list[CellxgeneAcquisitionChunk],
    min_free_bytes: int | None = None,
) -> dict[str, Any]:
    """Estimate acquisition scratch needs from completed chunk payloads."""

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(output_dir)
    completed_payloads: list[tuple[int, int]] = []
    for chunk in chunks:
        if chunk.status not in {"ok", "skipped"}:
            continue
        if not chunk.output_h5ad.exists():
            continue
        completed_payloads.append((int(chunk.n_obs), int(chunk.output_h5ad.stat().st_size)))
    completed_n_obs = sum(n_obs for n_obs, _ in completed_payloads)
    completed_bytes = sum(size for _, size in completed_payloads)
    bytes_per_obs = (completed_bytes / completed_n_obs) if completed_n_obs else None
    estimated_total_bytes = int(bytes_per_obs * selected_n_obs) if bytes_per_obs is not None else None
    safety_factor = 1.25
    recommended_free_bytes = int(estimated_total_bytes * safety_factor) if estimated_total_bytes is not None else None
    effective_required_free_bytes = max(
        value for value in (recommended_free_bytes, min_free_bytes) if value is not None
    ) if recommended_free_bytes is not None or min_free_bytes is not None else None
    if effective_required_free_bytes is None:
        status = "unknown"
        reason = "no_completed_chunks_for_size_estimate"
    elif usage.free >= effective_required_free_bytes:
        status = "ok"
        reason = "free_space_meets_estimate"
    else:
        status = "low_space"
        reason = "free_space_below_estimate"
    return {
        "status": status,
        "reason": reason,
        "output_dir": str(output_dir),
        "filesystem_total_bytes": int(usage.total),
        "filesystem_free_bytes": int(usage.free),
        "filesystem_used_bytes": int(usage.used),
        "selected_n_obs": int(selected_n_obs),
        "completed_chunk_count": len(completed_payloads),
        "completed_n_obs": int(completed_n_obs),
        "completed_payload_bytes": int(completed_bytes),
        "estimated_payload_bytes_per_obs": bytes_per_obs,
        "estimated_total_payload_bytes": estimated_total_bytes,
        "safety_factor": safety_factor,
        "recommended_free_bytes": recommended_free_bytes,
        "min_free_bytes": min_free_bytes,
        "effective_required_free_bytes": effective_required_free_bytes,
    }


def _cellxgene_storage_preflight_from_manifest(data: dict[str, Any], *, manifest_path: Path) -> dict[str, Any]:
    chunks: list[CellxgeneAcquisitionChunk] = []
    for chunk in data.get("chunks", []):
        if not isinstance(chunk, dict):
            continue
        chunks.append(
            CellxgeneAcquisitionChunk(
                chunk_index=int(chunk.get("chunk_index") or 0),
                output_h5ad=Path(str(chunk.get("output_h5ad") or "")),
                manifest_path=Path(str(chunk.get("manifest_path") or "")),
                n_obs=int(chunk.get("n_obs") or 0),
                first_soma_joinid=chunk.get("first_soma_joinid"),
                last_soma_joinid=chunk.get("last_soma_joinid"),
                status=str(chunk.get("status") or "unknown"),
                error=chunk.get("error"),
                fetch_result=chunk.get("fetch_result") if isinstance(chunk.get("fetch_result"), dict) else None,
            )
        )
    output_dir = Path(str(data.get("output_dir") or manifest_path.parent))
    return _cellxgene_storage_preflight(
        output_dir=output_dir,
        selected_n_obs=int(data.get("selected_n_obs") or 0),
        chunks=chunks,
    )


def _raise_if_storage_preflight_blocks(storage_preflight: dict[str, Any]) -> None:
    if storage_preflight.get("status") != "low_space":
        return
    free_bytes = storage_preflight.get("filesystem_free_bytes")
    required_bytes = storage_preflight.get("effective_required_free_bytes")
    raise RuntimeError(
        "CELLxGENE acquisition storage preflight failed: "
        f"free_bytes={free_bytes}, required_bytes={required_bytes}, "
        f"reason={storage_preflight.get('reason')}"
    )


def _sample_joinids(joinids: Any, *, n_obs: int, seed: int, np: Any) -> Any:
    if len(joinids) == 0:
        raise ValueError("CELLxGENE obs query returned no cells")
    if len(joinids) <= n_obs:
        return np.asarray(joinids)
    rng = np.random.default_rng(seed)
    selected = rng.choice(joinids, size=n_obs, replace=False)
    return np.sort(selected)


def _fetch_chunk_with_retries(
    *,
    output_h5ad: Path,
    organism: str,
    census_version: str,
    measurement_name: str,
    x_name: str,
    n_obs: int,
    obs_value_filter: str | None,
    var_value_filter: str | None,
    obs_columns: tuple[str, ...],
    var_columns: tuple[str, ...],
    seed: int,
    manifest_path: Path,
    progress: bool,
    engine: str,
    soma_block_size: int,
    obs_coords: Any,
    matched_n_obs: int,
    max_retries: int,
) -> CellxgeneFetchResult:
    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            if attempt:
                _progress(progress, f"retrying chunk after error; attempt {attempt + 1}/{max_retries + 1}")
            return fetch_cellxgene_census_h5ad(
                output_h5ad,
                organism=organism,
                census_version=census_version,
                measurement_name=measurement_name,
                x_name=x_name,
                n_obs=n_obs,
                obs_value_filter=obs_value_filter,
                var_value_filter=var_value_filter,
                obs_columns=obs_columns,
                var_columns=var_columns,
                seed=seed,
                manifest_path=manifest_path,
                progress=progress,
                engine=engine,
                soma_block_size=soma_block_size,
                obs_coords=obs_coords,
                matched_n_obs_override=matched_n_obs,
            )
        except Exception as exc:
            last_error = exc
            if attempt >= max_retries:
                raise
    assert last_error is not None
    raise last_error


def _select_joinids_for_acquisition(
    obs: Any,
    *,
    n_obs: int,
    seed: int,
    strategy: str,
    stratify_columns: tuple[str, ...],
    np: Any,
) -> Any:
    joinids = np.asarray(obs["soma_joinid"].to_numpy())
    if len(joinids) <= n_obs:
        return np.sort(joinids)
    if strategy == "contiguous":
        return np.sort(joinids)[:n_obs]
    if strategy == "random":
        return _sample_joinids(joinids, n_obs=n_obs, seed=seed, np=np)
    missing = [column for column in stratify_columns if column not in obs.columns]
    if missing:
        raise ValueError(f"stratified acquisition missing obs columns: {missing}")
    if not stratify_columns:
        raise ValueError("stratified acquisition requires --stratify-columns")
    rng = np.random.default_rng(seed)
    selected_chunks = []
    grouped = obs.groupby(list(stratify_columns), dropna=False, observed=True)
    per_group = max(1, int(np.ceil(n_obs / max(1, len(grouped)))))
    for _, group in grouped:
        values = group["soma_joinid"].to_numpy()
        take = min(per_group, len(values))
        if take:
            selected_chunks.append(rng.choice(values, size=take, replace=False))
    if not selected_chunks:
        raise ValueError("stratified acquisition selected no cells")
    selected = np.concatenate(selected_chunks)
    if len(selected) > n_obs:
        selected = rng.choice(selected, size=n_obs, replace=False)
    return np.sort(selected)


def _chunk_joinids(joinids: Any, *, chunk_size: int) -> list[Any]:
    return [joinids[start : start + chunk_size] for start in range(0, len(joinids), chunk_size)]


def _mean_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return float(sum(values) / len(values))


def _with_required_columns(columns: tuple[str, ...], required: tuple[str, ...]) -> tuple[str, ...]:
    result = list(columns)
    for column in required:
        if column not in result:
            result.insert(0, column)
    return tuple(result)


def _to_pandas(value: Any) -> Any:
    if hasattr(value, "concat"):
        value = value.concat()
    if hasattr(value, "to_pandas"):
        return value.to_pandas()
    return value


def _write_fetch_manifest(result: CellxgeneFetchResult, manifest_path: Path | None) -> None:
    if manifest_path is None:
        return
    Path(manifest_path).parent.mkdir(parents=True, exist_ok=True)
    Path(manifest_path).write_text(json.dumps(result.to_dict(), indent=2, sort_keys=True), encoding="utf-8")


def _write_acquisition_manifest(result: CellxgeneAcquisitionResult) -> None:
    result.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    result.manifest_path.write_text(json.dumps(result.to_dict(), indent=2, sort_keys=True), encoding="utf-8")


def _planned_chunk_record(
    chunk_index: int,
    joinids: Any,
    *,
    chunks_dir: Path,
    manifests_dir: Path,
    status: str,
) -> CellxgeneAcquisitionChunk:
    return CellxgeneAcquisitionChunk(
        chunk_index=chunk_index,
        output_h5ad=chunks_dir / f"chunk_{chunk_index:06d}.h5ad",
        manifest_path=manifests_dir / f"chunk_{chunk_index:06d}.json",
        n_obs=int(len(joinids)),
        first_soma_joinid=_first_joinid(joinids),
        last_soma_joinid=_last_joinid(joinids),
        status=status,
    )


def _chunk_is_complete(output_h5ad: Path, manifest_path: Path) -> bool:
    if not output_h5ad.exists() or not manifest_path.exists():
        return False
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return data.get("status") == "ok" and int(data.get("exported_n_obs", 0)) > 0


def _first_joinid(joinids: Any) -> int | None:
    if len(joinids) == 0:
        return None
    return int(joinids[0])


def _last_joinid(joinids: Any) -> int | None:
    if len(joinids) == 0:
        return None
    return int(joinids[-1])


def _progress(enabled: bool, message: str) -> None:
    if enabled:
        print(f"[cellxgene] {message}", file=sys.stderr, flush=True)


def _get_anndata_blockwise(
    census: Any,
    *,
    organism: str,
    measurement_name: str,
    x_name: str,
    obs_coords: Any,
    var_value_filter: str | None,
    obs_column_names: tuple[str, ...],
    var_column_names: tuple[str, ...],
    block_size: int,
    progress: bool,
) -> Any:
    import anndata as ad
    import numpy as np
    import pandas as pd
    import tiledbsoma as soma
    from scipy import sparse

    from cellxgene_census._experiment import _get_experiment

    exp = _get_experiment(census, organism)
    obs_coords = np.asarray(obs_coords)
    with exp.axis_query(
        measurement_name,
        obs_query=soma.AxisQuery(coords=(obs_coords,)),
        var_query=soma.AxisQuery(value_filter=var_value_filter, coords=(slice(None),)),
    ) as query:
        obs_table = query.obs(column_names=list(obs_column_names)).concat()
        var_table = query.var(column_names=list(var_column_names)).concat()
        obs = obs_table.to_pandas()
        var = var_table.to_pandas()
        if "soma_joinid" not in obs.columns or "soma_joinid" not in var.columns:
            raise ValueError("blockwise CELLxGENE export requires soma_joinid in obs and var metadata")

        var_joinids = np.asarray(query.var_joinids().to_numpy())
        x_chunks = []
        obs_joinid_chunks = []
        nnz = 0
        for chunk_index, (matrix, coords) in enumerate(
            query.X(x_name).blockwise(axis=0, size=block_size).scipy()
        ):
            if matrix.shape[0] == 0:
                continue
            chunk_obs_joinids = np.asarray(coords[0])
            obs_joinid_chunks.append(chunk_obs_joinids)
            x_chunks.append(matrix.tocsr())
            nnz += int(matrix.nnz)
            if chunk_index == 0 or (chunk_index + 1) % 10 == 0:
                _progress(
                    progress,
                    f"read block {chunk_index + 1}: rows={matrix.shape[0]} cols={matrix.shape[1]} cumulative_nnz={nnz}",
                )

        if not x_chunks:
            x_matrix = sparse.csr_matrix((0, len(var_joinids)), dtype="float32")
            obs_joinids = np.asarray([], dtype=obs_coords.dtype)
        else:
            x_matrix = sparse.vstack(x_chunks, format="csr")
            obs_joinids = np.concatenate(obs_joinid_chunks)

    obs = _reindex_axis_frame(obs, obs_joinids, id_column="soma_joinid", pd=pd)
    var = _reindex_axis_frame(var, var_joinids, id_column="soma_joinid", pd=pd)
    obs.index = obs.index.astype(str)
    var.index = var.index.astype(str)
    return ad.AnnData(X=x_matrix, obs=obs, var=var)


def _reindex_axis_frame(frame: Any, joinids: Any, *, id_column: str, pd: Any) -> Any:
    indexed = frame.drop_duplicates(subset=[id_column], keep="first").set_index(id_column, drop=False)
    ordered = indexed.reindex(joinids)
    if ordered[id_column].isna().any():
        raise ValueError(f"axis metadata missing {id_column} values needed for matrix alignment")
    ordered.index = pd.Index(ordered[id_column].astype(str), name=None)
    return ordered
