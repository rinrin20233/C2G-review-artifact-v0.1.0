"""Local web application server for BioFrame evaluation workflows."""

from __future__ import annotations

import argparse
import html
import json
import mimetypes
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import default
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.parse import unquote, urlparse

from bioframe.h5ad import inspect_h5ad
from bioframe.materialize import materialize_h5ad_analysis


ROOT = Path(__file__).resolve().parents[2]
SITE_DIR = ROOT / "site"
DEFAULT_STATE_DIR = ROOT / ".bioframe_web"


@dataclass(frozen=True)
class UploadedPart:
    field_name: str
    filename: str | None
    content_type: str
    data: bytes


def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 8899,
    site_dir: Path = SITE_DIR,
    state_dir: Path = DEFAULT_STATE_DIR,
) -> None:
    """Serve the BioFrame evaluation console and local JSON API."""

    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "uploads").mkdir(exist_ok=True)
    (state_dir / "datasets").mkdir(exist_ok=True)
    (state_dir / "jobs").mkdir(exist_ok=True)

    class Handler(BioFrameWebHandler):
        pass

    Handler.site_dir = site_dir
    Handler.state_dir = state_dir
    server = ThreadingHTTPServer((host, int(port)), Handler)
    print(f"BioFrame Evaluation Console: http://{host}:{port}")
    print(f"State directory: {state_dir}")
    server.serve_forever()


