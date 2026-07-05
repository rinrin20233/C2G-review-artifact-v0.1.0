import unittest
import json
import tempfile
from pathlib import Path

from bioframe.roundtrip import assert_anndata_equal
from bioframe.export_h5ad import export_h5ad_analysis
from bioframe.materialize import materialize_h5ad_analysis


class AnnDataEqualityTest(unittest.TestCase):
    def test_detects_category_order_mismatch(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        left = ad.AnnData(
            X=np.array([[1], [2]]),
            obs=pd.DataFrame(
                {
                    "cell_type": pd.Categorical(
                        ["T", "B"],
                        categories=["T", "B", "NK"],
                    )
                },
                index=["cell_1", "cell_2"],
            ),
            var=pd.DataFrame(index=["gene_A"]),
        )
        right = left.copy()
        right.obs["cell_type"] = right.obs["cell_type"].cat.reorder_categories(["B", "T", "NK"])

        with self.assertRaisesRegex(AssertionError, "category order mismatch"):
            assert_anndata_equal(left, right)

    def test_materialized_analysis_exports_h5ad_losslessly_for_core_fields(self):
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
            bioframe_root = root / "dataset.bioframe"
            exported = root / "exported.h5ad"
            original = ad.AnnData(
                X=sparse.csr_matrix(
                    np.array(
                        [
                            [0, 4, 0],
                            [2, 0, 0],
                            [0, 0, 7],
                        ],
                        dtype=np.float32,
                    )
                ),
                obs=pd.DataFrame(
                    {
                        "cell_type": pd.Categorical(
                            ["T", "B", "T"],
                            categories=["B", "T", "NK"],
                            ordered=True,
                        )
                    },
                    index=["cell_c", "cell_a", "cell_b"],
                ),
                var=pd.DataFrame(
                    {
                        "feature_name": ["G3", "G1", "G2"],
                        "feature_length": pd.Categorical([300, 100, 200], categories=[100, 200, 300]),
                    },
                    index=["gene_3", "gene_1", "gene_2"],
                ),
            )
            original.layers["counts"] = sparse.csr_matrix(original.X.astype(np.int32))
            original.raw = original
            original.obsm["X_pca"] = np.array(
                [
                    [0.0, 1.0],
                    [2.0, 3.0],
                    [4.0, 5.0],
                ],
                dtype=np.float32,
            )
            original.varm["PCs"] = np.array(
                [
                    [1.0, 0.0],
                    [0.0, 1.0],
                    [1.0, 1.0],
                ],
                dtype=np.float32,
            )
            original.obsp["connectivities"] = sparse.csr_matrix(
                np.array(
                    [
                        [0.0, 1.0, 0.0],
                        [1.0, 0.0, 0.5],
                        [0.0, 0.5, 0.0],
                    ],
                    dtype=np.float32,
                )
            )
            original.varp["feature_graph"] = sparse.csr_matrix(
                np.array(
                    [
                        [0.0, 0.2, 0.0],
                        [0.2, 0.0, 0.3],
                        [0.0, 0.3, 0.0],
                    ],
                    dtype=np.float32,
                )
            )
            original.uns["analysis"] = {
                "method": "fixture",
                "params": {"n": 3},
                "scores": np.array([1.0, 2.0, 3.0], dtype=np.float32),
            }
            original.write_h5ad(source)

            result = materialize_h5ad_analysis(source, bioframe_root, dataset_id="roundtrip_fixture")
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            export_h5ad_analysis(manifest, root=bioframe_root, output_path=exported)

            restored = ad.read_h5ad(exported)
            assert_anndata_equal(original, restored)


if __name__ == "__main__":
    unittest.main()
