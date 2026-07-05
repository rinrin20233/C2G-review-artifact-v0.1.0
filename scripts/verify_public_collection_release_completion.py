#!/usr/bin/env python
"""Verify the final publication gate for a BioFrame public collection release."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


OK_STATUSES = {"published", "ready_for_publication"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-version", required=True)
    parser.add_argument("--publication-readiness", type=Path, required=True)
    parser.add_argument("--archive-verification", type=Path, required=True)
    parser.add_argument("--public-archive-verification", type=Path, required=True)
    parser.add_argument("--public-registry-verification", type=Path, required=True)
    parser.add_argument("--handoff-verification", type=Path, required=True)
    parser.add_argument("--handoff-archive-verification", type=Path, required=True)
    parser.add_argument("--publication-record", type=Path)
    parser.add_argument("--require-published", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    report = verify_release_completion(
        release_version=args.release_version,
        publication_readiness=args.publication_readiness,
        archive_verification=args.archive_verification,
        public_archive_verification=args.public_archive_verification,
        public_registry_verification=args.public_registry_verification,
        handoff_verification=args.handoff_verification,
        handoff_archive_verification=args.handoff_archive_verification,
        publication_record=args.publication_record,
        require_published=args.require_published,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["status"] in OK_STATUSES else 1)


def verify_release_completion(
    *,
    release_version: str,
    publication_readiness: Path,
    archive_verification: Path,
    public_archive_verification: Path,
    public_registry_verification: Path,
    handoff_verification: Path,
    handoff_archive_verification: Path,
    publication_record: Path | None = None,
    require_published: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    gates = {
        "publication_readiness": _gate(
            publication_readiness,
            allowed_statuses={"published"} if require_published else {"ready_for_deposition", "published"},
            release_version=release_version,
            required=True,
        ),
        "archive_verification": _gate(
            archive_verification,
            allowed_statuses={"ok"},
            release_version=release_version,
            required=True,
        ),
        "public_archive_verification": _gate(
            public_archive_verification,
            allowed_statuses={"ok"},
            release_version=release_version,
            required=True,
        ),
        "public_registry_verification": _gate(
            public_registry_verification,
            allowed_statuses={"ok"},
            release_version=release_version,
            required=True,
        ),
        "handoff_verification": _gate(
            handoff_verification,
            allowed_statuses={"ok"},
            release_version=release_version,
            required=True,
        ),
        "handoff_archive_verification": _gate(
            handoff_archive_verification,
            allowed_statuses={"ok"},
            release_version=release_version,
            required=True,
        ),
    }

    publication_record_gate = _gate(
        publication_record,
        allowed_statuses={"published"},
        release_version=release_version,
        required=require_published,
        require_publication_locator=True,
    )
    gates["publication_record"] = publication_record_gate

    for name, gate in gates.items():
        errors.extend(f"{name}: {message}" for message in gate["errors"])
        warnings.extend(f"{name}: {message}" for message in gate["warnings"])

    if publication_record is None and not require_published:
        warnings.append("publication_record: not provided; release can be deposited but not announced as published")

    status = _completion_status(gates, errors)
    return {
        "schema_version": "bioframe.public_collection_release_completion.v1",
        "status": status,
        "created_at": _utc_now(),
        "release_version": release_version,
        "require_published": require_published,
        "gates": gates,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "next_actions": _next_actions(status, require_published, publication_record is not None),
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# Public Collection Release Completion {report.get('release_version')}",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Require published: `{report.get('require_published')}`",
        f"- Errors: `{report.get('error_count', 0)}`",
        f"- Warnings: `{report.get('warning_count', 0)}`",
        "",
        "## Gates",
        "",
        "| Gate | Passed | Status | Path |",
        "| --- | --- | --- | --- |",
    ]
    for name, gate in sorted(report.get("gates", {}).items()):
        lines.append(
            f"| `{name}` | `{gate.get('passed')}` | `{gate.get('status')}` | `{gate.get('path') or ''}` |"
        )
    if report.get("errors"):
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- {item}" for item in report["errors"])
    if report.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in report["warnings"])
    if report.get("next_actions"):
        lines.extend(["", "## Next Actions", ""])
        lines.extend(f"- {item}" for item in report["next_actions"])
    lines.append("")
    return "\n".join(lines)


def _gate(
    path: Path | None,
    *,
    allowed_statuses: set[str],
    release_version: str,
    required: bool,
    require_publication_locator: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if path is None:
        if required:
            errors.append("required artifact not provided")
        return {
            "passed": not required,
            "status": None,
            "path": None,
            "release_version": None,
            "errors": errors,
            "warnings": warnings,
        }

    path = path.resolve()
    if not path.exists():
        errors.append(f"artifact does not exist: {path}")
        return {
            "passed": False,
            "status": None,
            "path": str(path),
            "release_version": None,
            "errors": errors,
            "warnings": warnings,
        }

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(f"artifact is not valid JSON: {type(exc).__name__}: {exc}")
        return {
            "passed": False,
            "status": None,
            "path": str(path),
            "release_version": None,
            "errors": errors,
            "warnings": warnings,
        }

    status = payload.get("status")
    if status not in allowed_statuses:
        allowed = ", ".join(sorted(allowed_statuses))
        errors.append(f"status {status!r} is not one of: {allowed}")

    observed_version = _extract_release_version(payload)
    if observed_version is not None and observed_version != release_version:
        errors.append(f"release_version mismatch: expected {release_version}, found {observed_version}")

    if payload.get("error_count", 0) not in (0, None):
        errors.append(f"artifact reports error_count={payload.get('error_count')}")
    if isinstance(payload.get("errors"), list) and payload["errors"]:
        errors.append("artifact contains errors")

    if require_publication_locator and payload.get("status") == "published":
        if not payload.get("landing_url"):
            errors.append("publication record missing landing_url")
        if not payload.get("doi") and not payload.get("archive_url"):
            errors.append("publication record requires doi or archive_url")

    return {
        "passed": not errors,
        "status": status,
        "path": str(path),
        "release_version": observed_version,
        "errors": errors,
        "warnings": warnings,
    }


def _extract_release_version(payload: dict[str, Any]) -> str | None:
    value = payload.get("release_version")
    if isinstance(value, str) and value:
        return value
    lifecycle = payload.get("lifecycle")
    if isinstance(lifecycle, dict):
        value = lifecycle.get("release_version")
        if isinstance(value, str) and value:
            return value
    return None


def _completion_status(gates: dict[str, dict[str, Any]], errors: list[str]) -> str:
    if errors:
        return "failed"
    publication_record = gates["publication_record"]
    if publication_record["passed"] and publication_record["status"] == "published":
        return "published"
    return "ready_for_publication"


def _next_actions(status: str, require_published: bool, has_publication_record: bool) -> list[str]:
    if status == "failed":
        return ["Fix the failing gate artifacts, then rerun this completion verifier before announcing the release."]
    if status == "ready_for_publication":
        actions = ["Upload the verified public archive externally and record DOI/URL publication evidence."]
        if require_published:
            actions.append("Rerun without --require-published only for pre-publication candidate checks.")
        elif not has_publication_record:
            actions.append("After publication, rerun with --publication-record and --require-published.")
        return actions
    if status == "published":
        return ["Release completion evidence is green; publish the public registry and handoff archive to downstream users."]
    return []


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
