import unittest

from bioframe.h5ad import AnnDataLikeSummary, plan_h5ad_import
from bioframe.roundtrip import _compare_sparse_slice, check_interop_plan


class RoundTripGateTest(unittest.TestCase):
    def test_h5ad_plan_passes_gate(self):
        plan = plan_h5ad_import(
            AnnDataLikeSummary(
                source_ref="sample.h5ad",
                dataset_id="sample",
                n_obs=1,
                n_vars=1,
                obs_names=("cell_1",),
                var_names=("gene_A",),
                present_paths=("X", "obs", "var"),
            )
        )

        result = check_interop_plan(plan)

        self.assertTrue(result.ok)
        self.assertEqual(result.failures, ())

    def test_backed_slice_comparison_accepts_dense_arrays(self):
        import numpy as np

        report = {"slice_checks": {}}

        _compare_sparse_slice(
            "dense_X",
            np.array([[1, 0], [0, 2]], dtype=np.float32),
            np.array([[1, 0], [0, 2]], dtype=np.float32),
            report,
        )

        self.assertTrue(report["slice_checks"]["dense_X"]["shape_equal"])
        self.assertTrue(report["slice_checks"]["dense_X"]["nnz_equal"])
        self.assertTrue(report["slice_checks"]["dense_X"]["sum_equal"])


if __name__ == "__main__":
    unittest.main()
