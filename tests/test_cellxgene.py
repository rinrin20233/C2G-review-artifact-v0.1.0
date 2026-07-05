from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

from bioframe.cellxgene import (
    acquire_cellxgene_census_chunks,
    fetch_cellxgene_census_h5ad,
    summarize_cellxgene_acquisition,
)


class CellxgeneFetchTest(unittest.TestCase):
    def test_fetch_cellxgene_samples_joinids_before_export(self):
        fake_module = _FakeCellxgeneModule()
        previous_cellxgene = sys.modules.get("cellxgene_census")
        previous_numpy = sys.modules.get("numpy")
        sys.modules["cellxgene_census"] = fake_module
        sys.modules["numpy"] = np
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                result = fetch_cellxgene_census_h5ad(
                    root / "cellxgene.h5ad",
                    n_obs=5,
                    obs_value_filter="is_primary_data == True",
                    obs_columns=("cell_type", "donor_id"),
                    var_columns=("feature_name",),
                    seed=7,
                    manifest_path=root / "fetch_manifest.json",
                )

                self.assertEqual(result.exported_n_obs, 5)
                self.assertEqual(result.exported_n_vars, 3)
                self.assertEqual(result.matched_n_obs, 20)
                self.assertEqual(result.selected_n_obs, 5)
                self.assertTrue((root / "cellxgene.h5ad").exists())
                manifest = json.loads((root / "fetch_manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["requested_n_obs"], 5)
                self.assertEqual(manifest["matched_n_obs"], 20)
                self.assertEqual(manifest["obs_value_filter"], "is_primary_data == True")
                self.assertEqual(fake_module.last_get_obs["column_names"][0], "soma_joinid")
                self.assertEqual(len(fake_module.last_get_anndata["obs_coords"]), 5)
                self.assertIn("cell_type", fake_module.last_get_anndata["obs_column_names"])
        finally:
            if previous_cellxgene is None:
                sys.modules.pop("cellxgene_census", None)
            else:
                sys.modules["cellxgene_census"] = previous_cellxgene
            if previous_numpy is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = previous_numpy

    def test_fetch_cellxgene_dry_run_skips_anndata_export(self):
        fake_module = _FakeCellxgeneModule()
        previous_cellxgene = sys.modules.get("cellxgene_census")
        previous_numpy = sys.modules.get("numpy")
        sys.modules["cellxgene_census"] = fake_module
        sys.modules["numpy"] = np
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                result = fetch_cellxgene_census_h5ad(
                    root / "cellxgene.h5ad",
                    n_obs=7,
                    manifest_path=root / "dry_run.json",
                    dry_run_obs_only=True,
                )

                self.assertEqual(result.status, "dry_run_obs_only")
                self.assertEqual(result.exported_n_obs, 0)
                self.assertEqual(result.matched_n_obs, 20)
                self.assertEqual(result.selected_n_obs, 7)
                self.assertFalse((root / "cellxgene.h5ad").exists())
                self.assertEqual(fake_module.last_get_anndata, {})
        finally:
            if previous_cellxgene is None:
                sys.modules.pop("cellxgene_census", None)
            else:
                sys.modules["cellxgene_census"] = previous_cellxgene
            if previous_numpy is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = previous_numpy

    def test_acquire_cellxgene_dry_run_plans_chunks(self):
        fake_module = _FakeCellxgeneModule()
        previous_cellxgene = sys.modules.get("cellxgene_census")
        previous_numpy = sys.modules.get("numpy")
        sys.modules["cellxgene_census"] = fake_module
        sys.modules["numpy"] = np
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                result = acquire_cellxgene_census_chunks(
                    root / "acquire",
                    n_obs=9,
                    chunk_size=4,
                    sampling_strategy="contiguous",
                    dry_run_plan_only=True,
                )

                self.assertEqual(result.status, "planned")
                self.assertEqual(result.matched_n_obs, 20)
                self.assertEqual(result.selected_n_obs, 9)
                self.assertEqual(len(result.chunks), 3)
                self.assertEqual([chunk.n_obs for chunk in result.chunks], [4, 4, 1])
                self.assertTrue((root / "acquire" / "acquisition_manifest.json").exists())
                self.assertEqual(result.storage_preflight["status"], "unknown")
                self.assertEqual(result.storage_preflight["reason"], "no_completed_chunks_for_size_estimate")
                self.assertEqual(fake_module.last_get_anndata, {})
        finally:
            if previous_cellxgene is None:
                sys.modules.pop("cellxgene_census", None)
            else:
                sys.modules["cellxgene_census"] = previous_cellxgene
            if previous_numpy is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = previous_numpy

    def test_acquire_cellxgene_executes_chunks_with_explicit_coords(self):
        fake_module = _FakeCellxgeneModule()
        previous_cellxgene = sys.modules.get("cellxgene_census")
        previous_numpy = sys.modules.get("numpy")
        sys.modules["cellxgene_census"] = fake_module
        sys.modules["numpy"] = np
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                result = acquire_cellxgene_census_chunks(
                    root / "acquire",
                    n_obs=6,
                    chunk_size=3,
                    sampling_strategy="contiguous",
                    obs_columns=("cell_type",),
                )

                self.assertEqual(result.status, "ok")
                self.assertEqual(len(result.chunks), 2)
                self.assertEqual([chunk.status for chunk in result.chunks], ["ok", "ok"])
                self.assertTrue((root / "acquire" / "chunks" / "chunk_000000.h5ad").exists())
                self.assertTrue((root / "acquire" / "chunk_manifests" / "chunk_000001.json").exists())
                self.assertEqual(fake_module.last_get_anndata["obs_coords"], [3, 4, 5])
        finally:
            if previous_cellxgene is None:
                sys.modules.pop("cellxgene_census", None)
            else:
                sys.modules["cellxgene_census"] = previous_cellxgene
            if previous_numpy is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = previous_numpy

    def test_acquire_cellxgene_refuses_non_dry_run_when_min_free_space_is_unmet(self):
        fake_module = _FakeCellxgeneModule()
        previous_cellxgene = sys.modules.get("cellxgene_census")
        previous_numpy = sys.modules.get("numpy")
        sys.modules["cellxgene_census"] = fake_module
        sys.modules["numpy"] = np
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                with self.assertRaisesRegex(RuntimeError, "storage preflight failed"):
                    acquire_cellxgene_census_chunks(
                        root / "acquire",
                        n_obs=6,
                        chunk_size=3,
                        min_free_bytes=10**30,
                    )
                self.assertEqual(fake_module.last_get_anndata, {})
                manifest = json.loads((root / "acquire" / "acquisition_manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["storage_preflight"]["status"], "low_space")
                self.assertEqual(manifest["status"], "blocked_storage_preflight")
        finally:
            if previous_cellxgene is None:
                sys.modules.pop("cellxgene_census", None)
            else:
                sys.modules["cellxgene_census"] = previous_cellxgene
            if previous_numpy is None:
                sys.modules.pop("numpy", None)
            else:
                sys.modules["numpy"] = previous_numpy

    def test_summarize_cellxgene_acquisition_estimates_1m(self):
        with tempfile.TemporaryDirectory() as tmp:
            chunk_dir = Path(tmp) / "chunks"
            chunk_dir.mkdir()
            chunk_a = chunk_dir / "chunk_a.h5ad"
            chunk_b = chunk_dir / "chunk_b.h5ad"
            chunk_a.write_bytes(b"a" * 100)
            chunk_b.write_bytes(b"b" * 300)
            manifest = Path(tmp) / "acquisition_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "output_dir": tmp,
                        "requested_n_obs": 50,
                        "selected_n_obs": 50,
                        "chunk_size": 25,
                        "chunks": [
                            {
                                "status": "ok",
                                "n_obs": 25,
                                "output_h5ad": str(chunk_a),
                                "fetch_result": {
                                    "status": "ok",
                                    "timings_seconds": {
                                        "anndata_export": 100.0,
                                        "total": 101.0,
                                    },
                                },
                            },
                            {
                                "status": "skipped",
                                "n_obs": 25,
                                "output_h5ad": str(chunk_b),
                                "fetch_result": {
                                    "status": "ok",
                                    "timings_seconds": {
                                        "anndata_export": 200.0,
                                        "total": 202.0,
                                    },
                                },
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            summary = summarize_cellxgene_acquisition(manifest)

            self.assertEqual(summary.completed_chunks, 2)
            self.assertEqual(summary.completed_n_obs, 50)
            self.assertEqual(summary.mean_x_export_seconds, 150.0)
            self.assertEqual(summary.mean_x_export_seconds_per_cell, 6.0)
            self.assertEqual(summary.estimated_seconds_for_1m_by_chunk_mean, 6_000_000.0)
            self.assertEqual(summary.estimated_seconds_for_1m_by_per_cell_mean, 6_000_000.0)
            self.assertEqual(summary.storage_preflight["completed_payload_bytes"], 400)
            self.assertEqual(summary.storage_preflight["estimated_total_payload_bytes"], 400)
            self.assertIn(summary.storage_preflight["status"], {"ok", "low_space"})


class _FakeCellxgeneModule(types.ModuleType):
    def __init__(self) -> None:
        super().__init__("cellxgene_census")
        self.last_get_obs = {}
        self.last_get_anndata = {}

    def open_soma(self, *, census_version: str):
        return _FakeCensus(census_version)

    def get_obs(self, census, organism, *, value_filter, column_names):
        self.last_get_obs = {
            "census_version": census.census_version,
            "organism": organism,
            "value_filter": value_filter,
            "column_names": list(column_names),
        }
        return _FakeObsTable()

    def get_anndata(self, census, **kwargs):
        self.last_get_anndata = kwargs
        return _FakeAnnData(n_obs=len(kwargs["obs_coords"]), n_vars=3)


class _FakeCensus:
    def __init__(self, census_version: str) -> None:
        self.census_version = census_version

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


class _FakeObsTable:
    def concat(self):
        return self

    def to_pandas(self):
        import pandas as pd

        return pd.DataFrame({"soma_joinid": np.arange(20), "cell_type": ["T cell"] * 20})


class _FakeAnnData:
    def __init__(self, *, n_obs: int, n_vars: int) -> None:
        self.n_obs = n_obs
        self.n_vars = n_vars
        self.uns = {}

    def write_h5ad(self, path):
        Path(path).write_text("fake h5ad", encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
