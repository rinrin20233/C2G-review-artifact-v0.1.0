import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from bioframe.benchmark import run_spatial_query_benchmark
from bioframe.cli import main
from bioframe.dataset import open_dataset
from bioframe.materialize import materialize_h5ad_analysis


class SpatialQueryBenchmarkTest(unittest.TestCase):
    def test_spatial_query_benchmark_reports_methods_and_agreement(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dataset_dir = _write_fixture(root, ad=ad, np=np, pd=pd, sparse=sparse)
            ds = open_dataset(dataset_dir)
            _attach_media_and_objects(ds, pd=pd)

            result = run_spatial_query_benchmark(
                ds.manifest,
                root=dataset_dir,
                iterations=2,
                warmup=1,
                seed=7,
                window_size=35.0,
                radius=40.0,
                feature_count=2,
                max_selected_cells=3,
            )

            self.assertEqual(result["benchmark"], "spatial_query_capability")
            self.assertIn("bioframe_indexed", result["methods"])
            self.assertIn("bioframe_no_index", result["methods"])
            self.assertIn("raw_artifact_scan", result["methods"])
            self.assertGreater(result["index"]["size_bytes"], 0)
            indexed_queries = result["methods"]["bioframe_indexed"]["queries"]
            self.assertIn("q1_window_cells", indexed_queries)
            self.assertIn("q6_transcript_object_in_window", indexed_queries)
            raw_queries = result["methods"]["raw_artifact_scan"]["queries"]
            self.assertIn("q1_window_cells", raw_queries)
            self.assertIn("q6_transcript_object_in_window", raw_queries)
            self.assertEqual(result["agreement"]["q1_window_cells"]["count_agreement_fraction"], 1.0)
            self.assertEqual(result["baselines"]["spatialdata"]["status"], "not_implemented")

    def test_cli_accepts_dataset_dir_and_writes_json(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dataset_dir = _write_fixture(root, ad=ad, np=np, pd=pd, sparse=sparse)
            ds = open_dataset(dataset_dir)
            _attach_media_and_objects(ds, pd=pd)
            output_json = root / "spatial_benchmark.json"

            with redirect_stdout(StringIO()):
                exit_code = main(
                    [
                        "benchmark-spatial-query",
                        str(dataset_dir),
                        "--iterations",
                        "1",
                        "--warmup",
                        "0",
                        "--feature-count",
                        "2",
                        "--output-json",
                        str(output_json),
                    ]
                )

            self.assertEqual(exit_code, 0)
            payload = json.loads(output_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["target_experiment"], "E2 Spatial Query Capability")
            self.assertIn("q5_spatial_to_image_patch", payload["methods"]["bioframe_indexed"]["queries"])
            self.assertIn("raw_artifact_scan", payload["methods"])

    def test_spatial_objects_can_use_duckdb_cost_route(self):
        try:
            import anndata as ad
            import duckdb  # noqa: F401
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dataset_dir = _write_fixture(root, ad=ad, np=np, pd=pd, sparse=sparse)
            ds = open_dataset(dataset_dir)
            _attach_media_and_objects(ds, pd=pd)
            ds.spatial.build_object_index(payload_columns=("transcript_id", "gene"))
            previous = os.environ.get("BIOFRAME_OBJECT_QUERY_DUCKDB_MIN_HITS")
            os.environ["BIOFRAME_OBJECT_QUERY_DUCKDB_MIN_HITS"] = "0"
            try:
                transcripts = ds.spatial.transcripts(0, 0, 25, 30)
            finally:
                if previous is None:
                    os.environ.pop("BIOFRAME_OBJECT_QUERY_DUCKDB_MIN_HITS", None)
                else:
                    os.environ["BIOFRAME_OBJECT_QUERY_DUCKDB_MIN_HITS"] = previous
            self.assertEqual(transcripts["transcript_id"].tolist(), ["tx1", "tx2"])


def _write_fixture(root, *, ad, np, pd, sparse):
    source = root / "source.h5ad"
    dataset_dir = root / "fixture.bioframe"
    adata = ad.AnnData(
        X=sparse.csr_matrix(
            np.array(
                [
                    [1, 0, 3],
                    [0, 2, 0],
                    [4, 0, 5],
                    [0, 6, 1],
                ],
                dtype=np.float32,
            )
        ),
        obs=pd.DataFrame({"cell_type": ["T", "B", "T", "M"]}, index=["cell_a", "cell_b", "cell_c", "cell_d"]),
        var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3"]),
    )
    adata.obsm["spatial"] = np.array(
        [
            [0.0, 0.0],
            [20.0, 20.0],
            [50.0, 50.0],
            [80.0, 80.0],
        ],
        dtype=np.float32,
    )
    adata.write_h5ad(source)
    materialize_h5ad_analysis(source, dataset_dir, dataset_id="spatial_benchmark_fixture")
    return dataset_dir


def _attach_media_and_objects(ds, *, pd):
    media_dir = ds.root / "artifacts" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    media_path = media_dir / "he.txt"
    media_path.write_text("placeholder\n", encoding="utf-8")
    object_dir = ds.root / "artifacts" / "objects"
    object_dir.mkdir(parents=True, exist_ok=True)
    objects_path = object_dir / "transcripts.parquet"
    pd.DataFrame(
        {
            "transcript_id": ["tx1", "tx2", "tx3"],
            "x": [5.0, 22.0, 70.0],
            "y": [5.0, 21.0, 70.0],
            "gene": ["gene_1", "gene_2", "gene_3"],
        }
    ).to_parquet(objects_path, index=False)
    ds.manifest.setdefault("analysis_artifacts", []).extend(
        [
            {
                "artifact_id": "media/he",
                "artifact_type": "spatial_image",
                "source_path": "images/he",
                "storage_ref": str(media_path.relative_to(ds.root)),
                "media_type": "H&E",
                "coordinate_system": "source_obsm_spatial",
            },
            {
                "artifact_id": "objects/transcripts",
                "artifact_type": "spatial_object_table",
                "source_path": "transcripts/default",
                "storage_ref": str(objects_path.relative_to(ds.root)),
                "object_type": "transcript",
                "coordinate_system": "source_obsm_spatial",
            },
        ]
    )
    ds._save_manifest()


if __name__ == "__main__":
    unittest.main()
