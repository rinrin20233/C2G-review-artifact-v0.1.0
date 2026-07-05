#!/usr/bin/env python
"""Verify a BioFrame public collection handoff bundle manifest."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff_manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    module = _load_handoff_module()
    report = module.verify_handoff_bundle(args.handoff_manifest)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(0 if report["status"] == "ok" else 1)


def _load_handoff_module():
    path = Path(__file__).with_name("build_public_collection_handoff_bundle.py")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load handoff bundle module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    main()
