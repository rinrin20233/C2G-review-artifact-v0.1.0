import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = REPO_ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load script: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BafEvalReportTest(unittest.TestCase):
    def test_eval_report_summarizes_metrics_ablations_and_case_studies(self):
        module = _load_script("build_baf_eval_report.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = root / "datasetops" / "releases" / "2026.07-seed"
            registry = root / "public_registry"
            archives = root / "archives"
            handoff = root / "public_handoff"
            release.mkdir(parents=True)
            registry.mkdir()
            archives.mkdir()
            handoff.mkdir()

            datasets = [
                {
                    "dataset_id": "spatial_seed",
                    "title": "Spatial seed",
                    "omics_domain": "spatial_omics",
                    "release_policy": "materialize",
                    "license": "CC-BY-4.0",
                    "redistributable": True,
                    "source_url": "https://zenodo.org/records/1/files/spatial.h5ad",
                    "source_sha256": "a" * 64,
                    "release_manifest": "data/spatial_seed/manifest.json",
                },
                {
                    "dataset_id": "single_seed",
                    "title": "Single-cell seed",
                    "omics_domain": "single_cell_omics",
                    "release_policy": "materialize",
                    "license": "BSD-3-Clause",
                    "redistributable": True,
                    "source_url": "https://cellxgene.example/single.h5ad",
                    "source_sha256": "b" * 64,
                    "release_manifest": "data/single_seed/manifest.json",
                },
                {
                    "dataset_id": "geo_recipe",
                    "title": "GEO recipe",
                    "omics_domain": "single_cell_omics",
                    "release_policy": "recipe_only",
                    "license": "unknown",
                    "redistributable": False,
                    "source_url": "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE1",
                },
            ]
            assets = [
                {
                    "asset_id": "spatial_h5ad",
                    "dataset_id": "spatial_seed",
                    "sample_id": "spatial_sample",
                    "checksum": "a" * 64,
                    "release_policy": "materialize",
                },
                {
                    "asset_id": "single_h5ad",
                    "dataset_id": "single_seed",
                    "sample_id": "single_sample",
                    "checksum": "b" * 64,
                    "release_policy": "materialize",
                },
                {
                    "asset_id": "geo_h5ad",
                    "dataset_id": "geo_recipe",
                    "sample_id": "geo_sample",
                    "release_policy": "recipe_only",
                },
            ]
            redistribution = [
                {
                    "dataset_id": "spatial_seed",
                    "redistributable": True,
                    "has_license_evidence": True,
                    "redistribution_status": "redistributed_in_release",
                },
                {
                    "dataset_id": "single_seed",
                    "redistributable": True,
                    "has_license_evidence": True,
                    "redistribution_status": "redistributed_in_release",
                },
                {
                    "dataset_id": "geo_recipe",
                    "redistributable": False,
                    "has_license_evidence": False,
                    "redistribution_status": "not_redistributed_recipe_only",
                },
            ]
            _write_jsonl(release / "datasets.jsonl", datasets)
            _write_jsonl(release / "samples.jsonl", [{"sample_id": "spatial_sample"}, {"sample_id": "single_sample"}])
            _write_jsonl(release / "assets.jsonl", assets)
            _write_jsonl(release / "redistribution_evidence.jsonl", redistribution)
            _write_json(release / "release_summary.json", {"collection_version": "2026.07-seed"})
            _write_json(release / "materialization_plan.json", {"summary": {"candidate_count": 4, "blocked_count": 1}})
            _write_json(
                release / "public_collection_source_coverage.json",
                {
                    "status": "ok",
                    "summary": {
                        "source_count": 3,
                        "single_cell_sources": 2,
                        "spatial_sources": 1,
                        "materialized_sources": 2,
                        "recipe_only_sources": 1,
                    },
                },
            )
            _write_json(release / "public_collection_scale_summary.json", {"status": "small_seed"})
            _write_json(release / "publication_review_packet.json", {"status": "ready_for_curator_review"})
            _write_json(
                release / "publication_acceptance_checklist.json",
                {
                    "manual_items": [
                        {"id": "curator_license_review", "timing": "required"},
                        {"id": "external_publication_approval", "timing": "required_later"},
                    ]
                },
            )
            _write_json(release / "public_collection_scope_verification.json", {"status": "ok", "warnings": []})
            _write_json(
                release / "public_collection_data_body_manifest.json",
                {
                    "status": "ok",
                    "summary": {"payload_file_count": 2, "payload_sha256_count": 2},
                    "data_body": [
                        {"dataset_id": "spatial_seed", "payload_file_count": 1, "payload_sha256_count": 1},
                        {"dataset_id": "single_seed", "payload_file_count": 1, "payload_sha256_count": 1},
                    ],
                },
            )
            _write_json(release / "bundle_verification.json", {"status": "ok"})
            _write_json(registry / "2026.07-seed.release_delta.json", {"summary": {"added_datasets": 3}})
            _write_json(registry / "public_collection_public_registry_verification.json", {"status": "ok"})
            _write_json(archives / "2026.07-seed.publication_archive_verification.json", {"status": "ok"})
            _write_json(archives / "2026.07-seed.public_archive_verification.json", {"status": "ok"})
            _write_json(archives / "2026.07-seed.deposition_metadata.json", {"metadata_file": "deposition.json"})
            _write_json(handoff / "2026.07-seed.release_completion.json", {"status": "ready_for_publication"})

            report = module.build_eval_report(
                release,
                run_root=root,
                public_registry_dir=registry,
                archives_dir=archives,
            )
            markdown = module.render_markdown(report)

            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["project_name"], "BioFrame Atlas Foundry")
            self.assertEqual(report["metrics"]["candidate_count"], 4)
            self.assertEqual(report["metrics"]["license_gate_passed_count"], 2)
            self.assertEqual(report["metrics"]["blocked_count"], 1)
            self.assertEqual(report["metrics"]["checksum_coverage"]["asset_checksum_ratio"], 0.666667)
            self.assertEqual(report["metrics"]["checksum_coverage"]["payload_checksum_ratio"], 1.0)
            self.assertEqual(report["metrics"]["source_coverage"]["source_count"], 3)
            self.assertEqual(report["metrics"]["manual_review_burden"]["required_manual_item_count"], 1)
            self.assertEqual(report["ablations"]["no_license_gate"]["status"], "observed_blocking_needed")
            self.assertEqual(report["ablations"]["no_recipe_only_policy"]["status"], "coverage_loss")
            self.assertEqual(report["case_studies"]["spatial_release"]["dataset_id"], "spatial_seed")
            self.assertEqual(report["case_studies"]["single_cell_release"]["dataset_id"], "single_seed")
            self.assertIn("BAF-Eval-1", markdown)
            self.assertIn("| Candidates | 4 |", markdown)


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
