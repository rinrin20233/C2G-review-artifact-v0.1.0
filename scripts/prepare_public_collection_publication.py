#!/usr/bin/env python
"""Prepare an approved public collection release for archive deposition."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--reviewer")
    parser.add_argument("--notes")
    parser.add_argument("--completed-manual-item", action="append", dest="completed_manual_items")
    parser.add_argument("--creator", action="append", dest="creators")
    parser.add_argument("--skip-zenodo-dry-run", action="store_true")
    args = parser.parse_args()

    report = prepare_publication(
        args.release_dir,
        output_dir=args.output_dir,
        reviewer=args.reviewer,
        notes=args.notes,
        completed_manual_items=args.completed_manual_items,
        creators=args.creators,
        zenodo_dry_run=not args.skip_zenodo_dry_run,
    )
    output = args.output_dir / f"{args.release_dir.name}.publication_prepare_report.json"
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "json": str(output)}, sort_keys=True))


def prepare_publication(
    release_dir: Path,
    *,
    output_dir: Path,
    reviewer: str | None = None,
    notes: str | None = None,
    completed_manual_items: list[str] | None = None,
    creators: list[str] | None = None,
    zenodo_dry_run: bool = True,
) -> dict[str, Any]:
    release_dir = release_dir.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    artifacts: dict[str, str] = {}
    checklist_path = release_dir / "publication_acceptance_checklist.json"
    if checklist_path.exists():
        checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
    else:
        checklist = _acceptance_checklist_module().build_checklist(release_dir)
        _write_json(checklist_path, checklist)
        (release_dir / "publication_acceptance_checklist.md").write_text(
            _acceptance_checklist_module().render_markdown(checklist),
            encoding="utf-8",
        )
    artifacts["acceptance_checklist"] = str(checklist_path)

    if reviewer or notes:
        if not reviewer or not notes:
            raise ValueError("reviewer and notes must be supplied together")
        decision_path = release_dir / "publication_acceptance_decision.json"
        if not decision_path.exists():
            manual_items = completed_manual_items or _required_manual_items(checklist)
            acceptance_decision = _acceptance_decision_module().build_acceptance_decision(
                release_dir,
                reviewer=reviewer,
                notes=notes,
                completed_manual_items=manual_items,
                decision="accepted_for_publication",
            )
            _write_json(decision_path, acceptance_decision)
            (release_dir / "publication_acceptance_decision.md").write_text(
                _acceptance_decision_module().render_markdown(acceptance_decision),
                encoding="utf-8",
            )
        artifacts["acceptance_decision"] = str(decision_path)
        approval = _approval_module().build_approval(
            release_dir,
            reviewer=reviewer,
            notes=notes,
            decision="approved_for_mirroring",
        )
        _write_json(release_dir / "publication_approval.json", approval)
        (release_dir / "publication_approval.md").write_text(_approval_module().render_markdown(approval), encoding="utf-8")
        artifacts["approval"] = str(release_dir / "publication_approval.json")
    elif not (release_dir / "publication_approval.json").exists():
        raise FileNotFoundError(
            "publication approval not found; pass --reviewer and --notes to record approval, "
            "or run approve_public_collection_release.py first"
        )
    else:
        artifacts["approval"] = str(release_dir / "publication_approval.json")
        decision_path = release_dir / "publication_acceptance_decision.json"
        if decision_path.exists():
            artifacts["acceptance_decision"] = str(decision_path)

    package = _package_module().package_release(release_dir, output_dir=output_dir)
    archive_manifest_path = output_dir / f"{release_dir.name}.publication_archive_manifest.json"
    _write_json(archive_manifest_path, package)
    artifacts["archive"] = package["archive_path"]
    artifacts["archive_manifest"] = str(archive_manifest_path)

    archive_verification = _verify_archive_module().verify_archive(archive_manifest_path)
    archive_verification_path = output_dir / f"{release_dir.name}.publication_archive_verification.json"
    _write_json(archive_verification_path, archive_verification)
    artifacts["archive_verification"] = str(archive_verification_path)

    public_archive_verification = _public_archive_module().verify_public_archive(archive_manifest_path)
    public_archive_verification_path = output_dir / f"{release_dir.name}.public_archive_verification.json"
    _write_json(public_archive_verification_path, public_archive_verification)
    artifacts["public_archive_verification"] = str(public_archive_verification_path)

    deposition = _deposition_module().build_deposition_metadata(archive_manifest_path, creators=creators)
    deposition_path = output_dir / f"{release_dir.name}.deposition_metadata.json"
    _write_json(deposition_path, deposition)
    artifacts["deposition_metadata"] = str(deposition_path)

    instructions = _instructions_module().build_deposition_instructions(
        deposition_path,
        release_dir=release_dir,
        archive_dir=output_dir,
        public_registry_dir=output_dir.parent / "public_registry",
        handoff_dir=output_dir.parent / "public_handoff" / release_dir.name,
    )
    instructions_path = output_dir / f"{release_dir.name}.deposition_instructions.json"
    instructions_md_path = output_dir / f"{release_dir.name}.deposition_instructions.md"
    _write_json(instructions_path, instructions)
    instructions_md_path.write_text(_instructions_module().render_markdown(instructions), encoding="utf-8")
    artifacts["deposition_instructions"] = str(instructions_path)
    artifacts["deposition_instructions_markdown"] = str(instructions_md_path)

    lifecycle = _lifecycle_module().audit_lifecycle(release_dir, archive_manifest=archive_manifest_path)
    lifecycle_path = output_dir / f"{release_dir.name}.publication_lifecycle_audit.json"
    _write_json(lifecycle_path, lifecycle)
    artifacts["publication_lifecycle_audit"] = str(lifecycle_path)

    readiness = _readiness_module().verify_publication_readiness(
        release_dir,
        archive_manifest=archive_manifest_path,
        deposition_metadata=deposition_path,
    )
    readiness_path = output_dir / f"{release_dir.name}.publication_readiness.json"
    _write_json(readiness_path, readiness)
    artifacts["publication_readiness"] = str(readiness_path)

    zenodo_report = None
    if zenodo_dry_run:
        zenodo_report = _zenodo_module().upload_public_collection_to_zenodo(
            deposition_path,
            token=None,
            sandbox=True,
            execute=False,
        )
        zenodo_report_path = output_dir / f"{release_dir.name}.zenodo_upload_report.json"
        _write_json(zenodo_report_path, zenodo_report)
        artifacts["zenodo_upload_report"] = str(zenodo_report_path)

    status = "ready_for_deposition" if (
        archive_verification.get("status") == "ok"
        and public_archive_verification.get("status") == "ok"
        and readiness.get("status") == "ready_for_deposition"
    ) else "failed"
    return {
        "schema_version": "bioframe.public_collection_publication_prepare_report.v1",
        "status": status,
        "release_dir": str(release_dir),
        "output_dir": str(output_dir),
        "artifacts": artifacts,
        "archive_verification_status": archive_verification.get("status"),
        "public_archive_verification_status": public_archive_verification.get("status"),
        "publication_readiness_status": readiness.get("status"),
        "zenodo_dry_run_status": zenodo_report.get("status") if zenodo_report else None,
        "next_actions": _next_actions(status),
    }


def _next_actions(status: str) -> list[str]:
    if status == "ready_for_deposition":
        return [
            "Curator may upload the archive to Zenodo/OSF/Hugging Face or rerun upload_public_collection_zenodo.py with --execute.",
            "After public DOI/URL exists, record publication evidence and rerun verify_public_collection_publication.py.",
        ]
    return ["Inspect failed prepare artifacts before attempting external deposition."]


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _load_script(name: str):
    path = Path(__file__).resolve().parent / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load script: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _approval_module():
    return _load_script("approve_public_collection_release.py")


def _acceptance_checklist_module():
    return _load_script("write_public_collection_acceptance_checklist.py")


def _acceptance_decision_module():
    return _load_script("record_public_collection_acceptance.py")


def _required_manual_items(checklist: dict[str, Any]) -> list[str]:
    return [
        str(item.get("name"))
        for item in checklist.get("manual_items", [])
        if isinstance(item, dict) and item.get("status") == "required" and item.get("name")
    ]


def _package_module():
    return _load_script("package_approved_public_collection.py")


def _verify_archive_module():
    return _load_script("verify_publication_archive.py")


def _public_archive_module():
    return _load_script("verify_public_collection_public_archive.py")


def _deposition_module():
    return _load_script("write_archive_deposition_metadata.py")


def _instructions_module():
    return _load_script("write_public_collection_deposition_instructions.py")


def _lifecycle_module():
    return _load_script("audit_public_collection_lifecycle.py")


def _readiness_module():
    return _load_script("verify_public_collection_publication.py")


def _zenodo_module():
    return _load_script("upload_public_collection_zenodo.py")


if __name__ == "__main__":
    main()
