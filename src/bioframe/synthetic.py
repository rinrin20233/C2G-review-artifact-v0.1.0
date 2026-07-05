"""Synthetic h5ad generator for pressure-test staging."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SyntheticH5adResult:
    path: Path
    n_obs: int
    n_vars: int
    nnz: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "n_obs": self.n_obs,
            "n_vars": self.n_vars,
            "nnz": self.nnz,
        }


def generate_synthetic_h5ad(
    path: Path,
    *,
    n_obs: int,
    n_vars: int,
    density: float,
    n_batches: int = 8,
    n_cell_types: int = 16,
    seed: int = 1,
) -> SyntheticH5adResult:
    """Generate a sparse AnnData fixture with categorical metadata."""

    try:
        import anndata as ad
        import numpy as np
        import pandas as pd
        from scipy import sparse
    except ModuleNotFoundError as exc:
        raise RuntimeError(f"missing optional synthetic dependency: {exc.name}") from exc

    rng = np.random.default_rng(seed)
    nnz_target = max(1, int(n_obs * n_vars * density))
    rows = rng.integers(0, n_obs, size=nnz_target, dtype="int64")
    cols = rng.integers(0, n_vars, size=nnz_target, dtype="int64")
    values = rng.poisson(1.5, size=nnz_target).astype("float32") + 1.0
    matrix = sparse.coo_matrix((values, (rows, cols)), shape=(n_obs, n_vars)).tocsr()
    matrix.sum_duplicates()

    cell_type_categories = [f"cell_type_{idx:03d}" for idx in range(n_cell_types)]
    batch_categories = [f"batch_{idx:03d}" for idx in range(n_batches)]
    obs = pd.DataFrame(
        {
            "cell_type": pd.Categorical(
                rng.choice(cell_type_categories, size=n_obs),
                categories=cell_type_categories,
            ),
            "batch": pd.Categorical(
                rng.choice(batch_categories, size=n_obs),
                categories=batch_categories,
            ),
            "donor_id": pd.Categorical(
                rng.choice([f"donor_{idx:03d}" for idx in range(max(2, n_batches // 2))], size=n_obs)
            ),
        },
        index=[f"cell_{idx:09d}" for idx in range(n_obs)],
    )
    var = pd.DataFrame(
        {
            "feature_name": [f"GENE{idx:05d}" for idx in range(n_vars)],
            "highly_variable": rng.random(n_vars) < 0.2,
        },
        index=[f"gene_{idx:08d}" for idx in range(n_vars)],
    )
    adata = ad.AnnData(X=matrix, obs=obs, var=var)
    adata.layers["counts"] = matrix.copy()
    adata.obsm["X_pca"] = rng.normal(size=(n_obs, 16)).astype("float32")
    adata.uns["synthetic"] = {
        "seed": seed,
        "density": density,
        "note": "Generated for BioFrame pressure-test staging.",
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    adata.write_h5ad(path)
    return SyntheticH5adResult(path=path, n_obs=n_obs, n_vars=n_vars, nnz=int(matrix.nnz))
