import csv
import json
import tempfile
import unittest
from pathlib import Path

from bioframe.watchers.htan import watch_htan_offline


class HTANWatcherTest(unittest.TestCase):
    def test_watch_htan_biospecimens_builds_layered_catalog(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            biospecimens = root / "biospecimens.tsv"
            fields = [
                "HTAN Biospecimen ID",
                "Atlas Name",
                "Atlas ID",
                "HTAN Parent ID",
                "Timepoint Label",
                "Participant ID",
                "Adjacent Biospecimen IDs",
                "Biospecimen Type",
                "Analyte Type",
                "Histologic Morphology Code",
                "Topography Code",
                "Additional Topography",
                "Tumor Tissue Type",
                "Preservation Method",
                "Specimen Laterality",
                "Synapse ID",
                "Level",
                "Site Data Source",
            ]
            rows = [
                {
                    "HTAN Biospecimen ID": "HTA3_1_1001",
                    "Atlas Name": "HTAN BU",
                    "Atlas ID": "HTA3",
                    "HTAN Parent ID": "HTA3_1",
                    "Timepoint Label": "TimepointBaseline",
                    "Participant ID": "HTA3_1",
                    "Adjacent Biospecimen IDs": "HTA3_1_1002",
                    "Biospecimen Type": "Tissue Biospecimen Type",
                    "Analyte Type": "RNA Analyte",
                    "Histologic Morphology Code": "8551/3",
                    "Topography Code": "C34",
                    "Tumor Tissue Type": "Primary",
                    "Preservation Method": "Fresh dissociated",
                    "Specimen Laterality": "Left",
                    "Synapse ID": "syn123",
                    "Level": "Unknown",
                    "Site Data Source": "UCLA",
                },
                {
                    "HTAN Biospecimen ID": "HTA3_1_1002",
                    "Atlas Name": "HTAN BU",
                    "Atlas ID": "HTA3",
                    "HTAN Parent ID": "HTA3_1",
                    "Participant ID": "HTA3_1",
                    "Biospecimen Type": "Analyte Biospecimen Type",
                    "Analyte Type": "DNA Analyte",
                    "Tumor Tissue Type": "Not Otherwise Specified",
                    "Preservation Method": "Snap Frozen",
                },
            ]
            with biospecimens.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow(row)

            result = watch_htan_offline(root / "out", biospecimens_path=biospecimens)

            self.assertEqual(result.sample_count, 2)
            self.assertEqual(result.dataset_count, 1)
            self.assertTrue(result.collections_path.exists())
            self.assertTrue(result.datasets_path.exists())
            self.assertTrue(result.samples_path.exists())
            self.assertTrue(result.assets_path.exists())

            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["summary"]["sample_count"], 2)
            self.assertEqual(layered["summary"]["asset_count"], 1)
            self.assertEqual(layered["collections"][0]["collection_id"], "htan_hta3")
            self.assertEqual(layered["datasets"][0]["dataset_id"], "htan_hta3_biospecimens")
            self.assertEqual(layered["samples"][0]["donor_id"], "HTA3_1")
            self.assertEqual(layered["assets"][0]["asset_type"], "metadata_table")

            validation = json.loads(result.validation_report_path.read_text(encoding="utf-8"))
            self.assertEqual(validation["status"], "ok")
            self.assertEqual(validation["error_count"], 0)

    def test_watch_htan_component_index_builds_synapse_assets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            component_index = root / "components.json"
            component_index.write_text(
                json.dumps(
                    {
                        "HTA3": [
                            {"component": "ScRNA-seqLevel1", "synapseId": "syn39147409", "numItems": 506},
                            {"component": "ImagingLevel2", "synapseId": "syn52965394", "numItems": 13},
                            {"component": "BulkRNA-seqLevel1", "synapseId": "syn51668044", "numItems": 1556},
                        ]
                    }
                ),
                encoding="utf-8",
            )

            result = watch_htan_offline(
                root / "out",
                component_index_path=component_index,
                atlas_id="HTA3",
                atlas_name="HTAN BU",
            )

            self.assertEqual(result.sample_count, 0)
            self.assertEqual(result.dataset_count, 3)
            self.assertEqual(result.component_count, 3)
            self.assertIsNotNone(result.component_index_path)

            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["summary"]["asset_count"], 3)
            domains = {dataset["dataset_id"]: dataset["omics_domain"] for dataset in layered["datasets"]}
            self.assertEqual(domains["htan_hta3_scrna_seqlevel1_syn39147409"], "single_cell_omics")
            self.assertEqual(domains["htan_hta3_imaginglevel2_syn52965394"], "spatial_omics")
            self.assertEqual(domains["htan_hta3_bulkrna_seqlevel1_syn51668044"], "bulk_omics")
            self.assertTrue(layered["assets"][0]["source_url"].startswith("https://www.synapse.org/Synapse:"))

            validation = json.loads(result.validation_report_path.read_text(encoding="utf-8"))
            self.assertEqual(validation["status"], "ok")
            self.assertEqual(validation["error_count"], 0)

    def test_watch_htan_file_manifest_expands_file_assets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            component_index = root / "components.json"
            component_index.write_text(
                json.dumps(
                    {
                        "HTA3": [
                            {"component": "ScRNA-seqLevel1", "synapseId": "syn39147409", "numItems": 506},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            manifest = root / "files.tsv"
            fields = [
                "Synapse ID",
                "parentId",
                "File Name",
                "File Format",
                "Size",
                "md5",
                "HTAN Biospecimen ID",
                "HTAN Data File ID",
            ]
            rows = [
                {
                    "Synapse ID": "syn9001",
                    "parentId": "syn39147409",
                    "File Name": "sample_1_raw_feature_bc_matrix.h5",
                    "File Format": "h5",
                    "Size": "123,456",
                    "md5": "0123456789abcdef0123456789abcdef",
                    "HTAN Biospecimen ID": "HTA3_1_1001",
                    "HTAN Data File ID": "HTA3_FILE_1",
                },
                {
                    "Synapse ID": "syn9002",
                    "parentId": "syn39147409",
                    "File Name": "sample_1_metadata.tsv",
                    "Size": "42",
                    "HTAN Biospecimen ID": "HTA3_1_1001",
                },
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow(row)

            result = watch_htan_offline(
                root / "out",
                component_index_path=component_index,
                file_manifest_paths=[manifest],
                atlas_id="HTA3",
                atlas_name="HTAN BU",
            )

            self.assertEqual(result.dataset_count, 1)
            self.assertEqual(result.component_count, 1)
            self.assertEqual(result.file_asset_count, 2)

            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))
            assets = {asset["asset_id"]: asset for asset in layered["assets"]}
            self.assertEqual(assets["syn9001"]["asset_type"], "file")
            self.assertEqual(assets["syn9001"]["dataset_id"], "htan_hta3_scrna_seqlevel1_syn39147409")
            self.assertEqual(assets["syn9001"]["bytes"], 123456)
            self.assertEqual(assets["syn9001"]["checksum_algorithm"], "md5")
            self.assertIn("htan_biospecimen_id=HTA3_1_1001", assets["syn9001"]["notes"])
            self.assertEqual(assets["syn9002"]["asset_format"], "tsv")

            validation = json.loads(result.validation_report_path.read_text(encoding="utf-8"))
            self.assertEqual(validation["status"], "ok")
            self.assertEqual(validation["error_count"], 0)

    def test_watch_htan_metadata_dir_discovers_layered_exports(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            metadata_dir = root / "htan_exports"
            metadata_dir.mkdir()
            biospecimens = metadata_dir / "biospecimens.tsv"
            with biospecimens.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    delimiter="\t",
                    fieldnames=[
                        "HTAN Biospecimen ID",
                        "Atlas Name",
                        "Atlas ID",
                        "Participant ID",
                        "Biospecimen Type",
                        "Analyte Type",
                        "Tumor Tissue Type",
                        "Preservation Method",
                    ],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "HTAN Biospecimen ID": "HTA3_1_1001",
                        "Atlas Name": "HTAN BU",
                        "Atlas ID": "HTA3",
                        "Participant ID": "HTA3_1",
                        "Biospecimen Type": "Tissue",
                        "Analyte Type": "RNA",
                        "Tumor Tissue Type": "Primary",
                        "Preservation Method": "Fresh Frozen",
                    }
                )
            (metadata_dir / "components.json").write_text(
                json.dumps({"HTA3": [{"component": "ScRNA-seqLevel1", "synapseId": "syn39147409"}]}),
                encoding="utf-8",
            )
            files = metadata_dir / "scrna_files.tsv"
            with files.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    delimiter="\t",
                    fieldnames=["Synapse ID", "parentId", "File Name", "Size", "HTAN Biospecimen ID"],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "Synapse ID": "syn9001",
                        "parentId": "syn39147409",
                        "File Name": "sample_1.h5ad",
                        "Size": "123",
                        "HTAN Biospecimen ID": "HTA3_1_1001",
                    }
                )
            (metadata_dir / "notes.txt").write_text("not metadata\n", encoding="utf-8")

            result = watch_htan_offline(root / "out", metadata_dirs=[metadata_dir])

            self.assertEqual(result.sample_count, 1)
            self.assertEqual(result.component_count, 1)
            self.assertEqual(result.file_asset_count, 1)
            self.assertIsNotNone(result.metadata_discovery_path)
            discovery = json.loads(result.metadata_discovery_path.read_text(encoding="utf-8"))
            self.assertEqual(Path(discovery["biospecimens"]).resolve(), biospecimens.resolve())
            self.assertEqual(Path(discovery["component_index"]).resolve(), (metadata_dir / "components.json").resolve())
            self.assertEqual([Path(path).resolve() for path in discovery["file_manifests"]], [files.resolve()])
            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["summary"]["sample_count"], 1)
            self.assertEqual(layered["summary"]["asset_count"], 3)


if __name__ == "__main__":
    unittest.main()
