#!/usr/bin/env python
"""Upload a verified public collection archive to Zenodo or Zenodo Sandbox."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


ZENODO_API = "https://zenodo.org/api"
ZENODO_SANDBOX_API = "https://sandbox.zenodo.org/api"


class ZenodoHttpClient(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        token: str,
        json_body: dict[str, Any] | None = None,
        file_path: Path | None = None,
    ) -> tuple[int, dict[str, Any]]:
        ...


class UrllibZenodoClient:
    def request(
        self,
        method: str,
        url: str,
        *,
        token: str,
        json_body: dict[str, Any] | None = None,
        file_path: Path | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {token}"}
        data = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(json_body).encode("utf-8")
        elif file_path is not None:
            data = file_path.read_bytes()
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request) as response:
                body = response.read()
                return response.status, json.loads(body.decode("utf-8")) if body else {}
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                payload = {"message": body}
            raise RuntimeError(f"Zenodo API {method} {url} failed with {exc.code}: {payload}") from exc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deposition_metadata", type=Path)
    parser.add_argument("--token-env", default="ZENODO_ACCESS_TOKEN")
    parser.add_argument("--token")
    parser.add_argument("--production", action="store_true", help="Use zenodo.org instead of sandbox.zenodo.org.")
    parser.add_argument("--execute", action="store_true", help="Perform network upload. Omit for dry-run.")
    parser.add_argument("--publish", action="store_true", help="Publish the deposition after upload.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--publication-record-output", type=Path)
    parser.add_argument("--publication-index", type=Path)
    args = parser.parse_args()

    token = args.token or os.environ.get(args.token_env)
    report = upload_public_collection_to_zenodo(
        args.deposition_metadata,
        token=token,
        sandbox=not args.production,
        execute=args.execute,
        publish=args.publish,
        publication_record_output=args.publication_record_output,
        publication_index=args.publication_index,
    )
    output = args.output or args.deposition_metadata.with_name(
        args.deposition_metadata.name.replace(".deposition_metadata.json", ".zenodo_upload_report.json")
    )
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "json": str(output)}, sort_keys=True))


def upload_public_collection_to_zenodo(
    deposition_metadata_path: Path,
    *,
    token: str | None,
    sandbox: bool = True,
    execute: bool = False,
    publish: bool = False,
    http_client: ZenodoHttpClient | None = None,
    publication_record_output: Path | None = None,
    publication_index: Path | None = None,
) -> dict[str, Any]:
    deposition_metadata_path = deposition_metadata_path.resolve()
    metadata = _read_json(deposition_metadata_path)
    if metadata.get("status") != "ready_for_deposition":
        raise ValueError(f"deposition metadata is not ready_for_deposition: {metadata.get('status')}")
    archive = metadata.get("archive", {})
    if not isinstance(archive, dict) or not archive.get("path") or not archive.get("sha256"):
        raise ValueError("deposition metadata archive block is incomplete")
    archive_path = Path(str(archive["path"])).expanduser()
    if not archive_path.exists():
        raise FileNotFoundError(f"archive tarball not found: {archive_path}")
    archive_sha = _sha256_file(archive_path)
    if archive_sha != archive.get("sha256"):
        raise ValueError("archive sha256 does not match deposition metadata")

    base_url = ZENODO_SANDBOX_API if sandbox else ZENODO_API
    planned = [
        {"method": "POST", "url": f"{base_url}/deposit/depositions", "purpose": "create_empty_deposition"},
        {"method": "PUT", "url": "<bucket>/<archive_filename>", "purpose": "upload_archive_tarball"},
        {"method": "PUT", "url": "<deposition_self>", "purpose": "write_zenodo_metadata"},
    ]
    if publish:
        planned.append({"method": "POST", "url": "<deposition_publish>", "purpose": "publish_deposition"})
    if not execute:
        return {
            "schema_version": "bioframe.zenodo_upload_report.v1",
            "status": "dry_run",
            "created_at": _utc_now(),
            "sandbox": sandbox,
            "publish_requested": publish,
            "deposition_metadata": str(deposition_metadata_path),
            "archive": {
                "path": str(archive_path),
                "filename": archive.get("filename"),
                "bytes": archive.get("bytes"),
                "sha256": archive_sha,
            },
            "planned_requests": planned,
            "next_actions": [
                "Set ZENODO_ACCESS_TOKEN and rerun with --execute after curator approval.",
                "Use --production only for the real public Zenodo record.",
            ],
        }
    if not token:
        raise ValueError("Zenodo access token is required for --execute")

    client = http_client or UrllibZenodoClient()
    created_status, deposition = client.request(
        "POST",
        f"{base_url}/deposit/depositions",
        token=token,
        json_body={},
    )
    _require_status(created_status, {201}, "create deposition")
    links = deposition.get("links", {}) if isinstance(deposition, dict) else {}
    bucket_url = str(links.get("bucket") or "")
    self_url = str(links.get("self") or "")
    publish_url = str(links.get("publish") or "")
    if not bucket_url or not self_url:
        raise RuntimeError("Zenodo create response did not include bucket/self links")

    filename = str(archive.get("filename") or archive_path.name)
    upload_status, upload_payload = client.request(
        "PUT",
        f"{bucket_url}/{quote(filename)}",
        token=token,
        file_path=archive_path,
    )
    _require_status(upload_status, {200, 201}, "upload archive")

    zenodo_metadata = metadata.get("zenodo_metadata")
    if not isinstance(zenodo_metadata, dict) or not isinstance(zenodo_metadata.get("metadata"), dict):
        raise ValueError("deposition metadata is missing zenodo_metadata.metadata")
    metadata_status, metadata_payload = client.request(
        "PUT",
        self_url,
        token=token,
        json_body=zenodo_metadata,
    )
    _require_status(metadata_status, {200, 201}, "write metadata")

    publish_payload = None
    publication_record = None
    if publish:
        if not publish_url:
            raise RuntimeError("Zenodo create response did not include publish link")
        publish_status, publish_payload = client.request("POST", publish_url, token=token)
        _require_status(publish_status, {200, 201, 202}, "publish deposition")
        publication_record = _write_publication_record(
            deposition_metadata_path,
            publish_payload,
            publication_record_output=publication_record_output,
            publication_index=publication_index,
        )

    return {
        "schema_version": "bioframe.zenodo_upload_report.v1",
        "status": "published" if publish else "draft_uploaded",
        "created_at": _utc_now(),
        "sandbox": sandbox,
        "publish_requested": publish,
        "deposition_metadata": str(deposition_metadata_path),
        "archive": {
            "path": str(archive_path),
            "filename": filename,
            "bytes": archive.get("bytes"),
            "sha256": archive_sha,
        },
        "deposition": {
            "id": deposition.get("id"),
            "record_id": deposition.get("record_id"),
            "links": links,
        },
        "upload_response": upload_payload,
        "metadata_response": metadata_payload,
        "publish_response": publish_payload,
        "publication_record": publication_record,
        "next_actions": _next_actions(publish=publish, sandbox=sandbox),
    }


def _write_publication_record(
    deposition_metadata_path: Path,
    publish_payload: dict[str, Any],
    *,
    publication_record_output: Path | None,
    publication_index: Path | None,
) -> dict[str, Any]:
    record_module = _load_record_module()
    landing_url = publish_payload.get("record_url") or publish_payload.get("doi_url")
    links = publish_payload.get("links", {}) if isinstance(publish_payload.get("links"), dict) else {}
    if not landing_url:
        landing_url = links.get("html")
    if not landing_url:
        raise RuntimeError("published Zenodo response did not include a public landing URL")
    record = record_module.build_publication_record(
        deposition_metadata_path,
        platform="zenodo",
        landing_url=str(landing_url),
        doi=publish_payload.get("doi"),
        accession=str(publish_payload.get("record_id") or publish_payload.get("id") or ""),
    )
    if publication_record_output is not None:
        publication_record_output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if publication_index is not None:
        index = record_module.update_publication_index(publication_index, record)
        publication_index.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "status": record["status"],
        "path": str(publication_record_output) if publication_record_output else None,
        "index": str(publication_index) if publication_index else None,
        "doi": record.get("doi"),
        "landing_url": record.get("landing_url"),
    }


def _require_status(status: int, expected: set[int], action: str) -> None:
    if status not in expected:
        raise RuntimeError(f"Zenodo {action} returned status {status}, expected {sorted(expected)}")


def _load_record_module():
    path = Path(__file__).resolve().parent / "record_public_collection_deposition.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load publication record module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _next_actions(*, publish: bool, sandbox: bool) -> list[str]:
    if publish and not sandbox:
        return ["Run verify_public_collection_publication.py with the generated publication record."]
    if publish:
        return ["Sandbox publish completed; repeat on production Zenodo only after final curator approval."]
    return ["Inspect the Zenodo draft, then publish manually or rerun with --publish after approval."]


if __name__ == "__main__":
    main()
