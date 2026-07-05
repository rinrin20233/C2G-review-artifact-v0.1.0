import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path

from bioframe.cli import main
from bioframe.export_h5ad import export_h5ad_analysis
import bioframe.lifecycle as lifecycle
from bioframe.lifecycle import evict_layouts, optimize_profile
from bioframe.materialize import materialize_h5ad_analysis
from bioframe.roundtrip import assert_anndata_equal


class LifecycleProfileTest(unittest.TestCase):
    def test_minimal_optimize_evict_roundtrip(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            output = root / "dataset.bioframe"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0, 3], [0, 2, 0]], dtype=np.float32)),
                obs=pd.DataFrame(
                    {
                        "cell_type": pd.Categorical(["T", "B"], categories=["B", "T"]),
                        "donor_id": ["D1", "D2"],
                    },
                    index=["cell_b", "cell_a"],
                ),
                var=pd.DataFrame(index=["gene_3", "gene_1", "gene_2"]),
            )
            adata.layers["counts"] = sparse.csr_matrix(
                np.array([[1, 0, 3], [0, 2, 0]], dtype=np.int32)
            )
            adata.obsm["X_umap"] = np.array([[0.0, 1.0], [2.0, 3.0]], dtype=np.float32)
            adata.uns["note"] = {"roundtrip": True}
            adata.write_h5ad(source)
            original = adata.copy()

            result = materialize_h5ad_analysis(
                source,
                output,
                dataset_id="lifecycle_fixture",
                profile="minimal",
            )
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            layout_ids = {layout["layout_id"] for layout in manifest["physical_layouts"]}
            self.assertIn("X_csr_zarr", layout_ids)
            self.assertNotIn("X_csc_zarr", layout_ids)
            self.assertNotIn("obs_point_lookup_sqlite", layout_ids)
            self.assertEqual(manifest["lifecycle"]["active_profile"], "minimal")

            exported_minimal = root / "minimal_export.h5ad"
            export_h5ad_analysis(manifest, root=output, output_path=exported_minimal)
            assert_anndata_equal(original, ad.read_h5ad(exported_minimal))

            source.unlink()
            optimized = optimize_profile(result.manifest_path, profile="analysis")
            self.assertIn("X_csc_zarr", optimized.changed_layouts)
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            layout_ids = {layout["layout_id"] for layout in manifest["physical_layouts"]}
            self.assertIn("X_csc_zarr", layout_ids)
            self.assertIn("layer_counts_csc_zarr", layout_ids)
            self.assertIn("obs_point_lookup_sqlite", layout_ids)
            self.assertTrue((output / "matrices" / "X.csc.zarr").exists())
            self.assertEqual(manifest["lifecycle"]["active_profile"], "analysis")

            evicted = evict_layouts(result.manifest_path, profile="analysis")
            self.assertIn("X_csc_zarr", evicted.changed_layouts)
            self.assertIn("layer_counts_csc_zarr", evicted.changed_layouts)
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            layout_ids = {layout["layout_id"] for layout in manifest["physical_layouts"]}
            self.assertNotIn("X_csc_zarr", layout_ids)
            self.assertNotIn("layer_counts_csc_zarr", layout_ids)
            self.assertNotIn("obs_point_lookup_sqlite", layout_ids)
            self.assertFalse((output / "matrices" / "X.csc.zarr").exists())
            self.assertFalse((output / "matrices" / "layer_counts.csc.zarr").exists())

            exported_evicted = root / "evicted_export.h5ad"
            export_h5ad_analysis(manifest, root=output, output_path=exported_evicted)
            assert_anndata_equal(original, ad.read_h5ad(exported_evicted))

    def test_analysis_optimize_streams_large_csc_derivation(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            output = root / "dataset.bioframe"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_1", "gene_2"]),
            )
            adata.write_h5ad(source)
            result = materialize_h5ad_analysis(
                source,
                output,
                dataset_id="large_csc_guard_fixture",
                profile="minimal",
            )
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"]["lossless_export"] = False
            manifest["lifecycle"]["lossless_limitations"] = ["fixture limitation"]
            result.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not marked lossless-exportable"):
                export_h5ad_analysis(manifest, root=output, output_path=root / "blocked.h5ad")

            manifest["lifecycle"]["streaming_large_h5ad"] = True
            result.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            original_limit = lifecycle.MAX_IN_MEMORY_CSC_DERIVATION_NNZ
            lifecycle.MAX_IN_MEMORY_CSC_DERIVATION_NNZ = 1
            try:
                optimize_profile(result.manifest_path, profile="analysis")
            finally:
                lifecycle.MAX_IN_MEMORY_CSC_DERIVATION_NNZ = original_limit

            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            layout_ids = {layout["layout_id"] for layout in manifest["physical_layouts"]}
            layouts = {layout["layout_id"]: layout for layout in manifest["physical_layouts"]}
            self.assertIn("X_csc_zarr", layout_ids)
            self.assertEqual(layouts["X_csc_zarr"]["derivation_engine"], "streaming_csr_to_csc_v1")
            self.assertFalse(manifest["lifecycle"]["lossless_export"])
            streamed = root / "streamed.h5ad"
            manifest["lifecycle"]["lossless_export"] = True
            export_h5ad_analysis(manifest, root=output, output_path=streamed)
            restored = ad.read_h5ad(streamed)
            self.assertEqual(restored.shape, adata.shape)
            self.assertEqual(restored.X.toarray().tolist(), adata.X.toarray().tolist())

    def test_verify_roundtrip_uses_backed_comparison_for_streaming_manifest(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            output = root / "dataset.bioframe"
            exported = root / "exported.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0, 3], [0, 2, 0]], dtype=np.float32)),
                obs=pd.DataFrame(
                    {"cell_type": pd.Categorical(["T", "B"], categories=["B", "T"])},
                    index=["cell_1", "cell_2"],
                ),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3"]),
            )
            adata.write_h5ad(source)
            result = materialize_h5ad_analysis(source, output, dataset_id="streaming_cli_guard")
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"]["streaming_large_h5ad"] = True
            manifest["lifecycle"]["lossless_export"] = True
            result.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                exit_code = main(
                    [
                        "verify-roundtrip",
                        str(result.manifest_path),
                        "--source",
                        str(source),
                        "--export-path",
                        str(exported),
                    ]
                )

            self.assertEqual(exit_code, 0, stderr.getvalue())
            report = json.loads(stdout.getvalue())
            self.assertEqual(report["comparison"]["mode"], "backed_structural_sampled")
            self.assertTrue(report["comparison"]["ok"])
            self.assertTrue(exported.exists())

    def test_analysis_optimize_registers_existing_streaming_raw_layout(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            output = root / "dataset.bioframe"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_1", "gene_2"]),
            )
            adata.raw = adata
            adata.write_h5ad(source)
            result = materialize_h5ad_analysis(
                source,
                output,
                dataset_id="raw_layout_migration_fixture",
                profile="minimal",
            )
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            manifest["lifecycle"]["streaming_large_h5ad"] = True
            manifest["physical_layouts"] = [
                layout for layout in manifest["physical_layouts"] if layout["layout_id"] != "raw_X_csr_zarr"
            ]
            result.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            optimize_profile(result.manifest_path, profile="analysis")

            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            layouts = {layout["layout_id"]: layout for layout in manifest["physical_layouts"]}
            self.assertEqual(layouts["raw_X_csr_zarr"]["layout_type"], "raw_matrix")
            self.assertIn("matrices/raw_X.csr.zarr", layouts["raw_X_csr_zarr"]["storage_refs"])

    def test_training_evict_removes_shard_directory(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            output = root / "dataset.bioframe"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2], [3, 0]], dtype=np.float32)),
                obs=pd.DataFrame({"cell_type": ["T", "B", "T"]}, index=["c1", "c2", "c3"]),
                var=pd.DataFrame(index=["g1", "g2"]),
            )
            adata.write_h5ad(source)
            result = materialize_h5ad_analysis(source, output, dataset_id="training_evict_fixture")
            optimize_profile(result.manifest_path, profile="training", metadata_columns=("cell_type",))
            self.assertTrue((output / "training_shards").exists())
            self.assertTrue((output / "training_shards" / "manifest.json").exists())

            evicted = evict_layouts(result.manifest_path, profile="training")

            self.assertIn("training_shards_rna_sparse_tokens", evicted.changed_layouts)
            self.assertIn("training_shards/manifest.json", evicted.removed_refs)
            self.assertFalse((output / "training_shards").exists())
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            layout_ids = {layout["layout_id"] for layout in manifest["physical_layouts"]}
            self.assertNotIn("training_shards_rna_sparse_tokens", layout_ids)
            self.assertNotIn("training", manifest["lifecycle"]["available_profiles"])


if __name__ == "__main__":
    unittest.main()
