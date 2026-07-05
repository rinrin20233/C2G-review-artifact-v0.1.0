# Using BioFrame In The DM_PR vs DM_SD Workflow

This note explains how to embed BioFrame into the existing
`/path/to/local/user/Downloads/compare_dm_pr_dm_sd.py` workflow.

## Current Script Shape

The original script is a Scanpy/AnnData workflow:

- `sc.read_h5ad(...)` loads each sample.
- `adata.X` is converted to CSR and stored as `SampleData.x_counts`.
- `adata.obs` drives QC, cluster summaries, plotting, and spatial coordinates.
- `adata.var["real_gene_name"]` maps feature IDs to symbols.
- sparse matrix slices drive pseudobulk, cluster means, marker signatures, and
  exploratory differential expression.
- `adata.uns["rank_genes_groups"]` is used when present.

This is a good migration target because the existing `SampleData` dataclass is
already a natural adapter boundary.

## Stage 1: One-Time BioFrame Materialization

Use BioFrame as a transparent, reversible cache for each h5ad.

```bash
cd /path/to/local/user/dev/bioframe

PYTHONPATH=src .venv/bin/python -m bioframe.cli deliver-h5ad \
  /path/to/local/user/Downloads/DM_PR_analysis \
  /path/to/local/user/Downloads/DM_PR_analysis/C04874D3.bin50_1.0.bioframe \
  --filename-contains C04874D3.bin50_1.0.h5ad \
  --dataset-id DM_PR_bin50 \
  --delivery-profile analysis \
  --metadata-index online \
  --online-filter-column leiden \
  --max-selected-cells 1024 \
  --skip-training-benchmark \
  --summary-json /path/to/local/user/Downloads/DM_PR_analysis/DM_PR_bin50.bioframe_summary.json \
  --summary-md /path/to/local/user/Downloads/DM_PR_analysis/DM_PR_bin50.bioframe_summary.md

PYTHONPATH=src .venv/bin/python -m bioframe.cli deliver-h5ad \
  /path/to/local/user/Downloads/DM_SD_analysis \
  /path/to/local/user/Downloads/DM_SD_analysis/D05114A1.bin50_1.0.bioframe \
  --filename-contains D05114A1.bin50_1.0.h5ad \
  --dataset-id DM_SD_bin50 \
  --delivery-profile analysis \
  --metadata-index online \
  --online-filter-column leiden \
  --max-selected-cells 1024 \
  --skip-training-benchmark \
  --summary-json /path/to/local/user/Downloads/DM_SD_analysis/DM_SD_bin50.bioframe_summary.json \
  --summary-md /path/to/local/user/Downloads/DM_SD_analysis/DM_SD_bin50.bioframe_summary.md
```

For a lower-storage first pass, replace `--delivery-profile analysis` with
`--delivery-profile minimal`. Add `analysis` when interactive metadata/matrix
query latency matters.

## Stage 2: Minimal Code Integration

Keep the old script structure, but replace `read_sample` with a BioFrame-aware
loader. The old downstream functions can continue to receive `SampleData`.

Conceptually:

```python
import bioframe as bf


def read_sample_bioframe(name: str, cfg: dict[str, Path | str]) -> SampleData:
    ds = bf.open(cfg["bioframe"])

    obs = ds.obs()
    obs["sample"] = name
    obs["leiden"] = obs["leiden"].astype(str)
    obs["leiden_num"] = pd.to_numeric(obs["leiden"], errors="coerce")
    obs["cluster_label"] = name + "_C" + obs["leiden"].astype(str)

    var = ds.var()
    gene_symbols = var["real_gene_name"].astype(str).to_numpy()

    # For the current script, most downstream functions expect an AnnData-like
    # object and a CSR matrix. This preserves compatibility while letting the
    # source be the BioFrame materialized layout.
    adata = ds.to_anndata()
    adata.obs = obs
    x_counts = adata.X.tocsr() if sparse.issparse(adata.X) else sparse.csr_matrix(adata.X)

    return SampleData(
        name=name,
        sn=str(cfg["sn"]),
        adata=adata,
        x_counts=x_counts,
        gene_ids=var.index.astype(str).to_numpy(),
        gene_symbols=gene_symbols,
    )
```

Then change `SAMPLES` to point at BioFrame directories:

```python
SAMPLES = {
    "DM_PR": {
        "sn": "C04874D3",
        "h5ad": Path("/path/to/local/user/Downloads/DM_PR_analysis/C04874D3.bin50_1.0.h5ad"),
        "bioframe": Path("/path/to/local/user/Downloads/DM_PR_analysis/C04874D3.bin50_1.0.bioframe"),
        "markers": Path("/path/to/local/user/Downloads/DM_PR_analysis/C04874D3.bin50_1.0.marker_features.csv"),
    },
    "DM_SD": {
        "sn": "D05114A1",
        "h5ad": Path("/path/to/local/user/Downloads/DM_SD_analysis/D05114A1.bin50_1.0.h5ad"),
        "bioframe": Path("/path/to/local/user/Downloads/DM_SD_analysis/D05114A1.bin50_1.0.bioframe"),
        "markers": Path("/path/to/local/user/Downloads/DM_SD_analysis/D05114A1.bin50_1.0.marker_features.csv"),
    },
}
```

Use `read_sample_bioframe` inside `main` instead of `read_sample`.

## Stage 3: Higher-Value Refactor

Once the compatibility version works, replace the heaviest operations with
BioFrame-native calls:

- Use `ds.obs(columns=[...])` for QC and plotting metadata.
- Use `ds.query_cells(leiden="3")` for cluster selection.
- Use `ds.X.select(cells=selection, features=feature_selection)` for matrix
  slices.
- Use `ds.spatial.window(...)` or `ds.spatial.radius(...)` when doing spatial
  ROI analysis.
- Use `ds.training.write_shards(...)` if the selected bins/cells should feed a
  model training workflow.

This second phase removes the need to construct a full in-memory AnnData object
for every analysis.

## Expected Benefits In This Workflow

For the current two bin50 files, the immediate speed gain may be modest because
each h5ad is only a few hundred MB. The bigger benefits are structural:

- Repeated runs avoid treating h5ad as the only working representation.
- Matrix and metadata access use Zarr/Parquet/SQLite-backed layouts instead of
  repeated h5ad full reads.
- PR/SD can be queried interactively by cluster, marker genes, or spatial
  region without loading the whole object into memory.
- The same materialized datasets can feed analysis and training.
- Round-trip export remains available, so BioFrame does not lock the workflow
  away from Scanpy/AnnData.
- The path scales better when moving from bin50 to bin20, cellbin, more
  samples, or online analysis.

## What Does Not Change Immediately

- Existing biological logic, plots, pseudobulk calculations, and report writing
  can stay the same.
- Scanpy-specific steps like `sc.pp.neighbors`, `sc.tl.umap`, and
  `sc.get.rank_genes_groups_df` can remain in the compatibility layer until
  there is a clear reason to replace them.
- The h5ad files can remain the user's canonical source; BioFrame is initially
  a transparent acceleration and training substrate.
