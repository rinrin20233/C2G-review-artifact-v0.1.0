import unittest

from bioframe.h5ad import AnnDataLikeSummary, plan_h5ad_import
from bioframe.interop import manifest_from_interop_plan
from bioframe.manifest import validate_manifest


class InteropManifestTest(unittest.TestCase):
    def test_manifest_from_h5ad_plan_validates(self):
        plan = plan_h5ad_import(
            AnnDataLikeSummary(
                source_ref="sample.h5ad",
                dataset_id="sample",
                n_obs=1,
                n_vars=1,
                obs_names=("cell_1",),
                var_names=("gene_A",),
                present_paths=("X", "obs", "var"),
                unknown_paths=("custom",),
            )
        )

        manifest = manifest_from_interop_plan(
            plan,
            dataset_id="sample",
            dataset_version="0.0.1",
            created_at="2026-06-16T00:00:00Z",
        )

        validated = validate_manifest(manifest)
        self.assertEqual(validated.dataset_id, "sample")
        self.assertEqual(len(manifest["source_maps"]), 4)
        self.assertEqual(len(manifest["foreign_payloads"]), 1)


if __name__ == "__main__":
    unittest.main()
