import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.bibm2026_experiment_audit import build_report, inspect_h5ad_light, inspect_xenium_zip


class Bibm2026ExperimentAuditTest(unittest.TestCase):
    def test_build_report_from_small_fixtures(self):
        try:
            import h5py
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            xenium_zip = root / "xenium.zip"
            with zipfile.ZipFile(xenium_zip, "w") as zf:
                zf.writestr("outs/cell_feature_matrix.h5", "placeholder")
                zf.writestr("outs/transcripts.parquet", "placeholder")
                zf.writestr("outs/cells.parquet", "placeholder")
                zf.writestr("outs/cell_boundaries.parquet", "placeholder")
                zf.writestr("outs/nucleus_boundaries.parquet", "placeholder")
            h5ad = root / "atlas.h5ad"
            with h5py.File(h5ad, "w") as h5:
                h5.create_group("X").attrs["encoding-type"] = "csr_matrix"
                h5.create_group("obs")
                h5.create_group("var")
                h5.create_group("obsm")
                h5.create_group("uns")
            manifest = {
                "dataset_id": "fixture",
                "physical_layouts": [
                    {"layout_id": "X_csr_zarr", "derived": True, "provenance": {"operation": "csr"}},
                    {"layout_id": "training_shards_rna_sparse_tokens", "storage_refs": ["training_shards/manifest.json"]},
                ],
                "analysis_artifacts": [
                    {"artifact_type": "spatial_points", "coordinate_system": "source"},
                    {"artifact_type": "spatial_image", "coordinate_system": "source"},
                    {"artifact_type": "spatial_object_table", "source_path": "transcripts.parquet"},
                ],
            }
            e2 = {
                "dataset_id": "fixture",
                "methods": {"bioframe_indexed": {}, "duckdb_parquet_scan": {}},
                "baselines": {"spatialdata": {"status": "not_run"}},
                "parameters": {},
                "agreement": {},
            }

            report = build_report(
                xenium_zip=xenium_zip,
                he_image=None,
                atlas_h5ad=h5ad,
                manifest=manifest,
                manifest_path=root / "manifest.json",
                e2=e2,
                e2_path=root / "e2.json",
            )

            self.assertEqual(report["experiments"]["E1_multimodal_cell_profiling_coverage"]["status"], "smoke_audit_complete")
            self.assertEqual(report["experiments"]["E2_spatial_query_capability"]["status"], "result_available")
            self.assertIn("E3_online_access_performance", report["experiments"])
            self.assertIn("E4_foundation_model_training_readiness", report["experiments"])
            self.assertTrue(inspect_xenium_zip(xenium_zip)["signals"]["rna"])
            self.assertEqual(inspect_h5ad_light(h5ad)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
