import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bioframe.watchers.cellxgene import (
    cellxgene_discover_api_manifest_rows,
    export_cellxgene_discover_api_manifest,
    watch_cellxgene_offline,
)


class CellxgeneWatcherTest(unittest.TestCase):
    def test_watch_cellxgene_manifest_builds_layered_catalog(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "cellxgene_manifest.tsv"
            fields = [
                "dataset_id",
                "dataset_title",
                "collection_name",
                "collection_id",
                "organism",
                "tissue",
                "disease",
                "assay",
                "cell_count",
                "donor_count",
                "sample_id",
                "sample_title",
                "h5ad_url",
                "license",
                "redistributable",
                "doi",
            ]
            rows = [
                {
                    "dataset_id": "abc-123",
                    "dataset_title": "Human lung immune cells",
                    "collection_name": "Human lung atlas",
                    "collection_id": "collection-1",
                    "organism": "Homo sapiens",
                    "tissue": "lung",
                    "disease": "normal",
                    "assay": "10x 3' v3",
                    "cell_count": "12,345",
                    "donor_count": "4",
                    "sample_id": "sample-1",
                    "sample_title": "donor 1 lung",
                    "h5ad_url": "https://datasets.cellxgene.cziscience.com/abc-123.h5ad",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "doi": "10.1234/example",
                },
                {
                    "dataset_id": "abc-123",
                    "dataset_title": "Human lung immune cells",
                    "collection_name": "Human lung atlas",
                    "collection_id": "collection-1",
                    "organism": "Homo sapiens",
                    "tissue": "lung",
                    "disease": "normal",
                    "assay": "10x 3' v3",
                    "cell_count": "12,345",
                    "donor_count": "4",
                    "sample_id": "sample-2",
                    "sample_title": "donor 2 lung",
                    "h5ad_url": "https://datasets.cellxgene.cziscience.com/abc-123.h5ad",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "doi": "10.1234/example",
                },
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow(row)

            result = watch_cellxgene_offline(root / "out", manifest_paths=[manifest])

            self.assertEqual(result.dataset_count, 1)
            self.assertEqual(result.sample_count, 2)
            self.assertEqual(result.asset_count, 1)

            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["collections"][0]["collection_id"], "cellxgene_discover")
            dataset = layered["datasets"][0]
            self.assertEqual(dataset["dataset_id"], "abc_123")
            self.assertEqual(dataset["omics_domain"], "single_cell_omics")
            self.assertEqual(dataset["cell_count"], 12345)
            self.assertEqual(dataset["donor_count"], 4)
            self.assertEqual(dataset["modalities"], ["transcriptomics"])
            self.assertTrue(dataset["redistributable"])
            self.assertEqual(layered["samples"][0]["sample_id"], "sample-1")
            self.assertEqual(layered["assets"][0]["asset_type"], "h5ad")
            self.assertEqual(layered["assets"][0]["asset_format"], "h5ad")
            self.assertEqual(layered["assets"][0]["license"], "CC-BY-4.0")

            validation = json.loads(result.validation_report_path.read_text(encoding="utf-8"))
            self.assertEqual(validation["status"], "ok")
            self.assertEqual(validation["error_count"], 0)

    def test_cellxgene_discover_api_manifest_rows_feed_offline_watcher(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            api_payload = [
                {
                    "collection_id": "collection-1",
                    "collection_version_id": "collection-version-1",
                    "collection_url": "https://cellxgene.cziscience.com/collections/collection-1",
                    "name": "Human retina atlas",
                    "doi": "10.1234/retina",
                    "datasets": [
                        {
                            "dataset_id": "dataset-1",
                            "dataset_version_id": "dataset-version-1",
                            "title": "Retinal ganglion cells",
                            "assets": [
                                {
                                    "filetype": "H5AD",
                                    "filesize": 123456,
                                    "url": "https://datasets.cellxgene.cziscience.com/dataset-version-1.h5ad",
                                }
                            ],
                            "assay": [{"label": "10x 3' v3"}],
                            "organism": [{"label": "Homo sapiens"}],
                            "tissue": [{"label": "retina"}],
                            "disease": [{"label": "normal"}],
                            "cell_count": 1000,
                            "donor_id": ["donor-a", "donor-b"],
                            "citation": "Publication: https://doi.org/10.1234/retina",
                            "published_at": "2026-01-01T00:00:00+00:00",
                            "revised_at": "2026-06-01T00:00:00+00:00",
                        }
                    ],
                }
            ]

            rows = cellxgene_discover_api_manifest_rows(api_payload)

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["h5ad_url"], "https://datasets.cellxgene.cziscience.com/dataset-version-1.h5ad")
            self.assertEqual(rows[0]["bytes"], 123456)
            self.assertEqual(rows[0]["license"], "unknown")
            self.assertFalse(rows[0]["redistributable"])
            self.assertEqual(rows[0]["terms_url"], "https://cellxgene.cziscience.com/tos/")
            self.assertEqual(rows[0]["donor_count"], 2)

            manifest = root / "discover.tsv"
            fields = list(rows[0])
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)

            result = watch_cellxgene_offline(root / "out", manifest_paths=[manifest])
            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))

            self.assertEqual(result.dataset_count, 1)
            self.assertEqual(result.asset_count, 1)
            self.assertEqual(layered["datasets"][0]["dataset_id"], "dataset_1")
            self.assertEqual(layered["datasets"][0]["publication_doi"], "10.1234/retina")
            self.assertEqual(layered["assets"][0]["bytes"], 123456)

    def test_export_cellxgene_discover_api_manifest_expands_collection_details(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            output = root / "discover.tsv"

            def fake_fetch(url: str):
                if url == "https://api.example.org/collections":
                    return [{"collection_id": "collection-1", "name": "Summary only"}]
                if url == "https://api.example.org/collections/collection-1":
                    return {
                        "collection_id": "collection-1",
                        "name": "Detailed collection",
                        "datasets": [
                            {
                                "dataset_id": "dataset-1",
                                "title": "Dataset 1",
                                "assets": [
                                    {
                                        "filetype": "H5AD",
                                        "filesize": 100,
                                        "url": "https://datasets.cellxgene.cziscience.com/dataset-1.h5ad",
                                    }
                                ],
                            }
                        ],
                    }
                raise AssertionError(url)

            with mock.patch("bioframe.watchers.cellxgene._fetch_json", side_effect=fake_fetch):
                result = export_cellxgene_discover_api_manifest(
                    output,
                    api_url="https://api.example.org/collections",
                    limit_collections=1,
                )

            self.assertEqual(result["dataset_count"], 1)
            with output.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(rows[0]["dataset_id"], "dataset-1")
            self.assertEqual(rows[0]["h5ad_url"], "https://datasets.cellxgene.cziscience.com/dataset-1.h5ad")


if __name__ == "__main__":
    unittest.main()
