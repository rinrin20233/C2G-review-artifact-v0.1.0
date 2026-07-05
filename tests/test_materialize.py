import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from bioframe.benchmark import check_benchmark_readiness
from bioframe.benchmark import run_analysis_smoke_benchmark, storage_amplification_report
from bioframe.manifest import validate_manifest
from bioframe.matrix_store import (
    read_csc_zarr_feature_slice,
    read_csr_zarr_matrix,
    write_csc_zarr_from_csr_zarr,
    write_csr_zarr,
    write_h5ad_csr_zarr,
)
from bioframe.materialize import _write_indexed_frame, materialize_h5ad_analysis


class H5adMaterializationTest(unittest.TestCase):
    def test_materialize_h5ad_analysis_layout(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "fixture.h5ad"
            output = root / "bioframe_fixture"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame(
                    {
                        "cell_type": pd.Categorical(
                            ["T", "B"],
                            categories=["B", "T"],
                        )
                    },
                    index=["cell_1", "cell_2"],
                ),
                var=pd.DataFrame({"feature_name": ["A", "B"]}, index=["gene_A", "gene_B"]),
            )
            adata.layers["counts"] = sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.int32))
            adata.raw = adata
            adata.write_h5ad(source)

            result = materialize_h5ad_analysis(source, output, dataset_id="fixture")

            self.assertTrue((output / "tables" / "obs_wide.parquet").exists())
            self.assertTrue((output / "tables" / "var_wide.parquet").exists())
            self.assertTrue((output / "tables" / "obs_categories.json").exists())
            self.assertTrue((output / "tables" / "var_categories.json").exists())
            self.assertTrue((output / "matrices" / "X.csr.zarr").exists())
            self.assertTrue((output / "matrices" / "layer_counts.csr.zarr").exists())

            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            validate_manifest(manifest)
            self.assertEqual(manifest["metadata_model"]["canonical"], "hierarchical_metadata")
            layouts = {layout["layout_id"]: layout for layout in manifest["physical_layouts"]}
            self.assertEqual(layouts["X_csr_zarr"]["matrix_format"], "csr_zarr_v2")
            self.assertEqual(layouts["X_csc_zarr"]["matrix_format"], "csc_zarr_v2")
            self.assertEqual(layouts["raw_X_csr_zarr"]["layout_type"], "raw_matrix")
            self.assertIn("tables/raw_var.parquet", layouts["raw_X_csr_zarr"]["storage_refs"])
            self.assertTrue(layouts["X_csr_zarr"]["immutable"])
            self.assertIn("chunk_policy", layouts["X_csr_zarr"])
            self.assertEqual(
                manifest["category_dictionaries"]["obs"]["columns"]["cell_type"]["categories"],
                ["B", "T"],
            )
            category_source_paths = {
                entry["source_path"]
                for entry in manifest["source_maps"]
                if entry["bioframe_object_type"] == "category_dictionary"
            }
            self.assertIn("obs/cell_type/categories", category_source_paths)
            readiness = check_benchmark_readiness(manifest, root=output)
            by_name = {item.workload: item for item in readiness.workloads}
            self.assertEqual(by_name["metadata_filter"].status, "ready")
            self.assertEqual(by_name["matrix_cell_slice"].status, "ready")
            self.assertEqual(by_name["matrix_feature_slice"].status, "ready")

            smoke = run_analysis_smoke_benchmark(
                manifest,
                root=output,
                metadata_column="cell_type",
            )
            self.assertEqual(smoke["obs_rows"], 2)
            self.assertEqual(smoke["matrix_shape"], [2, 2])
            self.assertEqual(smoke["filter_result_rows"], 1)

            storage = storage_amplification_report(manifest, root=output)
            self.assertGreater(storage["local_layout_total_size_bytes"], 0)
            self.assertIsNotNone(storage["analysis_storage_amplification"])
            self.assertEqual(storage["storage_amplification"], storage["analysis_storage_amplification"])
            self.assertIn("minimal", storage["by_profile"])
            self.assertIn("analysis", storage["by_profile"])
            self.assertIn("analysis_matrix", storage["by_layout_type"])
            self.assertIn("raw_matrix", storage["by_layout_type"])

    def test_indexed_frame_writer_deduplicates_metadata_columns(self):
        try:
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            output = root / "obs_wide.parquet"
            categories = root / "obs_categories.json"
            obs = pd.DataFrame(
                [["A", "B", "E"], ["C", "D", "F"]],
                columns=["Clusters", "Clusters", "clusters"],
                index=["cell_1", "cell_2"],
            )

            _write_indexed_frame(
                obs,
                output,
                index_name="obs_id",
                categories_path=categories,
                row_group_size=1024,
            )

            materialized_obs = pd.read_parquet(output)
            self.assertIn("Clusters", materialized_obs.columns)
            self.assertIn("Clusters__2", materialized_obs.columns)
            self.assertIn("clusters__3", materialized_obs.columns)
            self.assertTrue(categories.exists())

    def test_metadata_index_modes_control_sqlite_size_features(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "fixture.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2], [3, 0]], dtype=np.float32)),
                obs=pd.DataFrame({"cell_type": ["T", "B", "T"]}, index=["cell_1", "cell_2", "cell_3"]),
                var=pd.DataFrame(index=["gene_1", "gene_2"]),
            )
            adata.write_h5ad(source)

            point_output = root / "point.bioframe"
            online_output = root / "online.bioframe"
            point_result = materialize_h5ad_analysis(
                source,
                point_output,
                dataset_id="point_fixture",
                metadata_index="point",
            )
            online_result = materialize_h5ad_analysis(
                source,
                online_output,
                dataset_id="online_fixture",
                metadata_index="online",
            )

            point_manifest = json.loads(point_result.manifest_path.read_text(encoding="utf-8"))
            online_manifest = json.loads(online_result.manifest_path.read_text(encoding="utf-8"))
            point_layout = {layout["layout_id"]: layout for layout in point_manifest["physical_layouts"]}[
                "obs_point_lookup_sqlite"
            ]
            online_layout = {layout["layout_id"]: layout for layout in online_manifest["physical_layouts"]}[
                "obs_point_lookup_sqlite"
            ]
            self.assertEqual(point_layout["index"]["mode"], "point")
            self.assertFalse(point_layout["index"]["secondary_indexes"])
            self.assertEqual(online_layout["index"]["mode"], "online")
            self.assertTrue(online_layout["index"]["value_counts"])
            self.assertFalse(_sqlite_has_table(point_output / "tables" / "obs_point_lookup.sqlite", "obs_value_counts"))
            self.assertTrue(_sqlite_has_table(online_output / "tables" / "obs_point_lookup.sqlite", "obs_value_counts"))
            self.assertLess(
                (point_output / "tables" / "obs_point_lookup.sqlite").stat().st_size,
                (online_output / "tables" / "obs_point_lookup.sqlite").stat().st_size,
            )

    def test_storage_report_counts_training_shard_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            source.write_bytes(b"source-data")
            shard_dir = root / "training_shards"
            shard_dir.mkdir()
            (shard_dir / "manifest.json").write_bytes(b"{}")
            (shard_dir / "shard_00000.bin").write_bytes(b"payload")
            manifest = {
                "dataset_id": "storage_fixture",
                "provenance": [{"source_ref": str(source)}],
                "physical_layouts": [
                    {
                        "layout_id": "training_shards_rna_sparse_tokens",
                        "layout_type": "training_shards",
                        "storage_refs": ["training_shards/manifest.json"],
                    }
                ],
            }

            storage = storage_amplification_report(manifest, root=root)

            self.assertEqual(storage["layouts"][0]["storage_refs"][0]["ref"], "training_shards")
            self.assertEqual(storage["layouts"][0]["total_local_size_bytes"], len(b"{}") + len(b"payload"))

    def test_stream_h5ad_csr_zarr_preserves_matrix(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            output = root / "X.csr.zarr"
            matrix = sparse.csr_matrix(
                np.array(
                    [
                        [0, 1, 0, 2],
                        [3, 0, 4, 0],
                        [0, 0, 5, 6],
                    ],
                    dtype=np.float32,
                )
            )
            adata = ad.AnnData(
                X=matrix,
                obs=pd.DataFrame(index=["cell_1", "cell_2", "cell_3"]),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3", "gene_4"]),
            )
            adata.write_h5ad(source)

            write_h5ad_csr_zarr(source, output, copy_chunk_nnz=2)
            restored = read_csr_zarr_matrix(output)

            self.assertEqual(restored.shape, matrix.shape)
            self.assertEqual(restored.toarray().tolist(), matrix.toarray().tolist())

    def test_stream_csr_to_csc_zarr_preserves_feature_slices(self):
        try:
            import numpy as np
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            csr_path = root / "X.csr.zarr"
            csc_path = root / "X.csc.zarr"
            matrix = sparse.csr_matrix(
                np.array(
                    [
                        [0, 1, 0, 2, 0],
                        [3, 0, 4, 0, 0],
                        [0, 0, 5, 6, 7],
                        [8, 0, 0, 0, 9],
                    ],
                    dtype=np.float32,
                )
            )
            write_csr_zarr(matrix, csr_path, sparse=sparse, np=np)

            result = write_csc_zarr_from_csr_zarr(
                csr_path,
                csc_path,
                temp_dir=root / "tmp",
                n_col_partitions=2,
                row_chunk_nnz=3,
            )
            restored = read_csc_zarr_feature_slice(csc_path, 0, matrix.shape[1]).tocsr()

            self.assertEqual(result["nnz"], matrix.nnz)
            self.assertEqual(restored.toarray().tolist(), matrix.toarray().tolist())


def _sqlite_has_table(path: Path, table_name: str) -> bool:
    connection = sqlite3.connect(path)
    try:
        row = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
    finally:
        connection.close()
    return row is not None


if __name__ == "__main__":
    unittest.main()
