import hashlib
import csv
import json
import tempfile
import unittest
from pathlib import Path

from bioframe.datasetops import (
    audit_release,
    assemble_monthly_layered_catalog,
    build_release_candidate,
    build_layered_catalog,
    build_source_catalog,
    diff_release,
    discover_sources,
    init_datasetops,
    layered_catalog_to_source_catalog,
    materialize_monthly_assembly,
    merge_layered_catalogs,
    promote_release_candidate,
    release_month,
    resolve_monthly_review,
    run_layered_monthly_release,
    run_monthly,
    triage_candidates,
    update_release_index,
    validate_layered_catalog_file,
    verify_release_bundle,
    write_review_queue,
)


def _minimal_layered_catalog(
    *,
    collection_id: str,
    dataset_id: str,
    sample_id: str,
    asset_id: str,
    title: str | None = None,
) -> dict:
    return {
        "layered_catalog_version": "0.1",
        "collections": [
            {
                "collection_id": collection_id,
                "title": collection_id,
                "provider": "Example",
                "landing_page": "https://example.org",
                "license": "unknown",
                "access_type": "open",
                "access_controlled": False,
            }
        ],
        "datasets": [
            {
                "dataset_id": dataset_id,
                "collection_id": collection_id,
                "title": title or dataset_id,
                "omics_domain": "single_cell_omics",
                "assay": "scRNA-seq",
                "modalities": ["transcriptomics"],
                "license": "unknown",
                "access_type": "open",
                "access_controlled": False,
            }
        ],
        "samples": [
            {
                "sample_id": sample_id,
                "dataset_id": dataset_id,
            }
        ],
        "assets": [
            {
                "asset_id": asset_id,
                "dataset_id": dataset_id,
                "sample_id": sample_id,
                "asset_type": "h5ad",
                "asset_format": "h5ad",
                "source_url": f"https://example.org/{asset_id}.h5ad",
                "access_type": "open",
                "access_controlled": False,
            }
        ],
    }


