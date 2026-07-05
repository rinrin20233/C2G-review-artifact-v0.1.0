import unittest

from bioframe.h5ad import AnnDataLikeSummary, plan_h5ad_import


class H5adPlanTest(unittest.TestCase):
    def test_plan_promotes_h5ad_core_objects(self):
        plan = plan_h5ad_import(
            AnnDataLikeSummary(
                source_ref="sample.h5ad",
                dataset_id="sample",
                n_obs=2,
                n_vars=2,
                obs_names=("cell_1", "cell_2"),
                var_names=("gene_A", "gene_B"),
                present_paths=("X", "obs", "var", "layers", "obsm", "obsp", "uns"),
                layer_keys=("counts",),
                obsm_keys=("X_pca", "spatial"),
                varm_keys=("PCs",),
                obsp_keys=("connectivities",),
                varp_keys=("feature_graph",),
                uns_keys=("neighbors",),
                unknown_paths=("awkward_future_group",),
            )
        )

        self.assertFalse(plan.is_blocked)
        patch = plan.manifest_patch
        self.assertEqual(len(patch["logical_schema"]["entities"]), 4)
        self.assertEqual(patch["logical_schema"]["assays"][0]["assay_id"], "rna")
        self.assertEqual(len(patch["foreign_payloads"]), 1)

        source_paths = {entry.source_path for entry in plan.source_map}
        self.assertIn("X", source_paths)
        self.assertIn("layers/counts", source_paths)
        self.assertIn("obsm/spatial", source_paths)
        self.assertIn("varm/PCs", source_paths)
        self.assertIn("obsp/connectivities", source_paths)
        self.assertIn("varp/feature_graph", source_paths)
        self.assertIn("uns/neighbors", source_paths)
        self.assertIn("awkward_future_group", source_paths)

    def test_unknown_paths_are_foreign_payloads(self):
        plan = plan_h5ad_import(
            AnnDataLikeSummary(
                source_ref="sample.h5ad",
                dataset_id="sample",
                n_obs=1,
                n_vars=1,
                obs_names=("cell_1",),
                var_names=("gene_A",),
                present_paths=("X", "obs", "var", "custom"),
                unknown_paths=("custom",),
            )
        )

        payload = plan.foreign_payloads[0]
        self.assertEqual(payload.source_path, "custom")
        self.assertEqual(payload.roundtrip_policy, "preserve_original_group")


if __name__ == "__main__":
    unittest.main()
