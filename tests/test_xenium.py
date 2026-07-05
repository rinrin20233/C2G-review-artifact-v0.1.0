from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse

from bioframe.cli import main
from bioframe.dataset import open_dataset
from bioframe.xenium import xenium_to_h5ad


class XeniumImportTest(unittest.TestCase):
    def test_xenium_bundle_converts_to_h5ad_with_spatial_coordinates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xenium_dir = root / "xenium"
            xenium_dir.mkdir()
            _write_xenium_fixture(xenium_dir)

            output_h5ad = root / "fixture.h5ad"
            result = xenium_to_h5ad(xenium_dir, output_h5ad, compression=None)

            self.assertEqual(result.n_obs, 3)
            self.assertEqual(result.n_vars, 4)
            self.assertEqual(result.spatial_key, "spatial")

            import anndata as ad

            adata = ad.read_h5ad(output_h5ad)
            self.assertEqual(adata.shape, (3, 4))
            self.assertIn("spatial", adata.obsm)
            np.testing.assert_array_equal(adata.obs_names.to_numpy(), np.array(["cell_a", "cell_b", "cell_c"]))
            np.testing.assert_allclose(adata.obsm["spatial"][1], np.array([20.0, 25.0]))

    def test_import_xenium_cli_materializes_bioframe_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xenium_dir = root / "xenium"
            xenium_dir.mkdir()
            _write_xenium_fixture(xenium_dir)
            output_dir = root / "xenium.bioframe"
            work_dir = root / "work"

            stdout = StringIO()
            stderr = StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                exit_code = main(
                    [
                        "import-xenium",
                        str(xenium_dir),
                        str(output_dir),
                        "--work-dir",
                        str(work_dir),
                        "--dataset-id",
                        "xenium_fixture",
                    ]
                )

            self.assertEqual(exit_code, 0)
            manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["dataset_id"], "xenium_fixture")
            ds = open_dataset(output_dir)
            self.assertTrue(ds.spatial.has_spatial())
            self.assertEqual(ds.spatial.window(0, 0, 30, 30).ids, ("cell_a", "cell_b"))

    def test_deliver_xenium_builds_then_reuses_existing_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xenium_dir = root / "xenium"
            xenium_dir.mkdir()
            _write_xenium_fixture(xenium_dir)
            output_dir = root / "xenium.bioframe"
            work_dir = root / "work"
            report_path = root / "xenium_delivery.json"
            summary_json = root / "xenium_delivery_summary.json"
            summary_md = root / "xenium_delivery_summary.md"

            stdout = StringIO()
            stderr = StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                exit_code = main(
                    [
                        "deliver-xenium",
                        str(xenium_dir),
                        str(output_dir),
                        "--work-dir",
                        str(work_dir),
                        "--dataset-id",
                        "xenium_fixture",
                        "--online-filter-column",
                        "transcript_counts",
                        "--max-selected-cells",
                        "2",
                        "--feature-count",
                        "2",
                        "--skip-training-benchmark",
                        "--max-analysis-storage-amp",
                        "1000",
                        "--max-final-storage-amp",
                        "1000",
                        "--max-training-storage-amp",
                        "1000",
                        "--max-metadata-query-p95-ms",
                        "1000",
                        "--max-matrix-slice-p95-ms",
                        "1000",
                        "--max-spatial-window-p95-ms",
                        "1000",
                        "--max-spatial-radius-p95-ms",
                        "1000",
                        "--output-json",
                        str(report_path),
                        "--summary-json",
                        str(summary_json),
                        "--summary-md",
                        str(summary_md),
                    ]
                )

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(exit_code, 0, report)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["delivery_mode"], "build_or_rebuild_artifact")
            self.assertEqual(report["conversion"]["n_obs"], 3)
            self.assertTrue((output_dir / "manifest.json").exists())
            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["source"]["x_shape"], [3, 4])
            self.assertIn("BioFrame Delivery Summary", summary_md.read_text(encoding="utf-8"))

            reuse_report_path = root / "xenium_delivery_reuse.json"
            reuse_summary_json = root / "xenium_delivery_reuse_summary.json"
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                reuse_code = main(
                    [
                        "deliver-xenium",
                        str(xenium_dir),
                        str(output_dir),
                        "--dataset-id",
                        "xenium_fixture",
                        "--online-filter-column",
                        "transcript_counts",
                        "--max-selected-cells",
                        "2",
                        "--feature-count",
                        "2",
                        "--skip-training-benchmark",
                        "--max-analysis-storage-amp",
                        "1000",
                        "--max-final-storage-amp",
                        "1000",
                        "--max-training-storage-amp",
                        "1000",
                        "--max-metadata-query-p95-ms",
                        "1000",
                        "--max-matrix-slice-p95-ms",
                        "1000",
                        "--max-spatial-window-p95-ms",
                        "1000",
                        "--max-spatial-radius-p95-ms",
                        "1000",
                        "--output-json",
                        str(reuse_report_path),
                        "--summary-json",
                        str(reuse_summary_json),
                    ]
                )
            reuse_report = json.loads(reuse_report_path.read_text(encoding="utf-8"))
            self.assertEqual(reuse_code, 0, reuse_report)
            self.assertEqual(reuse_report["delivery_mode"], "reuse_existing_artifact")
            reuse_summary = json.loads(reuse_summary_json.read_text(encoding="utf-8"))
            self.assertEqual(reuse_summary["delivery_mode"], "reuse_existing_artifact")
            self.assertEqual(reuse_summary["source"]["x_shape"], [3, 4])


def _write_xenium_fixture(root: Path) -> None:
    import h5py

    matrix = sparse.csr_matrix(
        np.array(
            [
                [1, 0, 2, 0],
                [0, 3, 0, 4],
                [5, 0, 0, 6],
            ],
            dtype=np.float32,
        )
    )
    tenx_matrix = matrix.T.tocsc()
    with h5py.File(root / "cell_feature_matrix.h5", "w") as handle:
        group = handle.create_group("matrix")
        group.create_dataset("data", data=tenx_matrix.data)
        group.create_dataset("indices", data=tenx_matrix.indices)
        group.create_dataset("indptr", data=tenx_matrix.indptr)
        group.create_dataset("shape", data=np.array(tenx_matrix.shape, dtype=np.int64))
        group.create_dataset("barcodes", data=np.array([b"cell_a", b"cell_b", b"cell_c"]))
        features = group.create_group("features")
        features.create_dataset("id", data=np.array([b"gene_1", b"gene_2", b"gene_3", b"gene_4"]))
        features.create_dataset("name", data=np.array([b"GeneA", b"GeneB", b"GeneC", b"GeneD"]))
        features.create_dataset("feature_type", data=np.array([b"Gene Expression"] * 4))
        features.create_dataset("genome", data=np.array([b"GRCh38"] * 4))

    pd.DataFrame(
        {
            "cell_id": ["cell_b", "cell_a", "cell_c"],
            "x_centroid": [20.0, 10.0, 40.0],
            "y_centroid": [25.0, 15.0, 45.0],
            "transcript_counts": [7, 3, 11],
            "cell_area": [50.0, 40.0, 60.0],
        }
    ).to_parquet(root / "cells.parquet", index=False)


if __name__ == "__main__":
    unittest.main()
