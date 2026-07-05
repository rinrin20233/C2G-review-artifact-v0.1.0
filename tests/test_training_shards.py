import tempfile
import unittest
from pathlib import Path
import json

import numpy as np

from bioframe.matrix_store import write_csr_zarr
from bioframe.training_shards import _planned_row_groups, _shard_worker, audit_training_shards
from bioframe.training_shards import write_rna_training_shards


class TrainingShardSamplingTest(unittest.TestCase):
    def test_span_sampling_bounds_physical_read_amplification(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            shard_dir = root / "shard_000000"
            shard_dir.mkdir()

            n_samples = 256
            offsets = np.arange(n_samples + 1, dtype=np.int64)
            gene_ids = np.arange(n_samples, dtype=np.int32)
            values = np.ones(n_samples, dtype=np.float32)
            offsets.tofile(shard_dir / "offsets.i64")
            gene_ids.tofile(shard_dir / "gene_ids.i32")
            values.tofile(shard_dir / "values.f32")

            manifest = {
                "shards": [
                    {
                        "shard_id": 0,
                        "path": shard_dir.name,
                        "n_samples": n_samples,
                    }
                ]
            }

            span = _shard_worker(
                str(root),
                manifest,
                worker_id=0,
                batches=40,
                batch_size=8,
                shuffle_window_shards=1,
                sampling_mode="span",
                local_window_size=16,
                seed=1,
            )
            random = _shard_worker(
                str(root),
                manifest,
                worker_id=0,
                batches=40,
                batch_size=8,
                shuffle_window_shards=1,
                sampling_mode="random",
                local_window_size=None,
                seed=1,
            )

            self.assertEqual(span["errors"], [])
            self.assertEqual(random["errors"], [])
            span_ratio = span["span_nnz"] / span["nnz"]
            random_ratio = random["span_nnz"] / random["nnz"]
            self.assertLessEqual(span_ratio, 2.0)
            self.assertGreater(random_ratio, span_ratio * 5)

    def test_length_binned_planner_groups_similar_nnz(self):
        nnz = np.array([1, 100, 2, 99, 3, 98, 4, 97], dtype=np.int64)
        groups = _planned_row_groups(
            len(nnz),
            shard_size=2,
            nnz_per_sample=nnz,
            length_binning=True,
            n_length_bins=2,
        )
        grouped_values = [sorted(int(nnz[index]) for index in group) for group in groups]

        self.assertIn([1, 2], grouped_values)
        self.assertIn([97, 98], grouped_values)

    def test_training_writer_uses_external_length_binning_when_matrix_exceeds_preload_limit(self):
        try:
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            matrix_path = root / "matrices" / "X.csr.zarr"
            matrix_path.parent.mkdir()
            matrix = sparse.csr_matrix(
                np.array(
                    [
                        [1, 0, 0, 0, 0, 0],
                        [1, 2, 3, 4, 5, 6],
                        [0, 7, 0, 0, 0, 0],
                        [8, 9, 10, 11, 12, 13],
                    ],
                    dtype=np.float32,
                )
            )
            write_csr_zarr(matrix, matrix_path, sparse=sparse, np=np)
            manifest = {
                "dataset_id": "fallback_fixture",
                "physical_layouts": [
                    {
                        "layout_id": "X_csr_zarr",
                        "storage_refs": ["matrices/X.csr.zarr"],
                    }
                ],
            }

            result = write_rna_training_shards(
                manifest,
                analysis_root=root,
                output_dir=root / "training_shards",
                shard_size=2,
                length_binning=True,
                n_length_bins=2,
                preload_nnz_limit=1,
            )
            shard_manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))

            self.assertEqual(shard_manifest["planner"]["name"], "length_binned_external_v1")
            self.assertTrue(shard_manifest["planner"]["length_binning"])
            self.assertFalse(shard_manifest["planner"]["preloaded_matrix_arrays"])
            self.assertIsNone(shard_manifest["planner"]["fallback_reason"])
            self.assertEqual(shard_manifest["planner"]["external_segment_size"], 1)
            self.assertEqual(
                [shard["sample_order"] for shard in shard_manifest["shards"]],
                ["length_binned_external", "length_binned_external"],
            )
            grouped_nnz = [shard["nnz"] for shard in shard_manifest["shards"]]
            self.assertEqual(grouped_nnz, [7, 7])

    def test_audit_training_shards_reports_tail_risk(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest_path = Path(tmpdir) / "manifest.json"
            manifest_path.write_text(
                """
{
  "source_dataset_id": "fixture",
  "training_shard_version": "rna_sparse_tokens_v1",
  "planner": {"name": "source_contiguous_v1"},
  "shards": [
    {"n_samples": 10, "nnz": 100, "nnz_p95": 2, "nnz_max": 100},
    {"n_samples": 10, "nnz": 110, "nnz_p95": 3, "nnz_max": 120}
  ]
}
""",
                encoding="utf-8",
            )

            audit = audit_training_shards(manifest_path)

            self.assertEqual(audit["n_shards"], 2)
            self.assertIn("high_within_shard_nnz_tail", audit["risk_flags"])

    def test_training_writer_removes_stale_shard_directories_on_rewrite(self):
        try:
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            matrix_path = root / "matrices" / "X.csr.zarr"
            matrix_path.parent.mkdir()
            matrix = sparse.identity(8, dtype=np.float32, format="csr")
            write_csr_zarr(matrix, matrix_path, sparse=sparse, np=np)
            manifest = {
                "dataset_id": "rewrite_fixture",
                "physical_layouts": [
                    {
                        "layout_id": "X_csr_zarr",
                        "storage_refs": ["matrices/X.csr.zarr"],
                    }
                ],
            }
            output_dir = root / "training_shards"

            write_rna_training_shards(
                manifest,
                analysis_root=root,
                output_dir=output_dir,
                shard_size=2,
            )
            self.assertEqual(len(list(output_dir.glob("shard_*"))), 4)

            write_rna_training_shards(
                manifest,
                analysis_root=root,
                output_dir=output_dir,
                shard_size=4,
            )

            self.assertEqual(len(list(output_dir.glob("shard_*"))), 2)

    def test_audit_ignores_single_remainder_shard_for_balance_risk(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest_path = Path(tmpdir) / "manifest.json"
            shards = []
            for shard_id in range(127):
                shards.append(
                    {
                        "shard_id": shard_id,
                        "path": f"shard_{shard_id:06d}",
                        "n_samples": 8192,
                        "nnz": 350000,
                        "nnz_p95": 64,
                        "nnz_max": 70,
                    }
                )
            shards.append(
                {
                    "shard_id": 127,
                    "path": "shard_000127",
                    "n_samples": 2120,
                    "nnz": 53000,
                    "nnz_p95": 64,
                    "nnz_max": 70,
                }
            )
            manifest_path.write_text(
                json.dumps(
                    {
                        "source_dataset_id": "fixture",
                        "training_shard_version": "rna_sparse_tokens_v1",
                        "planner": {"name": "length_binned_v1"},
                        "shards": shards,
                    }
                ),
                encoding="utf-8",
            )

            audit = audit_training_shards(manifest_path)

            self.assertNotIn("uneven_sample_counts", audit["risk_flags"])
            self.assertNotIn("uneven_shard_payloads", audit["risk_flags"])

    def test_length_binned_planner_recycles_bin_remainders(self):
        nnz_per_sample = np.arange(1000, dtype=np.int64)

        groups = _planned_row_groups(
            1000,
            shard_size=128,
            nnz_per_sample=nnz_per_sample,
            length_binning=True,
            n_length_bins=8,
        )

        sizes = [len(group) for group in groups]
        self.assertEqual(sum(sizes), 1000)
        self.assertEqual(sizes.count(125), 0)
        self.assertEqual(sum(1 for size in sizes if size < 128), 1)

    def test_audit_training_shards_reports_metadata_balance(self):
        try:
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            for shard_id, labels in [(0, ["T", "T"]), (1, ["B", "T"])]:
                shard_dir = root / f"shard_{shard_id:06d}"
                shard_dir.mkdir()
                pd.DataFrame(
                    {
                        "obs_id": [f"cell_{shard_id}_{i}" for i in range(2)],
                        "__bioframe_order": [shard_id * 2, shard_id * 2 + 1],
                        "cell_type": labels,
                    }
                ).to_parquet(shard_dir / "sample_metadata.parquet", index=False)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(
                """
{
  "source_dataset_id": "fixture",
  "training_shard_version": "rna_sparse_tokens_v1",
  "planner": {"name": "source_contiguous_v1"},
  "shards": [
    {"shard_id": 0, "path": "shard_000000", "n_samples": 2, "nnz": 2, "nnz_p95": 1, "nnz_max": 1, "files": {"sample_metadata": "sample_metadata.parquet"}},
    {"shard_id": 1, "path": "shard_000001", "n_samples": 2, "nnz": 2, "nnz_p95": 1, "nnz_max": 1, "files": {"sample_metadata": "sample_metadata.parquet"}}
  ]
}
""",
                encoding="utf-8",
            )

            audit = audit_training_shards(manifest_path)

            self.assertEqual(audit["metadata_balance"]["cell_type"]["n_categories"], 2)
            self.assertEqual(audit["metadata_balance"]["cell_type"]["global_top"]["T"], 3)

    def test_training_writer_records_group_split_without_leakage(self):
        try:
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            matrix_path = root / "matrices" / "X.csr.zarr"
            table_path = root / "tables" / "obs_wide.parquet"
            matrix_path.parent.mkdir()
            table_path.parent.mkdir()
            matrix = sparse.identity(8, dtype=np.float32, format="csr")
            write_csr_zarr(matrix, matrix_path, sparse=sparse, np=np)
            pd.DataFrame(
                {
                    "obs_id": [f"cell_{index}" for index in range(8)],
                    "__bioframe_order": list(range(8)),
                    "donor_id": ["d1", "d1", "d2", "d2", "d3", "d3", "d4", "d4"],
                    "cell_type": ["T", "B", "T", "B", "T", "B", "T", "B"],
                }
            ).to_parquet(table_path, index=False)
            manifest = {
                "dataset_id": "split_fixture",
                "physical_layouts": [
                    {
                        "layout_id": "X_csr_zarr",
                        "storage_refs": ["matrices/X.csr.zarr"],
                    },
                    {
                        "layout_id": "obs_wide_parquet",
                        "storage_refs": ["tables/obs_wide.parquet"],
                    },
                ],
            }

            result = write_rna_training_shards(
                manifest,
                analysis_root=root,
                output_dir=root / "training_shards",
                shard_size=4,
                metadata_columns=("cell_type",),
                split_columns=("donor_id",),
                val_fraction=0.25,
                test_fraction=0.25,
                split_seed=7,
            )
            shard_manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            audit = audit_training_shards(result.manifest_path)

            self.assertEqual(shard_manifest["split_policy"]["name"], "group_hash_split_v1")
            self.assertEqual(shard_manifest["split_policy"]["split_columns"], ["donor_id"])
            self.assertEqual(audit["split_audit"]["leakage_violations"], [])
            self.assertEqual(audit["risk_flags"], [])
            self.assertEqual(set(audit["split_audit"]["split_counts"]), {"train", "val", "test"})


if __name__ == "__main__":
    unittest.main()
