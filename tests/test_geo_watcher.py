import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bioframe.watchers.geo import (
    export_geo_search_manifest,
    export_geo_series_manifest,
    geo_soft_manifest_rows,
    watch_geo_offline,
)


class GEOWatcherTest(unittest.TestCase):
    def test_geo_soft_manifest_rows_parse_series_samples_and_assets(self):
        text = """
^SERIES = GSE123456
!Series_title = Spatial transcriptomics of human breast cancer using Visium
!Series_summary = 10x Visium spatial transcriptomics dataset.
!Series_pubmed_id = 12345
^SAMPLE = GSM1001
!Sample_title = tumor section 1
!Sample_geo_accession = GSM1001
!Sample_organism_ch1 = Homo sapiens
!Sample_source_name_ch1 = breast tumor
!Sample_characteristics_ch1 = tissue: breast tumor
!Sample_characteristics_ch1 = disease: breast cancer
!Sample_supplementary_file = ftp://ftp.ncbi.nlm.nih.gov/geo/samples/GSM1nnn/GSM1001/suppl/GSM1001_filtered_feature_bc_matrix.h5
!Sample_relation = SRA: https://www.ncbi.nlm.nih.gov/sra/SRR9001
!Sample_platform_id = GPL24676
^SAMPLE = GSM1002
!Sample_title = tumor section 2
!Sample_geo_accession = GSM1002
!Sample_organism_ch1 = Homo sapiens
!Sample_source_name_ch1 = breast tumor
!Sample_supplementary_file = NONE
"""
        rows = geo_soft_manifest_rows(text, accession="GSE123456")

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["series_accession"], "GSE123456")
        self.assertEqual(rows[0]["sample_accession"], "GSM1001")
        self.assertEqual(rows[0]["tissue"], "breast tumor")
        self.assertEqual(rows[0]["disease"], "breast cancer")
        self.assertIn("GSM1001_filtered_feature_bc_matrix.h5", rows[0]["supplementary_file"])
        self.assertEqual(rows[0]["sra_run"], "SRR9001")
        self.assertEqual(rows[1]["sample_accession"], "GSM1002")
        self.assertEqual(rows[1]["supplementary_file"], "")

    def test_export_geo_series_manifest_writes_watcher_input(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = root / "GSE123456.soft.txt"
            fixture.write_text(
                "\n".join(
                    [
                        "^SERIES = GSE123456",
                        "!Series_title = Single-cell RNA-seq of human blood",
                        "!Series_summary = single cell transcriptomics",
                        "^SAMPLE = GSM1001",
                        "!Sample_geo_accession = GSM1001",
                        "!Sample_title = blood sample",
                        "!Sample_organism_ch1 = Homo sapiens",
                        "!Sample_source_name_ch1 = blood",
                        "!Sample_supplementary_file = ftp://ftp.ncbi.nlm.nih.gov/geo/samples/GSM1nnn/GSM1001/suppl/GSM1001_counts.h5ad",
                    ]
                ),
                encoding="utf-8",
            )
            manifest = root / "geo.tsv"
            result = export_geo_series_manifest(
                manifest,
                accessions=["GSE123456"],
                geo_text_url_template=fixture.as_uri(),
            )

            self.assertEqual(result["series_count"], 1)
            self.assertEqual(result["sample_count"], 1)
            with manifest.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(rows[0]["series_accession"], "GSE123456")
            self.assertEqual(rows[0]["sample_accession"], "GSM1001")

    def test_export_geo_search_manifest_writes_discovered_gse_accessions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            calls = []

            def fake_fetch_json(url: str):
                calls.append(url)
                if "esearch" in url:
                    return {"esearchresult": {"idlist": ["1", "2"]}}
                return {
                    "result": {
                        "uids": ["1", "2"],
                        "1": {
                            "accession": "GSE123456",
                            "title": "Spatial transcriptomics using Visium",
                            "summary": "10x Visium spatial transcriptomics",
                            "entrytype": "GSE",
                            "n_samples": 2,
                            "taxon": "Homo sapiens",
                        },
                        "2": {
                            "accession": "GSE123456",
                            "title": "Duplicate GEO summary record",
                        },
                    }
                }

            manifest = root / "geo_search.tsv"
            with mock.patch("bioframe.watchers.geo._fetch_json", side_effect=fake_fetch_json):
                result = export_geo_search_manifest(
                    manifest,
                    query="spatial transcriptomics",
                    limit=10,
                    esearch_url="https://eutils.example/esearch",
                    esummary_url="https://eutils.example/esummary",
                )

            self.assertEqual(result["series_count"], 1)
            self.assertEqual(result["accessions"], ["GSE123456"])
            self.assertTrue(any("term=spatial+transcriptomics" in call for call in calls))
            with manifest.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(rows[0]["series_accession"], "GSE123456")
            self.assertEqual(rows[0]["query"], "spatial transcriptomics")
            self.assertEqual(rows[0]["geo_url"], "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE123456")

    def test_watch_geo_manifest_builds_layered_catalog(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "geo_manifest.tsv"
            fields = [
                "GSE",
                "Series Title",
                "Summary",
                "GSM",
                "Sample Title",
                "Organism",
                "Tissue",
                "supplementary_file",
                "platform",
                "pmid",
            ]
            rows = [
                {
                    "GSE": "GSE123456",
                    "Series Title": "Spatial transcriptomics of human breast cancer using Visium",
                    "Summary": "10x Visium spatial transcriptomics dataset.",
                    "GSM": "GSM1001",
                    "Sample Title": "tumor section 1",
                    "Organism": "Homo sapiens",
                    "Tissue": "breast tumor",
                    "supplementary_file": "ftp://ftp.ncbi.nlm.nih.gov/geo/samples/GSM1nnn/GSM1001/suppl/GSM1001_filtered_feature_bc_matrix.h5",
                    "platform": "10x Visium",
                    "pmid": "12345",
                },
                {
                    "GSE": "GSE123456",
                    "Series Title": "Spatial transcriptomics of human breast cancer using Visium",
                    "Summary": "10x Visium spatial transcriptomics dataset.",
                    "GSM": "GSM1002",
                    "Sample Title": "tumor section 2",
                    "Organism": "Homo sapiens",
                    "Tissue": "breast tumor",
                    "supplementary_file": "SRR9001",
                    "platform": "10x Visium",
                    "pmid": "12345",
                },
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow(row)

            result = watch_geo_offline(root / "out", manifest_paths=[manifest])

            self.assertEqual(result.dataset_count, 1)
            self.assertEqual(result.sample_count, 2)
            self.assertEqual(result.asset_count, 2)
            self.assertTrue(result.layered_catalog_path.exists())

            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["collections"][0]["collection_id"], "geo")
            self.assertEqual(layered["datasets"][0]["dataset_id"], "gse123456")
            self.assertEqual(layered["datasets"][0]["omics_domain"], "spatial_omics")
            self.assertEqual(layered["datasets"][0]["modalities"], ["transcriptomics", "spatial_coordinates"])
            self.assertEqual(layered["samples"][0]["sample_id"], "GSM1001")
            assets = {asset["asset_id"]: asset for asset in layered["assets"]}
            self.assertEqual(assets["gsm1001_filtered_feature_bc_matrix_h5"]["asset_format"], "h5")
            self.assertEqual(assets["srr9001"]["asset_type"], "sra_run")

            validation = json.loads(result.validation_report_path.read_text(encoding="utf-8"))
            self.assertEqual(validation["status"], "ok")
            self.assertEqual(validation["error_count"], 0)


if __name__ == "__main__":
    unittest.main()
