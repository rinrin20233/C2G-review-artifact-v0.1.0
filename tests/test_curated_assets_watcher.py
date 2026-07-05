import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bioframe.watchers import curated_assets as curated_assets_module
from bioframe.watchers.curated_assets import (
    apply_curated_asset_triage_policy,
    audit_curated_asset_manifests,
    enrich_curated_asset_manifest,
    run_curated_assets_monthly_release,
    run_curated_assets_monthly_release_config,
    triage_curated_asset_manifests,
    watch_curated_assets_offline,
)
from bioframe.datasetops import layered_catalog_to_source_catalog


class CuratedAssetsWatcherTest(unittest.TestCase):
    def test_watch_curated_assets_manifest_builds_layered_catalog(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "curated_assets.tsv"
            fields = [
                "collection_id",
                "collection_title",
                "provider",
                "landing_page",
                "dataset_id",
                "title",
                "omics_domain",
                "assay",
                "modalities",
                "sample_id",
                "organism",
                "tissue",
                "platform",
                "cell_count",
                "asset_id",
                "asset_format",
                "local_path",
                "source_url",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
                "publication_doi",
            ]
            rows = [
                {
                    "collection_id": "public_spatial_h5ad",
                    "collection_title": "Public spatial h5ad seeds",
                    "provider": "curated",
                    "landing_page": "https://example.org/atlas",
                    "dataset_id": "spatial-ds-1",
                    "title": "Spatial transcriptomics h5ad with coordinates",
                    "omics_domain": "spatial_omics",
                    "assay": "visium",
                    "modalities": "transcriptomics|spatial_coordinates",
                    "sample_id": "sample-a",
                    "organism": "human",
                    "tissue": "lung",
                    "platform": "10x Visium",
                    "cell_count": "1,234",
                    "asset_id": "spatial-ds-1-h5ad",
                    "asset_format": "h5ad",
                    "local_path": "/tmp/spatial-ds-1.h5ad",
                    "source_url": "https://example.org/spatial-ds-1.h5ad",
                    "checksum": "a" * 64,
                    "checksum_algorithm": "sha256",
                    "bytes": "1024",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    "publication_doi": "10.1234/spatial",
                },
                {
                    "collection_id": "public_spatial_h5ad",
                    "collection_title": "Public spatial h5ad seeds",
                    "provider": "curated",
                    "landing_page": "https://example.org/atlas",
                    "dataset_id": "spatial-ds-1",
                    "title": "Spatial transcriptomics h5ad with coordinates",
                    "omics_domain": "spatial_omics",
                    "assay": "visium",
                    "modalities": "transcriptomics|spatial_coordinates",
                    "sample_id": "sample-b",
                    "organism": "human",
                    "tissue": "lung",
                    "platform": "10x Visium",
                    "cell_count": "1,234",
                    "asset_id": "",
                    "asset_format": "",
                    "local_path": "",
                    "source_url": "",
                    "checksum": "",
                    "checksum_algorithm": "",
                    "bytes": "",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    "publication_doi": "10.1234/spatial",
                },
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow(row)

            result = watch_curated_assets_offline(root / "out", manifest_paths=[manifest])

            self.assertEqual(result.collection_count, 1)
            self.assertEqual(result.dataset_count, 1)
            self.assertEqual(result.sample_count, 2)
            self.assertEqual(result.asset_count, 1)
            self.assertTrue(result.layered_catalog_path.exists())

            layered = json.loads(result.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["collections"][0]["collection_id"], "public_spatial_h5ad")
            dataset = layered["datasets"][0]
            self.assertEqual(dataset["dataset_id"], "spatial_ds_1")
            self.assertEqual(dataset["omics_domain"], "spatial_omics")
            self.assertEqual(dataset["modalities"], ["transcriptomics", "spatial_coordinates"])
            self.assertTrue(dataset["has_spatial_coordinates"])
            self.assertTrue(dataset["redistributable"])
            self.assertEqual(dataset["cell_count"], 1234)
            self.assertEqual(dataset["license_url"], "https://creativecommons.org/licenses/by/4.0/")

            samples = {sample["sample_id"] for sample in layered["samples"]}
            self.assertEqual(samples, {"sample-a", "sample-b"})
            asset = layered["assets"][0]
            self.assertEqual(asset["asset_id"], "spatial_ds_1_h5ad")
            self.assertEqual(asset["asset_type"], "h5ad")
            self.assertEqual(asset["checksum_algorithm"], "sha256")
            self.assertTrue(asset["redistributable"])

            validation = json.loads(result.validation_report_path.read_text(encoding="utf-8"))
            self.assertEqual(validation["status"], "ok")
            self.assertEqual(validation["error_count"], 0)

    def test_triage_curated_asset_manifest_scores_materialization_candidates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "curated_assets.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "asset_format",
                "source_url",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
            ]
            rows = [
                {
                    "dataset_id": "small-spatial",
                    "title": "Small spatial h5ad",
                    "sample_id": "sample-1",
                    "organism": "human",
                    "tissue": "lung",
                    "assay": "spatial_transcriptomics",
                    "modalities": "transcriptomics|spatial_coordinates",
                    "asset_id": "small-spatial-h5ad",
                    "asset_format": "h5ad",
                    "source_url": "https://example.org/small.h5ad",
                    "checksum": "a" * 64,
                    "checksum_algorithm": "sha256",
                    "bytes": "1000",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                },
                {
                    "dataset_id": "large-single-cell",
                    "title": "Large single-cell h5ad",
                    "sample_id": "sample-2",
                    "organism": "human",
                    "tissue": "blood",
                    "assay": "single_cell_rna_seq",
                    "modalities": "transcriptomics",
                    "asset_id": "large-single-cell-h5ad",
                    "asset_format": "h5ad",
                    "source_url": "https://example.org/large.h5ad",
                    "checksum": "b" * 64,
                    "checksum_algorithm": "sha256",
                    "bytes": "9000",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                },
                {
                    "dataset_id": "missing-checksum",
                    "title": "Missing checksum",
                    "sample_id": "sample-3",
                    "organism": "human",
                    "tissue": "blood",
                    "assay": "single_cell_rna_seq",
                    "modalities": "transcriptomics",
                    "asset_id": "missing-checksum-h5ad",
                    "asset_format": "h5ad",
                    "source_url": "https://example.org/missing.h5ad",
                    "checksum": "",
                    "checksum_algorithm": "",
                    "bytes": "1000",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                },
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)

            result = triage_curated_asset_manifests([manifest], max_recommended_bytes=5000)

            self.assertEqual(result.status, "ok")
            by_dataset = {candidate["dataset_id"]: candidate for candidate in result.candidates}
            self.assertEqual(by_dataset["small_spatial"]["recommendation"], "materialize")
            self.assertEqual(by_dataset["large_single_cell"]["recommendation"], "recipe_only")
            self.assertEqual(by_dataset["missing_checksum"]["recommendation"], "blocked")
            self.assertIn("spatial_priority", by_dataset["small_spatial"]["reasons"])

    def test_materialization_plan_marks_download_required_sources(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "curated_assets.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "asset_format",
                "source_url",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "remote-spatial",
                        "title": "Remote spatial h5ad",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "lung",
                        "assay": "spatial_transcriptomics",
                        "modalities": "transcriptomics|spatial_coordinates",
                        "asset_id": "remote-spatial-h5ad",
                        "asset_format": "h5ad",
                        "source_url": "https://example.org/remote-spatial.h5ad",
                        "checksum": "c" * 64,
                        "checksum_algorithm": "sha256",
                        "bytes": "1234",
                        "license": "CC-BY-4.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    }
                )

            triage = triage_curated_asset_manifests([manifest], max_recommended_bytes=5000)
            policy = apply_curated_asset_triage_policy(
                [manifest],
                triage,
                root / "curated_assets.policy.tsv",
                materialize_top_n=1,
            )
            plan = curated_assets_module._materialization_plan(
                config_path=root / "config.json",
                root=root,
                month="2026-06",
                version="2026.06-remote",
                triage=triage,
                policy=policy,
                release_config={},
            )

            self.assertEqual(plan["summary"]["planned_materialize_count"], 1)
            self.assertEqual(plan["summary"]["local_ready_materialize_count"], 0)
            self.assertEqual(plan["summary"]["download_required_materialize_count"], 1)
            self.assertEqual(plan["summary"]["download_required_bytes"], 1234)
            planned = plan["planned_materializations"][0]
            self.assertEqual(planned["source_materialization_status"], "download_required")
            self.assertFalse(planned["has_local_source"])
            self.assertTrue(planned["download_required"])
            self.assertTrue(planned["download_available"])
            self.assertNotIn("local_path", planned)

    def test_apply_triage_policy_demotes_nonselected_assets_to_recipe_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "curated_assets.tsv"
            policy_manifest = root / "curated_assets.policy.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "asset_format",
                "source_url",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
            ]
            rows = [
                {
                    "dataset_id": "small-a",
                    "title": "Small A h5ad",
                    "sample_id": "sample-a",
                    "organism": "human",
                    "tissue": "blood",
                    "assay": "single_cell_rna_seq",
                    "modalities": "transcriptomics",
                    "asset_id": "small-a-h5ad",
                    "asset_format": "h5ad",
                    "source_url": "https://example.org/a.h5ad",
                    "checksum": "a" * 64,
                    "checksum_algorithm": "sha256",
                    "bytes": "1000",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                },
                {
                    "dataset_id": "small-b",
                    "title": "Small B h5ad",
                    "sample_id": "sample-b",
                    "organism": "human",
                    "tissue": "blood",
                    "assay": "single_cell_rna_seq",
                    "modalities": "transcriptomics",
                    "asset_id": "small-b-h5ad",
                    "asset_format": "h5ad",
                    "source_url": "https://example.org/b.h5ad",
                    "checksum": "b" * 64,
                    "checksum_algorithm": "sha256",
                    "bytes": "2000",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                },
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)

            triage = triage_curated_asset_manifests([manifest], max_recommended_bytes=5000)
            policy = apply_curated_asset_triage_policy(
                [manifest],
                triage,
                policy_manifest,
                materialize_top_n=1,
                materialize_tiers=["high"],
            )

            self.assertEqual(policy.materialize_row_count, 1)
            self.assertEqual(policy.recipe_only_row_count, 1)
            with policy_manifest.open("r", encoding="utf-8", newline="") as handle:
                policy_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(policy_rows[0]["release_policy_override"], "materialize")
            self.assertEqual(policy_rows[1]["release_policy_override"], "recipe_only")
            self.assertEqual(policy_rows[1]["source_url"], "https://example.org/b.h5ad")
            self.assertEqual(policy_rows[1]["asset_id"], "small-b-h5ad")
            self.assertEqual(policy_rows[1]["dataset_source_url"], "https://example.org/b.h5ad")
            audit = audit_curated_asset_manifests([policy_manifest])
            self.assertEqual(audit.status, "ok")

    def test_policy_selected_asset_drives_dataset_materialization_source(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            policy_manifest = root / "policy.tsv"
            fields = [
                "collection_id",
                "collection_title",
                "provider",
                "landing_page",
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "asset_format",
                "asset_source_url",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
                "release_policy_override",
            ]
            rows = [
                {
                    "collection_id": "zenodo_multi",
                    "collection_title": "Zenodo multi asset",
                    "provider": "Zenodo",
                    "landing_page": "https://zenodo.org/records/1",
                    "dataset_id": "zenodo_multi",
                    "title": "Multi asset h5ad record",
                    "sample_id": "sample-a",
                    "organism": "human",
                    "tissue": "blood",
                    "assay": "single_cell_rna_seq",
                    "modalities": "transcriptomics",
                    "asset_id": "large-file",
                    "asset_format": "h5ad",
                    "asset_source_url": "https://example.org/large.h5ad",
                    "checksum": "a" * 32,
                    "checksum_algorithm": "md5",
                    "bytes": "900000000",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    "release_policy_override": "recipe_only",
                },
                {
                    "collection_id": "zenodo_multi",
                    "collection_title": "Zenodo multi asset",
                    "provider": "Zenodo",
                    "landing_page": "https://zenodo.org/records/1",
                    "dataset_id": "zenodo_multi",
                    "title": "Multi asset h5ad record",
                    "sample_id": "sample-a",
                    "organism": "human",
                    "tissue": "blood",
                    "assay": "single_cell_rna_seq",
                    "modalities": "transcriptomics",
                    "asset_id": "small-file",
                    "asset_format": "h5ad",
                    "asset_source_url": "https://example.org/small.h5ad",
                    "checksum": "b" * 32,
                    "checksum_algorithm": "md5",
                    "bytes": "1000",
                    "license": "CC-BY-4.0",
                    "redistributable": "true",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    "release_policy_override": "materialize",
                },
            ]
            with policy_manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)

            watch = watch_curated_assets_offline(root / "watch", manifest_paths=[policy_manifest])
            source_catalog = root / "sources.json"
            layered_catalog_to_source_catalog(watch.layered_catalog_path, source_catalog)

            layered = json.loads(watch.layered_catalog_path.read_text(encoding="utf-8"))
            self.assertEqual(layered["datasets"][0]["release_policy_override"], "materialize")
            projected = json.loads(source_catalog.read_text(encoding="utf-8"))
            source = projected["sources"][0]
            self.assertEqual(source["release_policy_override"], "materialize")
            self.assertEqual(source["source_url"], "https://example.org/small.h5ad")
            self.assertEqual(source["bytes"], 1000)

    def test_apply_triage_policy_deduplicates_overlapping_search_hits(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest_a = root / "search_a.tsv"
            manifest_b = root / "search_b.tsv"
            policy_manifest = root / "policy.tsv"
            fields = [
                "collection_id",
                "collection_title",
                "provider",
                "landing_page",
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "asset_format",
                "asset_source_url",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
            ]
            duplicate_row = {
                "collection_id": "zenodo_1",
                "collection_title": "Zenodo record 1",
                "provider": "Zenodo",
                "landing_page": "https://zenodo.org/records/1",
                "dataset_id": "zenodo_1",
                "title": "Duplicated h5ad search hit",
                "sample_id": "sample-a",
                "organism": "human",
                "tissue": "blood",
                "assay": "single_cell_rna_seq",
                "modalities": "transcriptomics",
                "asset_id": "same-file-h5ad",
                "asset_format": "h5ad",
                "asset_source_url": "https://example.org/same.h5ad",
                "checksum": "a" * 32,
                "checksum_algorithm": "md5",
                "bytes": "1000",
                "license": "CC-BY-4.0",
                "redistributable": "true",
                "license_url": "https://creativecommons.org/licenses/by/4.0/",
            }
            for manifest in (manifest_a, manifest_b):
                with manifest.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                    writer.writeheader()
                    writer.writerow(duplicate_row)

            triage = triage_curated_asset_manifests([manifest_a, manifest_b], max_recommended_bytes=5000)
            policy = apply_curated_asset_triage_policy(
                [manifest_a, manifest_b],
                triage,
                policy_manifest,
                materialize_top_n=1,
                materialize_tiers=["high"],
            )

            self.assertEqual(policy.row_count, 1)
            self.assertEqual(policy.materialize_row_count, 1)
            self.assertEqual(policy.recipe_only_row_count, 0)
            self.assertEqual(len(policy.selected_assets), 1)
            with policy_manifest.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["release_policy_override"], "materialize")
            self.assertEqual(rows[0]["asset_source_url"], "https://example.org/same.h5ad")

    def test_audit_curated_assets_manifest_checks_publication_evidence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "curated_assets.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "source_url",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "public-h5ad-1",
                        "title": "Public h5ad dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "public-h5ad-1",
                        "source_url": "https://data.example.com/public-h5ad-1.h5ad",
                        "checksum": "b" * 64,
                        "checksum_algorithm": "sha256",
                        "bytes": "2048",
                        "license": "CC-BY-4.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    }
                )

            report_path = root / "audit.json"
            result = audit_curated_asset_manifests([manifest], report_path=report_path)

            self.assertEqual(result.status, "ok")
            self.assertEqual(result.materializable_row_count, 1)
            self.assertEqual(result.error_count, 0)
            self.assertTrue(report_path.exists())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "ok")

    def test_audit_curated_assets_manifest_fails_missing_materialization_evidence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "bad_curated_assets.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "source_url",
                "license",
                "redistributable",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "bad-h5ad-1",
                        "title": "Bad h5ad dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "bad-h5ad-1",
                        "source_url": "https://example.org/bad-h5ad-1.h5ad",
                        "license": "CC-BY-4.0",
                        "redistributable": "false",
                    }
                )

            result = audit_curated_asset_manifests([manifest])

            self.assertEqual(result.status, "failed")
            codes = {error["code"] for error in result.errors}
            self.assertIn("missing_checksum", codes)
            self.assertIn("missing_checksum_algorithm", codes)
            self.assertIn("missing_bytes", codes)
            self.assertIn("not_redistributable", codes)
            self.assertIn("missing_license_evidence", codes)
            warning_codes = {warning["code"] for warning in result.warnings}
            self.assertIn("placeholder_values", warning_codes)

    def test_enrich_curated_assets_manifest_fills_local_file_integrity_fields(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "source.h5ad"
            source.write_bytes(b"tiny h5ad fixture bytes")
            manifest = root / "curated_assets.tsv"
            enriched = root / "curated_assets.enriched.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "local_path",
                "license",
                "redistributable",
                "license_url",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "public-h5ad-1",
                        "title": "Public h5ad dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "public-h5ad-1",
                        "local_path": str(source),
                        "license": "CC-BY-4.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    }
                )

            result = enrich_curated_asset_manifest(manifest, enriched)

            self.assertEqual(result.status, "ok")
            self.assertEqual(result.enriched_count, 1)
            with enriched.open("r", encoding="utf-8", newline="") as handle:
                row = next(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(row["checksum"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(row["checksum_algorithm"], "sha256")
            self.assertEqual(row["bytes"], str(source.stat().st_size))
            audit = audit_curated_asset_manifests([enriched])
            self.assertEqual(audit.status, "ok")

    def test_enrich_curated_assets_manifest_warns_without_local_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "curated_assets.tsv"
            enriched = root / "curated_assets.enriched.tsv"
            fields = ["dataset_id", "title", "sample_id", "organism", "tissue", "assay", "modalities"]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "recipe-only-1",
                        "title": "Recipe only dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                    }
                )

            result = enrich_curated_asset_manifest(manifest, enriched)

            self.assertEqual(result.status, "ok")
            self.assertEqual(result.enriched_count, 0)
            self.assertEqual(result.skipped_count, 1)
            self.assertEqual(result.warning_count, 1)
            self.assertTrue(enriched.exists())

    def test_enrich_curated_assets_manifest_downloads_source_url_to_staging(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "remote_source.h5ad"
            source.write_bytes(b"remote fixture bytes")
            manifest = root / "curated_assets.tsv"
            enriched = root / "curated_assets.enriched.tsv"
            download_dir = root / "downloads"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "source_url",
                "license",
                "redistributable",
                "license_url",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "public-h5ad-remote",
                        "title": "Public remote h5ad dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "public-h5ad-remote",
                        "source_url": source.as_uri(),
                        "license": "CC-BY-4.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    }
                )

            result = enrich_curated_asset_manifest(
                manifest,
                enriched,
                download_sources=True,
                download_dir=download_dir,
                max_download_bytes=source.stat().st_size + 1,
            )

            self.assertEqual(result.status, "ok")
            self.assertEqual(result.enriched_count, 1)
            with enriched.open("r", encoding="utf-8", newline="") as handle:
                row = next(csv.DictReader(handle, delimiter="\t"))
            self.assertTrue(Path(row["local_path"]).exists())
            self.assertTrue(Path(row["local_path"]).is_relative_to(download_dir))
            self.assertEqual(Path(row["local_path"]).read_bytes(), source.read_bytes())
            self.assertEqual(row["checksum"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(row["bytes"], str(source.stat().st_size))
            self.assertEqual(audit_curated_asset_manifests([enriched]).status, "ok")

    def test_enrich_curated_assets_manifest_respects_max_download_bytes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "too_large.h5ad"
            source.write_bytes(b"0123456789")
            manifest = root / "curated_assets.tsv"
            enriched = root / "curated_assets.enriched.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "source_url",
                "license",
                "redistributable",
                "license_url",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "public-h5ad-large",
                        "title": "Public large h5ad dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "public-h5ad-large",
                        "source_url": source.as_uri(),
                        "license": "CC-BY-4.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    }
                )

            result = enrich_curated_asset_manifest(
                manifest,
                enriched,
                download_sources=True,
                download_dir=root / "downloads",
                max_download_bytes=3,
            )

            self.assertEqual(result.status, "failed")
            self.assertEqual(result.enriched_count, 0)
            self.assertEqual(result.error_count, 1)
            self.assertEqual(result.errors[0]["code"], "source_download_failed")

    def test_run_curated_assets_monthly_release_blocks_on_preflight_failure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            manifest = root / "bad_curated_assets.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "source_url",
                "license",
                "redistributable",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "bad-h5ad-1",
                        "title": "Bad h5ad dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "bad-h5ad-1",
                        "source_url": "https://example.org/bad-h5ad-1.h5ad",
                        "license": "CC-BY-4.0",
                        "redistributable": "true",
                    }
                )

            result = run_curated_assets_monthly_release(
                root / "datasetops",
                month="2026-06",
                version="2026.06-bad-curated",
                manifest_paths=[manifest],
            )

            self.assertEqual(result.status, "failed")
            self.assertTrue((root / "datasetops" / "watchers" / "2026-06" / "curated_assets" / "preflight_audit.json").exists())
            self.assertFalse((root / "datasetops" / "releases" / "2026.06-bad-curated" / "collection.json").exists())

    def test_run_curated_assets_monthly_release_materializes_public_h5ad(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "curated_public.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_A", "gene_B"]),
            )
            adata.write_h5ad(source)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            byte_count = source.stat().st_size

            manifest = root / "curated_assets.tsv"
            fields = [
                "collection_id",
                "collection_title",
                "provider",
                "landing_page",
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "local_path",
                "checksum",
                "checksum_algorithm",
                "bytes",
                "license",
                "redistributable",
                "license_url",
                "publication_doi",
            ]
            with manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "collection_id": "curated_public_h5ad",
                        "collection_title": "Curated public h5ad",
                        "provider": "BioFrame fixtures",
                        "landing_page": "https://fixtures.local/curated-public-h5ad",
                        "dataset_id": "curated-public-h5ad-1",
                        "title": "Curated public h5ad fixture",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "curated-public-h5ad-1",
                        "local_path": str(source),
                        "checksum": digest,
                        "checksum_algorithm": "sha256",
                        "bytes": str(byte_count),
                        "license": "CC0-1.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                        "publication_doi": "10.1234/curated",
                    }
                )

            result = run_curated_assets_monthly_release(
                root / "datasetops",
                month="2026-06",
                version="2026.06-curated",
                manifest_paths=[manifest],
                min_materialized=1,
            )

            self.assertEqual(result.status, "released")
            release_dir = root / "datasetops" / "releases" / "2026.06-curated"
            self.assertTrue((release_dir / "collection.json").exists())
            self.assertTrue((release_dir / "audit_report.json").exists())
            preflight = root / "datasetops" / "watchers" / "2026-06" / "curated_assets" / "preflight_audit.json"
            self.assertTrue(preflight.exists())
            self.assertEqual(json.loads(preflight.read_text(encoding="utf-8"))["status"], "ok")

    def test_run_curated_assets_monthly_release_config_enriches_and_releases(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "config_public.h5ad"
            adata = ad.AnnData(
                X=sparse.csr_matrix(np.array([[1, 0], [0, 2]], dtype=np.float32)),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_A", "gene_B"]),
            )
            adata.write_h5ad(source)

            raw_manifest = root / "curated_assets.raw.tsv"
            htan_dir = root / "htan_exports"
            htan_dir.mkdir()
            htan_biospecimens = htan_dir / "htan_biospecimens.tsv"
            htan_fields = [
                "HTAN Biospecimen ID",
                "Atlas ID",
                "Atlas Name",
                "Participant ID",
                "Biospecimen Type",
                "Analyte Type",
                "Preservation Method",
                "Tumor Tissue Type",
            ]
            with htan_biospecimens.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=htan_fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "HTAN Biospecimen ID": "HTA3_1_1001",
                        "Atlas ID": "HTA3",
                        "Atlas Name": "HTAN BU",
                        "Participant ID": "HTA3_1",
                        "Biospecimen Type": "Tissue",
                        "Analyte Type": "RNA",
                        "Preservation Method": "FFPE",
                        "Tumor Tissue Type": "Primary",
                    }
                )
            fields = [
                "collection_id",
                "collection_title",
                "provider",
                "landing_page",
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "local_path",
                "license",
                "redistributable",
                "license_url",
            ]
            with raw_manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "collection_id": "config_public_h5ad",
                        "collection_title": "Config public h5ad",
                        "provider": "BioFrame fixtures",
                        "landing_page": "https://fixtures.local/config-public-h5ad",
                        "dataset_id": "config-public-h5ad-1",
                        "title": "Config public h5ad fixture",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "config-public-h5ad-1",
                        "local_path": str(source),
                        "license": "CC0-1.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                    }
                )
            config = root / "monthly_config.json"
            config.write_text(
                json.dumps(
                    {
                        "root": str(root / "datasetops"),
                        "month": "2026-06",
                        "version": "2026.06-config",
                        "work_dir": str(root / "run"),
                        "cellxgene_discover": {
                            "api_url": "https://api.example.org/collections",
                            "limit_collections": 1,
                            "limit_datasets": 1,
                        },
                        "htan_offline": [
                            {
                                "id": "HTAN BU",
                                "metadata_dir": [str(htan_dir)],
                                "atlas_id": "HTA3",
                                "atlas_name": "HTAN BU",
                                "watcher_output_dir": str(root / "run" / "htan"),
                            }
                        ],
                        "enrichment": {
                            "input": str(raw_manifest),
                            "output": str(root / "run" / "curated_assets.tsv"),
                        },
                        "triage": {
                            "enabled": True,
                            "report": str(root / "run" / "curated_asset_triage.json"),
                            "max_recommended_bytes": 5000000,
                            "apply_policy": True,
                            "policy_output": str(root / "run" / "curated_assets.policy.tsv"),
                            "materialize_top_n": 1,
                        },
                        "release": {
                            "min_materialized": 1,
                            "require_recipe": True,
                            "allow_review_reason": ["unknown_license"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            def fake_fetch(url: str):
                if url == "https://api.example.org/collections":
                    return [{"collection_id": "cellxgene-collection-1", "name": "Summary only"}]
                if url == "https://api.example.org/collections/cellxgene-collection-1":
                    return {
                        "collection_id": "cellxgene-collection-1",
                        "name": "Detailed CELLxGENE collection",
                        "datasets": [
                            {
                                "dataset_id": "cellxgene-dataset-1",
                                "title": "CELLxGENE recipe dataset",
                                "assets": [
                                    {
                                        "filetype": "H5AD",
                                        "filesize": 100,
                                        "url": "https://datasets.cellxgene.cziscience.com/cellxgene-dataset-1.h5ad",
                                    }
                                ],
                                "assay": [{"label": "10x 3' v3"}],
                                "organism": [{"label": "Homo sapiens"}],
                                "tissue": [{"label": "blood"}],
                                "disease": [{"label": "normal"}],
                                "cell_count": 10,
                                "donor_id": ["donor-a"],
                                "citation": "CELLxGENE recipe citation",
                            }
                        ],
                    }
                raise AssertionError(url)

            with mock.patch("bioframe.watchers.cellxgene._fetch_json", side_effect=fake_fetch):
                result = run_curated_assets_monthly_release_config(config)

            self.assertEqual(result.status, "released")
            self.assertTrue((root / "run" / "curated_assets.tsv").exists())
            self.assertTrue((root / "run" / "curated_assets.policy.tsv").exists())
            self.assertTrue((root / "run" / "cellxgene_discover.tsv").exists())
            self.assertTrue((root / "run" / "htan" / "layered_catalog.json").exists())
            self.assertTrue((root / "run" / "htan" / "htan_metadata_discovery.json").exists())
            self.assertTrue((root / "run" / "curated_asset_triage.json").exists())
            self.assertTrue((root / "run" / "monthly_release_config_run.json").exists())
            self.assertTrue((root / "run" / "monthly_run_summary.json").exists())
            self.assertTrue((root / "datasetops" / "logs" / "2026-06" / "monthly_run_summary.json").exists())
            run_report = json.loads((root / "run" / "monthly_release_config_run.json").read_text(encoding="utf-8"))
            self.assertFalse(_contains_key(run_report, "local_path"))
            self.assertTrue(_contains_key(run_report, "local_path_redacted"))
            release_dir = root / "datasetops" / "releases" / "2026.06-config"
            self.assertTrue((release_dir / "collection.json").exists())
            audit = json.loads((release_dir / "audit_report.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["summary"]["materialized_count"], 1)
            self.assertEqual(audit["summary"]["recipe_only_count"], 2)
            with (release_dir / "collections.tsv").open("r", encoding="utf-8", newline="") as handle:
                collection_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertIn("htan_hta3", {row["collection_id"] for row in collection_rows})
            with (release_dir / "samples.tsv").open("r", encoding="utf-8", newline="") as handle:
                sample_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertIn("HTA3_1_1001", {row["sample_id"] for row in sample_rows})
            self.assertEqual(result.details["generated_sources"]["cellxgene_discover"]["export"]["dataset_count"], 1)
            self.assertEqual(result.details["generated_sources"]["htan_offline"]["jobs"][0]["watcher"]["sample_count"], 1)
            self.assertIn(
                "metadata_discovery_path",
                result.details["generated_sources"]["htan_offline"]["jobs"][0]["watcher"],
            )
            self.assertEqual(result.details["triage"]["recommended_materialize_count"], 1)
            self.assertFalse(_contains_key(result.details["triage"], "local_path"))
            self.assertEqual(result.details["triage_policy"]["materialize_row_count"], 1)
            run_summary = json.loads((root / "run" / "monthly_run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(run_summary["schema_version"], "bioframe.monthly_run_summary.v1")
            self.assertEqual(run_summary["status"], "released")
            self.assertEqual(run_summary["sources"]["cellxgene_discover"]["export"]["dataset_count"], 1)
            self.assertEqual(run_summary["sources"]["htan_offline"]["total_sample_count"], 1)
            self.assertEqual(run_summary["triage"]["recommended_materialize_count"], 1)
            self.assertEqual(run_summary["triage_policy"]["materialize_row_count"], 1)
            self.assertEqual(run_summary["release"]["summary"]["materialized_count"], 1)
            self.assertEqual(run_summary["release"]["release_dir"], str(release_dir))
            self.assertEqual(run_summary["release"]["path"], str(release_dir))
            self.assertTrue(run_summary["release"]["audit_report_path"].endswith("audit_report.json"))
            self.assertIn("monthly_run_summary", result.details)
            self.assertIn("materialization_plan", result.details)
            self.assertTrue((root / "run" / "materialization_plan.json").exists())
            self.assertTrue((release_dir / "materialization_plan.json").exists())
            self.assertTrue((release_dir / "materialization_plan.md").exists())
            plan = json.loads((release_dir / "materialization_plan.json").read_text(encoding="utf-8"))
            self.assertEqual(plan["schema_version"], "bioframe.public_collection_materialization_plan.v1")
            self.assertEqual(plan["summary"]["planned_materialize_count"], 1)
            self.assertEqual(plan["summary"]["planned_recipe_only_count"], 0)
            self.assertEqual(plan["summary"]["local_ready_materialize_count"], 1)
            self.assertEqual(plan["summary"]["download_required_materialize_count"], 0)
            self.assertEqual(plan["summary"]["local_missing_materialize_count"], 0)
            self.assertEqual(plan["planned_materializations"][0]["dataset_id"], "config_public_h5ad_1")
            self.assertEqual(plan["planned_materializations"][0]["source_materialization_status"], "local_ready")
            self.assertTrue(plan["planned_materializations"][0]["has_local_source"])
            self.assertTrue(plan["planned_materializations"][0]["local_source_exists"])
            self.assertFalse(plan["planned_materializations"][0]["download_required"])
            self.assertEqual(run_summary["materialization_plan"]["release_json"], str(release_dir / "materialization_plan.json"))
            self.assertEqual(run_summary["materialization_plan"]["summary"]["local_ready_materialize_count"], 1)
            checksums = json.loads((release_dir / "checksums.json").read_text(encoding="utf-8"))
            checksum_paths = {item["path"] for item in checksums["files"]}
            self.assertIn("releases/2026.06-config/materialization_plan.json", checksum_paths)
            self.assertIn("releases/2026.06-config/materialization_plan.md", checksum_paths)
            bundle = json.loads((release_dir / "bundle_manifest.json").read_text(encoding="utf-8"))
            bundle_paths = {item["path"] for item in bundle["files"]}
            self.assertIn("releases/2026.06-config/materialization_plan.json", bundle_paths)
            self.assertIn("releases/2026.06-config/materialization_plan.md", bundle_paths)
            release_index = json.loads((root / "datasetops" / "releases" / "index.json").read_text(encoding="utf-8"))
            latest = json.loads((root / "datasetops" / "releases" / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                release_index["releases"][0]["materialization_plan"],
                "releases/2026.06-config/materialization_plan.json",
            )
            self.assertEqual(
                release_index["releases"][0]["materialization_plan_md"],
                "releases/2026.06-config/materialization_plan.md",
            )
            self.assertEqual(
                release_index["releases"][0]["materialization_plan_summary"]["planned_materialize_count"],
                1,
            )
            self.assertEqual(
                release_index["releases"][0]["materialization_plan_summary"]["local_ready_materialize_count"],
                1,
            )
            self.assertEqual(
                latest["latest"]["materialization_plan"],
                "releases/2026.06-config/materialization_plan.json",
            )

    def test_run_curated_assets_monthly_release_config_blocks_failed_enrichment(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            raw_manifest = root / "curated_assets.raw.tsv"
            fields = [
                "dataset_id",
                "title",
                "sample_id",
                "organism",
                "tissue",
                "assay",
                "modalities",
                "asset_id",
                "local_path",
                "license",
                "redistributable",
                "license_url",
            ]
            with raw_manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, delimiter="\t", fieldnames=fields)
                writer.writeheader()
                writer.writerow(
                    {
                        "dataset_id": "missing-local-path-1",
                        "title": "Missing local path dataset",
                        "sample_id": "sample-1",
                        "organism": "human",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                        "modalities": "transcriptomics",
                        "asset_id": "missing-local-path-1",
                        "local_path": str(root / "missing.h5ad"),
                        "license": "CC-BY-4.0",
                        "redistributable": "true",
                        "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    }
                )
            config = root / "monthly_config.json"
            config.write_text(
                json.dumps(
                    {
                        "root": str(root / "datasetops"),
                        "month": "2026-06",
                        "version": "2026.06-config-failed",
                        "work_dir": str(root / "run"),
                        "enrichment": {
                            "input": str(raw_manifest),
                            "output": str(root / "run" / "curated_assets.tsv"),
                        },
                        "release": {"min_materialized": 1},
                    }
                ),
                encoding="utf-8",
            )

            result = run_curated_assets_monthly_release_config(config)

            self.assertEqual(result.status, "failed")
            self.assertTrue((root / "run" / "monthly_release_config_run.json").exists())
            self.assertTrue((root / "run" / "monthly_run_summary.json").exists())
            self.assertTrue((root / "datasetops" / "logs" / "2026-06" / "monthly_run_summary.json").exists())
            self.assertFalse((root / "datasetops" / "releases" / "2026.06-config-failed" / "collection.json").exists())
            run_summary = json.loads((root / "run" / "monthly_run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(run_summary["status"], "failed")
            self.assertEqual(run_summary["enrichment"]["error_count"], 1)

    def test_run_curated_assets_monthly_release_config_with_cellxgene_discover_recipe_source(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            def fake_fetch(url: str):
                if url == "https://api.example.org/collections":
                    return [{"collection_id": "collection-1", "name": "Summary only"}]
                if url == "https://api.example.org/collections/collection-1":
                    return {
                        "collection_id": "collection-1",
                        "collection_url": "https://cellxgene.cziscience.com/collections/collection-1",
                        "name": "Detailed collection",
                        "doi": "10.1234/cellxgene",
                        "datasets": [
                            {
                                "dataset_id": "dataset-1",
                                "dataset_version_id": "dataset-version-1",
                                "title": "Dataset 1",
                                "assets": [
                                    {
                                        "filetype": "H5AD",
                                        "filesize": 100,
                                        "url": "https://datasets.cellxgene.cziscience.com/dataset-1.h5ad",
                                    }
                                ],
                                "assay": [{"label": "10x 3' v3"}],
                                "organism": [{"label": "Homo sapiens"}],
                                "tissue": [{"label": "blood"}],
                                "disease": [{"label": "normal"}],
                                "cell_count": 10,
                                "donor_id": ["donor-a"],
                                "citation": "Publication: https://doi.org/10.1234/cellxgene",
                            }
                        ],
                    }
                raise AssertionError(url)

            config = root / "monthly_config.json"
            config.write_text(
                json.dumps(
                    {
                        "root": str(root / "datasetops"),
                        "month": "2026-06",
                        "version": "2026.06-cellxgene",
                        "work_dir": str(root / "run"),
                        "cellxgene_discover": {
                            "api_url": "https://api.example.org/collections",
                            "limit_collections": 1,
                            "limit_datasets": 1,
                        },
                        "release": {
                            "require_recipe": True,
                            "allow_review_reason": ["unknown_license"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch("bioframe.watchers.cellxgene._fetch_json", side_effect=fake_fetch):
                result = run_curated_assets_monthly_release_config(config)

            self.assertEqual(result.status, "released")
            self.assertTrue((root / "run" / "cellxgene_discover.tsv").exists())
            self.assertTrue((root / "run" / "cellxgene" / "layered_catalog.json").exists())
            release_dir = root / "datasetops" / "releases" / "2026.06-cellxgene"
            self.assertTrue((release_dir / "collection.json").exists())
            collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(collection["summary"]["by_release_policy"]["recipe_only"], 1)
            self.assertEqual(collection["datasets"][0]["release_policy"], "recipe_only")
            self.assertEqual(result.details["generated_sources"]["cellxgene_discover"]["export"]["dataset_count"], 1)

    def test_run_curated_assets_monthly_release_config_with_geo_series_recipe_source(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            soft_text = "\n".join(
                [
                    "^SERIES = GSE123456",
                    "!Series_title = Spatial transcriptomics of human breast cancer using Visium",
                    "!Series_summary = 10x Visium spatial transcriptomics dataset.",
                    "!Series_pubmed_id = 12345",
                    "^SAMPLE = GSM1001",
                    "!Sample_geo_accession = GSM1001",
                    "!Sample_title = tumor section 1",
                    "!Sample_organism_ch1 = Homo sapiens",
                    "!Sample_source_name_ch1 = breast tumor",
                    "!Sample_characteristics_ch1 = tissue: breast tumor",
                    "!Sample_supplementary_file = ftp://ftp.ncbi.nlm.nih.gov/geo/samples/GSM1nnn/GSM1001/suppl/GSM1001_filtered_feature_bc_matrix.h5",
                ]
            )
            config = root / "monthly_config.json"
            config.write_text(
                json.dumps(
                    {
                        "root": str(root / "datasetops"),
                        "month": "2026-06",
                        "version": "2026.06-geo",
                        "work_dir": str(root / "run"),
                        "geo_series": {
                            "accession": ["GSE123456"],
                            "geo_text_url_template": "https://geo.example.org/{accession}.txt",
                        },
                        "release": {
                            "require_recipe": True,
                            "allow_review_reason": ["unknown_license"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch("bioframe.watchers.geo._fetch_text", return_value=soft_text):
                result = run_curated_assets_monthly_release_config(config)

            self.assertEqual(result.status, "released")
            self.assertTrue((root / "run" / "geo_series.tsv").exists())
            self.assertTrue((root / "run" / "geo" / "layered_catalog.json").exists())
            release_dir = root / "datasetops" / "releases" / "2026.06-geo"
            collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(collection["summary"]["by_release_policy"]["recipe_only"], 1)
            self.assertEqual(collection["datasets"][0]["dataset_id"], "gse123456")
            self.assertEqual(collection["datasets"][0]["release_policy"], "recipe_only")
            self.assertEqual(result.details["generated_sources"]["geo_series"]["export"]["series_count"], 1)
            run_summary = json.loads((root / "run" / "monthly_run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(run_summary["sources"]["geo_series"]["export"]["series_count"], 1)
            self.assertEqual(run_summary["sources"]["geo_series"]["watcher"]["sample_count"], 1)

    def test_run_curated_assets_monthly_release_config_with_geo_search_recipe_source(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            soft_text = "\n".join(
                [
                    "^SERIES = GSE654321",
                    "!Series_title = Single-cell multiome profiling of human tumor",
                    "!Series_summary = single-cell multiome transcriptomics and chromatin accessibility.",
                    "^SAMPLE = GSM2001",
                    "!Sample_geo_accession = GSM2001",
                    "!Sample_title = tumor sample",
                    "!Sample_organism_ch1 = Homo sapiens",
                    "!Sample_source_name_ch1 = tumor",
                    "!Sample_supplementary_file = ftp://ftp.ncbi.nlm.nih.gov/geo/samples/GSM2nnn/GSM2001/suppl/GSM2001_counts.h5ad",
                ]
            )
            config = root / "monthly_config.json"
            config.write_text(
                json.dumps(
                    {
                        "root": str(root / "datasetops"),
                        "month": "2026-06",
                        "version": "2026.06-geo-search",
                        "work_dir": str(root / "run"),
                        "geo_search": [
                            {
                                "query": "single-cell multiome",
                                "limit": 5,
                                "esearch_url": "https://eutils.example/esearch",
                                "esummary_url": "https://eutils.example/esummary",
                                "geo_text_url_template": "https://geo.example.org/{accession}.txt",
                            }
                        ],
                        "release": {
                            "require_recipe": True,
                            "allow_review_reason": ["unknown_license"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            def fake_fetch_json(url: str):
                if "esearch" in url:
                    return {"esearchresult": {"idlist": ["10"]}}
                return {"result": {"10": {"accession": "GSE654321", "title": "Single-cell multiome tumor"}}}

            with mock.patch("bioframe.watchers.geo._fetch_json", side_effect=fake_fetch_json):
                with mock.patch("bioframe.watchers.geo._fetch_text", return_value=soft_text):
                    result = run_curated_assets_monthly_release_config(config)

            self.assertEqual(result.status, "released")
            self.assertTrue((root / "run" / "geo_search.tsv").exists())
            self.assertTrue((root / "run" / "geo_search_series.tsv").exists())
            self.assertTrue((root / "run" / "geo_search" / "layered_catalog.json").exists())
            release_dir = root / "datasetops" / "releases" / "2026.06-geo-search"
            collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(collection["datasets"][0]["dataset_id"], "gse654321")
            self.assertEqual(collection["datasets"][0]["release_policy"], "recipe_only")
            with (release_dir / "datasets.tsv").open("r", encoding="utf-8", newline="") as handle:
                dataset_rows = list(csv.DictReader(handle, delimiter="\t"))
            self.assertEqual(dataset_rows[0]["omics_domain"], "single_cell_omics")
            run_summary = json.loads((root / "run" / "monthly_run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(run_summary["sources"]["geo_search"]["job_count"], 1)
            self.assertEqual(run_summary["sources"]["geo_search"]["jobs"][0]["search"]["series_count"], 1)
            self.assertEqual(run_summary["sources"]["geo_search"]["jobs"][0]["watcher"]["sample_count"], 1)

    def test_run_curated_assets_monthly_release_config_with_zenodo_record_source(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            record = {
                "id": 12345,
                "links": {"html": "https://zenodo.org/records/12345"},
                "metadata": {
                    "title": "Small public metadata file",
                    "doi": "10.5281/zenodo.12345",
                    "keywords": ["single-cell", "metadata"],
                    "license": {
                        "id": "cc-by-4.0",
                        "links": {"self": "https://creativecommons.org/licenses/by/4.0/"},
                    },
                    "custom": {
                        "organism": "Homo sapiens",
                        "tissue": "blood",
                        "assay": "single_cell_rna_seq",
                    },
                },
                "files": [
                    {
                        "key": "small_public.txt",
                        "size": 123,
                        "checksum": "md5:0123456789abcdef0123456789abcdef",
                        "links": {"self": "file:///tmp/small_public.txt"},
                    }
                ],
            }
            config = root / "monthly_config.json"
            config.write_text(
                json.dumps(
                    {
                        "root": str(root / "datasetops"),
                        "month": "2026-06",
                        "version": "2026.06-zenodo",
                        "work_dir": str(root / "run"),
                        "zenodo_records": {
                            "api_url_template": "https://api.example.org/records/{record_id}",
                            "record_id": ["12345"],
                            "include_file_pattern": [r"\.txt$"],
                        },
                        "release": {
                            "require_recipe": True,
                            "max_download_bytes": 0,
                        },
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch("bioframe.watchers.zenodo._fetch_json", return_value=record):
                result = run_curated_assets_monthly_release_config(config)

            self.assertEqual(result.status, "released")
            self.assertTrue((root / "run" / "zenodo_records.tsv").exists())
            release_dir = root / "datasetops" / "releases" / "2026.06-zenodo"
            self.assertTrue((release_dir / "collection.json").exists())
            collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(collection["summary"]["by_release_policy"]["recipe_only"], 1)
            self.assertEqual(result.details["generated_sources"]["zenodo_records"]["export"]["asset_count"], 1)

    def test_run_curated_assets_monthly_release_config_with_multiple_zenodo_search_sources(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            payloads = {
                "single-cell": {
                    "hits": {
                        "hits": [
                            {
                                "id": 12345,
                                "links": {"html": "https://zenodo.org/records/12345"},
                                "metadata": {
                                    "title": "Small public metadata file",
                                    "doi": "10.5281/zenodo.12345",
                                    "keywords": ["single-cell", "metadata"],
                                    "license": {
                                        "id": "cc-by-4.0",
                                        "links": {"self": "https://creativecommons.org/licenses/by/4.0/"},
                                    },
                                    "custom": {
                                        "organism": "Homo sapiens",
                                        "tissue": "blood",
                                        "assay": "single_cell_rna_seq",
                                    },
                                },
                                "files": [
                                    {
                                        "key": "single_cell_public.txt",
                                        "size": 123,
                                        "checksum": "md5:0123456789abcdef0123456789abcdef",
                                        "links": {"self": "file:///tmp/single_cell_public.txt"},
                                    }
                                ],
                            }
                        ]
                    }
                },
                "spatial": {
                    "hits": {
                        "hits": [
                        {
                            "id": 67890,
                            "links": {"html": "https://zenodo.org/records/67890"},
                            "metadata": {
                                "title": "Small public spatial metadata file",
                                "doi": "10.5281/zenodo.67890",
                                "keywords": ["spatial", "metadata"],
                                "license": {
                                    "id": "cc0-1.0",
                                    "links": {"self": "https://creativecommons.org/publicdomain/zero/1.0/"},
                                },
                                "custom": {
                                    "organism": "Homo sapiens",
                                    "tissue": "lung",
                                    "assay": "spatial_transcriptomics",
                                },
                            },
                            "files": [
                                {
                                    "key": "spatial_public.txt",
                                    "size": 456,
                                    "checksum": "md5:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                                    "links": {"self": "file:///tmp/spatial_public.txt"},
                                }
                            ],
                        }
                        ]
                    }
                },
            }
            config = root / "monthly_config.json"
            config.write_text(
                json.dumps(
                    {
                        "root": str(root / "datasetops"),
                        "month": "2026-06",
                        "version": "2026.06-zenodo-search",
                        "work_dir": str(root / "run"),
                        "zenodo_search": [
                            {
                                "search_url": "https://api.example.org/records",
                                "query": "single-cell metadata",
                                "size": 5,
                                "include_file_pattern": [r"\.txt$"],
                            },
                            {
                                "search_url": "https://api.example.org/records",
                                "query": "spatial metadata",
                                "size": 5,
                                "include_file_pattern": [r"\.txt$"],
                            },
                        ],
                        "release": {
                            "require_recipe": True,
                            "max_download_bytes": 0,
                        },
                    }
                ),
                encoding="utf-8",
            )

            def fake_fetch(url: str):
                if "single-cell+metadata" in url:
                    return payloads["single-cell"]
                if "spatial+metadata" in url:
                    return payloads["spatial"]
                raise AssertionError(url)

            with mock.patch("bioframe.watchers.zenodo._fetch_json", side_effect=fake_fetch):
                result = run_curated_assets_monthly_release_config(config)

            self.assertEqual(result.status, "released")
            self.assertTrue((root / "run" / "zenodo_search_001.tsv").exists())
            self.assertTrue((root / "run" / "zenodo_search_002.tsv").exists())
            release_dir = root / "datasetops" / "releases" / "2026.06-zenodo-search"
            collection = json.loads((release_dir / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(collection["summary"]["by_release_policy"]["recipe_only"], 2)
            self.assertEqual(len(result.details["generated_sources"]["zenodo_search"]["jobs"]), 2)
            run_summary = json.loads((root / "run" / "monthly_run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(run_summary["sources"]["zenodo_search"]["total_candidate_file_count"], 2)
            self.assertEqual(run_summary["sources"]["zenodo_search"]["total_skipped_file_count"], 0)
            self.assertEqual(run_summary["sources"]["zenodo_search"]["jobs"][0]["candidate_file_count"], 1)

def _contains_key(value, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_contains_key(item, key) for item in value.values())
    if isinstance(value, list):
        return any(_contains_key(item, key) for item in value)
    return False


if __name__ == "__main__":
    unittest.main()
