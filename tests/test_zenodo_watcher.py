import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bioframe.watchers.curated_assets import audit_curated_asset_manifests, watch_curated_assets_offline
from bioframe.watchers.zenodo import (
    export_zenodo_records_manifest,
    export_zenodo_search_manifest,
    zenodo_record_manifest_rows,
)


class ZenodoWatcherTest(unittest.TestCase):
    def test_zenodo_record_manifest_rows_pass_curated_asset_audit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "zenodo.tsv"
            record = {
                "id": 12345,
                "links": {"html": "https://zenodo.org/records/12345"},
                "metadata": {
                    "title": "Small public single-cell h5ad",
                    "doi": "10.5281/zenodo.12345",
                    "description": "A single-cell RNA-seq h5ad fixture.",
                    "keywords": ["single-cell", "h5ad"],
                    "license": {
                        "id": "cc-by-4.0",
                        "links": {"self": "https://creativecommons.org/licenses/by/4.0/"},
                    },
                    "creators": [{"name": "Curator, Example"}],
                    "custom": {
                        "organism": "Homo sapiens",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                    },
                },
                "files": [
                    {
                        "key": "small_public.h5ad",
                        "size": 1234,
                        "checksum": "md5:0123456789abcdef0123456789abcdef",
                        "links": {"self": "https://zenodo.org/api/records/12345/files/small_public.h5ad/content"},
                    }
                ],
            }

            rows = zenodo_record_manifest_rows(record)

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["dataset_id"], "zenodo_12345")
            self.assertEqual(rows[0]["asset_format"], "h5ad")
            self.assertEqual(rows[0]["checksum_algorithm"], "md5")
            self.assertTrue(rows[0]["redistributable"])

            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)

            audit = audit_curated_asset_manifests([manifest])
            self.assertEqual(audit.status, "ok")

            watched = watch_curated_assets_offline(root / "watch", manifest_paths=[manifest])
            self.assertEqual(watched.dataset_count, 1)
            layered = json.loads(watched.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["assets"][0]["source_url"], rows[0]["asset_source_url"])

    def test_export_zenodo_records_manifest_fetches_records(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            output = root / "zenodo.tsv"
            record = {
                "id": 67890,
                "metadata": {
                    "title": "Spatial h5ad public fixture",
                    "doi": "10.5281/zenodo.67890",
                    "keywords": ["spatial", "h5ad"],
                    "license": {
                        "id": "cc0-1.0",
                        "links": {"self": "https://creativecommons.org/publicdomain/zero/1.0/"},
                    },
                    "custom": {"organism": "Homo sapiens", "tissue": "lung", "assay": "spatial_transcriptomics"},
                },
                "files": [
                    {
                        "key": "spatial_public.h5ad",
                        "size": 42,
                        "checksum": "md5:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                        "links": {"self": "https://zenodo.org/api/records/67890/files/spatial_public.h5ad/content"},
                    },
                    {
                        "key": "readme.txt",
                        "size": 10,
                        "checksum": "md5:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                        "links": {"self": "https://zenodo.org/api/records/67890/files/readme.txt/content"},
                    },
                ],
            }

            with mock.patch("bioframe.watchers.zenodo._fetch_json", return_value=record):
                result = export_zenodo_records_manifest(
                    output,
                    record_ids=["67890"],
                    include_file_patterns=[r"\.h5ad$"],
                )

            self.assertEqual(result["asset_count"], 1)
            with output.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(rows[0]["asset_id"], "zenodo_67890_spatial_public_h5ad")
            self.assertEqual(rows[0]["omics_domain"], "spatial_omics")

    def test_export_zenodo_search_manifest_filters_to_redistributable_complete_assets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            output = root / "zenodo_search.tsv"
            payload = {
                "hits": {
                    "hits": [
                        {
                            "id": 111,
                            "metadata": {
                                "title": "Public h5ad",
                                "doi": "10.5281/zenodo.111",
                                "license": {
                                    "id": "cc-by-4.0",
                                    "links": {"self": "https://creativecommons.org/licenses/by/4.0/"},
                                },
                                "custom": {"organism": "Homo sapiens", "tissue": "blood"},
                            },
                            "files": [
                                {
                                    "key": "public.h5ad",
                                    "size": 100,
                                    "checksum": "md5:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                                    "links": {"self": "https://zenodo.org/api/records/111/files/public.h5ad/content"},
                                },
                                {
                                    "key": "readme.txt",
                                    "size": 10,
                                    "checksum": "md5:cccccccccccccccccccccccccccccccc",
                                    "links": {"self": "https://zenodo.org/api/records/111/files/readme.txt/content"},
                                },
                                {
                                    "key": "too_large.h5ad",
                                    "size": 999,
                                    "checksum": "md5:dddddddddddddddddddddddddddddddd",
                                    "links": {"self": "https://zenodo.org/api/records/111/files/too_large.h5ad/content"},
                                },
                            ],
                        },
                        {
                            "id": 222,
                            "metadata": {
                                "title": "Restricted h5ad",
                                "license": {"id": "other-closed"},
                            },
                            "files": [
                                {
                                    "key": "restricted.h5ad",
                                    "size": 100,
                                    "checksum": "md5:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                                    "links": {"self": "https://zenodo.org/api/records/222/files/restricted.h5ad/content"},
                                }
                            ],
                        },
                        {
                            "id": 333,
                            "metadata": {
                                "title": "Missing checksum h5ad",
                                "license": {"id": "cc0-1.0"},
                            },
                            "files": [
                                {
                                    "key": "missing_checksum.h5ad",
                                    "size": 100,
                                    "links": {"self": "https://zenodo.org/api/records/333/files/missing_checksum.h5ad/content"},
                                }
                            ],
                        },
                    ]
                }
            }

            with mock.patch("bioframe.watchers.zenodo._fetch_json", return_value=payload) as fetch:
                result = export_zenodo_search_manifest(
                    output,
                    query="h5ad single-cell",
                    include_file_patterns=[r"\.h5ad$"],
                    max_asset_bytes=500,
                )

            self.assertIn("q=h5ad+single-cell", fetch.call_args.args[0])
            self.assertEqual(result["hit_count"], 3)
            self.assertEqual(result["candidate_file_count"], 5)
            self.assertEqual(result["skipped_file_count"], 4)
            self.assertEqual(result["skipped_by_reason"]["filename_pattern_mismatch"], 1)
            self.assertEqual(result["skipped_by_reason"]["asset_over_max_bytes"], 1)
            self.assertEqual(result["skipped_by_reason"]["non_redistributable_license"], 1)
            self.assertEqual(result["skipped_by_reason"]["incomplete_asset_metadata"], 1)
            self.assertEqual(result["record_count"], 1)
            self.assertEqual(result["asset_count"], 1)
            with output.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(rows[0]["dataset_id"], "zenodo_111")


if __name__ == "__main__":
    unittest.main()
