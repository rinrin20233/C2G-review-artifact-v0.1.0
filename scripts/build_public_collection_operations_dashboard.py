#!/usr/bin/env python
"""Build an operations dashboard for monthly public collection releases."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


STATUS_ORDER = [
    "not_ready",
    "ready_for_review",
    "ready_for_curator_acceptance",
    "accepted",
    "approved",
    "ready_for_deposition",
    "published_pending_handoff",
    "published",
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", action="append", type=Path, default=[])
    parser.add_argument("--archive-dir", action="append", type=Path, default=[])
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    dashboard = build_dashboard(release_dirs=args.release_dir, archive_dirs=args.archive_dir)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(dashboard, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(dashboard), encoding="utf-8")
    print(json.dumps({"status": dashboard["status"], "json": str(args.output_json), "markdown": str(args.output_md) if args.output_md else None}, sort_keys=True))


def build_dashboard(*, release_dirs: list[Path], archive_dirs: list[Path]) -> dict[str, Any]:
    releases: dict[str, dict[str, Any]] = {}
    for release_dir in release_dirs:
        release_dir = release_dir.resolve()
        version = release_dir.name
        releases.setdefault(version, _base_record(version))
        releases[version].update(_release_state(release_dir))

    for archive_dir in archive_dirs:
        archive_dir = archive_dir.resolve()
        if not archive_dir.exists():
            continue
        for path in archive_dir.glob("*.publication_prepare_report.json"):
            version = path.name.removesuffix(".publication_prepare_report.json")
            releases.setdefault(version, _base_record(version))
            releases[version]["prepare_report"] = str(path)
            report = _read_json(path)
            releases[version]["prepare_status"] = report.get("status")
            _set_event_time(releases[version], "prepare", _json_time(report, path))
            releases[version]["artifacts"].update(report.get("artifacts", {}))
        for path in archive_dir.glob("*.publication_readiness.json"):
            version = path.name.removesuffix(".publication_readiness.json")
            releases.setdefault(version, _base_record(version))
            releases[version]["publication_readiness"] = str(path)
            readiness = _read_json(path)
            releases[version]["readiness_status"] = readiness.get("status")
            _set_event_time(releases[version], "readiness", _json_time(readiness, path))
        for path in archive_dir.glob("*.public_archive_verification.json"):
            version = path.name.removesuffix(".public_archive_verification.json")
            releases.setdefault(version, _base_record(version))
            verification = _read_json(path)
            releases[version]["public_archive_verification"] = str(path)
            releases[version]["public_archive_verification_status"] = verification.get("status")
            releases[version]["public_archive_member_count"] = verification.get("member_count")
            _set_event_time(releases[version], "public_archive_verification", _json_time(verification, path))
        for path in archive_dir.glob("*.deposition_metadata.json"):
            version = path.name.removesuffix(".deposition_metadata.json")
            releases.setdefault(version, _base_record(version))
            metadata = _read_json(path)
            releases[version]["deposition_metadata"] = str(path)
            releases[version]["deposition_status"] = metadata.get("status")
            releases[version]["data_body_summary"] = metadata.get("data_body_summary", {})
            archive = metadata.get("archive", {})
            if isinstance(archive, dict):
                releases[version]["archive"] = {
                    "filename": archive.get("filename"),
                    "bytes": archive.get("bytes"),
                    "sha256": archive.get("sha256"),
                    "file_count": archive.get("file_count"),
                    "total_uncompressed_member_bytes": archive.get("total_uncompressed_member_bytes"),
                }
            _set_event_time(releases[version], "deposition_metadata", _json_time(metadata, path))
        for path in archive_dir.glob("*.publication_record.json"):
            version = path.name.removesuffix(".publication_record.json")
            releases.setdefault(version, _base_record(version))
            record = _read_json(path)
            releases[version]["publication_record"] = str(path)
            releases[version]["publication_record_status"] = record.get("status")
            releases[version]["doi"] = record.get("doi")
            releases[version]["landing_url"] = record.get("landing_url")
            _set_event_time(releases[version], "publication_record", record.get("published_at") or _json_time(record, path))
        for path in archive_dir.glob("*.zenodo_upload_report.json"):
            version = path.name.removesuffix(".zenodo_upload_report.json")
            releases.setdefault(version, _base_record(version))
            releases[version]["zenodo_upload_report"] = str(path)
            report = _read_json(path)
            releases[version]["zenodo_upload_status"] = report.get("status")
            _set_event_time(releases[version], "zenodo_upload", _json_time(report, path))
        for path in archive_dir.glob("*.publication_complete_report.json"):
            version = path.name.removesuffix(".publication_complete_report.json")
            releases.setdefault(version, _base_record(version))
            report = _read_json(path)
            releases[version]["publication_complete_report"] = str(path)
            releases[version]["publication_complete_status"] = report.get("status")
            _set_event_time(releases[version], "publication_complete", _json_time(report, path))
            releases[version]["artifacts"].update(report.get("artifacts", {}))

    records = []
    for record in releases.values():
        record["status"] = _derive_status(record)
        record["status_since"] = _derive_status_since(record)
        record["next_action"] = _next_action(record["status"])
        records.append(record)
    records.sort(key=lambda item: str(item.get("version") or ""))
    status_counts: dict[str, int] = {}
    for record in records:
        status_counts[record["status"]] = status_counts.get(record["status"], 0) + 1
    return {
        "schema_version": "bioframe.public_collection_operations_dashboard.v1",
        "status": "ok",
        "created_at": _utc_now(),
        "release_count": len(records),
        "status_counts": status_counts,
        "releases": records,
    }


def render_markdown(dashboard: dict[str, Any]) -> str:
    lines = [
        "# BioFrame Public Collection Operations Dashboard",
        "",
        f"- Status: `{dashboard.get('status')}`",
        f"- Release count: `{dashboard.get('release_count')}`",
        "",
        "| Version | Status | Readiness | Prepare | Data body files | Archive bytes | Zenodo | DOI | Next action |",
        "| --- | --- | --- | --- | ---: | ---: | --- | --- | --- |",
    ]
    for record in dashboard.get("releases", []):
        doi = record.get("doi") or ""
        doi_cell = f"[{doi}](https://doi.org/{doi})" if doi else ""
        data_body = record.get("data_body_summary", {}) if isinstance(record.get("data_body_summary"), dict) else {}
        archive = record.get("archive", {}) if isinstance(record.get("archive"), dict) else {}
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{record.get('version')}`",
                    f"`{record.get('status')}`",
                    f"`{record.get('readiness_status') or ''}`",
                    f"`{record.get('prepare_status') or ''}`",
                    str(data_body.get("payload_file_count", "")),
                    str(archive.get("bytes", "")),
                    f"`{record.get('zenodo_upload_status') or ''}`",
                    doi_cell,
                    str(record.get("next_action") or ""),
                ]
            )
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def _release_state(release_dir: Path) -> dict[str, Any]:
    packet = _read_json_if_exists(release_dir / "publication_review_packet.json")
    checklist = _read_json_if_exists(release_dir / "publication_acceptance_checklist.json")
    decision = _read_json_if_exists(release_dir / "publication_acceptance_decision.json")
    approval = _read_json_if_exists(release_dir / "publication_approval.json")
    readiness = _read_json_if_exists(release_dir / "publication_readiness.json")
    release_summary = _read_json_if_exists(release_dir / "release_summary.json")
    packet_path = release_dir / "publication_review_packet.json"
    checklist_path = release_dir / "publication_acceptance_checklist.json"
    decision_path = release_dir / "publication_acceptance_decision.json"
    approval_path = release_dir / "publication_approval.json"
    readiness_path = release_dir / "publication_readiness.json"
    return {
        "release_dir": str(release_dir),
        "release_counts": release_summary.get("counts", {}),
        "review_packet_status": packet.get("status"),
        "acceptance_checklist_status": checklist.get("status"),
        "acceptance_decision_status": decision.get("status"),
        "approval_status": approval.get("status"),
        "readiness_status": readiness.get("status"),
        "event_times": {
            key: value
            for key, value in {
                "review_packet": _json_time(packet, packet_path),
                "acceptance_checklist": _json_time(checklist, checklist_path),
                "acceptance_decision": decision.get("accepted_at") or _json_time(decision, decision_path),
                "approval": approval.get("approved_at") or _json_time(approval, approval_path),
                "readiness": _json_time(readiness, readiness_path),
            }.items()
            if value
        },
        "artifacts": {
            key: str(release_dir / name)
            for key, name in {
                "review_packet": "publication_review_packet.json",
                "acceptance_checklist": "publication_acceptance_checklist.json",
                "acceptance_decision": "publication_acceptance_decision.json",
                "approval": "publication_approval.json",
                "release_readiness": "publication_readiness.json",
            }.items()
            if (release_dir / name).exists()
        },
    }


def _derive_status(record: dict[str, Any]) -> str:
    if record.get("publication_complete_status") == "published":
        return "published"
    if record.get("publication_record_status") == "published":
        return "published_pending_handoff"
    if record.get("readiness_status") == "ready_for_deposition" or record.get("prepare_status") == "ready_for_deposition":
        return "ready_for_deposition"
    if record.get("approval_status") == "approved":
        return "approved"
    if record.get("acceptance_decision_status") == "accepted":
        return "accepted"
    if record.get("acceptance_checklist_status") == "ready_for_curator_acceptance":
        return "ready_for_curator_acceptance"
    if record.get("review_packet_status") == "ready_for_curator_review" or record.get("readiness_status") == "ready_for_review":
        return "ready_for_review"
    return "not_ready"


def _next_action(status: str) -> str:
    return {
        "not_ready": "Fix failed monthly build/review gates.",
        "ready_for_review": "Curator reviews evidence and runs acceptance checklist/manual checks.",
        "ready_for_curator_acceptance": "Record acceptance decision after manual checks.",
        "accepted": "Record approval and prepare archive deposition.",
        "approved": "Run prepare_public_collection_publication.py.",
        "ready_for_deposition": "Upload externally and record DOI/URL publication evidence.",
        "published_pending_handoff": "Run complete_public_collection_publication.py to refresh registry and finalize handoff.",
        "published": "Publish public registry and mirrors.",
    }.get(status, "Inspect release evidence.")


def _derive_status_since(record: dict[str, Any]) -> str | None:
    event_times = record.get("event_times", {})
    if not isinstance(event_times, dict):
        return None
    status = record.get("status")
    keys_by_status = {
        "published": ["publication_complete", "publication_record"],
        "published_pending_handoff": ["publication_record"],
        "ready_for_deposition": ["readiness", "prepare"],
        "approved": ["approval"],
        "accepted": ["acceptance_decision"],
        "ready_for_curator_acceptance": ["acceptance_checklist"],
        "ready_for_review": ["review_packet", "readiness"],
    }
    for key in keys_by_status.get(str(status), []):
        value = event_times.get(key)
        if value:
            return str(value)
    return None


def _set_event_time(record: dict[str, Any], key: str, value: Any) -> None:
    if not value:
        return
    event_times = record.setdefault("event_times", {})
    if isinstance(event_times, dict):
        event_times[key] = str(value)


def _base_record(version: str) -> dict[str, Any]:
    return {"version": version, "status": "not_ready", "artifacts": {}, "event_times": {}}


def _read_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return _read_json(path)


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _json_time(payload: dict[str, Any], path: Path) -> str | None:
    value = payload.get("created_at")
    if value:
        return str(value)
    if path.exists():
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return None


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
