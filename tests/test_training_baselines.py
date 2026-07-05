import tempfile
import unittest
from pathlib import Path

from scripts.benchmark_training_baselines import (
    benchmark_backed_h5ad,
    benchmark_plain_token_dump,
    write_plain_token_dump,
)


class TrainingBaselinesTest(unittest.TestCase):
    def test_backed_and_plain_token_baselines(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            h5ad = root / "source.h5ad"
            matrix = sparse.csr_matrix(np.eye(8, 5, dtype=np.float32))
            ad.AnnData(
                X=matrix,
                obs=pd.DataFrame(index=[f"cell_{i}" for i in range(8)]),
                var=pd.DataFrame(index=[f"gene_{i}" for i in range(5)]),
            ).write_h5ad(h5ad)
            plain_dir = root / "plain"
            manifest = write_plain_token_dump(h5ad, plain_dir)
            self.assertEqual(manifest["n_samples"], 8)
            backed = benchmark_backed_h5ad(h5ad, batch_size=2, batches=2, local_window_size=4, seed=1)
            plain = benchmark_plain_token_dump(plain_dir / "manifest.json", batch_size=2, batches=2, local_window_size=4, seed=1)
            self.assertGreater(backed["total_samples"], 0)
            self.assertGreater(plain["total_samples"], 0)


if __name__ == "__main__":
    unittest.main()