class BioFrameWebHandler(SimpleHTTPRequestHandler):
    """Static file handler with small JSON APIs for local evaluation."""

    site_dir: Path = SITE_DIR
    state_dir: Path = DEFAULT_STATE_DIR

    def translate_path(self, path: str) -> str:
        parsed = urlparse(path)
        rel = unquote(parsed.path).lstrip("/") or "index.html"
        safe = Path(rel)
        if safe.is_absolute() or ".." in safe.parts:
            return str(self.site_dir / "index.html")
        return str(self.site_dir / safe)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._write_json({"status": "ok", "service": "bioframe.webapp"})
            return
        if parsed.path == "/api/datasets":
            self._write_json({"datasets": _list_datasets(self.state_dir)})
            return
        if parsed.path == "/api/jobs":
            self._write_json({"jobs": _list_jobs(self.state_dir)})
            return
        if parsed.path.startswith("/api/jobs/"):
            job_id = parsed.path.rsplit("/", 1)[-1]
            path = self.state_dir / "jobs" / _safe_id(job_id) / "job.json"
            if not path.exists():
                self._write_json({"error": "job not found", "job_id": job_id}, status=HTTPStatus.NOT_FOUND)
                return
            self._write_json(_read_json(path))
            return
        if parsed.path.startswith("/artifacts/jobs/"):
            self._serve_job_artifact(parsed.path)
            return
        super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path.startswith("/artifacts/jobs/"):
            self._serve_job_artifact(parsed.path, head_only=True)
            return
        super().do_HEAD()

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/upload":
                self._write_json(_handle_upload(self))
                return
            if parsed.path == "/api/eval-run":
                payload = self._read_json_body()
                self._write_json(_handle_eval_run(self.state_dir, payload))
                return
        except Exception as exc:  # pragma: no cover - defensive server boundary
            self._write_json(
                {"error": f"{type(exc).__name__}: {exc}"},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return
        self._write_json({"error": "unknown endpoint"}, status=HTTPStatus.NOT_FOUND)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        body = self.rfile.read(length)
        if not body:
            return {}
        return json.loads(body.decode("utf-8"))

    def _write_json(self, payload: dict[str, Any], *, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_job_artifact(self, request_path: str, *, head_only: bool = False) -> None:
        parts = request_path.strip("/").split("/")
        if len(parts) != 4:
            self.send_error(int(HTTPStatus.NOT_FOUND), "artifact not found")
            return
        _, _, job_id, filename = parts
        safe_job_id = _safe_id(job_id)
        safe_filename = _safe_filename(filename)
        path = self.state_dir / "jobs" / safe_job_id / safe_filename
        if not path.exists() or not path.is_file():
            self.send_error(int(HTTPStatus.NOT_FOUND), "artifact not found")
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        body = path.read_bytes()
        self.send_response(int(HTTPStatus.OK))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)


def _handle_upload(handler: BioFrameWebHandler) -> dict[str, Any]:
    content_type = handler.headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type:
        raise ValueError("upload requires multipart/form-data")
    length = int(handler.headers.get("Content-Length") or "0")
    body = handler.rfile.read(length)
    parts = _parse_multipart(content_type, body)
    fields = {
        part.field_name: part.data.decode("utf-8", errors="replace")
        for part in parts
        if part.filename is None
    }
    file_parts = [part for part in parts if part.filename]
    if not file_parts:
        raise ValueError("no uploaded file parts found")

    dataset_id = _safe_id(fields.get("dataset_id") or Path(file_parts[0].filename or "dataset").stem)
    upload_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    upload_dir = handler.state_dir / "uploads" / upload_id
    upload_dir.mkdir(parents=True, exist_ok=True)

    saved_files: list[dict[str, Any]] = []
    for part in file_parts:
        filename = _safe_filename(part.filename or "upload.bin")
        path = upload_dir / filename
        path.write_bytes(part.data)
        saved_files.append(
            {
                "filename": filename,
                "path": str(path),
                "content_type": part.content_type,
                "size_bytes": len(part.data),
            }
        )

    primary = Path(saved_files[0]["path"])
    dataset = {
        "dataset_id": dataset_id,
        "upload_id": upload_id,
        "analysis_type": fields.get("analysis_type", "single_cell"),
        "scenario_id": fields.get("scenario_id", ""),
        "created_at": _now(),
        "files": saved_files,
        "source_path": str(primary),
        "source_format": _infer_source_format(primary, len(saved_files)),
        "status": "uploaded",
    }
    if primary.suffix.lower() == ".h5ad":
        dataset.update(_quick_h5ad_summary(primary, dataset_id=dataset_id))
    else:
        dataset["summary"] = {
            "message": "SpatialData or generic bundle uploaded; schema inspection is deferred to the spatial importer.",
            "file_count": len(saved_files),
        }

    path = handler.state_dir / "datasets" / f"{dataset_id}.json"
    _write_json(path, dataset)
    return {"status": "uploaded", "dataset": dataset}


def _handle_eval_run(state_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    started = perf_counter()
    dataset_id = _safe_id(str(payload.get("dataset_id") or "demo_dataset"))
    scenario_id = str(payload.get("scenario_id") or "single_h5ad_100k")
    route = str(payload.get("route") or "bioframe")
    materialize = bool(payload.get("materialize"))
    dataset_path = state_dir / "datasets" / f"{dataset_id}.json"
    dataset = _read_json(dataset_path) if dataset_path.exists() else None

    job_id = f"job_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    job_dir = state_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    steps: list[dict[str, Any]] = []
    materialized: dict[str, Any] | None = None
    if route == "bioframe" and materialize and dataset and dataset.get("source_format") == "h5ad":
        step_start = perf_counter()
        output_dir = state_dir / "materialized" / dataset_id
        result = materialize_h5ad_analysis(
            Path(str(dataset["source_path"])),
            output_dir,
            dataset_id=dataset_id,
            profile="analysis",
            metadata_index="online",
        )
        materialized = result.to_dict()
        steps.append(
            {
                "step": "materialize_h5ad_analysis",
                "seconds": perf_counter() - step_start,
                "result": materialized,
            }
        )
    else:
        steps.append(
            {
                "step": "plan",
                "seconds": 0.0,
                "result": "materialization skipped; run with materialize=true for a real BioFrame layout build",
            }
        )

    report = _build_report_html(
        job_id=job_id,
        scenario_id=scenario_id,
        route=route,
        dataset=dataset,
        materialized=materialized,
    )
    report_path = job_dir / "report.html"
    report_path.write_text(report, encoding="utf-8")

    job = {
        "job_id": job_id,
        "status": "complete",
        "created_at": _now(),
        "scenario_id": scenario_id,
        "route": route,
        "dataset_id": dataset_id,
        "dataset": dataset,
        "requested": payload,
        "steps": steps,
        "artifacts": {
            "job_json": str(job_dir / "job.json"),
            "report_html": str(report_path),
            "job_json_url": f"/api/jobs/{job_id}",
            "report_html_url": f"/artifacts/jobs/{job_id}/report.html",
        },
        "metrics": _planned_metrics(route=route, dataset=dataset, materialized=materialized),
        "seconds": perf_counter() - started,
    }
    _write_json(job_dir / "job.json", job)
    return job


def _parse_multipart(content_type: str, body: bytes) -> list[UploadedPart]:
    message = BytesParser(policy=default).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    )
    if not message.is_multipart():
        raise ValueError("request body is not multipart")
    parts: list[UploadedPart] = []
    for part in message.iter_parts():
        disposition = part.get("Content-Disposition", "")
        params = dict(part.get_params(header="Content-Disposition") or [])
        field_name = str(params.get("name") or "")
        filename = params.get("filename")
        parts.append(
            UploadedPart(
                field_name=field_name,
                filename=str(filename) if filename is not None else None,
                content_type=part.get_content_type(),
                data=part.get_payload(decode=True) or b"",
            )
        )
    return parts


def _quick_h5ad_summary(path: Path, *, dataset_id: str) -> dict[str, Any]:
    plan = inspect_h5ad(path, dataset_id=dataset_id)
    try:
        import h5py

        with h5py.File(path, "r") as handle:
            n_obs = _axis_length(handle, "obs")
            n_vars = _axis_length(handle, "var")
            obs_columns = list(handle.get("obs", {}).keys()) if "obs" in handle else []
            var_columns = list(handle.get("var", {}).keys()) if "var" in handle else []
            obsm_keys = list(handle.get("obsm", {}).keys()) if "obsm" in handle else []
            uns_keys = list(handle.get("uns", {}).keys()) if "uns" in handle else []
    except Exception as exc:
        return {
            "summary": {"error": f"{type(exc).__name__}: {exc}"},
            "interop_blocked_reasons": list(plan.blocked_reasons),
        }
    return {
        "n_obs": int(n_obs),
        "n_vars": int(n_vars),
        "summary": {
            "shape": [int(n_obs), int(n_vars)],
            "obs_columns": obs_columns[:64],
            "var_columns": var_columns[:64],
            "obsm_keys": obsm_keys,
            "uns_keys": uns_keys[:64],
            "interop_blocked_reasons": list(plan.blocked_reasons),
        },
    }


def _axis_length(handle: Any, axis: str) -> int:
    if axis not in handle:
        return 0
    group = handle[axis]
    index_key = group.attrs.get("_index", "_index")
    if index_key in group:
        return int(group[index_key].shape[0])
    for key in group.keys():
        try:
            return int(group[key].shape[0])
        except Exception:
            continue
    return 0


def _planned_metrics(
    *,
    route: str,
    dataset: dict[str, Any] | None,
    materialized: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "route": route,
        "dataset_shape": dataset.get("summary", {}).get("shape") if dataset else None,
        "materialized": materialized is not None,
        "open_latency_target": "milliseconds for BioFrame manifest; source-dependent for baseline",
        "memory_target": "bounded online query memory for BioFrame; source-object dependent for baseline",
        "report_modules": [
            "clustering",
            "cell_type_annotation",
            "marker_visualization",
            "pathway_visualization",
            "cell_communication",
            "spatial_overlay_if_available",
        ],
    }


def _build_report_html(
    *,
    job_id: str,
    scenario_id: str,
    route: str,
    dataset: dict[str, Any] | None,
    materialized: dict[str, Any] | None,
) -> str:
    dataset_title = dataset.get("dataset_id") if dataset else "demo_dataset"
    shape = dataset.get("summary", {}).get("shape") if dataset else None
    rows = [
        ("Job", job_id),
        ("Scenario", scenario_id),
        ("Route", route),
        ("Dataset", dataset_title),
        ("Shape", " x ".join(map(str, shape)) if shape else "unknown"),
        ("Materialized", "yes" if materialized else "not requested"),
    ]
    body = "\n".join(
        f"<tr><th>{html.escape(str(key))}</th><td>{html.escape(str(value))}</td></tr>"
        for key, value in rows
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>BioFrame Evaluation Report {html.escape(job_id)}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 32px; color: #17211f; }}
    table {{ border-collapse: collapse; min-width: 520px; }}
    th, td {{ border: 1px solid #d8ded8; padding: 10px 12px; text-align: left; }}
    th {{ background: #eef3f0; }}
    section {{ margin-top: 24px; max-width: 880px; }}
  </style>
</head>
<body>
  <h1>BioFrame Evaluation Report</h1>
  <table>{body}</table>
  <section>
    <h2>Analysis Modules</h2>
    <p>This report shell records the modules required for product acceptance:
    clustering, cell type annotation, marker visualization, pathway
    visualization, cell communication, and spatial overlays when spatial data
    is available.</p>
  </section>
</body>
</html>
"""


def _list_datasets(state_dir: Path) -> list[dict[str, Any]]:
    datasets = []
    for path in sorted((state_dir / "datasets").glob("*.json")):
        datasets.append(_read_json(path))
    return datasets


def _list_jobs(state_dir: Path) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    for path in sorted((state_dir / "jobs").glob("*/job.json"), reverse=True):
        payload = _read_json(path)
        jobs.append(
            {
                "job_id": payload.get("job_id"),
                "status": payload.get("status"),
                "created_at": payload.get("created_at"),
                "scenario_id": payload.get("scenario_id"),
                "route": payload.get("route"),
                "dataset_id": payload.get("dataset_id"),
                "seconds": payload.get("seconds"),
                "artifacts": payload.get("artifacts", {}),
            }
        )
    return jobs


def _infer_source_format(path: Path, file_count: int) -> str:
    suffix = path.suffix.lower()
    if suffix == ".h5ad":
        return "h5ad"
    if suffix in {".zarr", ".zip"} or file_count > 1:
        return "spatial_bundle"
    return suffix.lstrip(".") or "unknown"


def _safe_filename(value: str) -> str:
    name = Path(value).name
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return name or "upload.bin"


def _safe_id(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return safe or "dataset"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bioframe-webapp")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--site-dir", type=Path, default=SITE_DIR)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    args = parser.parse_args(argv)
    serve(host=args.host, port=args.port, site_dir=args.site_dir, state_dir=args.state_dir)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