class DatasetOpsTest(unittest.TestCase):
    def test_layered_catalog_builds_and_projects_to_sources(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            collections = root / "collections.csv"
            datasets = root / "datasets.csv"
            samples = root / "samples.csv"
            assets = root / "assets.csv"
            layered = root / "layered.json"
            sources = root / "sources.json"

            collections.write_text(
                "\n".join(
                    [
                        "collection_id,title,provider,landing_page,license,redistributable,access_type,access_controlled",
                        "atlas_a,Atlas A,Example Portal,https://example.org,CC-BY-4.0,true,open,false",
                    ]
                ),
                encoding="utf-8",
            )
            datasets.write_text(
                "\n".join(
                    [
                        "dataset_id,collection_id,title,domain,platform,assay,modalities,organism,tissue,has_segmentation,release_policy_override",
                        "dataset_a,atlas_a,Dataset A,spatial_omics,Xenium,spatial_transcriptomics,transcriptomics|segmentation,human,breast,true,recipe_only",
                    ]
                ),
                encoding="utf-8",
            )
            samples.write_text(
                "\n".join(
                    [
                        "sample_id,dataset_id,donor_id,tissue,sample_type",
                        "sample_a,dataset_a,donor_a,breast,tissue section",
                    ]
                ),
                encoding="utf-8",
            )
            assets.write_text(
                "\n".join(
                    [
                        "asset_id,dataset_id,sample_id,asset_type,asset_format,source_url,is_primary,license,redistributable",
                        "asset_a,dataset_a,sample_a,canonical_spatialdata,spatialdata_zarr,https://example.org/a.zarr,true,CC-BY-4.0,true",
                    ]
                ),
                encoding="utf-8",
            )

            result = build_layered_catalog(
                collections_path=collections,
                datasets_path=datasets,
                samples_path=samples,
                assets_path=assets,
                output=layered,
            )
            self.assertEqual(result.records, 1)
            catalog = json.loads(layered.read_text(encoding="utf-8"))
            self.assertEqual(catalog["summary"]["collection_count"], 1)
            self.assertEqual(catalog["summary"]["sample_count"], 1)
            self.assertEqual(catalog["summary"]["asset_count"], 1)
            self.assertEqual(catalog["summary"]["by_omics_domain"]["spatial_omics"], 1)

            projection = layered_catalog_to_source_catalog(layered, sources)
            self.assertEqual(projection.records, 1)
            projected = json.loads(sources.read_text(encoding="utf-8"))
            source = projected["sources"][0]
            self.assertEqual(source["dataset_id"], "dataset_a")
            self.assertEqual(source["source_url"], "https://example.org/a.zarr")
            self.assertEqual(source["collection_name"], "Atlas A")
            self.assertEqual(source["modalities"], ["transcriptomics", "segmentation"])
            self.assertEqual(source["release_policy_override"], "recipe_only")

            validation = validate_layered_catalog_file(layered)
            self.assertEqual(validation.status, "ok")
            report = json.loads(validation.path.read_text(encoding="utf-8"))
            self.assertEqual(report["error_count"], 0)

    def test_layered_catalog_validator_reports_contract_errors(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "bad_layered.json"
            path.write_text(
                json.dumps(
                    {
                        "collections": [
                            {
                                "collection_id": "atlas_a",
                                "title": "Atlas A",
                                "provider": "Example",
                                "landing_page": "https://example.org",
                            }
                        ],
                        "datasets": [
                            {
                                "dataset_id": "dataset_a",
                                "collection_id": "missing_collection",
                                "title": "Dataset A",
                                "omics_domain": "bad_domain",
                                "assay": "spatial_transcriptomics",
                                "modalities": ["transcriptomics"],
                            }
                        ],
                        "samples": [{"sample_id": "sample_a", "dataset_id": "dataset_a"}],
                        "assets": [
                            {
                                "asset_id": "asset_a",
                                "dataset_id": "dataset_a",
                                "sample_id": "missing_sample",
                                "asset_type": "matrix",
                                "asset_format": "h5ad",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            result = validate_layered_catalog_file(path)

            self.assertEqual(result.status, "invalid")
            report = json.loads(result.path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(report["error_count"], 3)
            self.assertTrue(any("unknown collection_id" in error for error in report["errors"]))
            self.assertTrue(any("invalid omics_domain" in error for error in report["errors"]))
            self.assertTrue(any("unknown sample_id" in error for error in report["errors"]))

    def test_build_catalog_normalizes_spatial_and_single_cell_multiomics(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            json_input = root / "spatial.json"
            csv_input = root / "single_cell.csv"
            output = root / "sources.json"
            json_input.write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "id": "spatial_xenium_multiome",
                                "name": "Spatial Xenium multi-omics",
                                "source": "10x",
                                "format": "xenium_output",
                                "url": "https://example.org/xenium",
                                "license_id": "CC-BY-4.0",
                                "can_redistribute": "yes",
                                "collection": "Example tumor atlas",
                                "access": "open",
                                "species": "human",
                                "organ": "breast",
                                "tumor_type": "breast cancer",
                                "donors": "12",
                                "platform_name": "Xenium",
                                "assay_type": "spatial transcriptomics",
                                "modalities": ["transcriptomics", "morphology_image", "segmentation"],
                                "has_segmentation": "true",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            csv_input.write_text(
                "\n".join(
                    [
                        "dataset_id,title,domain,repository,file_format,download_url,license,redistributable,access_controlled,organism,tissue,platform,assay,modalities,cell_count,has_annotations",
                        "single_cell_multiome,Single-cell multiome,single_cell_omics,CELLxGENE,h5ad,https://example.org/sc.h5ad,CC-BY-4.0,true,false,human,blood,10x Multiome,snRNA+snATAC,transcriptomics|chromatin_accessibility,12345,true",
                    ]
                ),
                encoding="utf-8",
            )

            result = build_source_catalog([json_input, csv_input], output)

            self.assertEqual(result.records, 2)
            catalog = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(catalog["summary"]["by_omics_domain"]["spatial_omics"], 1)
            self.assertEqual(catalog["summary"]["by_omics_domain"]["single_cell_omics"], 1)
            by_id = {source["dataset_id"]: source for source in catalog["sources"]}
            self.assertEqual(by_id["spatial_xenium_multiome"]["omics_domain"], "spatial_omics")
            self.assertEqual(by_id["spatial_xenium_multiome"]["collection_name"], "Example tumor atlas")
            self.assertEqual(by_id["spatial_xenium_multiome"]["donor_count"], 12)
            self.assertTrue(by_id["spatial_xenium_multiome"]["has_segmentation"])
            self.assertEqual(by_id["single_cell_multiome"]["omics_domain"], "single_cell_omics")
            self.assertEqual(by_id["single_cell_multiome"]["cell_count"], 12345)
            self.assertTrue(by_id["single_cell_multiome"]["has_annotations"])
            self.assertEqual(
                by_id["single_cell_multiome"]["modalities"],
                ["transcriptomics", "chromatin_accessibility"],
            )

            run_result = run_monthly(root / "datasetops", output, month="2026-06")
            collection = json.loads(run_result.path.read_text(encoding="utf-8"))
            self.assertEqual(collection["summary"]["by_omics_domain"]["spatial_omics"], 1)
            self.assertEqual(collection["summary"]["by_omics_domain"]["single_cell_omics"], 1)
            self.assertIn("chromatin_accessibility", collection["summary"]["modalities"])

    def test_recipe_only_release_from_source_catalog(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "datasetops"
            catalog = Path(tmpdir) / "sources.json"
            catalog.write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "dataset_id": "geo_gse_example",
                                "title": "Example GEO spatial dataset",
                                "source_type": "geo",
                                "source_format": "h5ad",
                                "source_url": "https://example.org/GSE/example.h5ad",
                                "license": "unknown",
                                "redistributable": False,
                                "organism": "human",
                                "tissue": "lung",
                                "platform": "Visium",
                                "assay": "spatial_transcriptomics",
                                "modalities": ["transcriptomics", "image"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            init_result = init_datasetops(root)
            discover_result = discover_sources(root, catalog, month="2026-06")
            triage_result = triage_candidates(root, month="2026-06")
            release_result = release_month(root, month="2026-06")

            self.assertEqual(init_result.status, "ok")
            self.assertEqual(discover_result.records, 1)
            self.assertEqual(triage_result.records, 1)
            self.assertEqual(release_result.records, 1)

            collection = json.loads(release_result.path.read_text(encoding="utf-8"))
            self.assertEqual(collection["collection_version"], "2026.06")
            self.assertEqual(collection["summary"]["by_release_policy"]["recipe_only"], 1)
            self.assertEqual(collection["datasets"][0]["status"], "recipe_only")
            self.assertTrue((root / "releases" / "2026.06" / "license_report.md").exists())
            self.assertTrue((root / "releases" / "2026.06" / "checksums.json").exists())
            self.assertTrue((root / "releases" / "2026.06" / "diff.json").exists())
            self.assertTrue((root / "releases" / "2026.06" / "cards" / "geo_gse_example.md").exists())
            review = json.loads((root / "review" / "2026-06" / "queue.json").read_text(encoding="utf-8"))
            self.assertEqual(review["summary"]["item_count"], 1)
            self.assertIn("missing_or_unknown_license", review["items"][0]["reasons"])

    def test_release_diff_tracks_added_and_unchanged_datasets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "datasetops"
            first_catalog = Path(tmpdir) / "sources_1.json"
            second_catalog = Path(tmpdir) / "sources_2.json"
            first_catalog.write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "dataset_id": "dataset_a",
                                "title": "Dataset A",
                                "source_type": "geo",
                                "source_format": "h5ad",
                                "source_url": "https://example.org/a.h5ad",
                                "license": "unknown",
                                "redistributable": False,
                                "organism": "human",
                                "tissue": "lung",
                                "platform": "Visium",
                                "assay": "spatial_transcriptomics",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            second_catalog.write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "dataset_id": "dataset_a",
                                "title": "Dataset A",
                                "source_type": "geo",
                                "source_format": "h5ad",
                                "source_url": "https://example.org/a.h5ad",
                                "license": "unknown",
                                "redistributable": False,
                                "organism": "human",
                                "tissue": "lung",
                                "platform": "Visium",
                                "assay": "spatial_transcriptomics",
                            },
                            {
                                "dataset_id": "dataset_b",
                                "title": "Dataset B",
                                "source_type": "geo",
                                "source_format": "h5ad",
                                "source_url": "https://example.org/b.h5ad",
                                "license": "unknown",
                                "redistributable": False,
                                "organism": "human",
                                "tissue": "heart",
                                "platform": "Xenium",
                                "assay": "spatial_transcriptomics",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )

            run_monthly(root, first_catalog, month="2026-06")
            run_monthly(root, second_catalog, month="2026-07")
            diff_result = diff_release(root, version="2026.07")

            diff = json.loads(diff_result.path.read_text(encoding="utf-8"))
            self.assertEqual(diff["previous_collection_version"], "2026.06")
            self.assertEqual(diff["added"], ["dataset_b"])
            self.assertEqual(diff["unchanged"], ["dataset_a"])
            self.assertEqual(diff["changed"], [])
            self.assertTrue((root / "releases" / "2026.07" / "diff.md").exists())

    def test_review_queue_can_be_rebuilt(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "datasetops"
            catalog = Path(tmpdir) / "sources.json"
            catalog.write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "dataset_id": "needs_review",
                                "title": "Needs review",
                                "source_type": "geo",
                                "source_format": "h5ad",
                                "source_url": "https://example.org/review.h5ad",
                                "license": "unknown",
                                "redistributable": None,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            init_datasetops(root)
            discover_sources(root, catalog, month="2026-06")
            triage_candidates(root, month="2026-06")
            result = write_review_queue(root, month="2026-06")

            self.assertEqual(result.records, 1)
            queue = json.loads(result.path.read_text(encoding="utf-8"))
            self.assertIn("unknown_redistribution_rights", queue["items"][0]["reasons"])

    def test_monthly_run_materializes_local_h5ad_when_dependencies_exist(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "datasetops"
            source = Path(tmpdir) / "fixture.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame({"cell_type": ["T", "B"]}, index=["cell_1", "cell_2"]),
                var=pd.DataFrame({"feature_name": ["A", "B"]}, index=["gene_A", "gene_B"]),
            )
            adata.write_h5ad(source)

            catalog = Path(tmpdir) / "sources.json"
            catalog.write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "dataset_id": "fixture",
                                "title": "Fixture h5ad",
                                "source_type": "local",
                                "source_format": "h5ad",
                                "local_path": str(source),
                                "license": "CC-BY-4.0",
                                "redistributable": True,
                                "organism": "human",
                                "tissue": "fixture",
                                "platform": "h5ad",
                                "assay": "single_cell_rna_seq",
                                "modalities": ["transcriptomics"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            result = run_monthly(root, catalog, month="2026-06")

            self.assertEqual(result.status, "ok")
            collection = json.loads(result.path.read_text(encoding="utf-8"))
            self.assertEqual(collection["summary"]["by_release_policy"]["materialize"], 1)
            self.assertEqual(collection["datasets"][0]["status"], "released")
            self.assertTrue((root / "canonical" / "fixture" / "manifest.json").exists())
            self.assertTrue((root / "qc" / "2026-06" / "fixture.json").exists())

    def test_merge_layered_catalogs_combines_inputs_and_writes_review_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            output = root / "merged.json"
            review = root / "review"

            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="cellxgene_discover",
                        dataset_id="cellxgene_dataset",
                        sample_id="sample_a",
                        asset_id="asset_a",
                    )
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )

            result = merge_layered_catalogs([first, second], output, review_dir=review)

            self.assertEqual(result.status, "review_required")
            merged = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(merged["summary"]["collection_count"], 2)
            self.assertEqual(merged["summary"]["dataset_count"], 2)
            self.assertEqual(merged["summary"]["sample_count"], 2)
            self.assertEqual(merged["summary"]["asset_count"], 2)
            self.assertTrue((review / "conflicts.json").exists())
            self.assertTrue((review / "warnings.json").exists())
            self.assertTrue((review / "merge_report.json").exists())

    def test_merge_layered_catalogs_reports_conflicts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            output = root / "merged.json"
            review = root / "review"

            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Original title",
                        sample_id="gsm1",
                        asset_id="asset_a",
                    )
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Conflicting title",
                        sample_id="gsm1",
                        asset_id="asset_a",
                    )
                ),
                encoding="utf-8",
            )

            result = merge_layered_catalogs([first, second], output, review_dir=review)

            self.assertEqual(result.status, "review_required")
            conflicts = json.loads((review / "conflicts.json").read_text(encoding="utf-8"))
            self.assertEqual(conflicts["conflict_count"], 1)
            dataset_conflicts = [item for item in conflicts["conflicts"] if item["layer"] == "dataset"]
            self.assertEqual(len(dataset_conflicts), 1)
            self.assertIn("title", dataset_conflicts[0]["differences"])

    def test_assemble_monthly_layered_catalog_writes_registry_source_and_gate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="cellxgene_discover",
                        dataset_id="cellxgene_dataset",
                        sample_id="sample_a",
                        asset_id="asset_a",
                    )
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )

            result = assemble_monthly_layered_catalog(
                datasetops_root,
                month="2026-06",
                layered_catalogs=[first, second],
            )

            self.assertEqual(result.status, "review_required")
            self.assertTrue((datasetops_root / "registry" / "2026-06" / "layered_catalog.json").exists())
            self.assertTrue((datasetops_root / "registry" / "2026-06" / "source_catalog.json").exists())
            self.assertTrue((datasetops_root / "review" / "2026-06" / "assembly_report.json").exists())
            report = json.loads((datasetops_root / "review" / "2026-06" / "assembly_report.json").read_text())
            self.assertEqual(report["gate"]["status"], "review_required")
            self.assertEqual(report["summary"]["dataset_count"], 2)

    def test_assemble_monthly_layered_catalog_blocks_on_conflicts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Original title",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Conflicting title",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )

            result = assemble_monthly_layered_catalog(
                datasetops_root,
                month="2026-06",
                layered_catalogs=[first, second],
            )

            self.assertEqual(result.status, "blocked")
            report = json.loads((datasetops_root / "review" / "2026-06" / "assembly_report.json").read_text())
            self.assertEqual(report["gate"]["status"], "blocked")
            self.assertIn("merge_conflicts", report["gate"]["blocked_reasons"])

    def test_build_release_candidate_from_monthly_assembly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="cellxgene_discover",
                        dataset_id="cellxgene_dataset",
                        sample_id="sample_a",
                        asset_id="asset_a",
                    )
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            assemble_monthly_layered_catalog(datasetops_root, month="2026-06", layered_catalogs=[first, second])

            result = build_release_candidate(datasetops_root, month="2026-06")

            self.assertEqual(result.status, "review_required")
            candidate_dir = datasetops_root / "release_candidates" / "2026.06"
            self.assertTrue((candidate_dir / "candidate.json").exists())
            self.assertTrue((candidate_dir / "candidate_notes.md").exists())
            self.assertTrue((candidate_dir / "license_report.md").exists())
            self.assertTrue((candidate_dir / "checksums.json").exists())
            self.assertTrue((candidate_dir / "artifacts" / "source_catalog.json").exists())
            candidate = json.loads((candidate_dir / "candidate.json").read_text(encoding="utf-8"))
            self.assertEqual(candidate["candidate_status"], "review_required")
            self.assertEqual(candidate["summary"]["dataset_count"], 2)

    def test_monthly_assembly_materialization_enters_release_candidate_and_release(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            datasetops_root = root / "datasetops"
            source = root / "fixture.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame({"cell_type": ["T", "B"]}, index=["cell_1", "cell_2"]),
                var=pd.DataFrame({"feature_name": ["A", "B"]}, index=["gene_A", "gene_B"]),
            )
            adata.write_h5ad(source)

            layered = root / "layered.json"
            layered.write_text(
                json.dumps(
                    {
                        "layered_catalog_version": "0.1",
                        "collections": [
                            {
                                "collection_id": "local_cc_collection",
                                "title": "Local CC Collection",
                                "provider": "BioFrame fixtures",
                                "landing_page": "https://example.org/local",
                                "license": "CC-BY-4.0",
                                "redistributable": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "datasets": [
                            {
                                "dataset_id": "fixture",
                                "collection_id": "local_cc_collection",
                                "title": "Fixture h5ad",
                                "omics_domain": "single_cell_omics",
                                "organism": "human",
                                "tissue": "fixture",
                                "platform": "h5ad",
                                "assay": "single_cell_rna_seq",
                                "modalities": ["transcriptomics"],
                                "license": "CC-BY-4.0",
                                "redistributable": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "samples": [
                            {
                                "sample_id": "fixture_sample",
                                "dataset_id": "fixture",
                                "organism": "human",
                                "tissue": "fixture",
                            }
                        ],
                        "assets": [
                            {
                                "asset_id": "fixture_h5ad",
                                "dataset_id": "fixture",
                                "sample_id": "fixture_sample",
                                "asset_type": "h5ad",
                                "asset_format": "h5ad",
                                "local_path": str(source),
                                "license": "CC-BY-4.0",
                                "redistributable": True,
                                "is_primary": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            assembly = assemble_monthly_layered_catalog(
                datasetops_root,
                month="2026-06",
                layered_catalogs=[layered],
            )
            self.assertEqual(assembly.status, "ready")
            materialized = materialize_monthly_assembly(datasetops_root, month="2026-06")
            self.assertEqual(materialized.status, "ok")
            self.assertEqual(materialized.records, 1)

            candidate_result = build_release_candidate(datasetops_root, month="2026-06")
            self.assertEqual(candidate_result.status, "ready")
            candidate = json.loads(candidate_result.path.read_text(encoding="utf-8"))
            dataset = candidate["datasets"][0]
            self.assertEqual(dataset["release_policy"], "materialize")
            self.assertEqual(dataset["status"], "released")
            self.assertIn("source_landing_page", dataset["license"]["evidence"])
            self.assertIn("manifest", dataset["artifacts"])
            self.assertTrue((datasetops_root / "review" / "2026-06" / "materialization_report.json").exists())

            promoted = promote_release_candidate(datasetops_root, version="2026.06")
            self.assertEqual(promoted.status, "released")
            release = json.loads(promoted.path.read_text(encoding="utf-8"))
            release_dataset = release["datasets"][0]
            self.assertEqual(release["summary"]["by_release_policy"]["materialize"], 1)
            self.assertIn("release_canonical_dir", release_dataset["artifacts"])
            self.assertTrue((datasetops_root / release_dataset["artifacts"]["release_manifest"]).exists())
            checksum_paths = {
                item["path"]
                for item in json.loads((datasetops_root / "releases" / "2026.06" / "checksums.json").read_text(
                    encoding="utf-8"
                ))["files"]
            }
            self.assertIn(release_dataset["artifacts"]["release_manifest"], checksum_paths)

            audit = audit_release(datasetops_root, version="2026.06", min_materialized=1)
            self.assertEqual(audit.status, "ok")
            audit_report = json.loads(audit.path.read_text(encoding="utf-8"))
            self.assertEqual(audit_report["summary"]["materialized_count"], 1)
            self.assertEqual(audit_report["summary"]["error_count"], 0)

            failed_audit = audit_release(datasetops_root, version="2026.06", min_spatial_materialized=1)
            self.assertEqual(failed_audit.status, "failed")
            failed_report = json.loads(failed_audit.path.read_text(encoding="utf-8"))
            self.assertIn("spatial materialized dataset count 0", "\n".join(failed_report["errors"]))

            failed_domain_audit = audit_release(datasetops_root, version="2026.06", min_spatial_records=1)
            self.assertEqual(failed_domain_audit.status, "failed")
            self.assertIn("spatial omics dataset count 0", "\n".join(failed_domain_audit.details["errors"]))

    def test_run_layered_monthly_release_orchestrates_materialized_release(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            datasetops_root = root / "datasetops"
            source = root / "orchestrated.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_A", "gene_B"]),
            )
            adata.write_h5ad(source)

            layered = root / "orchestrated_layered.json"
            layered.write_text(
                json.dumps(
                    {
                        "layered_catalog_version": "0.1",
                        "collections": [
                            {
                                "collection_id": "orchestrated_collection",
                                "title": "Orchestrated Collection",
                                "provider": "BioFrame fixtures",
                                "landing_page": "https://example.org/orchestrated",
                                "license": "CC0-1.0",
                                "redistributable": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "datasets": [
                            {
                                "dataset_id": "orchestrated_fixture",
                                "collection_id": "orchestrated_collection",
                                "title": "Orchestrated fixture h5ad",
                                "omics_domain": "single_cell_omics",
                                "organism": "human",
                                "tissue": "fixture",
                                "platform": "h5ad",
                                "assay": "single_cell_rna_seq",
                                "modalities": ["transcriptomics"],
                                "license": "CC0-1.0",
                                "redistributable": True,
                                "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "samples": [
                            {"sample_id": "orchestrated_sample", "dataset_id": "orchestrated_fixture"}
                        ],
                        "assets": [
                            {
                                "asset_id": "orchestrated_h5ad",
                                "dataset_id": "orchestrated_fixture",
                                "sample_id": "orchestrated_sample",
                                "asset_type": "h5ad",
                                "asset_format": "h5ad",
                                "local_path": str(source),
                                "license": "CC0-1.0",
                                "redistributable": True,
                                "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                                "is_primary": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            result = run_layered_monthly_release(
                datasetops_root,
                month="2026-06",
                version="2026.06-orchestrated",
                layered_catalogs=[layered],
                min_materialized=1,
            )

            self.assertEqual(result.status, "released")
            release_dir = datasetops_root / "releases" / "2026.06-orchestrated"
            self.assertTrue((release_dir / "collection.json").exists())
            self.assertTrue((release_dir / "audit_report.json").exists())
            self.assertTrue((release_dir / "README.md").exists())
            self.assertTrue((release_dir / "CITATION.cff").exists())
            self.assertTrue((release_dir / "release_summary.json").exists())
            self.assertTrue((release_dir / "reproducibility_recipe.json").exists())
            self.assertTrue((release_dir / "reproducibility_recipe.md").exists())
            self.assertTrue((release_dir / "collections.tsv").exists())
            self.assertTrue((release_dir / "collections.jsonl").exists())
            self.assertTrue((release_dir / "datasets.tsv").exists())
            self.assertTrue((release_dir / "datasets.jsonl").exists())
            self.assertTrue((release_dir / "samples.tsv").exists())
            self.assertTrue((release_dir / "samples.jsonl").exists())
            self.assertTrue((release_dir / "assets.tsv").exists())
            self.assertTrue((release_dir / "assets.jsonl").exists())
            self.assertTrue((release_dir / "data_access_manifest.tsv").exists())
            self.assertTrue((release_dir / "data_access_manifest.jsonl").exists())
            self.assertTrue((release_dir / "redistribution_evidence.tsv").exists())
            self.assertTrue((release_dir / "redistribution_evidence.jsonl").exists())
            self.assertTrue((release_dir / "bundle_manifest.json").exists())
            readme = (release_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("BioFrame Public Collection 2026.06-orchestrated", readme)
            self.assertIn("Materialized datasets", readme)
            self.assertIn("reproducibility_recipe.json", readme)
            self.assertIn("collections.tsv", readme)
            self.assertIn("datasets.tsv", readme)
            self.assertIn("samples.tsv", readme)
            self.assertIn("assets.tsv", readme)
            self.assertIn("data_access_manifest.tsv", readme)
            self.assertIn("redistribution_evidence.tsv", readme)
            self.assertIn("bundle_manifest.json", readme)
            self.assertIn("CITATION.cff", readme)
            release_summary = json.loads((release_dir / "release_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(release_summary["counts"]["materialized"], 1)
            self.assertEqual(release_summary["counts"]["datasets"], 1)
            public_collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            self.assertNotIn("local_path", public_collection["datasets"][0]["source"])
            self.assertTrue(public_collection["datasets"][0]["source"]["local_path_redacted"])
            self.assertNotIn("local_path", public_collection["assets"][0])
            self.assertTrue(public_collection["assets"][0]["local_path_redacted"])
            source_catalog_artifact = json.loads(
                (release_dir / "artifacts" / "source_catalog.json").read_text(encoding="utf-8")
            )
            self.assertNotIn('"local_path"', json.dumps(source_catalog_artifact))
            self.assertIn("local_path_redacted", json.dumps(source_catalog_artifact))
            recipe = json.loads((release_dir / "reproducibility_recipe.json").read_text(encoding="utf-8"))
            self.assertEqual(recipe["schema_version"], "bioframe.public_collection_reproducibility_recipe.v1")
            self.assertEqual(recipe["release_version"], "2026.06-orchestrated")
            self.assertTrue(recipe["release_requirements"]["local_paths_redacted"])
            self.assertIn("artifact_publication_boundary", recipe)
            self.assertIn("run/*.tsv", recipe["artifact_publication_boundary"]["private_or_local_run_artifacts"])
            self.assertIn("materialization_plan.json", recipe["artifact_publication_boundary"]["public_artifacts"])
            self.assertTrue(any(item["path"].endswith("datasets.tsv") for item in recipe["release_tables"]))
            self.assertTrue(any(item["path"].endswith("source_catalog.json") for item in recipe["provenance_artifacts"]))
            citation = (release_dir / "CITATION.cff").read_text(encoding="utf-8")
            self.assertIn("cff-version: 1.2.0", citation)
            self.assertIn('title: "BioFrame Public Collection 2026.06-orchestrated"', citation)
            self.assertIn("1 materialized datasets", citation)
            with (release_dir / "datasets.tsv").open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(rows[0]["dataset_id"], "orchestrated_fixture")
            self.assertEqual(rows[0]["release_policy"], "materialize")
            jsonl_rows = [
                json.loads(line)
                for line in (release_dir / "datasets.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(jsonl_rows[0]["dataset_id"], "orchestrated_fixture")
            with (release_dir / "collections.tsv").open("r", encoding="utf-8", newline="") as handle:
                collection_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(collection_rows[0]["collection_id"], "orchestrated_collection")
            with (release_dir / "samples.tsv").open("r", encoding="utf-8", newline="") as handle:
                sample_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(sample_rows[0]["sample_id"], "orchestrated_sample")
            self.assertEqual(sample_rows[0]["dataset_id"], "orchestrated_fixture")
            with (release_dir / "assets.tsv").open("r", encoding="utf-8", newline="") as handle:
                asset_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(asset_rows[0]["asset_id"], "orchestrated_h5ad")
            self.assertNotIn("local_path", asset_rows[0])
            self.assertEqual(asset_rows[0]["local_path_redacted"], "true")
            self.assertEqual(asset_rows[0]["release_policy"], "materialize")
            self.assertIn("manifest.json", asset_rows[0]["release_manifest"])
            with (release_dir / "data_access_manifest.tsv").open("r", encoding="utf-8", newline="") as handle:
                access_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(access_rows[0]["dataset_id"], "orchestrated_fixture")
            self.assertEqual(access_rows[0]["access_mode"], "packaged_canonical")
            self.assertIn("manifest.json", access_rows[0]["primary_access"])
            access_jsonl_rows = [
                json.loads(line)
                for line in (release_dir / "data_access_manifest.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(access_jsonl_rows[0]["release_policy"], "materialize")
            self.assertEqual(access_jsonl_rows[0]["access_mode"], "packaged_canonical")
            with (release_dir / "redistribution_evidence.tsv").open("r", encoding="utf-8", newline="") as handle:
                evidence_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(evidence_rows[0]["dataset_id"], "orchestrated_fixture")
            self.assertEqual(evidence_rows[0]["redistribution_status"], "redistributed_in_release")
            self.assertEqual(evidence_rows[0]["redistributable"], "true")
            self.assertTrue(evidence_rows[0]["packaged_source_sha256"])
            evidence_jsonl_rows = [
                json.loads(line)
                for line in (release_dir / "redistribution_evidence.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertTrue(evidence_jsonl_rows[0]["has_license_evidence"])
            self.assertEqual(evidence_jsonl_rows[0]["release_policy"], "materialize")
            self.assertTrue((datasetops_root / "releases" / "index.json").exists())
            self.assertTrue((datasetops_root / "releases" / "latest.json").exists())
            release_index = json.loads((datasetops_root / "releases" / "index.json").read_text(encoding="utf-8"))
            latest = json.loads((datasetops_root / "releases" / "latest.json").read_text(encoding="utf-8"))
            bundle = json.loads((release_dir / "bundle_manifest.json").read_text(encoding="utf-8"))
            bundle_paths = {item["path"] for item in bundle["files"]}
            self.assertEqual(len(bundle_paths), len(bundle["files"]))
            self.assertIn("releases/2026.06-orchestrated/collection.json", bundle_paths)
            self.assertIn("releases/2026.06-orchestrated/reproducibility_recipe.json", bundle_paths)
            self.assertIn("releases/2026.06-orchestrated/collections.tsv", bundle_paths)
            self.assertIn("releases/2026.06-orchestrated/datasets.tsv", bundle_paths)
            self.assertIn("releases/2026.06-orchestrated/samples.tsv", bundle_paths)
            self.assertIn("releases/2026.06-orchestrated/assets.tsv", bundle_paths)
            self.assertIn("releases/2026.06-orchestrated/data_access_manifest.tsv", bundle_paths)
            self.assertIn("releases/2026.06-orchestrated/redistribution_evidence.tsv", bundle_paths)
            self.assertGreater(bundle["total_bytes"], 0)
            bundle_verification = verify_release_bundle(datasetops_root, version="2026.06-orchestrated")
            self.assertEqual(bundle_verification.status, "ok")
            self.assertTrue((release_dir / "bundle_verification.json").exists())
            release_collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            release_dataset = release_collection["datasets"][0]
            canonical_prefix = release_dataset["artifacts"]["release_canonical_dir"] + "/"
            canonical_bundle_paths = sorted(path for path in bundle_paths if path.startswith(canonical_prefix))
            self.assertTrue(canonical_bundle_paths)
            payload_bundle = json.loads((release_dir / "bundle_manifest.json").read_text(encoding="utf-8"))
            payload_bundle["files"] = [
                item for item in payload_bundle["files"] if not str(item["path"]).startswith(canonical_prefix)
            ]
            payload_bundle["file_count"] = len(payload_bundle["files"])
            payload_bundle["total_bytes"] = sum(int(item["bytes"]) for item in payload_bundle["files"])
            (release_dir / "bundle_manifest.json").write_text(
                json.dumps(payload_bundle, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            failed_payload_audit = audit_release(datasetops_root, version="2026.06-orchestrated")
            self.assertEqual(failed_payload_audit.status, "failed")
            self.assertIn("canonical file missing from bundle_manifest.json", "\n".join(failed_payload_audit.details["errors"]))
            (release_dir / "bundle_manifest.json").write_text(
                json.dumps(bundle, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            collection_path = release_dir / "collection.json"
            original_collection_text = collection_path.read_text(encoding="utf-8")
            leaked_collection = json.loads(original_collection_text)
            leaked_collection["datasets"][0]["source"]["local_path"] = str(source)
            leaked_collection["assets"][0]["local_path"] = str(source)
            collection_path.write_text(json.dumps(leaked_collection, indent=2, sort_keys=True), encoding="utf-8")
            failed_local_path_audit = audit_release(datasetops_root, version="2026.06-orchestrated")
            self.assertEqual(failed_local_path_audit.status, "failed")
            local_path_errors = "\n".join(failed_local_path_audit.details["errors"])
            self.assertIn("exposes local_path", local_path_errors)
            collection_path.write_text(original_collection_text, encoding="utf-8")
            source_catalog_artifact_path = release_dir / "artifacts" / "source_catalog.json"
            original_source_catalog_artifact = source_catalog_artifact_path.read_text(encoding="utf-8")
            leaked_artifact = json.loads(original_source_catalog_artifact)
            leaked_artifact["sources"][0]["local_path"] = str(source)
            source_catalog_artifact_path.write_text(json.dumps(leaked_artifact, indent=2, sort_keys=True), encoding="utf-8")
            failed_artifact_path_audit = audit_release(datasetops_root, version="2026.06-orchestrated")
            self.assertEqual(failed_artifact_path_audit.status, "failed")
            self.assertIn("release artifact exposes local_path", "\n".join(failed_artifact_path_audit.details["errors"]))
            source_catalog_artifact_path.write_text(original_source_catalog_artifact, encoding="utf-8")
            failed_domain_audit = audit_release(
                datasetops_root,
                version="2026.06-orchestrated",
                min_single_cell_records=1,
                min_spatial_records=1,
            )
            self.assertEqual(failed_domain_audit.status, "failed")
            self.assertIn("spatial omics dataset count 0", "\n".join(failed_domain_audit.details["errors"]))
            access_jsonl_path = release_dir / "data_access_manifest.jsonl"
            original_access_jsonl = access_jsonl_path.read_text(encoding="utf-8")
            broken_access_row = json.loads(original_access_jsonl.splitlines()[0])
            broken_access_row["access_mode"] = "external_recipe"
            access_jsonl_path.write_text(json.dumps(broken_access_row, sort_keys=True) + "\n", encoding="utf-8")
            failed_access_audit = audit_release(datasetops_root, version="2026.06-orchestrated")
            self.assertEqual(failed_access_audit.status, "failed")
            self.assertIn("data access is not packaged_canonical", "\n".join(failed_access_audit.details["errors"]))
            access_jsonl_path.write_text(original_access_jsonl, encoding="utf-8")
            duplicated_bundle = json.loads((release_dir / "bundle_manifest.json").read_text(encoding="utf-8"))
            duplicated_bundle["files"].append(dict(duplicated_bundle["files"][0]))
            duplicated_bundle["file_count"] = len(duplicated_bundle["files"])
            duplicated_bundle["total_bytes"] += int(duplicated_bundle["files"][0]["bytes"])
            (release_dir / "bundle_manifest.json").write_text(
                json.dumps(duplicated_bundle, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            duplicate_bundle_verification = verify_release_bundle(datasetops_root, version="2026.06-orchestrated")
            self.assertEqual(duplicate_bundle_verification.status, "failed")
            self.assertIn("duplicate bundle manifest path", "\n".join(duplicate_bundle_verification.details["errors"]))
            _write_json = json.dumps(bundle, indent=2, sort_keys=True)
            (release_dir / "bundle_manifest.json").write_text(_write_json, encoding="utf-8")
            broken_bundle = json.loads((release_dir / "bundle_manifest.json").read_text(encoding="utf-8"))
            broken_bundle["files"][0]["bytes"] = int(broken_bundle["files"][0]["bytes"]) + 1
            (release_dir / "bundle_manifest.json").write_text(
                json.dumps(broken_bundle, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            failed_bundle_verification = verify_release_bundle(datasetops_root, version="2026.06-orchestrated")
            self.assertEqual(failed_bundle_verification.status, "failed")
            self.assertIn("byte mismatch", "\n".join(failed_bundle_verification.details["errors"]))
            self.assertEqual(release_index["latest_version"], "2026.06-orchestrated")
            self.assertEqual(release_index["public_release_count"], 1)
            self.assertEqual(release_index["releases"][0]["readme"], "releases/2026.06-orchestrated/README.md")
            self.assertEqual(
                release_index["releases"][0]["citation"],
                "releases/2026.06-orchestrated/CITATION.cff",
            )
            self.assertEqual(
                release_index["releases"][0]["bundle_manifest"],
                "releases/2026.06-orchestrated/bundle_manifest.json",
            )
            self.assertEqual(
                release_index["releases"][0]["release_summary"],
                "releases/2026.06-orchestrated/release_summary.json",
            )
            self.assertEqual(release_index["releases"][0]["datasets_tsv"], "releases/2026.06-orchestrated/datasets.tsv")
            self.assertEqual(
                release_index["releases"][0]["collections_tsv"],
                "releases/2026.06-orchestrated/collections.tsv",
            )
            self.assertEqual(release_index["releases"][0]["samples_tsv"], "releases/2026.06-orchestrated/samples.tsv")
            self.assertEqual(release_index["releases"][0]["assets_tsv"], "releases/2026.06-orchestrated/assets.tsv")
            self.assertEqual(
                release_index["releases"][0]["datasets_jsonl"],
                "releases/2026.06-orchestrated/datasets.jsonl",
            )
            self.assertEqual(
                release_index["releases"][0]["data_access_tsv"],
                "releases/2026.06-orchestrated/data_access_manifest.tsv",
            )
            self.assertEqual(
                release_index["releases"][0]["data_access_jsonl"],
                "releases/2026.06-orchestrated/data_access_manifest.jsonl",
            )
            self.assertEqual(
                release_index["releases"][0]["redistribution_evidence_tsv"],
                "releases/2026.06-orchestrated/redistribution_evidence.tsv",
            )
            self.assertEqual(
                release_index["releases"][0]["redistribution_evidence_jsonl"],
                "releases/2026.06-orchestrated/redistribution_evidence.jsonl",
            )
            self.assertEqual(latest["latest"]["version"], "2026.06-orchestrated")
            self.assertTrue((datasetops_root / "logs" / "2026-06" / "monthly_release_run.json").exists())
            run_report = json.loads((datasetops_root / "logs" / "2026-06" / "monthly_release_run.json").read_text())
            self.assertEqual(run_report["status"], "released")
            self.assertEqual([step["step"] for step in run_report["steps"]][-1], "audit_release")

    def test_run_layered_monthly_release_stops_on_blocked_assembly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Original title",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Conflicting title",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )

            result = run_layered_monthly_release(
                datasetops_root,
                month="2026-06",
                version="2026.06-blocked",
                layered_catalogs=[first, second],
            )

            self.assertEqual(result.status, "blocked")
            self.assertFalse((datasetops_root / "releases" / "2026.06-blocked" / "collection.json").exists())
            run_report = json.loads((datasetops_root / "logs" / "2026-06" / "monthly_release_run.json").read_text())
            self.assertEqual(run_report["status"], "blocked")
            self.assertEqual([step["step"] for step in run_report["steps"]], ["assemble_monthly"])

    def test_monthly_assembly_downloads_checksums_and_materializes_source_url(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            datasetops_root = root / "datasetops"
            source = root / "remote_fixture.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[3, 0], [0, 4]], dtype=np.float32)),
                obs=pd.DataFrame({"cell_type": ["myeloid", "epithelial"]}, index=["cell_1", "cell_2"]),
                var=pd.DataFrame({"feature_name": ["C", "D"]}, index=["gene_C", "gene_D"]),
            )
            adata.write_h5ad(source)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()

            layered = root / "layered_remote.json"
            layered.write_text(
                json.dumps(
                    {
                        "layered_catalog_version": "0.1",
                        "collections": [
                            {
                                "collection_id": "remote_cc_collection",
                                "title": "Remote CC Collection",
                                "provider": "BioFrame fixtures",
                                "landing_page": "https://example.org/remote",
                                "license": "CC-BY-4.0",
                                "redistributable": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "datasets": [
                            {
                                "dataset_id": "remote_fixture",
                                "collection_id": "remote_cc_collection",
                                "title": "Remote Fixture h5ad",
                                "omics_domain": "single_cell_omics",
                                "organism": "human",
                                "tissue": "fixture",
                                "platform": "h5ad",
                                "assay": "single_cell_rna_seq",
                                "modalities": ["transcriptomics"],
                                "license": "CC-BY-4.0",
                                "redistributable": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "samples": [
                            {
                                "sample_id": "remote_fixture_sample",
                                "dataset_id": "remote_fixture",
                                "organism": "human",
                                "tissue": "fixture",
                            }
                        ],
                        "assets": [
                            {
                                "asset_id": "remote_fixture_h5ad",
                                "dataset_id": "remote_fixture",
                                "sample_id": "remote_fixture_sample",
                                "asset_type": "h5ad",
                                "asset_format": "h5ad",
                                "source_url": source.as_uri(),
                                "checksum": digest,
                                "checksum_algorithm": "sha256",
                                "bytes": source.stat().st_size,
                                "license": "CC-BY-4.0",
                                "redistributable": True,
                                "is_primary": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            assembly = assemble_monthly_layered_catalog(
                datasetops_root,
                month="2026-06",
                layered_catalogs=[layered],
            )
            self.assertEqual(assembly.status, "ready")
            pre_materialize_candidate = build_release_candidate(datasetops_root, month="2026-06")
            self.assertEqual(pre_materialize_candidate.status, "ready")
            pre_materialize = json.loads(pre_materialize_candidate.path.read_text(encoding="utf-8"))
            self.assertEqual(pre_materialize["datasets"][0]["release_policy"], "materialize")

            materialized = materialize_monthly_assembly(
                datasetops_root,
                month="2026-06",
                max_download_bytes=source.stat().st_size + 1024,
            )
            self.assertEqual(materialized.status, "ok")
            self.assertEqual(materialized.records, 1)

            candidate_result = build_release_candidate(datasetops_root, month="2026-06")
            candidate = json.loads(candidate_result.path.read_text(encoding="utf-8"))
            dataset = candidate["datasets"][0]
            self.assertEqual(dataset["release_policy"], "materialize")
            self.assertEqual(dataset["artifacts"]["source_sha256"], digest)
            self.assertTrue((datasetops_root / dataset["artifacts"]["raw_source"]).exists())

            promoted = promote_release_candidate(datasetops_root, version="2026.06")
            release = json.loads(promoted.path.read_text(encoding="utf-8"))
            self.assertEqual(release["summary"]["by_release_policy"]["materialize"], 1)
            self.assertTrue((datasetops_root / release["datasets"][0]["artifacts"]["release_manifest"]).exists())
            license_report = (datasetops_root / "releases" / "2026.06" / "license_report.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("source_landing_page", license_report)

    def test_monthly_assembly_materializes_spatial_h5ad_qc(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            datasetops_root = root / "datasetops"
            source = root / "spatial_fixture.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2], [3, 0]], dtype=np.float32)),
                obs=pd.DataFrame({"region": ["tumor", "edge", "normal"]}, index=["spot_1", "spot_2", "spot_3"]),
                var=pd.DataFrame({"feature_name": ["A", "B"]}, index=["gene_A", "gene_B"]),
                obsm={"spatial": np.array([[10.0, 20.0], [12.0, 22.0], [30.0, 40.0]], dtype=np.float32)},
            )
            adata.write_h5ad(source)

            layered = root / "spatial_layered.json"
            layered.write_text(
                json.dumps(
                    {
                        "layered_catalog_version": "0.1",
                        "collections": [
                            {
                                "collection_id": "spatial_fixture_collection",
                                "title": "Spatial Fixture Collection",
                                "provider": "BioFrame fixtures",
                                "landing_page": "https://example.org/spatial",
                                "license": "CC0-1.0",
                                "redistributable": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "datasets": [
                            {
                                "dataset_id": "spatial_fixture",
                                "collection_id": "spatial_fixture_collection",
                                "title": "Spatial fixture h5ad",
                                "omics_domain": "spatial_omics",
                                "organism": "human",
                                "tissue": "fixture",
                                "platform": "generic spatial h5ad",
                                "assay": "spatial_transcriptomics",
                                "modalities": ["transcriptomics", "spatial_coordinates"],
                                "has_spatial_coordinates": True,
                                "license": "CC0-1.0",
                                "redistributable": True,
                                "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                        "samples": [
                            {
                                "sample_id": "spatial_fixture_sample",
                                "dataset_id": "spatial_fixture",
                                "organism": "human",
                                "tissue": "fixture",
                            }
                        ],
                        "assets": [
                            {
                                "asset_id": "spatial_fixture_h5ad",
                                "dataset_id": "spatial_fixture",
                                "sample_id": "spatial_fixture_sample",
                                "asset_type": "h5ad",
                                "asset_format": "h5ad",
                                "local_path": str(source),
                                "license": "CC0-1.0",
                                "redistributable": True,
                                "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                                "is_primary": True,
                                "access_type": "open",
                                "access_controlled": False,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            assembly = assemble_monthly_layered_catalog(
                datasetops_root,
                month="2026-06",
                layered_catalogs=[layered],
            )
            self.assertEqual(assembly.status, "ready")
            materialized = materialize_monthly_assembly(datasetops_root, month="2026-06")
            self.assertEqual(materialized.status, "ok")
            self.assertEqual(materialized.records, 1)

            candidate_result = build_release_candidate(datasetops_root, month="2026-06")
            self.assertEqual(candidate_result.status, "ready")
            candidate = json.loads(candidate_result.path.read_text(encoding="utf-8"))
            dataset = candidate["datasets"][0]
            self.assertEqual(candidate["summary"]["spatial_materialized_count"], 1)
            self.assertTrue(dataset["qc"]["has_spatial_points"])
            self.assertEqual(dataset["qc"]["spatial_point_artifact_count"], 1)
            self.assertEqual(dataset["qc"]["coordinate_view_source_map_count"], 1)

            promoted = promote_release_candidate(datasetops_root, version="2026.06")
            release = json.loads(promoted.path.read_text(encoding="utf-8"))
            self.assertEqual(release["summary"]["spatial_materialized_count"], 1)
            self.assertTrue((datasetops_root / release["datasets"][0]["artifacts"]["release_manifest"]).exists())

    def test_build_release_candidate_blocks_when_assembly_gate_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            second = root / "second.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Original title",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        title="Conflicting title",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            assemble_monthly_layered_catalog(datasetops_root, month="2026-06", layered_catalogs=[first, second])

            result = build_release_candidate(datasetops_root, month="2026-06")

            self.assertEqual(result.status, "blocked")
            report = json.loads(
                (datasetops_root / "release_candidates" / "2026.06" / "candidate_report.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(report["status"], "blocked")
            self.assertIn("merge_conflicts", report["gate"]["blocked_reasons"])

    def test_resolve_monthly_review_allows_review_reasons_and_candidate_becomes_ready(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            assemble_monthly_layered_catalog(datasetops_root, month="2026-06", layered_catalogs=[first])

            result = resolve_monthly_review(
                datasetops_root,
                month="2026-06",
                allow_reason=["unknown_license"],
                reviewer="curator",
                notes="Reviewed license manually for smoke test.",
            )

            self.assertEqual(result.status, "ready")
            overrides = json.loads((datasetops_root / "review" / "2026-06" / "review_overrides.json").read_text())
            self.assertEqual(overrides["allowed_review_reasons"], ["unknown_license"])
            report = json.loads((datasetops_root / "review" / "2026-06" / "assembly_report.json").read_text())
            self.assertEqual(report["gate"]["status"], "ready")
            self.assertEqual(report["gate"]["review_reasons"], [])
            self.assertEqual(report["gate_before_overrides"]["status"], "review_required")

            candidate = build_release_candidate(datasetops_root, month="2026-06")
            self.assertEqual(candidate.status, "ready")

    def test_promote_release_candidate_requires_ready_candidate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            assemble_monthly_layered_catalog(datasetops_root, month="2026-06", layered_catalogs=[first])
            build_release_candidate(datasetops_root, month="2026-06")

            result = promote_release_candidate(datasetops_root, version="2026.06")

            self.assertEqual(result.status, "blocked")
            self.assertTrue((datasetops_root / "release_candidates" / "2026.06" / "promotion_report.json").exists())
            self.assertFalse((datasetops_root / "releases" / "2026.06" / "collection.json").exists())

    def test_promote_release_candidate_writes_formal_release(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first.json"
            datasetops_root = root / "datasetops"
            first.write_text(
                json.dumps(
                    _minimal_layered_catalog(
                        collection_id="geo",
                        dataset_id="gse123",
                        sample_id="gsm1",
                        asset_id="geo_asset",
                    )
                ),
                encoding="utf-8",
            )
            assemble_monthly_layered_catalog(datasetops_root, month="2026-06", layered_catalogs=[first])
            resolve_monthly_review(datasetops_root, month="2026-06", allow_reason=["unknown_license"])
            build_release_candidate(datasetops_root, month="2026-06")

            result = promote_release_candidate(datasetops_root, version="2026.06")

            self.assertEqual(result.status, "released")
            release_dir = datasetops_root / "releases" / "2026.06"
            self.assertTrue((release_dir / "collection.json").exists())
            self.assertTrue((release_dir / "promotion_report.json").exists())
            self.assertTrue((release_dir / "diff.json").exists())
            self.assertTrue((release_dir / "changelog.md").exists())
            self.assertTrue((release_dir / "license_report.md").exists())
            self.assertTrue((release_dir / "README.md").exists())
            self.assertTrue((release_dir / "CITATION.cff").exists())
            self.assertTrue((release_dir / "release_summary.json").exists())
            self.assertTrue((release_dir / "datasets.tsv").exists())
            self.assertTrue((release_dir / "datasets.jsonl").exists())
            self.assertTrue((release_dir / "data_access_manifest.tsv").exists())
            self.assertTrue((release_dir / "data_access_manifest.jsonl").exists())
            self.assertTrue((release_dir / "redistribution_evidence.tsv").exists())
            self.assertTrue((release_dir / "redistribution_evidence.jsonl").exists())
            self.assertTrue((release_dir / "bundle_manifest.json").exists())
            self.assertTrue((release_dir / "checksums.json").exists())
            self.assertTrue((release_dir / "artifacts" / "source_catalog.json").exists())
            collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(collection["release_status"], "released")
            self.assertEqual(collection["summary"]["dataset_count"], 1)
            self.assertEqual(collection["summary"]["recipe_only_count"], 1)
            release_summary = json.loads((release_dir / "release_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(release_summary["counts"]["recipe_only"], 1)
            self.assertEqual(sum(release_summary["by_provider"].values()), 1)
            with (release_dir / "data_access_manifest.tsv").open("r", encoding="utf-8", newline="") as handle:
                access_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(access_rows[0]["access_mode"], "external_recipe")
            self.assertTrue(access_rows[0]["primary_access"])
            with (release_dir / "redistribution_evidence.tsv").open("r", encoding="utf-8", newline="") as handle:
                evidence_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(evidence_rows[0]["redistribution_status"], "not_redistributed_recipe_only")
            checksum_paths = {
                item["path"]
                for item in json.loads((release_dir / "checksums.json").read_text(encoding="utf-8"))["files"]
            }
            checksum_files = json.loads((release_dir / "checksums.json").read_text(encoding="utf-8"))["files"]
            self.assertEqual(len(checksum_paths), len(checksum_files))
            self.assertIn("releases/2026.06/README.md", checksum_paths)
            self.assertIn("releases/2026.06/CITATION.cff", checksum_paths)
            self.assertIn("releases/2026.06/release_summary.json", checksum_paths)
            self.assertIn("releases/2026.06/datasets.tsv", checksum_paths)
            self.assertIn("releases/2026.06/datasets.jsonl", checksum_paths)
            self.assertIn("releases/2026.06/data_access_manifest.tsv", checksum_paths)
            self.assertIn("releases/2026.06/data_access_manifest.jsonl", checksum_paths)
            self.assertIn("releases/2026.06/redistribution_evidence.tsv", checksum_paths)
            self.assertIn("releases/2026.06/redistribution_evidence.jsonl", checksum_paths)
            bundle_files = json.loads((release_dir / "bundle_manifest.json").read_text(encoding="utf-8"))["files"]
            self.assertEqual(len({item["path"] for item in bundle_files}), len(bundle_files))

            index = update_release_index(datasetops_root)
            self.assertEqual(index.status, "ok")
            release_index = json.loads((datasetops_root / "releases" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(release_index["release_count"], 1)
            self.assertEqual(release_index["public_release_count"], 0)


if __name__ == "__main__":
    unittest.main()
