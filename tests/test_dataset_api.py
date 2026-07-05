import tempfile
import unittest
from pathlib import Path

import bioframe as bf
from bioframe.materialize import materialize_h5ad_analysis


class DatasetApiTest(unittest.TestCase):
    def test_query_cells_matrix_select_and_anndata_view(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            output = root / "dataset.bioframe"
            adata = ad.AnnData(
                X=sparse.csr_matrix(
                    np.array(
                        [
                            [1, 0, 3],
                            [0, 2, 0],
                            [4, 0, 5],
                        ],
                        dtype=np.float32,
                    )
                ),
                obs=pd.DataFrame(
                    {
                        "cell_type": pd.Categorical(
                            ["T", "B", "T"],
                            categories=["B", "T"],
                        ),
                        "donor_id": ["D2", "D1", "D1"],
                        "leiden_1.0": pd.Categorical(
                            ["0", "1", "0"],
                            categories=["0", "1"],
                        ),
                        "leiden_0.5": pd.Categorical(
                            ["A", "A", "B"],
                            categories=["A", "B"],
                        ),
                    },
                    index=["cell_c", "cell_a", "cell_b"],
                ),
                var=pd.DataFrame(index=["gene_3", "gene_1", "gene_2"]),
            )
            adata.obsm["X_umap"] = np.array(
                [
                    [0.0, 3.0],
                    [1.0, 2.0],
                    [2.0, 1.0],
                ],
                dtype=np.float32,
            )
            adata.obsm["spatial"] = np.array(
                [
                    [10.0, 20.0],
                    [30.0, 40.0],
                    [50.0, 60.0],
                ],
                dtype=np.float32,
            )
            adata.obsp["connectivities"] = sparse.csr_matrix(
                np.array(
                    [
                        [0.0, 0.5, 0.9],
                        [0.5, 0.0, 0.1],
                        [0.9, 0.1, 0.0],
                    ],
                    dtype=np.float32,
                )
            )
            adata.varm["PCs"] = np.array(
                [
                    [1.0, 0.0],
                    [0.0, 1.0],
                    [1.0, 1.0],
                ],
                dtype=np.float32,
            )
            adata.varp["feature_graph"] = sparse.csr_matrix(
                np.array(
                    [
                        [0.0, 0.2, 0.8],
                        [0.2, 0.0, 0.1],
                        [0.8, 0.1, 0.0],
                    ],
                    dtype=np.float32,
                )
            )
            adata.uns["rank_genes_groups"] = {
                "names": np.array(
                    [("gene_3", "gene_1"), ("gene_2", "gene_2")],
                    dtype=[("0", "O"), ("1", "O")],
                ),
                "scores": np.array(
                    [(9.0, 8.0), (7.0, 6.0)],
                    dtype=[("0", "f4"), ("1", "f4")],
                ),
                "pvals_adj": np.array(
                    [(0.01, 0.02), (0.03, 0.04)],
                    dtype=[("0", "f4"), ("1", "f4")],
                ),
            }
            adata.write_h5ad(source)
            materialize_h5ad_analysis(source, output, dataset_id="dataset_api_fixture")

            ds = bf.open(output)
            self.assertEqual(ds.shape, (3, 3))
            cells = ds.query_cells(cell_type="T", donor_id=["D1", "D2"])
            self.assertEqual(cells.ids, ("cell_b", "cell_c"))

            features = ds.select_features(["gene_2", "gene_3"])
            matrix = ds.X.select(cells=cells, features=features)
            self.assertEqual(matrix.toarray().tolist(), [[5.0, 4.0], [3.0, 1.0]])

            view = ds.to_anndata(cells=cells, features=features)
            self.assertEqual(list(view.obs_names), ["cell_b", "cell_c"])
            self.assertEqual(list(view.var_names), ["gene_2", "gene_3"])
            self.assertEqual(view.X.toarray().tolist(), [[5.0, 4.0], [3.0, 1.0]])
            self.assertEqual(view.obsm["X_umap"].tolist(), [[2.0, 1.0], [0.0, 3.0]])

            self.assertEqual(ds.embeddings.keys(), ("X_umap", "spatial"))
            self.assertEqual(ds.embeddings["X_umap"].tolist(), [[0.0, 3.0], [1.0, 2.0], [2.0, 1.0]])
            self.assertEqual(ds.embeddings.read("X_umap", cells=cells).tolist(), [[2.0, 1.0], [0.0, 3.0]])
            self.assertTrue(ds.spatial.has_spatial())
            spatial_index = ds.spatial.build_index(cell_size=25.0)
            self.assertEqual(spatial_index["artifact_type"], "spatial_index")
            self.assertEqual(spatial_index["format"], "spatial_rtree_sqlite_v1")
            self.assertTrue(ds.spatial.has_index())
            self.assertEqual(ds.spatial.index_metadata()["cell_size"], 25.0)
            self.assertEqual(ds.spatial.window(0, 0, 35, 45).ids, ("cell_c", "cell_a"))
            radius_neighbors = ds.spatial.query_radius("cell_c", radius=30.0)
            self.assertEqual(radius_neighbors["cell_id"].tolist(), ["cell_a"])
            spatial_graph = ds.spatial.neighbors(radius=30.0, key="spatial_neighbors")
            self.assertEqual(spatial_graph["artifact_type"], "graph")
            self.assertEqual(spatial_graph["result_registry"], "bioframe.spatial.graphs")
            self.assertIn("spatial_neighbors", ds.graphs.keys())
            spatial_graph_neighbors = ds.graphs.neighbors("spatial_neighbors", "cell_c", top_n=1)
            self.assertEqual(spatial_graph_neighbors.iloc[0]["cell_id"], "cell_a")
            spatial_agg = ds.spatial.aggregate_by_window(x_bins=2, y_bins=2, obs_column="cell_type")
            self.assertEqual(int(spatial_agg["n_cells"].sum()), 3)
            _attach_spatial_query_fixture_artifacts(ds)
            knn = ds.spatial.neighborhood("cell_c", k=2, metadata_columns=("cell_type",))
            self.assertEqual(knn["cell_id"].tolist(), ["cell_a", "cell_b"])
            self.assertEqual(knn["cell_type"].tolist(), ["B", "T"])
            radius_neighborhood = ds.spatial.neighborhood(["cell_c", "cell_a"], radius=30.0)
            self.assertEqual(radius_neighborhood["source_cell_id"].tolist(), ["cell_c", "cell_a", "cell_a"])
            self.assertEqual(radius_neighborhood["cell_id"].tolist(), ["cell_a", "cell_c", "cell_b"])
            polygon_cells = ds.spatial.polygon([(0, 0), (35, 0), (35, 45), (0, 45)])
            self.assertEqual(polygon_cells.ids, ("cell_c", "cell_a"))
            patch = ds.spatial.image_patch(cell_id="cell_c", padding=5.0, media_key="he")
            self.assertEqual(patch["cell_ids"], ["cell_c"])
            self.assertEqual(patch["bounds"], {"x_min": 5.0, "y_min": 15.0, "x_max": 15.0, "y_max": 25.0})
            self.assertEqual(patch["media"][0]["artifact_id"], "media/he")
            transcripts = ds.spatial.transcripts(0, 0, 25, 30)
            self.assertEqual(transcripts["transcript_id"].tolist(), ["tx1", "tx2"])
            empty_objects = ds.spatial.objects(0, 0, 1, 1, key="missing")
            self.assertTrue(empty_objects.empty)
            with self.assertRaises(KeyError):
                ds.spatial.objects(0, 0, 1, 1, key="missing", allow_empty=False)

            self.assertEqual(ds.clusterings.keys(), ("leiden_0.5", "leiden_1.0"))
            self.assertEqual(ds.clusterings.metadata("leiden_1.0")["method"], "leiden")
            self.assertEqual(ds.clusterings.cells("leiden_1.0", "0").ids, ("cell_b", "cell_c"))
            summary = ds.clusterings.summary("leiden_1.0")
            self.assertEqual(dict(zip(summary["label"].astype(str), summary["n_cells"])), {"0": 2, "1": 1})
            comparison = ds.clusterings.compare("leiden_1.0", "leiden_0.5")
            self.assertEqual(int(comparison.loc["0", "A"]), 1)
            self.assertEqual(int(comparison.loc["0", "B"]), 1)

            self.assertEqual(ds.markers.keys(), ("rank_genes_groups",))
            top_markers = ds.markers.top("rank_genes_groups", group="0", n=1)
            self.assertEqual(top_markers.iloc[0]["feature_id"], "gene_3")
            self.assertEqual(float(top_markers.iloc[0]["scores"]), 9.0)
            self.assertEqual(ds.markers.metadata("rank_genes_groups")["groups"], ["0", "1"])

            self.assertIn("connectivities", ds.graphs.keys())
            self.assertEqual(ds.graphs.metadata("connectivities")["nnz"], 6)
            neighbors = ds.graphs.neighbors("connectivities", "cell_c", top_n=1)
            self.assertEqual(neighbors.iloc[0]["cell_id"], "cell_b")
            self.assertAlmostEqual(float(neighbors.iloc[0]["weight"]), 0.9, places=5)

            self.assertEqual(ds.feature_embeddings.keys(), ("PCs",))
            self.assertEqual(ds.feature_embeddings.read("PCs", features=features).tolist(), [[1.0, 1.0], [1.0, 0.0]])
            self.assertEqual(ds.feature_graphs.keys(), ("feature_graph",))
            feature_neighbors = ds.feature_graphs.neighbors("feature_graph", "gene_3", top_n=1)
            self.assertEqual(feature_neighbors.iloc[0]["feature_id"], "gene_2")
            self.assertAlmostEqual(float(feature_neighbors.iloc[0]["weight"]), 0.8, places=5)

            normalized = ds.pp.normalize_total(target_sum=10.0, output_layer="normalized")
            self.assertEqual(normalized["layout_id"], "layer_normalized_csr_zarr")
            log1p = ds.pp.log1p(input_layer="normalized", output_layer="log1p")
            self.assertEqual(log1p["layout_id"], "layer_log1p_csr_zarr")
            self.assertIn("normalized", ds.layers.keys())
            self.assertIn("log1p", ds.layers.keys())
            normalized_matrix = ds.layers["normalized"].select(cells=cells, features=features)
            self.assertEqual(normalized_matrix.shape, (2, 2))

            qc = ds.pp.qc_metrics(mito_prefix="gene_", output_key="basic_qc")
            self.assertEqual(qc["artifact_type"], "qc_metrics")
            self.assertEqual(qc["summary"]["n_obs"], 3)
            self.assertEqual(qc["summary"]["n_vars"], 3)
            self.assertIn("total_counts", ds.obs().columns)
            self.assertIn("n_cells_by_counts", ds.var().columns)

            hvg = ds.pp.highly_variable_genes(
                input_layer="log1p",
                n_top_genes=2,
                key="bioframe_hvg",
            )
            self.assertEqual(hvg["artifact_type"], "feature_selection")
            self.assertEqual(hvg["n_selected"], 2)
            self.assertIn("bioframe_hvg", ds.var().columns)

            pca = ds.tl.pca(input_layer="log1p", n_components=2, key="X_pca_bioframe")
            self.assertEqual(pca["artifact_type"], "embedding")
            self.assertIn("X_pca_bioframe", ds.embeddings.keys())
            self.assertEqual(ds.embeddings.read("X_pca_bioframe").shape, (3, 2))

            umap = ds.tl.umap(
                embedding_key="X_pca_bioframe",
                n_components=2,
                n_neighbors=2,
                key="X_umap_bioframe",
                random_state=2,
            )
            self.assertEqual(umap["artifact_type"], "embedding")
            self.assertIn("X_umap_bioframe", ds.embeddings.keys())
            self.assertEqual(ds.embeddings.read("X_umap_bioframe").shape, (3, 2))

            graph = ds.tl.neighbors(embedding_key="X_pca_bioframe", n_neighbors=1, key="bioframe_neighbors")
            self.assertEqual(graph["artifact_type"], "graph")
            self.assertIn("bioframe_neighbors", ds.graphs.keys())
            self.assertGreater(ds.graphs.metadata("bioframe_neighbors")["nnz"], 0)

            clustering = ds.tl.cluster(
                embedding_key="X_pca_bioframe",
                n_clusters=2,
                key="bioframe_clusters",
                random_state=2,
            )
            self.assertEqual(clustering["artifact_type"], "clustering")
            self.assertIn("bioframe_clusters", ds.clusterings.keys())
            self.assertEqual(len(ds.clusterings.read("bioframe_clusters")), 3)
            self.assertIn("bioframe_clusters", ds.obs().columns)

            leiden = ds.tl.leiden(
                embedding_key="X_pca_bioframe",
                graph_key="bioframe_neighbors",
                key="bioframe_leiden",
                fallback_n_clusters=2,
                random_state=2,
            )
            self.assertEqual(leiden["artifact_type"], "clustering")
            self.assertIn(leiden["method"], {"leiden", "leiden_fallback_kmeans"})
            self.assertIn("bioframe_leiden", ds.clusterings.keys())

            louvain = ds.tl.louvain(
                embedding_key="X_pca_bioframe",
                graph_key="bioframe_neighbors",
                key="bioframe_louvain",
                fallback_n_clusters=2,
                random_state=2,
            )
            self.assertEqual(louvain["artifact_type"], "clustering")
            self.assertIn(louvain["method"], {"louvain", "louvain_fallback_kmeans"})
            self.assertIn("bioframe_louvain", ds.clusterings.keys())

            markers = ds.tl.rank_genes_groups(
                groupby="bioframe_clusters",
                input_layer="log1p",
                key="bioframe_rank_genes_groups",
                top_n=2,
            )
            self.assertEqual(markers["artifact_type"], "marker_table")
            self.assertIn("bioframe_rank_genes_groups", ds.markers.keys())
            self.assertLessEqual(len(ds.markers.read("bioframe_rank_genes_groups")), 4)

            marker_alias = ds.tl.marker(
                groupby="bioframe_clusters",
                input_layer="log1p",
                key="bioframe_marker_alias",
                top_n=1,
            )
            self.assertEqual(marker_alias["artifact_type"], "marker_table")
            self.assertIn("bioframe_marker_alias", ds.markers.keys())

            annotation = ds.tl.annotate_cells(
                {
                    "type_gene_3": ["gene_3"],
                    "type_gene_1": ["gene_1"],
                },
                input_layer="log1p",
                key="bioframe_annotation",
            )
            self.assertEqual(annotation["artifact_type"], "cell_annotation")
            self.assertIn("bioframe_annotation", ds.obs().columns)
            self.assertTrue(
                any(
                    artifact.get("artifact_type") == "cell_annotation"
                    and artifact.get("column") == "bioframe_annotation"
                    for artifact in ds.manifest.get("analysis_artifacts", [])
                )
            )

            pathway = ds.tl.pathway_enrichment(
                {
                    "pathway_a": ["gene_3", "gene_2"],
                    "pathway_b": ["missing_gene"],
                },
                groupby="bioframe_annotation",
                input_layer="log1p",
                key="bioframe_pathway",
            )
            self.assertEqual(pathway["artifact_type"], "pathway_enrichment")
            self.assertGreaterEqual(pathway["n_rows"], 2)
            self.assertIn("pathways/bioframe_pathway", ds.results.keys())
            self.assertGreaterEqual(len(ds.results.read("bioframe_pathway")), 2)

            communication = ds.tl.cell_communication(
                [("gene_3", "gene_2"), {"ligand": "gene_1", "receptor": "missing_gene"}],
                groupby="bioframe_annotation",
                input_layer="log1p",
                key="bioframe_communication",
            )
            self.assertEqual(communication["artifact_type"], "cell_communication")
            self.assertGreaterEqual(communication["n_rows"], 2)
            self.assertIn("communication/bioframe_communication", ds.results.keys())
            self.assertGreaterEqual(len(ds.results.read("bioframe_communication")), 2)

            niche = ds.tl.spatial_niche(
                cell_type_column="bioframe_annotation",
                k=1,
                key="bioframe_spatial_niche",
                n_niches=2,
                random_state=2,
            )
            self.assertEqual(niche["artifact_type"], "spatial_niche")
            self.assertIn("bioframe_spatial_niche", ds.obs().columns)
            self.assertTrue(
                any(
                    artifact.get("artifact_type") == "spatial_niche"
                    for artifact in ds.manifest.get("analysis_artifacts", [])
                )
            )
            self.assertEqual(len(ds.results.read("bioframe_spatial_niche_composition")), 3)

            refreshed = bf.open(output)
            self.assertIn("log1p", refreshed.layers.keys())
            self.assertIn("X_pca_bioframe", refreshed.embeddings.keys())
            self.assertIn("X_umap_bioframe", refreshed.embeddings.keys())
            self.assertIn("bioframe_neighbors", refreshed.graphs.keys())
            self.assertIn("spatial_neighbors", refreshed.graphs.keys())
            self.assertTrue(refreshed.spatial.has_index())
            self.assertEqual(refreshed.spatial.window(0, 0, 35, 45).ids, ("cell_c", "cell_a"))
            self.assertIn("bioframe_clusters", refreshed.clusterings.keys())
            self.assertIn("bioframe_leiden", refreshed.clusterings.keys())
            self.assertIn("bioframe_louvain", refreshed.clusterings.keys())
            self.assertIn("bioframe_annotation", refreshed.obs().columns)
            self.assertIn("bioframe_spatial_niche", refreshed.obs().columns)
            self.assertIn("bioframe_rank_genes_groups", refreshed.markers.keys())
            self.assertIn("bioframe_marker_alias", refreshed.markers.keys())
            self.assertIn("pathways/bioframe_pathway", refreshed.results.keys())

            shard_result = refreshed.training.write_shards(
                shard_size=2,
                length_binning=True,
                n_length_bins=2,
                metadata_columns=("cell_type",),
            )
            self.assertEqual(shard_result.n_samples, 3)
            self.assertTrue(shard_result.manifest_path.exists())
            audit = refreshed.training.audit()
            self.assertEqual(audit["n_samples"], 3)
            self.assertIn("cell_type", audit["metadata_balance"])
            batches = list(refreshed.training.iter_batches(batch_size=2, shuffle=False, max_batches=2))
            self.assertEqual(len(batches), 2)
            self.assertEqual(batches[0]["offsets"].shape[0], 3)
            self.assertIn("metadata", batches[0])
            padded_batches = list(
                refreshed.training.iter_batches(
                    batch_size=2,
                    shuffle=False,
                    max_batches=1,
                    format="padded",
                )
            )
            padded = padded_batches[0]
            self.assertEqual(padded["padded_gene_ids"].shape[0], 2)
            self.assertEqual(padded["padded_values"].shape, padded["padded_gene_ids"].shape)
            self.assertEqual(padded["attention_mask"].shape, padded["padded_gene_ids"].shape)
            self.assertEqual(padded["dense"].shape, (2, 3))
            try:
                import torch  # noqa: F401
            except ModuleNotFoundError:
                pass
            else:
                torch_batch = next(
                    refreshed.training.iter_batches(
                        batch_size=2,
                        shuffle=False,
                        max_batches=1,
                        format="torch",
                    )
                )
                self.assertEqual(tuple(torch_batch["dense"].shape), (2, 3))
                torch_dataset = refreshed.training.torch_dataset(
                    batch_size=2,
                    shuffle=False,
                    max_batches=1,
                )
                dataset_batch = next(iter(torch_dataset))
                self.assertEqual(tuple(dataset_batch["dense"].shape), (2, 3))
                loader = refreshed.training.torch_dataloader(
                    batch_size=2,
                    shuffle=False,
                    max_batches=1,
                    num_workers=0,
                )
                loader_batch = next(iter(loader))
                self.assertEqual(tuple(loader_batch["dense"].shape), (2, 3))

            training_refreshed = bf.open(output)
            self.assertTrue(training_refreshed.training.manifest_path().exists())


def _attach_spatial_query_fixture_artifacts(ds):
    import pandas as pd

    media_dir = ds.root / "artifacts" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    media_path = media_dir / "he.txt"
    media_path.write_text("placeholder image payload\n", encoding="utf-8")
    objects_dir = ds.root / "artifacts" / "objects"
    objects_dir.mkdir(parents=True, exist_ok=True)
    transcripts_path = objects_dir / "transcripts.parquet"
    pd.DataFrame(
        {
            "transcript_id": ["tx1", "tx2", "tx3"],
            "gene": ["GeneA", "GeneB", "GeneC"],
            "x": [10.0, 21.0, 45.0],
            "y": [20.0, 26.0, 55.0],
        }
    ).to_parquet(transcripts_path, index=False)
    ds.manifest.setdefault("analysis_artifacts", []).extend(
        [
            {
                "artifact_id": "media/he",
                "artifact_type": "spatial_image",
                "source_path": "images/he",
                "storage_ref": str(media_path.relative_to(ds.root)),
                "media_type": "H&E",
                "coordinate_system": "source_obsm_spatial",
                "transform": {"type": "identity"},
                "width": 128,
                "height": 128,
            },
            {
                "artifact_id": "objects/transcripts",
                "artifact_type": "spatial_object_table",
                "source_path": "transcripts/default",
                "storage_ref": str(transcripts_path.relative_to(ds.root)),
                "object_type": "transcript",
                "coordinate_system": "source_obsm_spatial",
            },
        ]
    )
    ds._save_manifest()


if __name__ == "__main__":
    unittest.main()
