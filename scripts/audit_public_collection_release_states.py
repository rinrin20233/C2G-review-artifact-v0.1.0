#!/usr/bin/env python
"""Audit public collection release state freshness and operational blockers."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_LIMITS = {
    "not_ready": 14,
    "ready_for_review": 14,
    "ready_for_curator_acceptance": 14,
    "accepted": 14,
    "approved": 14,
    "ready_for_deposition": 30,
    "published_pending_handoff": 3,
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dashboard", type=Path)
    parser.add_argument("--now")
    parser.add_argument("--max-not-ready-days", type=int, default=DEFAULT_LIMITS["not_ready"])
    parser.add_argument("--max-review-days", type=int, default=DEFAULT_LIMITS["ready_for_review"])
    parser.add_argument("--max-curator-acceptance-days", type=int, default=DEFAULT_LIMITS["ready_for_curator_acceptance"])
    parser.add_argument("--max-accepted-days", type=int, default=DEFAULT_LIMITS["accepted"])
    parser.add_argument("--max-approved-days", type=int, default=DEFAULT_LIMITS["approved"])
    parser.add_argument("--max-ready-for-deposition-days", type=int, default=DEFAULT_LIMITS["ready_for_deposition"])
    parser.add_argument("--max-published-pending-handoff-days", type=int, default=DEFAULT_LIMITS["published_pending_handoff"])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    limits = {
        "not_ready": args.max_not_ready_days,
        "ready_for_review": args.max_review_days,
        "ready_for_curator_acceptance": args.max_curator_acceptance_days,
        "accepted": args.max_accepted_days,
        "approved": args.max_approved_days,
        "ready_for_deposition": args.max_ready_for_deposition_days,
        "published_pending_handoff": args.max_published_pending_handoff_days,
    }
    report = audit_release_states(args.dashboard, now=args.now, limits=limits)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    print(text)
    raise SystemExit(0 if report["status"] == "ok" else 1)


def audit_release_states(
    dashboard_path: Path,
    *,
    now: str | None = None,
    limits: dict[str, int] | None = None,
) -> dict[str, Any]:
    dashboard_path = dashboard_path.resolve()
    dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
    current_time = _parse_time(now) if now else datetime.now(timezone.utc)
    limits = dict(DEFAULT_LIMITS if limits is None else limits)
    warnings: list[str] = []
    stale_releases: list[dict[str, Any]] = []
    missing_timestamps: list[dict[str, Any]] = []

    for record in dashboard.get("releases", []):
        if not isinstance(record, dict):
            continue
        status = str(record.get("status") or "not_ready")
        if status == "published":
            continue
        version = str(record.get("version") or "")
        limit_days = limits.get(status)
        if limit_days is None:
            continue
        since_text = record.get("status_since")
        if not since_text:
            missing = {
                "version": version,
                "status": status,
                "limit_days": limit_days,
                "next_action": record.get("next_action"),
            }
            missing_timestamps.append(missing)
            warnings.append(f"{version}: status {status} is missing status_since")
            continue
        try:
            since = _parse_time(str(since_text))
        except ValueError as exc:
            missing_timestamps.append(
                {
                    "version": version,
                    "status": status,
                    "status_since": since_text,
                    "error": str(exc),
                    "next_action": record.get("next_action"),
                }
            )
            warnings.append(f"{version}: status_since is invalid")
            continue
        age_days = (current_time - since).total_seconds() / 86400
        if age_days > limit_days:
            stale = {
                "version": version,
                "status": status,
                "status_since": str(since_text),
                "age_days": round(age_days, 2),
                "limit_days": limit_days,
                "next_action": record.get("next_action"),
            }
            stale_releases.append(stale)
            warnings.append(f"{version}: status {status} has been open for {age_days:.1f} days")

    status = "attention" if warnings else "ok"
    return {
        "schema_version": "bioframe.public_collection_release_state_audit.v1",
        "status": status,
        "created_at": _utc_now(current_time),
        "dashboard": str(dashboard_path),
        "release_count": dashboard.get("release_count"),
        "status_counts": dashboard.get("status_counts", {}),
        "limits_days": limits,
        "stale_release_count": len(stale_releases),
        "missing_timestamp_count": len(missing_timestamps),
        "warning_count": len(warnings),
        "warnings": warnings,
        "stale_releases": stale_releases,
        "missing_timestamps": missing_timestamps,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Public Collection Release State Audit",
        "",
        f"- Status: `{report.get('status')}`",
        f"- Releases: `{report.get('release_count')}`",
        f"- Stale releases: `{report.get('stale_release_count')}`",
        f"- Missing timestamps: `{report.get('missing_timestamp_count')}`",
        "",
    ]
    stale = report.get("stale_releases", [])
    if stale:
        lines.extend(["## Stale Releases", "", "| Version | Status | Age days | Limit days | Next action |", "| --- | --- | ---: | ---: | --- |"])
        for item in stale:
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{item.get('version')}`",
                        f"`{item.get('status')}`",
                        str(item.get("age_days")),
                        str(item.get("limit_days")),
                        str(item.get("next_action") or ""),
                    ]
                )
                + " |"
            )
        lines.append("")
    if report.get("missing_timestamps"):
        lines.extend(["## Missing Timestamps", ""])
        for item in report["missing_timestamps"]:
            lines.append(f"- `{item.get('version')}` status `{item.get('status')}`")
        lines.append("")
    if not stale and not report.get("missing_timestamps"):
        lines.append("No stale release states detected.")
        lines.append("")
    return "\n".join(lines)


def _parse_time(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _utc_now(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
