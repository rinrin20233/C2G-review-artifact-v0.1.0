#!/usr/bin/env python
"""Write the monthly public collection delta or first-release status artifact."""

from __future__ import annotations

import argparse
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current_release_dir", type=Path)
    parser.add_argument("--previous-release-dir", type=Path)
    parser.add_argument("--releases-dir", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args()

    artifact = build_monthly_delta_artifact(
        args.current_release_dir,
        previous_release_dir=args.previous_release_dir,
        releases_dir=args.releases_dir,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(artifact), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": artifact["status"],
                "json": str(args.output_json),
                "markdown": str(args.output_md) if args.output_md else None,
                "previous_release": _previous_release_path(artifact),
            },
            sort_keys=True,
        )
    )


def build_monthly_delta_artifact(
    current_release_dir: Path,
    *,
    previous_release_dir: Path | None = None,
    releases_dir: Path | None = None,
) -> dict[str, Any]:
    current_release_dir = current_release_dir.resolve()
    if not current_release_dir.exists():
        raise FileNotFoundError(f"current release directory not found: {current_release_dir}")
    previous = previous_release_dir.resolve() if previous_release_dir is not None else None
    if previous is None:
        previous = discover_previous_release(current_release_dir, releases_dir=releases_dir)
    if previous is None:
        return _first_release_artifact(current_release_dir)
    if previous == current_release_dir:
        raise ValueError("previous release directory must be different from current release directory")
    if not previous.exists():
        raise FileNotFoundError(f"previous release directory not found: {previous}")

    delta_module = _load_delta_module()
    delta = delta_module.build_release_delta(previous, current_release_dir)
    delta["monthly_delta_status"] = "compared_to_previous_release"
    return delta


def discover_previous_release(current_release_dir: Path, *, releases_dir: Path | None = None) -> Path | None:
    current_release_dir = current_release_dir.resolve()
    releases_dir = (releases_dir.resolve() if releases_dir is not None else current_release_dir.parent)
    if not releases_dir.exists():
        return None
    candidates = []
    for path in releases_dir.iterdir():
        if not path.is_dir() or path.resolve() == current_release_dir:
            continue
        if not (path / "release_summary.json").exists():
            continue
        if path.name >= current_release_dir.name:
            continue
        candidates.append(path.resolve())
    if not candidates:
        return None
    return sorted(candidates, key=lambda path: path.name)[-1]


def render_markdown(artifact: dict[str, Any]) -> str:
    if artifact.get("status") == "first_release":
        return "\n".join(
            [
                f"# Public Collection Release Delta {artifact.get('current_release', {}).get('version')}",
                "",
                "- Status: `first_release`",
                "- Previous release: `none`",
                "",
                "This is the first release discovered for this monthly run, so no previous release delta was computed.",
                "",
            ]
        )
    delta_module = _load_delta_module()
    return delta_module.render_markdown(artifact)


def _previous_release_path(artifact: dict[str, Any]) -> str | None:
    previous = artifact.get("previous_release")
    if not isinstance(previous, dict):
        return None
    value = previous.get("path")
    return str(value) if value is not None else None


def _first_release_artifact(current_release_dir: Path) -> dict[str, Any]:
    summary = _read_json(current_release_dir / "release_summary.json")
    return {
        "schema_version": "bioframe.public_collection_monthly_delta.v1",
        "status": "first_release",
        "created_at": _utc_now(),
        "previous_release": None,
        "current_release": {
            "version": summary.get("collection_version") or current_release_dir.name,
            "path": str(current_release_dir),
            "counts": summary.get("counts", {}),
        },
        "counts_delta": {},
        "summary": {
            "datasets_added": int(summary.get("counts", {}).get("datasets") or 0),
            "datasets_removed": 0,
            "datasets_changed": 0,
            "assets_added": int(summary.get("counts", {}).get("assets") or 0),
            "assets_removed": 0,
            "assets_changed": 0,
        },
    }


def _load_delta_module():
    path = Path(__file__).with_name("build_public_collection_release_delta.py")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load release delta module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
