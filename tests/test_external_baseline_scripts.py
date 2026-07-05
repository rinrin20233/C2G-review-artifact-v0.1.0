import unittest

from scripts.benchmark_spatialdata_baseline import _normalize_xy_columns
from scripts.benchmark_soma_baseline import _should_use_manual_anndata_view
from bioframe.dataset import CellSelection


class ExternalBaselineScriptsTest(unittest.TestCase):
    def test_normalize_xy_columns(self):
        try:
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")
        frame = pd.DataFrame({"x_location": [1.0], "y_location": [2.0]})
        normalized = _normalize_xy_columns(frame)
        self.assertEqual(normalized["x"].tolist(), [1.0])
        self.assertEqual(normalized["y"].tolist(), [2.0])

    def test_large_soma_selection_uses_manual_anndata_view(self):
        small = CellSelection(ids=tuple(str(i) for i in range(900)), positions=tuple(range(900)))
        large = CellSelection(ids=tuple(str(i) for i in range(901)), positions=tuple(range(901)))
        self.assertFalse(_should_use_manual_anndata_view(small))
        self.assertTrue(_should_use_manual_anndata_view(large))


if __name__ == "__main__":
    unittest.main()
