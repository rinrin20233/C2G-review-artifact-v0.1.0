#!/usr/bin/env python
"""Write operator instructions for external public collection deposition."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deposition_metadata", type=Path)
    parser.add_argument("--release-dir", type=Path)
    parser.add_argument("--archive-dir", type=Path)
    parser.add_argument("--public-registry-dir", type=Path)
    parser.add_argument("--handoff-dir", type=Path)
    parser.add_argument("--release-delta", type=Path)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    instructions = build_deposition_instructions(
        args.deposition_metadata,
        release_dir=args.release_dir,
        archive_dir=args.archive_dir,
        public_registry_dir=args.public_registry_dir,
        handoff_dir=args.handoff_dir,
        release_delta=args.release_delta,
    )
    output_json = args.output_json or args.deposition_metadata.with_name(
        args.deposition_metadata.name.replace(".deposition_metadata.json", ".deposition_instructions.json")
    )
    output_md = args.output_md or output_json.with_suffix(".md")
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(instructions, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    output_md.write_text(render_markdown(instructions), encoding="utf-8")
    print(json.dumps({"status": instructions["status"], "json": str(output_json), "markdown": str(output_md)}, sort_keys=True))


def build_deposition_instructions(
    deposition_metadata_path: Path,
    *,
    release_dir: Path | None = None,
    archive_dir: Path | None = None,
    public_registry_dir: Path | None = None,
    handoff_dir: Path | None = None,
    release_delta: Path | None = None,
) -> dict[str, Any]:
    deposition_metadata_path = deposition_metadata_path.resolve()
    metadata = _read_json(deposition_metadata_path)
    if metadata.get("status") != "ready_for_deposition":
        raise ValueError(f"deposition metadata is not ready_for_deposition: {metadata.get('status')}")
    archive = metadata.get("archive", {})
    if not isinstance(archive, dict) or not archive.get("path") or not archive.get("sha256"):
        raise ValueError("deposition metadata archive block is incomplete")
    archive_path = Path(str(archive.get("path"))).expanduser().resolve()
    if not archive_path.exists():
        raise FileNotFoundError(f"archive tarball not found: {archive_path}")
    release_version = str(metadata.get("release_version") or archive_path.name.removesuffix(".tar.gz"))
    archive_dir = (archive_dir or deposition_metadata_path.parent).resolve()
    release_dir = release_dir.resolve() if release_dir is not None else Path("<release-dir>")
    public_registry_dir = (
        public_registry_dir.resolve() if public_registry_dir is not None else archive_dir.parent / "public_registry"
    )
    handoff_dir = handoff_dir.resolve() if handoff_dir is not None else archive_dir.parent / "public_handoff" / release_version
    publication_record = archive_dir / f"{release_version}.publication_record.json"
    publication_complete_report = archive_dir / f"{release_version}.publication_complete_report.json"

    commands = {
        "zenodo_dry_run": [
            "python",
            "scripts/upload_public_collection_zenodo.py",
            str(deposition_metadata_path),
            "--output",
            str(archive_dir / f"{release_version}.zenodo_upload_report.json"),
        ],
        "zenodo_production_publish": [
            "ZENODO_ACCESS_TOKEN=<production-token>",
            "python",
            "scripts/upload_public_collection_zenodo.py",
            str(deposition_metadata_path),
            "--production",
            "--execute",
            "--publish",
            "--publication-record-output",
            str(publication_record),
            "--publication-index",
            str(archive_dir / "publication_index.json"),
            "--output",
            str(archive_dir / f"{release_version}.zenodo_upload_report.json"),
        ],
        "manual_record_publication": [
            "python",
            "scripts/record_public_collection_deposition.py",
            str(deposition_metadata_path),
            "--platform",
            "<zenodo|osf|huggingface|s3|institutional|other>",
            "--landing-url",
            "<https://...>",
            "--doi",
            "<optional-doi>",
            "--archive-url",
            "<optional-archive-url>",
            "--output",
            str(publication_record),
        ],
        "complete_publication": _complete_command(
            release_dir=release_dir,
            archive_dir=archive_dir,
            deposition_metadata_path=deposition_metadata_path,
            public_registry_dir=public_registry_dir,
            handoff_dir=handoff_dir,
            publication_record=publication_record,
            release_version=release_version,
            release_delta=release_delta,
            publication_complete_report=publication_complete_report,
        ),
    }
    return {
        "schema_version": "bioframe.public_collection_deposition_instructions.v1",
        "status": "ready",
        "created_at": _utc_now(),
        "release_version": release_version,
        "deposition_metadata": str(deposition_metadata_path),
        "archive": {
            "path": str(archive_path),
            "filename": archive.get("filename") or archive_path.name,
            "bytes": archive.get("bytes"),
            "sha256": archive.get("sha256"),
            "file_count": archive.get("file_count"),
        },
        "release_counts": metadata.get("release_counts", {}),
        "data_body_summary": metadata.get("data_body_summary", {}),
        "required_external_fields": ["platform", "landing_url", "doi_or_archive_url", "accession_optional", "published_at_optional"],
        "commands": commands,
        "next_actions": [
            "Upload the archive path listed above to the selected external platform.",
            "Confirm the external page exposes a stable landing URL and either DOI or archive URL.",
            "Write the publication record, then run complete_public_collection_publication.py.",
        ],
    }


def render_markdown(instructions: dict[str, Any]) -> str:
    archive = instructions.get("archive", {})
    lines = [
        f"# Public Collection Deposition Instructions {instructions.get('release_version')}",
        "",
        f"- Status: `{instructions.get('status')}`",
        f"- Archive: `{archive.get('path')}`",
        f"- Archive SHA-256: `{archive.get('sha256')}`",
        f"- Archive bytes: `{archive.get('bytes')}`",
        "",
        "## Data Body",
        "",
    ]
    data_body = instructions.get("data_body_summary", {})
    if isinstance(data_body, dict) and data_body:
        for key in ("data_body_dataset_count", "payload_file_count", "payload_bytes", "packaged_source_bytes"):
            if key in data_body:
                lines.append(f"- `{key}`: `{data_body.get(key)}`")
    else:
        lines.append("No materialized data body summary recorded.")
    lines.extend(["", "## Commands", ""])
    for name, command in instructions.get("commands", {}).items():
        lines.extend([f"### {name}", "", "```bash", _shell_join(command), "```", ""])
    lines.extend(["## Required External Fields", ""])
    for item in instructions.get("required_external_fields", []):
        lines.append(f"- `{item}`")
    lines.extend(["", "## Next Actions", ""])
    for item in instructions.get("next_actions", []):
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def _complete_command(
    *,
    release_dir: Path,
    archive_dir: Path,
    deposition_metadata_path: Path,
    public_registry_dir: Path,
    handoff_dir: Path,
    publication_record: Path,
    release_version: str,
    release_delta: Path | None,
    publication_complete_report: Path,
) -> list[str]:
    command = [
        "python",
        "scripts/complete_public_collection_publication.py",
        "--release-dir",
        str(release_dir),
        "--archive-dir",
        str(archive_dir),
        "--archive-manifest",
        str(archive_dir / f"{release_version}.publication_archive_manifest.json"),
        "--deposition-metadata",
        str(deposition_metadata_path),
        "--archive-verification",
        str(archive_dir / f"{release_version}.publication_archive_verification.json"),
        "--public-archive-verification",
        str(archive_dir / f"{release_version}.public_archive_verification.json"),
        "--public-registry-dir",
        str(public_registry_dir),
        "--handoff-dir",
        str(handoff_dir),
        "--publication-record",
        str(publication_record),
    ]
    if release_delta is not None:
        command.extend(["--release-delta", str(release_delta.resolve())])
    command.extend(["--output", str(publication_complete_report)])
    return command


def _shell_join(parts: list[str]) -> str:
    return " ".join(_quote(part) for part in parts)


def _quote(part: str) -> str:
    if not part:
        return "''"
    if part.startswith("<") and part.endswith(">"):
        return part
    if "=<" in part and part.endswith(">") and part.split("=<", 1)[0].replace("_", "").isalnum():
        return part
    if all(ch.isalnum() or ch in "._/-:=@" for ch in part):
        return part
    return "'" + part.replace("'", "'\"'\"'") + "'"


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
