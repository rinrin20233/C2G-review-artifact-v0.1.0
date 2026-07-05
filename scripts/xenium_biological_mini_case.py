#!/usr/bin/env python3
"""Small cell-centric biological workflow on the Xenium kidney BioFrame."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from bioframe.dataset import open_dataset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--window-size", type=float, default=500.0)
    parser.add_argument("--feature-count", type=int, default=12)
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
    ds = open_dataset(args.manifest)
    coords = ds.spatial.coordinates()
    center = coords.iloc[len(coords) // 2]
    half = float(args.window_size) / 2.0
    bounds = {
        "x_min": float(center["x"] - half),
        "y_min": float(center["y"] - half),
        "x_max": float(center["x"] + half),
        "y_max": float(center["y"] + half),
    }
    cells = ds.spatial.window(bounds["x_min"], bounds["y_min"], bounds["x_max"], bounds["y_max"])
    cell_ids = tuple(str(value) for value in cells.ids[:512])
    obs = ds.obs().loc[list(cell_ids)] if cell_ids else ds.obs().iloc[0:0]
    features = list(ds.var().index[: int(args.feature_count)])
    selected = ds.select_features(features)
    cell_selection = cells if len(cells) <= 512 else _selection_from_ids(ds, cell_ids)
    matrix = ds.X.select(cells=cell_selection, features=selected) if len(cell_selection) else None
    transcripts = ds.spatial.transcripts(bounds["x_min"], bounds["y_min"], bounds["x_max"], bounds["y_max"])
    media = _compact_image_patch(
        ds.spatial.image_patch(window=(bounds["x_min"], bounds["y_min"], bounds["x_max"], bounds["y_max"]))
    )
    return {
        "status": "complete",
        "dataset_id": ds.dataset_id,
        "roi_bounds": bounds,
        "selected_cells": int(len(cells)),
        "profiled_cells": int(len(cell_ids)),
        "transcripts_in_roi": int(len(transcripts)),
        "transcripts_per_cell": None if len(cells) == 0 else float(len(transcripts) / len(cells)),
        "cell_morphology": _numeric_columns(obs, ["cell_area", "nucleus_area", "transcript_counts", "total_counts"]),
        "top_transcript_features": _top_counts(transcripts, ["feature_name", "gene", "gene_name", "target"], n=10),
        "matrix_feature_sums": _matrix_feature_sums(matrix, features),
        "image_patch_descriptor": media,
        "provenance": {
            "manifest": str(args.manifest),
            "access_pattern": "spatial_window -> cells -> obs/matrix/transcripts/image_patch",
            "claim": "C2G/BioFrame composed cell-centric access enables a small ROI/niche readout with provenance-linked matrix, transcript, morphology, and media descriptors.",
        },
    }


def _selection_from_ids(ds: Any, ids: tuple[str, ...]) -> Any:
    from bioframe.dataset import CellSelection

    obs = ds.obs()
    return CellSelection(ids=ids, positions=tuple(int(obs.loc[cell_id, "__bioframe_order"]) for cell_id in ids))


def _numeric_columns(frame: Any, columns: list[str]) -> dict[str, dict[str, float]]:
    report: dict[str, dict[str, float]] = {}
    for column in columns:
        if column not in frame.columns or len(frame) == 0:
            continue
        values = frame[column].astype(float)
        report[column] = {
            "mean": float(values.mean()),
            "median": float(values.median()),
            "min": float(values.min()),
            "max": float(values.max()),
        }
    return report


def _top_counts(frame: Any, candidates: list[str], *, n: int) -> dict[str, int]:
    for column in candidates:
        if column in frame.columns:
            return {str(k): int(v) for k, v in frame[column].astype(str).value_counts().head(n).items()}
    return {}


def _matrix_feature_sums(matrix: Any, features: list[str]) -> dict[str, float]:
    if matrix is None:
        return {}
    import numpy as np

    sums = np.asarray(matrix.sum(axis=0)).ravel()
    return {str(feature): float(value) for feature, value in zip(features, sums)}


def _compact_image_patch(patch: dict[str, Any]) -> dict[str, Any]:
    compact = dict(patch)
    cell_ids = list(compact.get("cell_ids", []))
    positions = list(compact.get("positions", []))
    compact["cell_count"] = len(cell_ids)
    compact["cell_ids_head"] = cell_ids[:20]
    compact["positions_head"] = positions[:20]
    compact.pop("cell_ids", None)
    compact.pop("positions", None)
    return compact


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Xenium Biological Mini-Case",
        "",
        f"- dataset: `{result['dataset_id']}`",
        f"- ROI bounds: `{result['roi_bounds']}`",
        f"- selected cells: {result['selected_cells']}",
        f"- profiled cells: {result['profiled_cells']}",
        f"- transcripts in ROI: {result['transcripts_in_roi']}",
        f"- transcripts per cell: {result['transcripts_per_cell']}",
        "",
        "## Top Transcript Features",
        "",
    ]
    for key, value in result["top_transcript_features"].items():
        lines.append(f"- {key}: {value}")
    lines.extend(["", "## Matrix Feature Sums", ""])
    for key, value in result["matrix_feature_sums"].items():
        lines.append(f"- {key}: {value:.3f}")
    lines.extend(["", "## Provenance", "", result["provenance"]["claim"], ""])
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
