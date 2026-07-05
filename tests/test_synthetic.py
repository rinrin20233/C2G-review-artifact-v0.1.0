import tempfile
import unittest
from pathlib import Path

from bioframe.synthetic import generate_synthetic_h5ad


class SyntheticGeneratorTest(unittest.TestCase):
    def test_generate_small_synthetic_h5ad(self):
        try:
            import anndata  # noqa: F401
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional synthetic dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "synthetic.h5ad"
            result = generate_synthetic_h5ad(
                path,
                n_obs=20,
                n_vars=30,
                density=0.05,
                seed=7,
            )

            self.assertTrue(path.exists())
            self.assertEqual(result.n_obs, 20)
            self.assertEqual(result.n_vars, 30)
            self.assertGreater(result.nnz, 0)


if __name__ == "__main__":
    unittest.main()
