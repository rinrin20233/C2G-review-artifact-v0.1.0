#!/usr/bin/env python3
"""Audit training split leakage on independent keys with an injected-leak control."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shard_manifest", type=Path)
    parser.add_argument("--audit-keys", default="donor_id,sample_id")
    parser.add_argument("--positive-control-dir", type=Path)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args(argv)

    result = run(args)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(result), encoding="utf-8")
    print(json.dumps({"output_json": str(args.output_json), "output_md": str(args.output_md) if args.output_md else None}, indent=2))
    return 0


def run(args: argparse.Namespace) -> dict[str, Any]:
    keys = [item.strip() for item in args.audit_keys.split(",") if item.strip()]
    baseline = audit_independent_keys(args.shard_manifest, keys)
    result: dict[str, Any] = {
        "status": "complete",
        "shard_manifest": str(args.shard_manifest),
        "audit_keys": keys,
        "baseline": baseline,
    }
    if args.positive_control_dir:
        if args.positive_control_dir.exists():
            shutil.rmtree(args.positive_control_dir)
        copy_metadata_only(args.shard_manifest, args.positive_control_dir)
        injected = inject_leak(args.positive_control_dir / "manifest.json", keys)
        result["positive_control"] = {
            "manifest": str(args.positive_control_dir / "manifest.json"),
            "injected": injected,
            "audit": audit_independent_keys(args.positive_control_dir / "manifest.json", keys),
        }
    return result


def copy_metadata_only(shard_manifest: Path, output_dir: Path) -> None:
    manifest = json.loads(shard_manifest.read_text(encoding="utf-8"))
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    root = shard_manifest.parent
    for shard in manifest.get("shards", []):
        metadata_file = shard.get("files", {}).get("sample_metadata")
        if not metadata_file:
            continue
        shard_dir = output_dir / str(shard["path"])
        shard_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / str(shard["path"]) / str(metadata_file), shard_dir / str(metadata_file))


def audit_independent_keys(shard_manifest: Path, keys: list[str]) -> dict[str, Any]:
    import pandas as pd

    manifest = json.loads(shard_manifest.read_text(encoding="utf-8"))
    root = shard_manifest.parent
    frames = []
    for shard in manifest.get("shards", []):
        metadata_file = shard.get("files", {}).get("sample_metadata")
        if not metadata_file:
            continue
        frame = pd.read_parquet(root / shard["path"] / metadata_file)
        frame["__shard_id"] = int(shard["shard_id"])
        frames.append(frame)
    if not frames:
        return {"status": "no_metadata", "leakage_violations": []}
    table = pd.concat(frames, ignore_index=True)
    violations: dict[str, list[str]] = {}
    missing = [key for key in keys if key not in table.columns]
    for key in keys:
        if key not in table.columns or "split" not in table.columns:
            continue
        key_violations: list[str] = []
        grouped = table[[key, "split"]].dropna().astype(str)
        for value, group in grouped.groupby(key):
            splits = sorted(set(group["split"]))
            if len(splits) > 1:
                key_violations.append(f"{value}:{','.join(splits)}")
                if len(key_violations) >= 20:
                    break
        violations[key] = key_violations
    return {
        "status": "complete",
        "n_rows": int(len(table)),
        "missing_keys": missing,
        "split_counts": {str(k): int(v) for k, v in table["split"].astype(str).value_counts(dropna=False).items()} if "split" in table else {},
        "leakage_violations": violations,
        "total_violations": int(sum(len(v) for v in violations.values())),
    }


def inject_leak(shard_manifest: Path, keys: list[str]) -> dict[str, Any]:
    import pandas as pd

    manifest = json.loads(shard_manifest.read_text(encoding="utf-8"))
    root = shard_manifest.parent
    key = keys[0] if keys else "donor_id"
    for shard in manifest.get("shards", []):
        metadata_file = shard.get("files", {}).get("sample_metadata")
        if not metadata_file:
            continue
        path = root / shard["path"] / metadata_file
        frame = pd.read_parquet(path)
        if key not in frame.columns or "split" not in frame.columns or len(frame) < 2:
            continue
        value = frame[key].dropna().astype(str).iloc[0]
        rows = frame.index[frame[key].astype(str) == value].tolist()
        if not rows:
            continue
        target = rows[0]
        old_split = str(frame.loc[target, "split"])
        new_split = "val" if old_split != "val" else "train"
        frame.loc[target, "split"] = new_split
        frame.to_parquet(path, index=False)
        return {"key": key, "value": value, "row": int(target), "old_split": old_split, "new_split": new_split, "metadata_path": str(path)}
    return {"status": "not_injected", "reason": "no suitable metadata row"}


def render_markdown(result: dict[str, Any]) -> str:
    lines = ["# Split Leakage Positive Control", "", f"- manifest: `{result['shard_manifest']}`", f"- audit keys: {', '.join(result['audit_keys'])}"]
    base = result["baseline"]
    lines.append(f"- baseline total violations: {base.get('total_violations')}")
    if "positive_control" in result:
        pc = result["positive_control"]
        lines.append("")
        lines.append("## Positive Control")
        lines.append(f"- injected: `{pc['injected']}`")
        lines.append(f"- detected total violations: {pc['audit'].get('total_violations')}")
        lines.append(f"- violations: `{pc['audit'].get('leakage_violations')}`")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
