#!/usr/bin/env python3
"""Audit split leakage for donor-crossing keys through anchored composites."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shard_manifest", type=Path)
    parser.add_argument("--anchor-key", default="donor_id")
    parser.add_argument("--cross-key", default="cell_type")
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
    baseline = audit_cross_key(args.shard_manifest, anchor_key=args.anchor_key, cross_key=args.cross_key)
    result: dict[str, Any] = {
        "status": "complete",
        "shard_manifest": str(args.shard_manifest),
        "anchor_key": args.anchor_key,
        "cross_key": args.cross_key,
        "interpretation": (
            "The cross key is allowed, and expected, to appear across donors and splits globally. "
            "Leakage is audited on the anchored composite anchor_key|cross_key, which should remain "
            "split-exclusive when the anchor key is split-exclusive."
        ),
        "baseline": baseline,
    }
    if args.positive_control_dir:
        if args.positive_control_dir.exists():
            shutil.rmtree(args.positive_control_dir)
        copy_metadata_only(args.shard_manifest, args.positive_control_dir)
        injected = inject_cross_key_leak(
            args.positive_control_dir / "manifest.json",
            anchor_key=args.anchor_key,
            cross_key=args.cross_key,
        )
        result["positive_control"] = {
            "manifest": str(args.positive_control_dir / "manifest.json"),
            "injected": injected,
            "audit": audit_cross_key(
                args.positive_control_dir / "manifest.json",
                anchor_key=args.anchor_key,
                cross_key=args.cross_key,
            ),
        }
    return result


def read_metadata(shard_manifest: Path) -> Any:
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
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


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


def audit_cross_key(shard_manifest: Path, *, anchor_key: str, cross_key: str) -> dict[str, Any]:
    table = read_metadata(shard_manifest)
    if table.empty:
        return {"status": "no_metadata"}
    missing = [key for key in (anchor_key, cross_key, "split") if key not in table.columns]
    if missing:
        return {"status": "missing_keys", "missing_keys": missing, "n_rows": int(len(table))}

    usable = table[[anchor_key, cross_key, "split"]].dropna().astype(str).copy()
    global_cross = {
        "n_values": int(usable[cross_key].nunique()),
        "values_crossing_splits": int((usable.groupby(cross_key)["split"].nunique() > 1).sum()),
        "values_crossing_anchors": int((usable.groupby(cross_key)[anchor_key].nunique() > 1).sum()),
        "top_values": {
            str(k): int(v)
            for k, v in usable[cross_key].value_counts(dropna=False).head(12).items()
        },
    }

    usable["__composite"] = usable[anchor_key] + "|" + usable[cross_key]
    violations: list[str] = []
    for value, group in usable[["__composite", "split"]].groupby("__composite"):
        splits = sorted(set(group["split"]))
        if len(splits) > 1:
            violations.append(f"{value}:{','.join(splits)}")
            if len(violations) >= 50:
                break

    return {
        "status": "complete",
        "n_rows": int(len(table)),
        "usable_rows": int(len(usable)),
        "global_cross_key_distribution": global_cross,
        "composite_key": f"{anchor_key}|{cross_key}",
        "composite_unique_count": int(usable["__composite"].nunique()),
        "composite_split_violations": violations,
        "total_composite_violations": int(len(violations)),
        "split_counts": {str(k): int(v) for k, v in table["split"].astype(str).value_counts(dropna=False).items()},
    }


def inject_cross_key_leak(shard_manifest: Path, *, anchor_key: str, cross_key: str) -> dict[str, Any]:
    import pandas as pd

    manifest = json.loads(shard_manifest.read_text(encoding="utf-8"))
    root = shard_manifest.parent
    for shard in manifest.get("shards", []):
        metadata_file = shard.get("files", {}).get("sample_metadata")
        if not metadata_file:
            continue
        path = root / shard["path"] / metadata_file
        frame = pd.read_parquet(path)
        if any(key not in frame.columns for key in (anchor_key, cross_key, "split")) or len(frame) < 2:
            continue
        target = frame[[anchor_key, cross_key, "split"]].dropna().index[0]
        old_split = str(frame.loc[target, "split"])
        new_split = "val" if old_split != "val" else "train"
        injected = {
            "row": int(target),
            "anchor_key": anchor_key,
            "anchor_value": str(frame.loc[target, anchor_key]),
            "cross_key": cross_key,
            "cross_value": str(frame.loc[target, cross_key]),
            "old_split": old_split,
            "new_split": new_split,
            "metadata_path": str(path),
        }
        frame.loc[target, "split"] = new_split
        frame.to_parquet(path, index=False)
        return injected
    return {"status": "not_injected", "reason": "no suitable metadata row"}


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Split Leakage Cross-Key Audit",
        "",
        f"- manifest: `{result['shard_manifest']}`",
        f"- anchor key: `{result['anchor_key']}`",
        f"- cross key: `{result['cross_key']}`",
        f"- interpretation: {result['interpretation']}",
    ]
    baseline = result["baseline"]
    global_cross = baseline.get("global_cross_key_distribution", {})
    lines.extend(
        [
            "",
            "## Baseline",
            f"- rows: {baseline.get('n_rows')}",
            f"- cross-key values: {global_cross.get('n_values')}",
            f"- cross-key values crossing splits globally: {global_cross.get('values_crossing_splits')}",
            f"- cross-key values crossing anchors globally: {global_cross.get('values_crossing_anchors')}",
            f"- composite key: `{baseline.get('composite_key')}`",
            f"- composite split violations: {baseline.get('total_composite_violations')}",
        ]
    )
    if "positive_control" in result:
        pc = result["positive_control"]
        lines.extend(
            [
                "",
                "## Positive Control",
                f"- injected: `{pc['injected']}`",
                f"- detected composite split violations: {pc['audit'].get('total_composite_violations')}",
                f"- violations: `{pc['audit'].get('composite_split_violations')}`",
            ]
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
