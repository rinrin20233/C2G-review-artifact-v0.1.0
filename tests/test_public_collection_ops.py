import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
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


class PublicCollectionOpsTest(unittest.TestCase):
    def test_strategy_renders_monthly_config_with_runtime_limits(self):
        module = _load_script("write_public_collection_monthly_config.py")
        strategy = {
            "license_policy": {
                "require_redistributable_for_materialization": True,
                "require_complete_asset_metadata": True,
                "allow_review_reason": ["unknown_license"],
            },
            "schema_version": "bioframe.public_collection_source_strategy.v1",
            "source_policy": {"include_domains": ["single_cell_omics", "spatial_omics"]},
            "cellxgene_discover": {"license": "unknown", "redistributable": False},
            "geo_series": {"accession": ["GSE1"]},
            "htan_offline": [
                {
                    "id": "HTAN BU",
                    "enabled": True,
                    "biospecimens": "/tmp/htan_biospecimens.tsv",
                    "atlas_id": "HTA3",
                    "atlas_name": "HTAN BU",
                }
            ],
            "zenodo_search": [
                {
                    "id": "Spatial Query",
                    "query": "h5ad spatial transcriptomics",
                    "size": 7,
                    "include_file_pattern": [r"\.h5ad$"],
                }
            ],
            "triage": {"materialize_tier": ["high"], "top_n": 20},
            "release": {
                "reviewer": "monthly-test",
                "require_recipe": True,
                "min_single_cell_records": 2,
                "min_spatial_records": 3,
            },
        }

        config = module.render_config(
            strategy,
            root="/tmp/run/datasetops",
            month="2026-06",
            version="2026.06-test",
            work_dir=Path("/tmp/run/work"),
            materialize_top_n=2,
            max_download_bytes=123,
            cellxgene_limit_collections=3,
            cellxgene_limit_datasets=4,
        )

        self.assertEqual(config["month"], "2026-06")
        self.assertEqual(config["cellxgene_discover"]["limit_collections"], 3)
        self.assertEqual(config["geo_series"]["accession"], ["GSE1"])
        self.assertEqual(config["htan_offline"][0]["biospecimens"], "/tmp/htan_biospecimens.tsv")
        self.assertEqual(config["htan_offline"][0]["watcher_output_dir"], "/tmp/run/work/htan_htan_bu")
        self.assertEqual(config["zenodo_search"][0]["manifest_output"], "/tmp/run/work/zenodo_search_spatial_query.tsv")
        self.assertTrue(config["zenodo_search"][0]["require_redistributable"])
        self.assertEqual(config["triage"]["materialize_top_n"], 2)
        self.assertEqual(config["triage"]["max_recommended_bytes"], 123)
        self.assertEqual(config["release"]["max_download_bytes"], 123)
        self.assertEqual(config["release"]["min_single_cell_records"], 2)
        self.assertEqual(config["release"]["min_spatial_records"], 3)

    def test_source_strategy_validation_reports_actionable_errors(self):
        module = _load_script("write_public_collection_monthly_config.py")
        valid = {
            "schema_version": "bioframe.public_collection_source_strategy.v1",
            "source_policy": {"include_domains": ["single_cell_omics", "spatial_omics"]},
            "license_policy": {
                "require_redistributable_for_materialization": True,
                "require_complete_asset_metadata": True,
            },
            "geo_series": {"accession": ["GSE1"]},
            "htan_offline": [{"enabled": False}],
            "zenodo_search": [{"id": "single", "query": "h5ad single-cell", "size": 1}],
            "release": {"require_recipe": True, "min_single_cell_records": 1, "min_spatial_records": 1},
        }

        module.validate_strategy(valid)

        invalid = dict(valid)
        invalid["schema_version"] = "wrong"
        invalid["geo_series"] = {"accession": []}
        invalid["htan_offline"] = [{"enabled": True}]
        invalid["release"] = {"require_recipe": True, "min_single_cell_records": 0, "min_spatial_records": 0}
        invalid["zenodo_search"] = [
            {"id": "dup", "query": "h5ad", "size": 1},
            {"id": "dup", "query": "", "size": 0},
        ]
        with self.assertRaisesRegex(
            ValueError,
            "schema_version.*geo_series.accession.*htan_offline.*duplicate id.*min_single_cell_records",
        ):
            module.validate_strategy(invalid)

    def test_static_public_collection_config_matches_strategy_renderer(self):
        module = _load_script("write_public_collection_monthly_config.py")
        strategy_path = REPO_ROOT / "examples" / "seed_manifests" / "public_collection_source_strategy.v1.json"
        static_config_path = REPO_ROOT / "examples" / "seed_manifests" / "public_collection_2026_06.config.json"
        strategy = json.loads(strategy_path.read_text(encoding="utf-8"))
        expected = module.render_config(
            strategy,
            root="/tmp/bioframe_public_collection_2026_06/datasetops",
            month="2026-06",
            version="2026.06-public-collection",
            work_dir=Path("/tmp/bioframe_public_collection_2026_06/run"),
            materialize_top_n=3,
            max_download_bytes=100000000,
            cellxgene_limit_collections=3,
            cellxgene_limit_datasets=25,
        )
        static_config = json.loads(static_config_path.read_text(encoding="utf-8"))

        self.assertEqual(static_config, expected)
        self.assertTrue(static_config["triage"]["apply_policy"])
        self.assertEqual(static_config["htan_offline"][0]["enabled"], False)
        self.assertEqual(static_config["release"]["min_spatial_records"], 1)

    def test_scope_verifier_reports_collection_composition_and_data_body_gate(self):
        module = _load_script("verify_public_collection_scope.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            release = Path(tmpdir) / "datasetops" / "releases" / "2026.06-public"
            release.mkdir(parents=True)
            datasets = [
                {
                    "dataset_id": "single_materialized",
                    "title": "Single-cell materialized",
                    "omics_domain": "single_cell_omics",
                    "release_policy": "materialize",
                    "license": "CC-BY-4.0",
                    "redistributable": True,
                    "source_format": "h5ad",
                },
                {
                    "dataset_id": "spatial_recipe",
                    "title": "Spatial recipe",
                    "omics_domain": "spatial_omics",
                    "release_policy": "recipe_only",
                    "license": "unknown",
                    "redistributable": False,
                    "source_url": "https://example.org/spatial.h5ad",
                    "has_spatial_coordinates": True,
                },
            ]
            assets = [
                {"asset_id": "single_h5ad", "dataset_id": "single_materialized", "release_policy": "materialize"},
                {"asset_id": "spatial_h5ad", "dataset_id": "spatial_recipe", "release_policy": "recipe_only"},
            ]
            access = [
                {
                    "dataset_id": "single_materialized",
                    "release_policy": "materialize",
                    "access_mode": "packaged_canonical",
                    "release_manifest": "data/single_materialized/manifest.json",
                    "release_canonical_dir": "data/single_materialized",
                    "primary_access": "data/single_materialized/manifest.json",
                },
                {
                    "dataset_id": "spatial_recipe",
                    "release_policy": "recipe_only",
                    "access_mode": "external_recipe",
                    "source_url": "https://example.org/spatial.h5ad",
                    "primary_access": "https://example.org/spatial.h5ad",
                },
            ]
            evidence = [
                {
                    "dataset_id": "single_materialized",
                    "release_policy": "materialize",
                    "redistribution_status": "redistributed_in_release",
                    "has_license_evidence": True,
                    "packaged_source_sha256": "a" * 64,
                    "packaged_source_bytes": 123,
                },
                {
                    "dataset_id": "spatial_recipe",
                    "release_policy": "recipe_only",
                    "redistribution_status": "not_redistributed_recipe_only",
                },
            ]
            _write_jsonl(release / "datasets.jsonl", datasets)
            _write_jsonl(release / "assets.jsonl", assets)
            _write_jsonl(release / "data_access_manifest.jsonl", access)
            _write_jsonl(release / "redistribution_evidence.jsonl", evidence)
            (release / "release_summary.json").write_text(
                json.dumps({"counts": {"datasets": 2, "materialized": 1, "recipe_only": 1}}),
                encoding="utf-8",
            )

            report = module.verify_scope(release)

            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["counts"]["single_cell_omics"], 1)
            self.assertEqual(report["counts"]["spatial_omics"], 1)
            self.assertTrue(report["gates"]["has_materialized_data"])
            self.assertTrue(report["gates"]["has_recipe_only_records"])
            self.assertIn("Public Collection Scope", module.render_markdown(report))

            failed = module.verify_scope(release, min_spatial_materialized=1)
            self.assertEqual(failed["status"], "failed")
            self.assertIn("spatial materialized dataset count 0", "\n".join(failed["errors"]))

    def test_data_body_manifest_audits_materialized_payloads(self):
        module = _load_script("build_public_collection_data_body_manifest.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            release = Path(tmpdir) / "datasetops" / "releases" / "2026.06-public"
            release.mkdir(parents=True)
            _write_jsonl(
                release / "datasets.jsonl",
                [
                    {
                        "dataset_id": "single_materialized",
                        "title": "Single-cell materialized",
                        "omics_domain": "single_cell_omics",
                        "modalities": ["transcriptomics"],
                        "release_policy": "materialize",
                        "license": "CC-BY-4.0",
                        "redistributable": True,
                        "release_manifest": "releases/2026.06-public/data/single_materialized/canonical/manifest.json",
                        "release_canonical_dir": "releases/2026.06-public/data/single_materialized/canonical",
                        "source_url": "https://example.org/single.h5ad",
                        "source_sha256": "a" * 64,
                        "source_format": "h5ad",
                    },
                    {
                        "dataset_id": "spatial_recipe",
                        "title": "Spatial recipe",
                        "omics_domain": "spatial_omics",
                        "release_policy": "recipe_only",
                        "source_url": "https://example.org/spatial.h5ad",
                    },
                ],
            )
            _write_jsonl(
                release / "assets.jsonl",
                [{"asset_id": "single_h5ad", "dataset_id": "single_materialized", "release_policy": "materialize"}],
            )
            _write_jsonl(
                release / "data_access_manifest.jsonl",
                [
                    {
                        "dataset_id": "single_materialized",
                        "release_policy": "materialize",
                        "access_mode": "packaged_canonical",
                        "primary_access": "releases/2026.06-public/data/single_materialized/canonical/manifest.json",
                        "release_manifest": "releases/2026.06-public/data/single_materialized/canonical/manifest.json",
                        "release_canonical_dir": "releases/2026.06-public/data/single_materialized/canonical",
                    },
                    {
                        "dataset_id": "spatial_recipe",
                        "release_policy": "recipe_only",
                        "access_mode": "external_recipe",
                        "primary_access": "https://example.org/spatial.h5ad",
                    },
                ],
            )
            _write_jsonl(
                release / "redistribution_evidence.jsonl",
                [
                    {
                        "dataset_id": "single_materialized",
                        "release_policy": "materialize",
                        "redistribution_status": "redistributed_in_release",
                        "redistributable": True,
                        "has_license_evidence": True,
                        "license": "CC-BY-4.0",
                        "license_evidence": {"terms_url": "https://example.org/license"},
                        "packaged_source_sha256": "b" * 64,
                        "packaged_source_bytes": 456,
                        "source_provider": "Example",
                    }
                ],
            )
            bundle_files = [
                {
                    "path": "releases/2026.06-public/data/single_materialized/canonical/manifest.json",
                    "bytes": 100,
                    "sha256": "c" * 64,
                },
                {
                    "path": "releases/2026.06-public/data/single_materialized/canonical/obs.parquet",
                    "bytes": 200,
                    "sha256": "d" * 64,
                },
            ]
            (release / "bundle_manifest.json").write_text(
                json.dumps({"files": bundle_files, "file_count": len(bundle_files)}),
                encoding="utf-8",
            )
            (release / "checksums.json").write_text(
                json.dumps({"algorithm": "sha256", "files": bundle_files}),
                encoding="utf-8",
            )
            (release / "release_summary.json").write_text(
                json.dumps({"counts": {"datasets": 2, "materialized": 1, "recipe_only": 1}}),
                encoding="utf-8",
            )

            report = module.build_data_body_manifest(release)

            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["summary"]["materialized_dataset_count"], 1)
            self.assertEqual(report["summary"]["payload_file_count"], 2)
            self.assertEqual(report["data_body"][0]["payload_bytes"], 300)
            self.assertTrue(report["gates"]["all_payloads_have_sha256"])
            self.assertIn("Public Collection Data Body Manifest", module.render_markdown(report))

            broken = json.loads((release / "bundle_manifest.json").read_text(encoding="utf-8"))
            broken["files"][1].pop("sha256")
            (release / "bundle_manifest.json").write_text(json.dumps(broken), encoding="utf-8")
            broken_checksums = json.loads((release / "checksums.json").read_text(encoding="utf-8"))
            broken_checksums["files"][1].pop("sha256")
            (release / "checksums.json").write_text(json.dumps(broken_checksums), encoding="utf-8")
            failed = module.build_data_body_manifest(release)
            self.assertEqual(failed["status"], "failed")
            self.assertFalse(failed["gates"]["all_payloads_have_sha256"])
            self.assertIn("missing sha256", "\n".join(failed["errors"]))

    def test_source_coverage_groups_release_records_by_provenance(self):
        module = _load_script("build_public_collection_source_coverage.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = root / "datasetops" / "releases" / "2026.06-public"
            release.mkdir(parents=True)
            _write_jsonl(
                release / "datasets.jsonl",
                [
                    {
                        "dataset_id": "cellxgene_a",
                        "title": "CELLxGENE recipe",
                        "omics_domain": "single_cell_omics",
                        "release_policy": "recipe_only",
                        "redistributable": False,
                        "source_landing_page": "https://cellxgene.cziscience.com/",
                        "source_url": "https://datasets.cellxgene.cziscience.com/a.h5ad",
                        "source_format": "h5ad",
                    },
                    {
                        "dataset_id": "zenodo_spatial",
                        "title": "Zenodo spatial",
                        "omics_domain": "spatial_omics",
                        "release_policy": "materialize",
                        "redistributable": True,
                        "source_landing_page": "https://zenodo.org/records/1",
                        "source_url": "https://zenodo.org/records/1/files/spatial.h5ad",
                        "source_format": "h5ad",
                    },
                ],
            )
            _write_jsonl(
                release / "assets.jsonl",
                [
                    {
                        "asset_id": "cellxgene_a_h5ad",
                        "dataset_id": "cellxgene_a",
                        "notes": "source_manifest=/tmp/run/cellxgene_discover.tsv; raw_asset=https://example.org/a.h5ad",
                    },
                    {
                        "asset_id": "zenodo_spatial_h5ad",
                        "dataset_id": "zenodo_spatial",
                        "notes": "source_manifest=/tmp/run/zenodo_search_spatial.tsv; raw_asset=https://zenodo.org/records/1/files/spatial.h5ad",
                    },
                ],
            )
            _write_jsonl(
                release / "redistribution_evidence.jsonl",
                [
                    {"dataset_id": "cellxgene_a", "source_provider": "CZ CELLxGENE", "release_policy": "recipe_only"},
                    {"dataset_id": "zenodo_spatial", "source_provider": "Zenodo", "release_policy": "materialize"},
                ],
            )
            strategy = root / "source_strategy.json"
            strategy.write_text(
                json.dumps(
                    {
                        "cellxgene_discover": {"enabled": True},
                        "geo_series": {"enabled": True},
                        "zenodo_search": [{"id": "spatial"}],
                    }
                ),
                encoding="utf-8",
            )
            monthly = root / "monthly_run_summary.json"
            monthly.write_text(
                json.dumps(
                    {
                        "sources": {
                            "zenodo_search": {
                                "total_hit_count": 4,
                                "total_candidate_file_count": 5,
                                "total_skipped_file_count": 3,
                                "total_dataset_count": 1,
                                "total_asset_count": 1,
                                "jobs": [
                                    {
                                        "skipped_by_reason": {
                                            "non_redistributable_license": 2,
                                            "incomplete_asset_metadata": 1,
                                        }
                                    }
                                ],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            report = module.build_source_coverage(release, source_strategy=strategy, monthly_summary=monthly)

            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["summary"]["source_count"], 2)
            self.assertEqual(report["discovery_summary"]["zenodo_search"]["candidate_file_count"], 5)
            self.assertEqual(report["discovery_summary"]["zenodo_search"]["skipped_file_count"], 3)
            self.assertEqual(report["discovery_summary"]["zenodo_search"]["skipped_by_reason"]["non_redistributable_license"], 2)
            by_family = {item["source_family"]: item for item in report["sources"]}
            self.assertEqual(by_family["cellxgene"]["single_cell_count"], 1)
            self.assertEqual(by_family["zenodo"]["materialized_count"], 1)
            self.assertTrue(any("geo" in warning for warning in report["warnings"]))
            markdown = module.render_markdown(report)
            self.assertIn("Public Collection Source Coverage", markdown)
            self.assertIn("Discovery Diagnostics", markdown)

    def test_monthly_runner_derives_current_month_defaults_without_args(self):
        fake_month = "2099-12"
        expected_root = Path(f"/tmp/bioframe_public_collection_{fake_month.replace('-', '_')}")
        shutil.rmtree(expected_root, ignore_errors=True)
        fake_python_code = r'''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

def write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")

def value(args, flag):
    return args[args.index(flag) + 1]

if sys.argv[1:] == ["-"]:
    sys.stdin.read()
    print(os.environ["FAKE_MONTH"])
    raise SystemExit(0)

args = sys.argv[1:]
log = Path(os.environ["FAKE_PYTHON_LOG"])
log.parent.mkdir(parents=True, exist_ok=True)
with log.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\n")

if args[:1] == ["scripts/write_public_collection_monthly_config.py"]:
    output = Path(value(args, "--output"))
    root = value(args, "--root")
    month = value(args, "--month")
    version = value(args, "--version")
    work_dir = Path(value(args, "--work-dir"))
    write_json(output, {"root": root, "month": month, "version": version})
    write_json(work_dir / "source_strategy.json", {"schema_version": "fake"})
    raise SystemExit(0)

if args[:2] == ["-m", "bioframe.cli"]:
    command = args[2]
    if command == "datasets-run-curated-assets-config":
        config = json.loads(Path(args[3]).read_text(encoding="utf-8"))
        root = Path(config["root"])
        version = config["version"]
        month = config["month"]
        release = root / "releases" / version
        logs = root / "logs" / month
        release.mkdir(parents=True, exist_ok=True)
        logs.mkdir(parents=True, exist_ok=True)
        write_json(release / "release_summary.json", {"status": "released"})
        write_json(logs / "monthly_release_run.json", {"status": "ok"})
        write_json(logs / "monthly_run_summary.json", {"status": "ok"})
        raise SystemExit(0)
    if command == "datasets-verify-release-bundle":
        root = Path(args[3])
        version = value(args, "--version")
        write_json(root / "releases" / version / "bundle_verification.json", {"status": "ok"})
        raise SystemExit(0)

if args[:1] == ["scripts/build_public_collection_source_coverage.py"]:
    release = Path(args[1])
    output = Path(value(args, "--output"))
    md = Path(value(args, "--output-md"))
    write_json(output, {"status": "ok", "summary": {"source_count": 1}, "sources": []})
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("source coverage\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/write_public_collection_review_packet.py"]:
    run_root = Path(args[1])
    version = value(args, "--version")
    release = run_root / "datasetops" / "releases" / version
    write_json(release / "publication_review_packet.json", {"status": "ready_for_curator_review"})
    (release / "publication_review_packet.md").write_text("ready\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/write_public_collection_acceptance_checklist.py"]:
    release = Path(args[1])
    write_json(release / "publication_acceptance_checklist.json", {"status": "ready_for_curator_acceptance"})
    (release / "publication_acceptance_checklist.md").write_text("ready\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/audit_public_collection_lifecycle.py"]:
    output = Path(value(args, "--output"))
    write_json(output, {"status": "ready_for_review"})
    raise SystemExit(0)

if args[:1] == ["scripts/verify_public_collection_publication.py"]:
    output = Path(value(args, "--output"))
    write_json(output, {"status": "ready_for_review"})
    raise SystemExit(0)

if args[:1] == ["scripts/write_public_collection_monthly_delta.py"]:
    output = Path(value(args, "--output-json"))
    md = Path(value(args, "--output-md"))
    release = Path(args[1])
    write_json(
        output,
        {
            "status": "first_release",
            "current_release": {"version": release.name, "path": str(release)},
            "summary": {"datasets_added": 0},
        },
    )
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("first release\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/build_public_collection_operations_dashboard.py"]:
    output = Path(value(args, "--output-json"))
    md = Path(value(args, "--output-md"))
    release = Path(value(args, "--release-dir"))
    write_json(
        output,
        {
            "status": "ok",
            "release_count": 1,
            "releases": [{"version": release.name, "status": "ready_for_review"}],
        },
    )
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("dashboard\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/audit_public_collection_release_states.py"]:
    output = Path(value(args, "--output"))
    md = Path(value(args, "--output-md"))
    write_json(output, {"status": "ok", "warning_count": 0, "stale_release_count": 0})
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("state audit\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/build_public_collection_portal_manifest.py"]:
    output = Path(value(args, "--output-json"))
    md = Path(value(args, "--output-md"))
    write_json(
        output,
        {
            "status": "ok",
            "summary": {"candidate_releases": 1, "published_releases": 0},
        },
    )
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("portal\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/verify_public_collection_public_registry.py"]:
    output = Path(value(args, "--output"))
    write_json(output, {"status": "ok", "errors": [], "warnings": []})
    raise SystemExit(0)

if args[:1] == ["scripts/build_public_collection_scale_summary.py"]:
    output = Path(value(args, "--output"))
    md = Path(value(args, "--output-md"))
    write_json(output, {"status": "small_seed", "scale_class": "seed_scale", "counts": {"datasets": 0}})
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("scale summary\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/write_public_collection_monthly_handoff.py"]:
    output = Path(value(args, "--output-json"))
    md = Path(value(args, "--output-md"))
    write_json(output, {"status": "ready_for_curator_acceptance", "missing_artifacts": []})
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("monthly handoff\n", encoding="utf-8")
    raise SystemExit(0)

if args[:1] == ["scripts/build_public_collection_release_history.py"]:
    output = Path(value(args, "--output-json"))
    md = Path(value(args, "--output-md"))
    write_json(output, {"status": "ok", "release_count": 1, "summary": {"latest_datasets": 0}})
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("release history\n", encoding="utf-8")
    raise SystemExit(0)

raise SystemExit(f"unhandled fake python invocation: {args}")
'''
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                fake_python = Path(tmpdir) / "python"
                fake_python.write_text(fake_python_code, encoding="utf-8")
                fake_python.chmod(0o755)
                env = os.environ.copy()
                env.update(
                    {
                        "PYTHON_BIN": str(fake_python),
                        "FAKE_MONTH": fake_month,
                        "FAKE_PYTHON_LOG": str(Path(tmpdir) / "fake-python.log"),
                        "PUBLIC_COLLECTION_MONTHLY_DRY_RUN": "1",
                    }
                )
                result = subprocess.run(
                    ["bash", "scripts/run_public_collection_monthly.sh"],
                    cwd=REPO_ROOT,
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                )

            config = json.loads((expected_root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(config["month"], fake_month)
            self.assertEqual(config["version"], "2099.12-public-collection")
            self.assertEqual(config["root"], str(expected_root / "datasetops"))
            delta = json.loads(
                (expected_root / "public_registry" / "2099.12-public-collection.release_delta.json").read_text(
                    encoding="utf-8"
                )
            )
            dashboard = json.loads(
                (expected_root / "public_registry" / "public_collection_operations_dashboard.json").read_text(
                    encoding="utf-8"
                )
            )
            portal = json.loads(
                (expected_root / "public_registry" / "public_collection_portal_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            verification = json.loads(
                (expected_root / "public_registry" / "public_collection_public_registry_verification.json").read_text(
                    encoding="utf-8"
                )
            )
            scale = json.loads(
                (
                    expected_root
                    / "datasetops"
                    / "releases"
                    / "2099.12-public-collection"
                    / "public_collection_scale_summary.json"
                ).read_text(encoding="utf-8")
            )
            handoff = json.loads(
                (expected_root / "public_registry" / "2099.12-public-collection.monthly_handoff.json").read_text(
                    encoding="utf-8"
                )
            )
            history = json.loads(
                (expected_root / "public_registry" / "public_collection_release_history.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(delta["status"], "first_release")
            self.assertEqual(dashboard["status"], "ok")
            self.assertEqual(portal["status"], "ok")
            self.assertEqual(verification["status"], "ok")
            self.assertEqual(scale["scale_class"], "seed_scale")
            self.assertEqual(handoff["status"], "ready_for_curator_acceptance")
            self.assertEqual(history["status"], "ok")
            self.assertIn(
                f"Public collection release written to: {expected_root}/datasetops/releases/2099.12-public-collection",
                result.stdout,
            )
            self.assertIn(
                f"Monthly release delta: {expected_root}/public_registry/2099.12-public-collection.release_delta.json",
                result.stdout,
            )
            self.assertIn(
                f"Operations dashboard: {expected_root}/public_registry/public_collection_operations_dashboard.json",
                result.stdout,
            )
            self.assertIn(
                f"Portal manifest: {expected_root}/public_registry/public_collection_portal_manifest.json",
                result.stdout,
            )
            self.assertIn(
                f"Public registry verification: {expected_root}/public_registry/public_collection_public_registry_verification.json",
                result.stdout,
            )
            self.assertIn(
                f"Scale summary: {expected_root}/datasetops/releases/2099.12-public-collection/public_collection_scale_summary.json",
                result.stdout,
            )
            self.assertIn(
                f"Monthly handoff: {expected_root}/public_registry/2099.12-public-collection.monthly_handoff.json",
                result.stdout,
            )
            self.assertIn(
                f"Release history: {expected_root}/public_registry/public_collection_release_history.json",
                result.stdout,
            )
        finally:
            shutil.rmtree(expected_root, ignore_errors=True)

    def test_monthly_workflow_does_not_upload_source_intermediate_tables(self):
        workflow = (REPO_ROOT / ".github" / "workflows" / "monthly-public-collection.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn("/run/monthly_release_config_run.json", workflow)
        self.assertIn("/run/monthly_run_summary.json", workflow)
        self.assertIn("/datasetops/releases/", workflow)
        self.assertIn("/public_registry/", workflow)
        self.assertIn("release_delta.json", workflow)
        self.assertIn("publication_acceptance_checklist.json", workflow)
        self.assertIn("publication_readiness.json", workflow)
        self.assertIn("public_collection_data_body_manifest.json", workflow)
        self.assertIn("public_collection_scale_summary.json", workflow)
        self.assertIn("monthly_handoff.json", workflow)
        self.assertIn("public_collection_release_history.json", workflow)
        self.assertNotIn("/run/*.tsv", workflow)

    def test_release_history_combines_candidate_and_published_growth_evidence(self):
        history_module = _load_script("build_public_collection_release_history.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            registry = root / "public_registry.json"
            registry.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "records": [
                            {
                                "release_version": "2026.05-public",
                                "status": "published",
                                "published_at": "2026-05-02T00:00:00Z",
                                "doi": "10.5281/zenodo.1",
                                "landing_url": "https://zenodo.org/records/1",
                                "release_counts": {"datasets": 1, "materialized": 1, "recipe_only": 0},
                                "data_body_summary": {"payload_file_count": 2, "payload_bytes": 50},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            dashboard = root / "dashboard.json"
            dashboard.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "releases": [
                            {
                                "version": "2026.06-test",
                                "status": "ready_for_review",
                                "release_counts": {"datasets": 2},
                                "next_action": "review",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            delta = root / "2026.06-test.release_delta.json"
            delta.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "current_release": {"version": "2026.06-test"},
                        "summary": {"datasets_added": 1},
                        "counts_delta": {"datasets": 1},
                    }
                ),
                encoding="utf-8",
            )

            history = history_module.build_release_history(
                registry_path=registry,
                dashboard_path=dashboard,
                release_delta_paths=[delta],
                release_dirs=[release],
            )

            self.assertEqual(history["status"], "ok")
            self.assertEqual(history["release_count"], 2)
            self.assertEqual(history["published_release_count"], 1)
            self.assertEqual(history["candidate_release_count"], 1)
            self.assertEqual(history["summary"]["latest_datasets"], 2)
            latest = history["timeline"][-1]
            self.assertEqual(latest["scale_summary"]["scale_class"], "seed_scale")
            self.assertEqual(latest["release_delta_summary"]["datasets_added"], 1)
            markdown = history_module.render_markdown(history)
            self.assertIn("Public Collection Release History", markdown)
            self.assertIn("2026.06-test", markdown)

    def test_scale_summary_classifies_seed_and_large_collection_evidence(self):
        module = _load_script("build_public_collection_scale_summary.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            (release / "public_collection_scope_verification.json").write_text(
                json.dumps({"status": "ok"}),
                encoding="utf-8",
            )
            (release / "public_collection_source_coverage.json").write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "summary": {"source_count": 3},
                        "discovery_summary": {
                            "zenodo_search": {
                                "candidate_file_count": 5,
                                "skipped_file_count": 2,
                                "skipped_by_reason": {"asset_over_max_bytes": 2},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            seed = module.build_scale_summary(
                release,
                min_datasets_for_large_scale=1000,
                min_sources_for_large_scale=3,
            )
            self.assertEqual(seed["status"], "small_seed")
            self.assertEqual(seed["scale_class"], "seed_scale")
            self.assertEqual(seed["counts"]["datasets"], 2)
            self.assertEqual(seed["data_body_summary"]["payload_file_count"], 1)
            self.assertEqual(seed["discovery_summary"]["zenodo_search"]["skipped_file_count"], 2)
            self.assertEqual(seed["ratios"]["materialized_dataset_ratio"], 0.5)

            large = module.build_scale_summary(
                release,
                min_datasets_for_large_scale=2,
                min_sources_for_large_scale=3,
            )
            self.assertEqual(large["status"], "ok")
            self.assertEqual(large["scale_class"], "large_scale")
            markdown = module.render_markdown(large)
            self.assertIn("Public Collection Scale Summary", markdown)
            self.assertIn("large_scale", markdown)

    def test_monthly_handoff_summarizes_candidate_release_for_operator_review(self):
        module = _load_script("write_public_collection_monthly_handoff.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            (release / "publication_acceptance_checklist.json").write_text(
                json.dumps({"status": "ready_for_curator_acceptance"}),
                encoding="utf-8",
            )
            (release / "publication_lifecycle_audit.json").write_text(
                json.dumps({"status": "ready_for_review"}),
                encoding="utf-8",
            )
            (release / "publication_readiness.json").write_text(
                json.dumps({"status": "ready_for_review"}),
                encoding="utf-8",
            )
            (release / "public_collection_scope_verification.json").write_text(
                json.dumps({"status": "ok", "summary": {"single_cell_records": 1, "spatial_records": 1}}),
                encoding="utf-8",
            )
            (release / "public_collection_source_coverage.json").write_text(
                json.dumps({"status": "ok", "summary": {"source_count": 3}}),
                encoding="utf-8",
            )
            (release / "public_collection_scale_summary.json").write_text(
                json.dumps(
                    {
                        "status": "small_seed",
                        "scale_class": "seed_scale",
                        "counts": {"datasets": 2},
                        "ratios": {"materialized_dataset_ratio": 0.5},
                    }
                ),
                encoding="utf-8",
            )
            registry = root / "public_registry"
            registry.mkdir()
            (registry / "2026.06-test.release_delta.json").write_text(
                json.dumps({"status": "first_release", "summary": {"datasets_added": 2}}),
                encoding="utf-8",
            )
            (registry / "public_collection_operations_dashboard.json").write_text(
                json.dumps({"status": "ok", "status_counts": {"ready_for_review": 1}}),
                encoding="utf-8",
            )
            (registry / "public_collection_portal_manifest.json").write_text(
                json.dumps({"status": "ok", "summary": {"candidate_releases": 1}}),
                encoding="utf-8",
            )
            (registry / "public_collection_public_registry_verification.json").write_text(
                json.dumps({"status": "ok", "errors": [], "warnings": []}),
                encoding="utf-8",
            )

            handoff = module.build_monthly_handoff(root, month="2026-06", version="2026.06-test")

            self.assertEqual(handoff["status"], "ready_for_curator_acceptance")
            self.assertEqual(handoff["summary"]["review_packet_status"], "ready_for_curator_review")
            self.assertEqual(handoff["data_body_summary"]["payload_file_count"], 1)
            self.assertEqual(handoff["scale_summary"]["scale_class"], "seed_scale")
            self.assertEqual(handoff["source_coverage_summary"]["source_count"], 3)
            self.assertTrue(handoff["artifacts"]["datasets_tsv"]["exists"])
            self.assertRegex(handoff["artifacts"]["datasets_tsv"]["sha256"], r"^[0-9a-f]{64}$")
            markdown = module.render_markdown(handoff)
            self.assertIn("Public Collection Monthly Handoff", markdown)
            self.assertIn("ready_for_curator_acceptance", markdown)

    def test_review_packet_includes_source_strategy_and_ready_gates(self):
        module = _load_script("write_public_collection_review_packet.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            (release / "public_collection_source_coverage.json").write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "summary": {"source_count": 3},
                        "discovery_summary": {
                            "zenodo_search": {
                                "candidate_file_count": 5,
                                "skipped_file_count": 4,
                                "skipped_by_reason": {
                                    "non_redistributable_license": 2,
                                    "incomplete_asset_metadata": 2,
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            packet = module.build_review_packet(root, month="2026-06", version="2026.06-test")

            self.assertEqual(packet["status"], "ready_for_curator_review")
            self.assertTrue(packet["gates"]["all_required_artifacts_exist"])
            self.assertTrue(packet["gates"]["single_cell_coverage"])
            self.assertTrue(packet["gates"]["spatial_coverage"])
            self.assertTrue(packet["gates"]["data_body_manifest_ok"])
            self.assertEqual(packet["audit_requirements"]["min_single_cell_records"], 1)
            self.assertEqual(packet["audit_summary"]["spatial_record_count"], 1)
            self.assertEqual(packet["discovery_summary"]["zenodo_search"]["candidate_file_count"], 5)
            self.assertEqual(packet["source_strategy"]["schema_version"], "bioframe.public_collection_source_strategy.v1")
            self.assertEqual(packet["release_dir"], str(release))
            markdown = module.render_markdown(packet)
            self.assertIn("Source Strategy", markdown)
            self.assertIn("Discovery Diagnostics", markdown)
            self.assertIn("Audit Requirements", markdown)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            audit = json.loads((release / "audit_report.json").read_text(encoding="utf-8"))
            audit["summary"]["spatial_record_count"] = 0
            audit["requirements"]["min_spatial_records"] = 1
            (release / "audit_report.json").write_text(json.dumps(audit), encoding="utf-8")

            packet = module.build_review_packet(root, month="2026-06", version="2026.06-test")
            self.assertEqual(packet["status"], "not_ready")
            self.assertFalse(packet["gates"]["spatial_coverage"])

    def test_approval_requires_ready_packet_and_hashes_core_artifacts(self):
        module = _load_script("approve_public_collection_release.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            _write_acceptance_decision(release)

            approval = module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )

            self.assertEqual(approval["status"], "approved")
            self.assertEqual(approval["reviewer"], "curator")
            self.assertIn("collection.json", approval["artifact_hashes"])
            self.assertIn("materialization_plan.json", approval["artifact_hashes"])
            self.assertIn("materialization_plan.md", approval["artifact_hashes"])
            self.assertEqual(approval["missing_artifacts"], [])
            self.assertTrue(approval["acceptance_decision_sha256"])

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")

            with self.assertRaisesRegex(ValueError, "without accepted publication_acceptance_decision"):
                module.build_approval(
                    release,
                    reviewer="curator",
                    notes="Reviewed evidence.",
                    decision="approved_for_mirroring",
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="not_ready")

            with self.assertRaisesRegex(ValueError, "cannot approve release"):
                module.build_approval(
                    release,
                    reviewer="curator",
                    notes="Reviewed evidence.",
                    decision="approved_for_mirroring",
                )

    def test_package_requires_approved_release_and_writes_archive_manifest(self):
        approval_module = _load_script("approve_public_collection_release.py")
        package_module = _load_script("package_approved_public_collection.py")
        verify_module = _load_script("verify_publication_archive.py")
        public_verify_module = _load_script("verify_public_collection_public_archive.py")
        deposition_module = _load_script("write_archive_deposition_metadata.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            _write_acceptance_decision(release)
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")

            manifest = package_module.package_release(release, output_dir=root / "archives")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            archive_path = Path(manifest["archive_path"])
            self.assertEqual(manifest["status"], "packaged")
            self.assertTrue(archive_path.exists())
            self.assertTrue(manifest["archive_sha256"])
            self.assertIn("2026.06-test/collection.json", {item["path"] for item in manifest["files"]})
            self.assertIn("2026.06-test/publication_approval.json", {item["path"] for item in manifest["files"]})
            verification = verify_module.verify_archive(manifest_path)
            self.assertEqual(verification["status"], "ok")
            public_verification = public_verify_module.verify_public_archive(manifest_path)
            self.assertEqual(public_verification["status"], "ok")

            deposition = deposition_module.build_deposition_metadata(manifest_path, creators=["Anonymous Authors"])
            self.assertEqual(deposition["status"], "ready_for_deposition")
            self.assertEqual(deposition["release_version"], "2026.06-test")
            self.assertEqual(deposition["archive"]["sha256"], manifest["archive_sha256"])
            self.assertEqual(deposition["release_counts"]["materialized"], 1)
            self.assertEqual(deposition["data_body_summary"]["payload_file_count"], 1)
            self.assertIn("public_collection_data_body_manifest.json", deposition["license_policy"]["evidence_files"])
            self.assertIn("public_collection_scale_summary.json", deposition["license_policy"]["evidence_files"])
            self.assertIsNone(deposition["license_policy"]["global_license"])
            self.assertIn("spatial omics", deposition["keywords"])
            self.assertEqual(deposition["zenodo_metadata"]["metadata"]["upload_type"], "dataset")
            self.assertEqual(deposition["zenodo_metadata"]["metadata"]["access_right"], "open")
            self.assertEqual(deposition["review"]["approval_sha256"], manifest["approval_sha256"])

            broken = dict(manifest)
            broken["files"] = [dict(item) for item in manifest["files"]]
            broken["files"][0]["sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(broken), encoding="utf-8")
            failed = verify_module.verify_archive(manifest_path)
            self.assertEqual(failed["status"], "failed")
            self.assertIn("sha256 mismatch", "\n".join(failed["errors"]))

            second_manifest = package_module.package_release(release, output_dir=root / "archives_again")
            self.assertEqual(second_manifest["archive_sha256"], manifest["archive_sha256"])

            (release / "data" / "dataset-a" / "payload.txt").unlink()
            broken_public = package_module.package_release(release, output_dir=root / "archives_broken_public")
            broken_public_path = root / "archives_broken_public" / "2026.06-test.publication_archive_manifest.json"
            broken_public_path.write_text(json.dumps(broken_public), encoding="utf-8")
            failed_public = public_verify_module.verify_public_archive(broken_public_path)
            self.assertEqual(failed_public["status"], "failed")
            self.assertIn("data body payload missing from archive", "\n".join(failed_public["errors"]))

            (release / "data" / "dataset-a" / "payload.txt").write_text("materialized\n", encoding="utf-8")
            (release / "public_collection_scale_summary.json").unlink()
            missing_scale = package_module.package_release(release, output_dir=root / "archives_missing_scale")
            missing_scale_path = root / "archives_missing_scale" / "2026.06-test.publication_archive_manifest.json"
            missing_scale_path.write_text(json.dumps(missing_scale), encoding="utf-8")
            failed_scale = public_verify_module.verify_public_archive(missing_scale_path)
            self.assertEqual(failed_scale["status"], "failed")
            self.assertIn("public_collection_scale_summary.json", "\n".join(failed_scale["errors"]))

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            with self.assertRaisesRegex(FileNotFoundError, "publication approval not found"):
                package_module.package_release(release, output_dir=root / "archives")

    def test_public_archive_verifier_rejects_local_path_leaks(self):
        approval_module = _load_script("approve_public_collection_release.py")
        package_module = _load_script("package_approved_public_collection.py")
        public_verify_module = _load_script("verify_public_collection_public_archive.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            _write_acceptance_decision(release)
            collection = json.loads((release / "collection.json").read_text(encoding="utf-8"))
            collection["assets"] = [{"asset_id": "asset-a", "local_path": "/tmp/private.h5ad"}]
            (release / "collection.json").write_text(json.dumps(collection), encoding="utf-8")
            (release / "assets.tsv").write_text("asset_id\tlocal_path\nasset-a\t/tmp/private.h5ad\n", encoding="utf-8")
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            manifest = package_module.package_release(release, output_dir=root / "archives")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            public_verification = public_verify_module.verify_public_archive(manifest_path)

            self.assertEqual(public_verification["status"], "failed")
            errors = "\n".join(public_verification["errors"])
            self.assertIn("JSON member exposes local_path key", errors)
            self.assertIn("TSV member exposes local_path column", errors)

    def test_deposition_metadata_requires_approved_archive_manifest(self):
        deposition_module = _load_script("write_archive_deposition_metadata.py")
        package_module = _load_script("package_approved_public_collection.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            approval = {
                "status": "rejected",
                "decision": "rejected",
                "version": release.name,
                "release_counts": {},
            }
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "release is not approved"):
                package_module.package_release(release, output_dir=root / "archives")

            archive = root / "archives" / "2026.06-test.tar.gz"
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b"not a real tarball")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "status": "packaged",
                        "release_version": release.name,
                        "approval": str(release / "publication_approval.json"),
                        "archive_path": str(archive),
                        "archive_sha256": _sha256_file(archive),
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "not approved for deposition"):
                deposition_module.build_deposition_metadata(manifest_path)

    def test_publication_record_registers_external_deposition_and_updates_index(self):
        approval_module = _load_script("approve_public_collection_release.py")
        package_module = _load_script("package_approved_public_collection.py")
        deposition_module = _load_script("write_archive_deposition_metadata.py")
        publication_module = _load_script("record_public_collection_deposition.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            _write_acceptance_decision(release)
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            manifest = package_module.package_release(release, output_dir=root / "archives")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            deposition = deposition_module.build_deposition_metadata(manifest_path, creators=["Anonymous Authors"])
            deposition_path = root / "archives" / "2026.06-test.deposition_metadata.json"
            deposition_path.write_text(json.dumps(deposition), encoding="utf-8")

            record = publication_module.build_publication_record(
                deposition_path,
                platform="zenodo",
                landing_url="https://zenodo.org/records/12345",
                doi="https://doi.org/10.5281/zenodo.12345",
                archive_url="https://zenodo.org/records/12345/files/2026.06-test.tar.gz",
                accession="12345",
                published_at="2026-06-17T00:00:00Z",
            )

            self.assertEqual(record["status"], "published")
            self.assertEqual(record["release_version"], "2026.06-test")
            self.assertEqual(record["doi"], "10.5281/zenodo.12345")
            self.assertEqual(record["archive"]["sha256"], manifest["archive_sha256"])
            self.assertEqual(record["data_body_summary"]["payload_file_count"], 1)
            self.assertEqual(record["release_counts"]["materialized"], 1)

            index_path = root / "archives" / "publication_index.json"
            index = publication_module.update_publication_index(index_path, record)
            index_path.write_text(json.dumps(index), encoding="utf-8")
            refreshed = publication_module.update_publication_index(index_path, record)
            self.assertEqual(refreshed["status"], "ok")
            self.assertEqual(refreshed["record_count"], 1)
            self.assertEqual(refreshed["latest_release_version"], "2026.06-test")
            self.assertEqual(refreshed["records"][0]["archive_sha256"], manifest["archive_sha256"])

            with self.assertRaisesRegex(ValueError, "either doi or archive_url"):
                publication_module.build_publication_record(
                    deposition_path,
                    platform="zenodo",
                    landing_url="https://zenodo.org/records/12345",
                )

    def test_public_collection_registry_builds_public_discovery_index(self):
        registry_module = _load_script("build_public_collection_registry.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            record_a = {
                "status": "published",
                "release_version": "2026.06-public",
                "title": "BioFrame Public Collection 2026.06-public",
                "published_at": "2026-06-17T00:00:00Z",
                "platform": "zenodo",
                "accession": "1",
                "doi": "10.5281/zenodo.1",
                "landing_url": "https://zenodo.org/records/1",
                "archive_url": "https://zenodo.org/records/1/files/archive.tar.gz",
                "archive": {
                    "filename": "archive.tar.gz",
                    "bytes": 100,
                    "sha256": "a" * 64,
                    "file_count": 10,
                },
                "data_body_summary": {"data_body_dataset_count": 1, "payload_file_count": 7, "payload_bytes": 700},
                "release_counts": {"datasets": 2, "materialized": 1, "recipe_only": 1},
            }
            record_b = dict(record_a)
            record_b.update(
                {
                    "release_version": "2026.07-public",
                    "published_at": "2026-07-17T00:00:00Z",
                    "doi": "10.5281/zenodo.2",
                    "landing_url": "https://zenodo.org/records/2",
                    "release_counts": {"datasets": 3, "materialized": 2, "recipe_only": 1},
                }
            )
            path_a = root / "a.publication_record.json"
            path_b = root / "b.publication_record.json"
            path_a.write_text(json.dumps(record_a), encoding="utf-8")
            path_b.write_text(json.dumps(record_b), encoding="utf-8")

            registry = registry_module.build_registry([path_b, path_a])
            self.assertEqual(registry["status"], "ok")
            self.assertEqual(registry["latest_release_version"], "2026.07-public")
            self.assertEqual(registry["record_count"], 2)
            self.assertEqual(registry["summary"]["datasets"], 5)
            self.assertEqual(registry["records"][0]["release_version"], "2026.06-public")
            self.assertEqual(registry["records"][0]["data_body_summary"]["payload_file_count"], 7)
            markdown = registry_module.render_markdown(registry)
            self.assertIn("BioFrame Public Collection Registry", markdown)
            self.assertIn("10.5281/zenodo.2", markdown)

            record_b["status"] = "draft_uploaded"
            path_b.write_text(json.dumps(record_b), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not published"):
                registry_module.build_registry([path_b])

    def test_operations_dashboard_tracks_release_publication_states(self):
        dashboard_module = _load_script("build_public_collection_operations_dashboard.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release_a = root / "datasetops" / "releases" / "2026.06-public"
            release_b = root / "datasetops" / "releases" / "2026.07-public"
            release_a.mkdir(parents=True)
            release_b.mkdir(parents=True)
            (release_a / "publication_review_packet.json").write_text(
                json.dumps({"status": "ready_for_curator_review", "created_at": "2026-06-01T00:00:00Z"}),
                encoding="utf-8",
            )
            (release_a / "publication_acceptance_checklist.json").write_text(
                json.dumps({"status": "ready_for_curator_acceptance", "created_at": "2026-06-02T00:00:00Z"}),
                encoding="utf-8",
            )
            (release_b / "publication_review_packet.json").write_text(
                json.dumps({"status": "ready_for_curator_review", "created_at": "2026-07-01T00:00:00Z"}),
                encoding="utf-8",
            )
            archive = root / "archive"
            archive.mkdir()
            (archive / "2026.07-public.publication_prepare_report.json").write_text(
                json.dumps(
                    {
                        "status": "ready_for_deposition",
                        "created_at": "2026-07-03T00:00:00Z",
                        "artifacts": {"archive": "/tmp/2026.07-public.tar.gz"},
                    }
                ),
                encoding="utf-8",
            )
            (archive / "2026.07-public.publication_readiness.json").write_text(
                json.dumps({"status": "ready_for_deposition", "created_at": "2026-07-04T00:00:00Z"}),
                encoding="utf-8",
            )
            (archive / "2026.07-public.public_archive_verification.json").write_text(
                json.dumps({"status": "ok", "created_at": "2026-07-04T01:00:00Z", "member_count": 99}),
                encoding="utf-8",
            )
            (archive / "2026.07-public.deposition_metadata.json").write_text(
                json.dumps(
                    {
                        "status": "ready_for_deposition",
                        "created_at": "2026-07-04T02:00:00Z",
                        "archive": {
                            "filename": "2026.07-public.tar.gz",
                            "bytes": 12345,
                            "sha256": "a" * 64,
                            "file_count": 99,
                        },
                        "data_body_summary": {"data_body_dataset_count": 1, "payload_file_count": 12},
                    }
                ),
                encoding="utf-8",
            )
            (archive / "2026.08-public.publication_record.json").write_text(
                json.dumps(
                    {
                        "status": "published",
                        "published_at": "2026-08-05T00:00:00Z",
                        "doi": "10.5281/zenodo.8",
                        "landing_url": "https://zenodo.org/records/8",
                    }
                ),
                encoding="utf-8",
            )
            (archive / "2026.09-public.publication_record.json").write_text(
                json.dumps(
                    {
                        "status": "published",
                        "published_at": "2026-09-05T00:00:00Z",
                        "doi": "10.5281/zenodo.9",
                        "landing_url": "https://zenodo.org/records/9",
                    }
                ),
                encoding="utf-8",
            )
            (archive / "2026.09-public.publication_complete_report.json").write_text(
                json.dumps(
                    {
                        "status": "published",
                        "created_at": "2026-09-06T00:00:00Z",
                        "artifacts": {"release_completion": "/tmp/2026.09-public.release_completion.json"},
                    }
                ),
                encoding="utf-8",
            )

            dashboard = dashboard_module.build_dashboard(
                release_dirs=[release_a, release_b],
                archive_dirs=[archive],
            )

            self.assertEqual(dashboard["status"], "ok")
            self.assertEqual(dashboard["release_count"], 4)
            self.assertEqual(dashboard["status_counts"]["ready_for_curator_acceptance"], 1)
            self.assertEqual(dashboard["status_counts"]["ready_for_deposition"], 1)
            self.assertEqual(dashboard["status_counts"]["published"], 1)
            self.assertEqual(dashboard["status_counts"]["published_pending_handoff"], 1)
            by_version = {item["version"]: item for item in dashboard["releases"]}
            self.assertEqual(by_version["2026.07-public"]["artifacts"]["archive"], "/tmp/2026.07-public.tar.gz")
            self.assertEqual(by_version["2026.07-public"]["public_archive_verification_status"], "ok")
            self.assertEqual(by_version["2026.07-public"]["public_archive_member_count"], 99)
            self.assertEqual(by_version["2026.07-public"]["archive"]["bytes"], 12345)
            self.assertEqual(by_version["2026.07-public"]["data_body_summary"]["payload_file_count"], 12)
            self.assertEqual(by_version["2026.08-public"]["status"], "published_pending_handoff")
            self.assertEqual(by_version["2026.08-public"]["status_since"], "2026-08-05T00:00:00Z")
            self.assertEqual(by_version["2026.09-public"]["status"], "published")
            self.assertEqual(by_version["2026.09-public"]["status_since"], "2026-09-06T00:00:00Z")
            self.assertEqual(
                by_version["2026.09-public"]["artifacts"]["release_completion"],
                "/tmp/2026.09-public.release_completion.json",
            )
            markdown = dashboard_module.render_markdown(dashboard)
            self.assertIn("Operations Dashboard", markdown)
            self.assertIn("10.5281/zenodo.8", markdown)

    def test_release_state_audit_reports_stale_operational_states(self):
        audit_module = _load_script("audit_public_collection_release_states.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard_path = root / "public_collection_operations_dashboard.json"
            dashboard_path.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "release_count": 3,
                        "status_counts": {
                            "ready_for_deposition": 1,
                            "published_pending_handoff": 1,
                            "published": 1,
                        },
                        "releases": [
                            {
                                "version": "2026.07-public",
                                "status": "ready_for_deposition",
                                "status_since": "2026-07-01T00:00:00Z",
                                "next_action": "Upload externally and record DOI/URL publication evidence.",
                            },
                            {
                                "version": "2026.08-public",
                                "status": "published_pending_handoff",
                                "status_since": "2026-08-10T00:00:00Z",
                                "next_action": "Run complete_public_collection_publication.py.",
                            },
                            {
                                "version": "2026.09-public",
                                "status": "published",
                                "status_since": "2026-09-01T00:00:00Z",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            report = audit_module.audit_release_states(
                dashboard_path,
                now="2026-08-20T00:00:00Z",
                limits={"ready_for_deposition": 30, "published_pending_handoff": 3},
            )

            self.assertEqual(report["status"], "attention")
            self.assertEqual(report["stale_release_count"], 2)
            self.assertEqual([item["version"] for item in report["stale_releases"]], ["2026.07-public", "2026.08-public"])
            markdown = audit_module.render_markdown(report)
            self.assertIn("Stale Releases", markdown)

    def test_portal_manifest_combines_registry_dashboard_and_release_notes(self):
        portal_module = _load_script("build_public_collection_portal_manifest.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            registry_path = root / "public_collection_registry.json"
            dashboard_path = root / "public_collection_operations_dashboard.json"
            delta_path = root / "2026.07-public.release_delta.json"
            registry_path.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "latest_release_version": "2026.07-public",
                        "records": [
                            {
                                "release_version": "2026.06-public",
                                "title": "BioFrame Public Collection 2026.06-public",
                                "published_at": "2026-06-17T00:00:00Z",
                                "doi": "10.5281/zenodo.1",
                                "landing_url": "https://zenodo.org/records/1",
                                "archive_url": "https://zenodo.org/records/1/files/archive.tar.gz",
                                "archive_sha256": "a" * 64,
                                "data_body_summary": {"data_body_dataset_count": 1, "payload_file_count": 7},
                                "release_counts": {"datasets": 2, "materialized": 1, "recipe_only": 1},
                                "publication_record": "/tmp/2026.06-public.publication_record.json",
                            },
                            {
                                "release_version": "2026.07-public",
                                "title": "BioFrame Public Collection 2026.07-public",
                                "published_at": "2026-07-17T00:00:00Z",
                                "doi": "10.5281/zenodo.2",
                                "landing_url": "https://zenodo.org/records/2",
                                "archive_url": "https://zenodo.org/records/2/files/archive.tar.gz",
                                "archive_sha256": "b" * 64,
                                "data_body_summary": {"data_body_dataset_count": 2, "payload_file_count": 9},
                                "release_counts": {"datasets": 3, "materialized": 2, "recipe_only": 1},
                                "publication_record": "/tmp/2026.07-public.publication_record.json",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            dashboard_path.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "releases": [
                            {
                                "version": "2026.08-public",
                                "status": "ready_for_deposition",
                                "readiness_status": "ready_for_deposition",
                                "deposition_status": "ready_for_deposition",
                                "public_archive_verification_status": "ok",
                                "archive": {"bytes": 12345, "sha256": "c" * 64},
                                "data_body_summary": {"data_body_dataset_count": 1, "payload_file_count": 12},
                                "release_counts": {"datasets": 4},
                                "next_action": "Upload externally and record DOI/URL publication evidence.",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            delta_path.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "previous_release": {"version": "2026.06-public"},
                        "current_release": {"version": "2026.07-public"},
                        "summary": {
                            "datasets_added": 1,
                            "datasets_removed": 0,
                            "datasets_changed": 1,
                            "assets_added": 2,
                        },
                        "counts_delta": {"datasets": 1},
                    }
                ),
                encoding="utf-8",
            )

            manifest = portal_module.build_portal_manifest(
                registry_path=registry_path,
                dashboard_path=dashboard_path,
                release_delta_paths=[delta_path],
            )

            self.assertEqual(manifest["status"], "ok")
            self.assertEqual(manifest["latest_published_release"], "2026.07-public")
            self.assertEqual(manifest["latest_candidate_release"], "2026.08-public")
            self.assertEqual(manifest["summary"]["published_releases"], 2)
            self.assertEqual(manifest["summary"]["candidate_releases"], 1)
            self.assertEqual(manifest["summary"]["release_notes"], 1)
            self.assertEqual(manifest["summary"]["datasets"], 5)
            self.assertEqual(manifest["published_releases"][0]["data_body_summary"]["payload_file_count"], 7)
            self.assertEqual(manifest["candidate_releases"][0]["data_body_summary"]["payload_file_count"], 12)
            self.assertEqual(manifest["candidate_releases"][0]["public_archive_verification_status"], "ok")
            self.assertEqual(manifest["release_notes"][0]["previous_version"], "2026.06-public")
            self.assertEqual(len(manifest["artifacts"]["release_deltas"]), 1)
            markdown = portal_module.render_markdown(manifest)
            self.assertIn("Published Releases", markdown)
            self.assertIn("10.5281/zenodo.2", markdown)
            self.assertIn("2026.08-public", markdown)

            with self.assertRaisesRegex(ValueError, "at least one"):
                portal_module.build_portal_manifest()

    def test_public_registry_refresh_driver_rebuilds_public_entrypoints(self):
        refresh_module = _load_script("refresh_public_collection_public_registry.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = root / "datasetops" / "releases" / "2026.07-public"
            archive = root / "archive"
            output = root / "public_registry"
            release.mkdir(parents=True)
            archive.mkdir()
            (release / "publication_review_packet.json").write_text(
                json.dumps({"status": "ready_for_curator_review"}),
                encoding="utf-8",
            )
            (release / "publication_acceptance_checklist.json").write_text(
                json.dumps({"status": "ready_for_curator_acceptance"}),
                encoding="utf-8",
            )
            (release / "publication_readiness.json").write_text(
                json.dumps({"status": "ready_for_deposition"}),
                encoding="utf-8",
            )
            (release / "release_summary.json").write_text(
                json.dumps({"counts": {"datasets": 3, "materialized": 2, "recipe_only": 1}}),
                encoding="utf-8",
            )
            record_path = archive / "2026.07-public.publication_record.json"
            record_path.write_text(
                json.dumps(
                    {
                        "status": "published",
                        "release_version": "2026.07-public",
                        "title": "BioFrame Public Collection 2026.07-public",
                        "published_at": "2026-07-17T00:00:00Z",
                        "platform": "zenodo",
                        "accession": "2",
                        "doi": "10.5281/zenodo.2",
                        "landing_url": "https://zenodo.org/records/2",
                        "archive_url": "https://zenodo.org/records/2/files/archive.tar.gz",
                        "archive": {
                            "filename": "archive.tar.gz",
                            "bytes": 100,
                            "sha256": "b" * 64,
                            "file_count": 10,
                        },
                        "release_counts": {"datasets": 3, "materialized": 2, "recipe_only": 1},
                    }
                ),
                encoding="utf-8",
            )
            delta_path = output / "2026.07-public.release_delta.json"
            delta_path.parent.mkdir(parents=True)
            delta_path.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "previous_release": {"version": "2026.06-public"},
                        "current_release": {"version": "2026.07-public"},
                        "summary": {"datasets_added": 1, "datasets_removed": 0, "datasets_changed": 1},
                        "counts_delta": {"datasets": 1},
                    }
                ),
                encoding="utf-8",
            )

            report = refresh_module.refresh_public_registry(
                publication_records=[record_path],
                release_dirs=[release],
                archive_dirs=[archive],
                release_deltas=[delta_path],
                output_dir=output,
            )

            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["summary"]["published_releases"], 1)
            self.assertEqual(report["summary"]["candidate_releases"], 1)
            self.assertEqual(report["summary"]["latest_published_release"], "2026.07-public")
            self.assertTrue((output / "public_collection_registry.json").exists())
            self.assertTrue((output / "public_collection_operations_dashboard.json").exists())
            self.assertTrue((output / "public_collection_release_state_audit.json").exists())
            self.assertTrue((output / "public_collection_portal_manifest.json").exists())
            self.assertTrue((output / "public_collection_release_history.json").exists())
            self.assertTrue((output / "public_collection_public_registry_verification.json").exists())
            registry = json.loads((output / "public_collection_registry.json").read_text(encoding="utf-8"))
            portal = json.loads((output / "public_collection_portal_manifest.json").read_text(encoding="utf-8"))
            history = json.loads((output / "public_collection_release_history.json").read_text(encoding="utf-8"))
            state_audit = json.loads((output / "public_collection_release_state_audit.json").read_text(encoding="utf-8"))
            verification = json.loads(
                (output / "public_collection_public_registry_verification.json").read_text(encoding="utf-8")
            )
            self.assertEqual(registry["latest_release_version"], "2026.07-public")
            self.assertEqual(portal["summary"]["release_notes"], 1)
            self.assertEqual(history["release_count"], 1)
            self.assertEqual(report["summary"]["release_history_entries"], 1)
            self.assertIn("release_history", report["artifacts"])
            self.assertIn(state_audit["status"], {"ok", "attention"})
            self.assertEqual(verification["status"], "ok")
            self.assertEqual(verification["summary"]["release_history_entries"], 1)
            self.assertEqual(report["summary"]["verification_status"], "ok")

            missing_delta_report = refresh_module.refresh_public_registry(
                publication_records=[record_path],
                release_dirs=[release],
                archive_dirs=[archive],
                release_deltas=[output / "missing.release_delta.json"],
                output_dir=output / "missing_delta_refresh",
            )
            self.assertEqual(missing_delta_report["status"], "ok")
            self.assertEqual(missing_delta_report["summary"]["release_notes"], 0)
            self.assertTrue(any("release_delta_not_found" in item for item in missing_delta_report["warnings"]))
            with mock.patch.object(
                sys,
                "argv",
                [
                    "refresh_public_collection_public_registry.py",
                    "--publication-record",
                    str(record_path),
                    "--release-dir",
                    str(release),
                    "--archive-dir",
                    str(archive),
                    "--release-delta",
                    str(delta_path),
                    "--output-dir",
                    str(output),
                ],
            ):
                refresh_module.main()
            refresh_report = json.loads(
                (output / "public_collection_registry_refresh_report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(refresh_report["status"], "ok")
            self.assertEqual(refresh_report["summary"]["latest_published_release"], "2026.07-public")

            with self.assertRaisesRegex(ValueError, "at least one"):
                refresh_module.refresh_public_registry(
                    publication_records=[],
                    release_dirs=[],
                    archive_dirs=[],
                    release_deltas=[],
                    output_dir=output,
                )

    def test_public_registry_verifier_catches_portal_artifact_mismatch(self):
        refresh_module = _load_script("refresh_public_collection_public_registry.py")
        verify_module = _load_script("verify_public_collection_public_registry.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = root / "datasetops" / "releases" / "2026.07-public"
            output = root / "public_registry"
            release.mkdir(parents=True)
            (release / "publication_review_packet.json").write_text(
                json.dumps({"status": "ready_for_curator_review"}),
                encoding="utf-8",
            )
            (release / "release_summary.json").write_text(
                json.dumps({"counts": {"datasets": 1, "materialized": 0, "recipe_only": 1}}),
                encoding="utf-8",
            )
            delta_path = output / "2026.07-public.release_delta.json"
            delta_path.parent.mkdir(parents=True)
            delta_path.write_text(
                json.dumps(
                    {
                        "status": "first_release",
                        "current_release": {"version": "2026.07-public"},
                        "summary": {"datasets_added": 1, "datasets_removed": 0, "datasets_changed": 0},
                        "counts_delta": {},
                    }
                ),
                encoding="utf-8",
            )
            refresh_module.refresh_public_registry(
                publication_records=[],
                release_dirs=[release],
                archive_dirs=[],
                release_deltas=[delta_path],
                output_dir=output,
            )

            ok_report = verify_module.verify_public_registry(output)
            self.assertEqual(ok_report["status"], "ok")

            delta_path.write_text(delta_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            failed = verify_module.verify_public_registry(output)
            self.assertEqual(failed["status"], "failed")
            self.assertTrue(any("sha256 mismatch" in error for error in failed["errors"]))

            refresh_module.refresh_public_registry(
                publication_records=[],
                release_dirs=[release],
                archive_dirs=[],
                release_deltas=[delta_path],
                output_dir=output,
            )
            history_path = output / "public_collection_release_history.json"
            history = json.loads(history_path.read_text(encoding="utf-8"))
            history["release_count"] = 99
            history_path.write_text(json.dumps(history, indent=2, sort_keys=True), encoding="utf-8")
            failed_history = verify_module.verify_public_registry(output)
            self.assertEqual(failed_history["status"], "failed")
            self.assertTrue(any("release history release_count" in error for error in failed_history["errors"]))
            history["release_count"] = 1
            history["timeline"] = [{}]
            history_path.write_text(json.dumps(history, indent=2, sort_keys=True), encoding="utf-8")
            malformed_history = verify_module.verify_public_registry(output)
            self.assertEqual(malformed_history["status"], "failed")
            self.assertTrue(any("missing release_version" in error for error in malformed_history["errors"]))

    def test_public_collection_handoff_bundle_copies_and_verifies_evidence(self):
        handoff_module = _load_script("build_public_collection_handoff_bundle.py")
        verify_handoff_module = _load_script("verify_public_collection_handoff_bundle.py")
        archive_handoff_module = _load_script("archive_public_collection_handoff_bundle.py")
        verify_archive_module = _load_script("verify_public_collection_handoff_archive.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            archive_dir = root / "archive"
            public_registry = root / "public_registry"
            output = root / "handoff"
            archive_dir.mkdir()
            public_registry.mkdir()
            archive_path = archive_dir / "2026.07-public.tar.gz"
            archive_path.write_bytes(b"archive-bytes")
            archive_manifest = archive_dir / "2026.07-public.publication_archive_manifest.json"
            archive_manifest.write_text(
                json.dumps(
                    {
                        "status": "packaged",
                        "release_version": "2026.07-public",
                        "archive_path": str(archive_path),
                        "archive_sha256": _sha256_file(archive_path),
                        "file_count": 3,
                    }
                ),
                encoding="utf-8",
            )
            readiness = archive_dir / "2026.07-public.publication_readiness.json"
            readiness.write_text(json.dumps({"status": "published"}), encoding="utf-8")
            archive_verification = archive_dir / "2026.07-public.publication_archive_verification.json"
            archive_verification.write_text(json.dumps({"status": "ok"}), encoding="utf-8")
            public_archive_verification = archive_dir / "2026.07-public.public_archive_verification.json"
            public_archive_verification.write_text(json.dumps({"status": "ok"}), encoding="utf-8")
            for name, payload in {
                "public_collection_portal_manifest.json": {"status": "ok"},
                "public_collection_operations_dashboard.json": {"status": "ok"},
                "public_collection_release_history.json": {
                    "schema_version": "bioframe.public_collection_release_history.v1",
                    "status": "ok",
                    "release_count": 1,
                    "latest_release_version": "2026.07-public",
                    "timeline": [{"release_version": "2026.07-public", "status": "published"}],
                },
                "public_collection_public_registry_verification.json": {"status": "ok"},
            }.items():
                (public_registry / name).write_text(json.dumps(payload), encoding="utf-8")

            manifest = handoff_module.build_handoff_bundle(
                release_version="2026.07-public",
                archive_manifest=archive_manifest,
                public_registry_dir=public_registry,
                output_dir=output,
                publication_readiness=readiness,
                archive_verification=archive_verification,
                public_archive_verification=public_archive_verification,
            )
            manifest_path = output / "public_collection_handoff_manifest.json"
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")

            self.assertEqual(manifest["status"], "ok")
            self.assertEqual(manifest["summary"]["publication_readiness_status"], "published")
            self.assertEqual(manifest["summary"]["public_registry_verification_status"], "ok")
            self.assertEqual(manifest["summary"]["release_history_status"], "ok")
            self.assertEqual(manifest["summary"]["release_history_entries"], 1)
            self.assertTrue((output / "public_registry" / "public_collection_portal_manifest.json").exists())
            self.assertTrue((output / "public_registry" / "public_collection_release_history.json").exists())
            verification = handoff_module.verify_handoff_bundle(manifest_path)
            self.assertEqual(verification["status"], "ok")
            verification_path = output / "public_collection_handoff_verification.json"
            with mock.patch.object(
                sys,
                "argv",
                [
                    "verify_public_collection_handoff_bundle.py",
                    str(manifest_path),
                    "--output",
                    str(verification_path),
                ],
            ):
                with self.assertRaises(SystemExit) as exit_ok:
                    verify_handoff_module.main()
            self.assertEqual(exit_ok.exception.code, 0)
            self.assertEqual(
                json.loads(verification_path.read_text(encoding="utf-8"))["status"],
                "ok",
            )
            markdown = handoff_module.render_markdown(manifest)
            self.assertIn("Public Collection Handoff", markdown)
            self.assertIn("Release history", markdown)

            copied_portal = output / "public_registry" / "public_collection_portal_manifest.json"
            copied_portal.write_text(copied_portal.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            failed = handoff_module.verify_handoff_bundle(manifest_path)
            self.assertEqual(failed["status"], "failed")
            self.assertTrue(any("sha256 mismatch" in error for error in failed["errors"]))
            with mock.patch.object(sys, "argv", ["verify_public_collection_handoff_bundle.py", str(manifest_path)]):
                with self.assertRaises(SystemExit) as exit_failed:
                    verify_handoff_module.main()
            self.assertEqual(exit_failed.exception.code, 1)

            rebuilt = handoff_module.build_handoff_bundle(
                release_version="2026.07-public",
                archive_manifest=archive_manifest,
                public_registry_dir=public_registry,
                output_dir=output,
                publication_readiness=readiness,
                archive_verification=archive_verification,
                public_archive_verification=public_archive_verification,
            )
            manifest_path.write_text(json.dumps(rebuilt, indent=2, sort_keys=True), encoding="utf-8")
            archive_report = archive_handoff_module.build_handoff_archive(
                handoff_dir=output,
                archive_path=root / "public_collection_handoff.tar.gz",
            )
            archive_report_path = root / "public_collection_handoff_archive.json"
            archive_report_path.write_text(json.dumps(archive_report, indent=2, sort_keys=True), encoding="utf-8")
            archive_verification_report = verify_archive_module.verify_handoff_archive(archive_report_path)
            self.assertEqual(archive_verification_report["status"], "ok")

            archive_report["archive"]["sha256"] = "0" * 64
            archive_report_path.write_text(json.dumps(archive_report, indent=2, sort_keys=True), encoding="utf-8")
            with mock.patch.object(
                sys,
                "argv",
                ["verify_public_collection_handoff_archive.py", str(archive_report_path)],
            ):
                with self.assertRaises(SystemExit) as archive_exit:
                    verify_archive_module.main()
            self.assertEqual(archive_exit.exception.code, 1)

    def test_finalize_public_collection_handoff_chains_final_artifacts(self):
        finalize_module = _load_script("finalize_public_collection_handoff.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            archive_dir = root / "archive"
            public_registry = root / "public_registry"
            handoff_dir = root / "public_handoff" / "2026.07-public"
            archive_dir.mkdir()
            public_registry.mkdir()
            archive_path = archive_dir / "2026.07-public.tar.gz"
            archive_path.write_bytes(b"archive-bytes")
            archive_manifest = archive_dir / "2026.07-public.publication_archive_manifest.json"
            archive_manifest.write_text(
                json.dumps(
                    {
                        "status": "packaged",
                        "release_version": "2026.07-public",
                        "archive_path": str(archive_path),
                        "archive_sha256": _sha256_file(archive_path),
                        "file_count": 3,
                    }
                ),
                encoding="utf-8",
            )
            readiness = archive_dir / "2026.07-public.publication_readiness.json"
            readiness.write_text(
                json.dumps({"status": "ready_for_deposition", "lifecycle": {"release_version": "2026.07-public"}}),
                encoding="utf-8",
            )
            archive_verification = archive_dir / "2026.07-public.publication_archive_verification.json"
            archive_verification.write_text(json.dumps({"status": "ok", "error_count": 0, "errors": []}), encoding="utf-8")
            public_archive_verification = archive_dir / "2026.07-public.public_archive_verification.json"
            public_archive_verification.write_text(
                json.dumps({"status": "ok", "release_version": "2026.07-public", "error_count": 0, "errors": []}),
                encoding="utf-8",
            )
            for name, payload in {
                "public_collection_portal_manifest.json": {"status": "ok"},
                "public_collection_operations_dashboard.json": {"status": "ok"},
                "public_collection_public_registry_verification.json": {"status": "ok", "error_count": 0, "errors": []},
            }.items():
                (public_registry / name).write_text(json.dumps(payload), encoding="utf-8")

            report = finalize_module.finalize_handoff(
                release_version="2026.07-public",
                archive_manifest=archive_manifest,
                public_registry_dir=public_registry,
                handoff_dir=handoff_dir,
                publication_readiness=readiness,
                archive_verification=archive_verification,
                public_archive_verification=public_archive_verification,
            )

            self.assertEqual(report["status"], "ready_for_publication")
            self.assertEqual(report["handoff_verification_status"], "ok")
            self.assertEqual(report["handoff_archive_verification_status"], "ok")
            self.assertTrue(Path(report["artifacts"]["handoff_manifest"]).exists())
            self.assertTrue(Path(report["artifacts"]["handoff_archive"]).exists())
            completion = json.loads(Path(report["artifacts"]["release_completion"]).read_text(encoding="utf-8"))
            self.assertEqual(completion["status"], "ready_for_publication")

    def test_complete_publication_driver_turns_public_record_into_published_handoff(self):
        prepare_module = _load_script("prepare_public_collection_publication.py")
        publication_module = _load_script("record_public_collection_deposition.py")
        complete_module = _load_script("complete_public_collection_publication.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            archive_dir = root / "archive"
            prepare = prepare_module.prepare_publication(
                release,
                output_dir=archive_dir,
                reviewer="curator",
                notes="Reviewed redistribution evidence.",
                creators=["Anonymous Authors"],
            )
            record = publication_module.build_publication_record(
                Path(prepare["artifacts"]["deposition_metadata"]),
                platform="zenodo",
                landing_url="https://zenodo.org/records/123",
                doi="10.5281/zenodo.123",
                archive_url="https://zenodo.org/records/123/files/2026.06-test.tar.gz",
                accession="123",
                published_at="2026-06-17T00:00:00Z",
            )
            record_path = archive_dir / "2026.06-test.publication_record.json"
            record_path.write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")

            report = complete_module.complete_publication(
                release_dir=release,
                archive_dir=archive_dir,
                public_registry_dir=root / "public_registry",
                handoff_dir=root / "public_handoff" / "2026.06-test",
                publication_record=record_path,
            )

            self.assertEqual(report["status"], "published")
            self.assertEqual(report["publication_readiness_status"], "published")
            self.assertEqual(report["public_registry_status"], "ok")
            self.assertEqual(report["handoff_finalize_status"], "published")
            completion = json.loads(Path(report["artifacts"]["release_completion"]).read_text(encoding="utf-8"))
            self.assertEqual(completion["status"], "published")
            registry = json.loads((root / "public_registry" / "public_collection_registry.json").read_text(encoding="utf-8"))
            self.assertEqual(registry["latest_release_version"], "2026.06-test")
            handoff_manifest = json.loads(
                (root / "public_handoff" / "2026.06-test" / "public_collection_handoff_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(handoff_manifest["summary"]["doi"], "10.5281/zenodo.123")
            self.assertEqual(handoff_manifest["summary"]["data_body_summary"]["payload_file_count"], 1)

    def test_release_completion_verifier_allows_candidate_before_publication_record(self):
        module = _load_script("verify_public_collection_release_completion.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            paths = _write_release_completion_artifacts(root, readiness_status="ready_for_deposition")

            report = module.verify_release_completion(
                release_version="2026.07-public",
                publication_readiness=paths["publication_readiness"],
                archive_verification=paths["archive_verification"],
                public_archive_verification=paths["public_archive_verification"],
                public_registry_verification=paths["public_registry_verification"],
                handoff_verification=paths["handoff_verification"],
                handoff_archive_verification=paths["handoff_archive_verification"],
            )

            self.assertEqual(report["status"], "ready_for_publication")
            self.assertTrue(report["gates"]["publication_record"]["passed"])
            self.assertTrue(any("not provided" in warning for warning in report["warnings"]))
            markdown = module.render_markdown(report)
            self.assertIn("Public Collection Release Completion", markdown)

    def test_release_completion_verifier_requires_publication_record_when_published(self):
        module = _load_script("verify_public_collection_release_completion.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            paths = _write_release_completion_artifacts(root, readiness_status="published")
            publication_record = root / "2026.07-public.publication_record.json"
            publication_record.write_text(
                json.dumps(
                    {
                        "status": "published",
                        "release_version": "2026.07-public",
                        "landing_url": "https://zenodo.org/records/123",
                        "doi": "10.5281/zenodo.123",
                    }
                ),
                encoding="utf-8",
            )
            output = root / "completion.json"
            output_md = root / "completion.md"

            with mock.patch.object(
                sys,
                "argv",
                [
                    "verify_public_collection_release_completion.py",
                    "--release-version",
                    "2026.07-public",
                    "--publication-readiness",
                    str(paths["publication_readiness"]),
                    "--archive-verification",
                    str(paths["archive_verification"]),
                    "--public-archive-verification",
                    str(paths["public_archive_verification"]),
                    "--public-registry-verification",
                    str(paths["public_registry_verification"]),
                    "--handoff-verification",
                    str(paths["handoff_verification"]),
                    "--handoff-archive-verification",
                    str(paths["handoff_archive_verification"]),
                    "--publication-record",
                    str(publication_record),
                    "--require-published",
                    "--output",
                    str(output),
                    "--output-md",
                    str(output_md),
                ],
            ):
                with self.assertRaises(SystemExit) as exit_ok:
                    module.main()

            self.assertEqual(exit_ok.exception.code, 0)
            written = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(written["status"], "published")
            self.assertTrue(output_md.read_text(encoding="utf-8").startswith("# Public Collection Release Completion"))

    def test_release_completion_verifier_blocks_failed_gate_and_missing_publication_record(self):
        module = _load_script("verify_public_collection_release_completion.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            paths = _write_release_completion_artifacts(root, readiness_status="ready_for_deposition")
            paths["public_registry_verification"].write_text(
                json.dumps({"status": "failed", "error_count": 1, "errors": ["bad registry"]}),
                encoding="utf-8",
            )

            failed = module.verify_release_completion(
                release_version="2026.07-public",
                publication_readiness=paths["publication_readiness"],
                archive_verification=paths["archive_verification"],
                public_archive_verification=paths["public_archive_verification"],
                public_registry_verification=paths["public_registry_verification"],
                handoff_verification=paths["handoff_verification"],
                handoff_archive_verification=paths["handoff_archive_verification"],
                require_published=True,
            )

            self.assertEqual(failed["status"], "failed")
            self.assertTrue(any("public_registry_verification" in error for error in failed["errors"]))
            self.assertTrue(any("publication_record" in error for error in failed["errors"]))

    def test_release_delta_reports_public_monthly_changes(self):
        delta_module = _load_script("build_public_collection_release_delta.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            previous = root / "datasetops" / "releases" / "2026.06-public"
            current = root / "datasetops" / "releases" / "2026.07-public"
            previous.mkdir(parents=True)
            current.mkdir(parents=True)

            _write_release_delta_fixture(
                previous,
                version="2026.06-public",
                datasets=[
                    {
                        "dataset_id": "kept",
                        "title": "Kept dataset",
                        "provider": "Zenodo",
                        "omics_domain": "spatial_omics",
                        "license": "CC-BY-4.0",
                        "redistributable": True,
                        "release_policy": "recipe_only",
                        "status": "recipe_only",
                    },
                    {
                        "dataset_id": "removed",
                        "title": "Removed dataset",
                        "provider": "GEO",
                        "omics_domain": "single_cell_omics",
                        "license": "unknown",
                        "redistributable": False,
                        "release_policy": "recipe_only",
                        "status": "recipe_only",
                    },
                ],
                assets=[
                    {
                        "asset_id": "asset-kept",
                        "dataset_id": "kept",
                        "asset_format": "h5ad",
                        "bytes": 10,
                        "license": "CC-BY-4.0",
                        "redistributable": True,
                        "release_policy": "recipe_only",
                        "status": "recipe_only",
                    }
                ],
                samples=[{"sample_id": "shared"}, {"sample_id": "shared"}],
            )
            _write_release_delta_fixture(
                current,
                version="2026.07-public",
                datasets=[
                    {
                        "dataset_id": "kept",
                        "title": "Kept dataset",
                        "provider": "Zenodo",
                        "omics_domain": "spatial_omics",
                        "license": "CC-BY-4.0",
                        "redistributable": True,
                        "release_policy": "materialize",
                        "status": "ok",
                    },
                    {
                        "dataset_id": "added",
                        "title": "Added dataset",
                        "provider": "CELLxGENE",
                        "omics_domain": "single_cell_omics",
                        "license": "CC-BY-4.0",
                        "redistributable": True,
                        "release_policy": "recipe_only",
                        "status": "recipe_only",
                    },
                ],
                assets=[
                    {
                        "asset_id": "asset-kept",
                        "dataset_id": "kept",
                        "asset_format": "h5ad",
                        "bytes": 12,
                        "license": "CC-BY-4.0",
                        "redistributable": True,
                        "release_policy": "materialize",
                        "status": "ok",
                    },
                    {
                        "asset_id": "asset-added",
                        "dataset_id": "added",
                        "asset_format": "h5ad",
                        "bytes": 20,
                        "license": "CC-BY-4.0",
                        "redistributable": True,
                        "release_policy": "recipe_only",
                        "status": "recipe_only",
                    },
                ],
                samples=[{"sample_id": "shared"}, {"sample_id": "shared"}],
            )

            delta = delta_module.build_release_delta(previous, current)

            self.assertEqual(delta["status"], "ok")
            self.assertEqual(delta["previous_release"]["version"], "2026.06-public")
            self.assertEqual(delta["current_release"]["version"], "2026.07-public")
            self.assertEqual(delta["counts_delta"]["datasets"], 0)
            self.assertEqual(delta["counts_delta"]["assets"], 1)
            self.assertEqual(delta["counts_delta"]["materialized"], 1)
            self.assertEqual(delta["summary"]["datasets_added"], 1)
            self.assertEqual(delta["summary"]["datasets_removed"], 1)
            self.assertEqual(delta["summary"]["datasets_changed"], 1)
            changed = {record["dataset_id"]: record for record in delta["datasets"]["changed"]}
            self.assertEqual(changed["kept"]["changes"]["release_policy"]["previous"], "recipe_only")
            self.assertEqual(changed["kept"]["changes"]["status"]["current"], "ok")
            self.assertEqual(delta["assets"]["changed"][0]["asset_id"], "asset-kept")
            markdown = delta_module.render_markdown(delta)
            self.assertIn("Public Collection Release Delta", markdown)
            self.assertIn("| `materialized` | 0 | 1 | +1 |", markdown)
            self.assertIn("`added`: Added dataset", markdown)

            duplicate = current / "datasets.jsonl"
            duplicate.write_text(
                duplicate.read_text(encoding="utf-8")
                + json.dumps({"dataset_id": "added", "title": "Duplicate"}) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate dataset_id"):
                delta_module.build_release_delta(previous, current)

    def test_monthly_delta_wrapper_discovers_previous_or_marks_first_release(self):
        monthly_delta_module = _load_script("write_public_collection_monthly_delta.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            releases = root / "datasetops" / "releases"
            previous = releases / "2026.06-public"
            current = releases / "2026.07-public"
            previous.mkdir(parents=True)
            current.mkdir(parents=True)
            _write_release_delta_fixture(
                previous,
                version="2026.06-public",
                datasets=[
                    {
                        "dataset_id": "dataset-a",
                        "title": "Dataset A",
                        "release_policy": "recipe_only",
                        "status": "recipe_only",
                    }
                ],
                assets=[
                    {
                        "asset_id": "asset-a",
                        "dataset_id": "dataset-a",
                        "release_policy": "recipe_only",
                        "status": "recipe_only",
                    }
                ],
            )
            _write_release_delta_fixture(
                current,
                version="2026.07-public",
                datasets=[
                    {
                        "dataset_id": "dataset-a",
                        "title": "Dataset A",
                        "release_policy": "materialize",
                        "status": "ok",
                    }
                ],
                assets=[
                    {
                        "asset_id": "asset-a",
                        "dataset_id": "dataset-a",
                        "release_policy": "materialize",
                        "status": "ok",
                    }
                ],
            )

            discovered = monthly_delta_module.discover_previous_release(current)
            self.assertEqual(discovered, previous.resolve())
            artifact = monthly_delta_module.build_monthly_delta_artifact(current)
            self.assertEqual(artifact["status"], "ok")
            self.assertEqual(artifact["monthly_delta_status"], "compared_to_previous_release")
            self.assertEqual(artifact["previous_release"]["version"], "2026.06-public")
            markdown = monthly_delta_module.render_markdown(artifact)
            self.assertIn("Public Collection Release Delta", markdown)

            first = monthly_delta_module.build_monthly_delta_artifact(previous)
            self.assertEqual(first["status"], "first_release")
            self.assertEqual(first["summary"]["datasets_added"], 1)
            self.assertIn("first_release", monthly_delta_module.render_markdown(first))
            output_json = root / "public_registry" / "first.release_delta.json"
            output_md = root / "public_registry" / "first.release_delta.md"
            with mock.patch.object(
                sys,
                "argv",
                [
                    "write_public_collection_monthly_delta.py",
                    str(previous),
                    "--output-json",
                    str(output_json),
                    "--output-md",
                    str(output_md),
                ],
            ):
                monthly_delta_module.main()
            self.assertEqual(json.loads(output_json.read_text(encoding="utf-8"))["status"], "first_release")
            self.assertIn("first_release", output_md.read_text(encoding="utf-8"))

    def test_acceptance_checklist_reports_curator_acceptance_gates(self):
        checklist_module = _load_script("write_public_collection_acceptance_checklist.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")

            checklist = checklist_module.build_checklist(release)

            self.assertEqual(checklist["status"], "ready_for_curator_acceptance")
            self.assertTrue(checklist["gates"]["review_packet_ready"]["passed"])
            self.assertTrue(checklist["gates"]["bundle_verified"]["passed"])
            self.assertTrue(checklist["gates"]["public_artifacts_present"]["passed"])
            self.assertIn("curator_license_review", {item["name"] for item in checklist["manual_items"]})
            markdown = checklist_module.render_markdown(checklist)
            self.assertIn("Public Collection Acceptance Checklist", markdown)

            (release / "redistribution_evidence.tsv").unlink()
            failed = checklist_module.build_checklist(release)
            self.assertEqual(failed["status"], "not_ready")
            self.assertFalse(failed["gates"]["redistribution_evidence_present"]["passed"])

    def test_acceptance_decision_requires_ready_checklist_and_manual_items(self):
        checklist_module = _load_script("write_public_collection_acceptance_checklist.py")
        decision_module = _load_script("record_public_collection_acceptance.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            checklist = checklist_module.build_checklist(release)
            (release / "publication_acceptance_checklist.json").write_text(json.dumps(checklist), encoding="utf-8")

            decision = decision_module.build_acceptance_decision(
                release,
                reviewer="curator",
                notes="Manual checks complete.",
                completed_manual_items=["curator_license_review", "source_spot_check"],
                decision="accepted_for_publication",
            )

            self.assertEqual(decision["status"], "accepted")
            self.assertEqual(decision["missing_manual_items"], [])
            self.assertTrue(decision["checklist_sha256"])
            markdown = decision_module.render_markdown(decision)
            self.assertIn("Public Collection Acceptance Decision", markdown)

            with self.assertRaisesRegex(ValueError, "incomplete manual items"):
                decision_module.build_acceptance_decision(
                    release,
                    reviewer="curator",
                    notes="Incomplete.",
                    completed_manual_items=["curator_license_review"],
                    decision="accepted_for_publication",
                )

    def test_publication_readiness_verifier_tracks_deposition_and_publication(self):
        approval_module = _load_script("approve_public_collection_release.py")
        package_module = _load_script("package_approved_public_collection.py")
        deposition_module = _load_script("write_archive_deposition_metadata.py")
        publication_module = _load_script("record_public_collection_deposition.py")
        readiness_module = _load_script("verify_public_collection_publication.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")

            ready = readiness_module.verify_publication_readiness(release)
            self.assertEqual(ready["status"], "ready_for_review")

            _write_acceptance_decision(release)
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            manifest = package_module.package_release(release, output_dir=root / "archives")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            archived = readiness_module.verify_publication_readiness(release, archive_manifest=manifest_path)
            self.assertEqual(archived["status"], "archived_verified")

            deposition = deposition_module.build_deposition_metadata(manifest_path, creators=["Anonymous Authors"])
            deposition_path = root / "archives" / "2026.06-test.deposition_metadata.json"
            deposition_path.write_text(json.dumps(deposition), encoding="utf-8")
            depositable = readiness_module.verify_publication_readiness(
                release,
                archive_manifest=manifest_path,
                deposition_metadata=deposition_path,
            )
            self.assertEqual(depositable["status"], "ready_for_deposition")
            self.assertTrue(depositable["gates"]["deposition_metadata_ready"])

            record = publication_module.build_publication_record(
                deposition_path,
                platform="zenodo",
                landing_url="https://zenodo.org/records/12345",
                doi="10.5281/zenodo.12345",
                archive_url="https://zenodo.org/records/12345/files/2026.06-test.tar.gz",
                published_at="2026-06-17T00:00:00Z",
            )
            record_path = root / "archives" / "2026.06-test.publication_record.json"
            record_path.write_text(json.dumps(record), encoding="utf-8")
            published = readiness_module.verify_publication_readiness(
                release,
                archive_manifest=manifest_path,
                deposition_metadata=deposition_path,
                publication_record=record_path,
            )
            self.assertEqual(published["status"], "published")
            self.assertTrue(published["gates"]["publication_record_valid"])

            record["archive"]["sha256"] = "0" * 64
            record_path.write_text(json.dumps(record), encoding="utf-8")
            failed = readiness_module.verify_publication_readiness(
                release,
                archive_manifest=manifest_path,
                deposition_metadata=deposition_path,
                publication_record=record_path,
            )
            self.assertEqual(failed["status"], "failed")
            self.assertIn("publication record archive sha256 mismatch", failed["errors"])

    def test_zenodo_upload_helper_dry_run_and_publish_flow(self):
        approval_module = _load_script("approve_public_collection_release.py")
        package_module = _load_script("package_approved_public_collection.py")
        deposition_module = _load_script("write_archive_deposition_metadata.py")
        upload_module = _load_script("upload_public_collection_zenodo.py")

        class FakeZenodoClient:
            def __init__(self):
                self.calls = []

            def request(self, method, url, *, token, json_body=None, file_path=None):
                self.calls.append(
                    {
                        "method": method,
                        "url": url,
                        "token": token,
                        "json_body": json_body,
                        "file_path": str(file_path) if file_path is not None else None,
                    }
                )
                if method == "POST" and url.endswith("/deposit/depositions"):
                    return 201, {
                        "id": 10,
                        "record_id": 12345,
                        "links": {
                            "bucket": "https://sandbox.zenodo.org/api/files/bucket-id",
                            "self": "https://sandbox.zenodo.org/api/deposit/depositions/10",
                            "publish": "https://sandbox.zenodo.org/api/deposit/depositions/10/actions/publish",
                        },
                    }
                if method == "PUT" and url.endswith(".tar.gz"):
                    return 201, {"key": Path(url).name, "checksum": "md5:fake"}
                if method == "PUT" and url.endswith("/deposit/depositions/10"):
                    return 200, {"metadata": json_body.get("metadata", {})}
                if method == "POST" and url.endswith("/actions/publish"):
                    return 202, {
                        "id": 10,
                        "record_id": 12345,
                        "doi": "10.5072/zenodo.12345",
                        "record_url": "https://sandbox.zenodo.org/records/12345",
                    }
                raise AssertionError(f"unexpected request: {method} {url}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            _write_acceptance_decision(release)
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            manifest = package_module.package_release(release, output_dir=root / "archives")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            deposition = deposition_module.build_deposition_metadata(manifest_path, creators=["Anonymous Authors"])
            deposition_path = root / "archives" / "2026.06-test.deposition_metadata.json"
            deposition_path.write_text(json.dumps(deposition), encoding="utf-8")

            dry_run = upload_module.upload_public_collection_to_zenodo(
                deposition_path,
                token=None,
                sandbox=True,
                execute=False,
            )
            self.assertEqual(dry_run["status"], "dry_run")
            self.assertEqual(len(dry_run["planned_requests"]), 3)
            self.assertTrue(dry_run["sandbox"])

            client = FakeZenodoClient()
            record_path = root / "archives" / "2026.06-test.publication_record.json"
            index_path = root / "archives" / "publication_index.json"
            report = upload_module.upload_public_collection_to_zenodo(
                deposition_path,
                token="fake-token",
                sandbox=True,
                execute=True,
                publish=True,
                http_client=client,
                publication_record_output=record_path,
                publication_index=index_path,
            )

            self.assertEqual(report["status"], "published")
            self.assertEqual([call["method"] for call in client.calls], ["POST", "PUT", "PUT", "POST"])
            self.assertEqual(client.calls[0]["token"], "fake-token")
            self.assertTrue(record_path.exists())
            self.assertTrue(index_path.exists())
            record = json.loads(record_path.read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "published")
            self.assertEqual(record["doi"], "10.5072/zenodo.12345")
            self.assertEqual(record["landing_url"], "https://sandbox.zenodo.org/records/12345")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            deposition_path = root / "bad.deposition_metadata.json"
            deposition_path.write_text(json.dumps({"status": "ready_for_deposition", "archive": {}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "archive block is incomplete"):
                upload_module.upload_public_collection_to_zenodo(
                    deposition_path,
                    token="fake-token",
                    execute=True,
                    http_client=FakeZenodoClient(),
                )

    def test_prepare_publication_driver_chains_post_review_artifacts(self):
        prepare_module = _load_script("prepare_public_collection_publication.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            output_dir = root / "archives"

            report = prepare_module.prepare_publication(
                release,
                output_dir=output_dir,
                reviewer="curator",
                notes="Reviewed redistribution evidence.",
                creators=["Anonymous Authors"],
            )

            self.assertEqual(report["status"], "ready_for_deposition")
            self.assertEqual(report["archive_verification_status"], "ok")
            self.assertEqual(report["public_archive_verification_status"], "ok")
            self.assertEqual(report["publication_readiness_status"], "ready_for_deposition")
            self.assertEqual(report["zenodo_dry_run_status"], "dry_run")
            for key in [
                "approval",
                "acceptance_checklist",
                "acceptance_decision",
                "archive",
                "archive_manifest",
                "archive_verification",
                "public_archive_verification",
                "deposition_metadata",
                "deposition_instructions",
                "deposition_instructions_markdown",
                "publication_lifecycle_audit",
                "publication_readiness",
                "zenodo_upload_report",
            ]:
                self.assertTrue(Path(report["artifacts"][key]).exists(), key)

            readiness = json.loads(Path(report["artifacts"]["publication_readiness"]).read_text(encoding="utf-8"))
            self.assertEqual(readiness["status"], "ready_for_deposition")
            instructions = json.loads(Path(report["artifacts"]["deposition_instructions"]).read_text(encoding="utf-8"))
            self.assertEqual(instructions["status"], "ready")
            self.assertEqual(instructions["data_body_summary"]["payload_file_count"], 1)
            self.assertIn("complete_publication", instructions["commands"])

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            with self.assertRaisesRegex(FileNotFoundError, "publication approval not found"):
                prepare_module.prepare_publication(release, output_dir=root / "archives")

    def test_deposition_instructions_capture_external_publish_commands(self):
        approval_module = _load_script("approve_public_collection_release.py")
        deposition_module = _load_script("write_archive_deposition_metadata.py")
        instructions_module = _load_script("write_public_collection_deposition_instructions.py")
        package_module = _load_script("package_approved_public_collection.py")
        verify_module = _load_script("verify_public_collection_public_archive.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            _write_acceptance_decision(release)
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            archive_dir = root / "archives"
            manifest = package_module.package_release(release, output_dir=archive_dir)
            manifest_path = archive_dir / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
            self.assertEqual(verify_module.verify_public_archive(manifest_path)["status"], "ok")
            deposition = deposition_module.build_deposition_metadata(manifest_path, creators=["Anonymous Authors"])
            deposition_path = archive_dir / "2026.06-test.deposition_metadata.json"
            deposition_path.write_text(json.dumps(deposition, indent=2, sort_keys=True), encoding="utf-8")

            instructions = instructions_module.build_deposition_instructions(
                deposition_path,
                release_dir=release,
                archive_dir=archive_dir,
                public_registry_dir=root / "public_registry",
                handoff_dir=root / "public_handoff" / "2026.06-test",
                release_delta=root / "public_registry" / "2026.06-test.release_delta.json",
            )

            self.assertEqual(instructions["status"], "ready")
            self.assertEqual(instructions["archive"]["sha256"], manifest["archive_sha256"])
            self.assertEqual(instructions["data_body_summary"]["payload_file_count"], 1)
            self.assertIn("complete_publication", instructions["commands"])
            complete_command = instructions["commands"]["complete_publication"]
            self.assertIn("--archive-manifest", complete_command)
            self.assertIn("--deposition-metadata", complete_command)
            self.assertIn("--release-delta", complete_command)
            markdown = instructions_module.render_markdown(instructions)
            self.assertIn("Public Collection Deposition Instructions", markdown)
            self.assertIn("ZENODO_ACCESS_TOKEN=<production-token> python", markdown)
            self.assertIn("record_public_collection_deposition.py", markdown)

    def test_lifecycle_audit_reports_release_stage(self):
        approval_module = _load_script("approve_public_collection_release.py")
        package_module = _load_script("package_approved_public_collection.py")
        lifecycle_module = _load_script("audit_public_collection_lifecycle.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")

            ready = lifecycle_module.audit_lifecycle(release)
            self.assertEqual(ready["status"], "ready_for_review")

            _write_acceptance_decision(release)
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            approved = lifecycle_module.audit_lifecycle(release)
            self.assertEqual(approved["status"], "approved")

            manifest = package_module.package_release(release, output_dir=root / "archives")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            archived = lifecycle_module.audit_lifecycle(release, archive_manifest=manifest_path)
            self.assertEqual(archived["status"], "archived_verified")
            self.assertTrue(archived["gates"]["archive_verified"])

    def test_lifecycle_audit_cli_writes_output_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            output = release / "publication_lifecycle_audit.json"

            subprocess.check_call(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "audit_public_collection_lifecycle.py"),
                    str(release),
                    "--output",
                    str(output),
                ]
            )

            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "ready_for_review")

    def test_lifecycle_audit_cli_refuses_archive_report_inside_release(self):
        approval_module = _load_script("approve_public_collection_release.py")
        package_module = _load_script("package_approved_public_collection.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            release = _write_minimal_ready_release(root)
            _write_review_packet(release, status="ready_for_curator_review")
            _write_acceptance_decision(release)
            approval = approval_module.build_approval(
                release,
                reviewer="curator",
                notes="Reviewed evidence.",
                decision="approved_for_mirroring",
            )
            (release / "publication_approval.json").write_text(json.dumps(approval), encoding="utf-8")
            manifest = package_module.package_release(release, output_dir=root / "archives")
            manifest_path = root / "archives" / "2026.06-test.publication_archive_manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            result = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "audit_public_collection_lifecycle.py"),
                    str(release),
                    "--archive-manifest",
                    str(manifest_path),
                    "--output",
                    str(release / "publication_lifecycle_audit.json"),
                ],
                check=False,
                stderr=subprocess.PIPE,
                text=True,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must be outside release_dir", result.stderr)


def _write_minimal_ready_release(root: Path) -> Path:
    month = "2026-06"
    version = "2026.06-test"
    release = root / "datasetops" / "releases" / version
    logs = root / "datasetops" / "logs" / month
    run = root / "run"
    release.mkdir(parents=True)
    logs.mkdir(parents=True)
    run.mkdir(parents=True)
    (run / "source_strategy.json").write_text(
        json.dumps(
            {
                "schema_version": "bioframe.public_collection_source_strategy.v1",
                "name": "test strategy",
                "source_policy": {"materialization_candidate_sources": ["zenodo_search"]},
                "license_policy": {"require_redistributable_for_materialization": True},
            }
        ),
        encoding="utf-8",
    )
    (logs / "monthly_run_summary.json").write_text(
        json.dumps({"status": "released", "sources": {}, "triage_policy": {"selected_assets": []}}),
        encoding="utf-8",
    )
    (logs / "monthly_release_run.json").write_text(json.dumps({"status": "released"}), encoding="utf-8")
    (release / "release_summary.json").write_text(
        json.dumps({"counts": {"datasets": 2, "materialized": 1, "recipe_only": 1}}),
        encoding="utf-8",
    )
    (release / "audit_report.json").write_text(
        json.dumps(
            {
                "status": "ok",
                "summary": {
                    "dataset_count": 2,
                    "materialized_count": 1,
                    "recipe_only_count": 1,
                    "single_cell_record_count": 1,
                    "spatial_record_count": 1,
                    "spatial_materialized_count": 0,
                    "error_count": 0,
                    "warning_count": 0,
                },
                "requirements": {
                    "min_materialized": 1,
                    "min_single_cell_records": 1,
                    "min_spatial_records": 1,
                    "require_recipe": True,
                },
            }
        ),
        encoding="utf-8",
    )
    (release / "bundle_verification.json").write_text(json.dumps({"status": "ok", "summary": {}}), encoding="utf-8")
    (release / "materialization_plan.json").write_text(
        json.dumps(
            {
                "schema_version": "bioframe.public_collection_materialization_plan.v1",
                "summary": {
                    "candidate_count": 2,
                    "planned_materialize_count": 1,
                    "planned_recipe_only_count": 1,
                    "blocked_count": 0,
                    "planned_download_bytes": 123,
                },
                "planned_materializations": [
                    {
                        "dataset_id": "dataset-a",
                        "asset_id": "asset-a",
                        "bytes": 123,
                        "tier": "high",
                    }
                ],
                "recipe_only": [],
                "blocked": [],
            }
        ),
        encoding="utf-8",
    )
    (release / "materialization_plan.md").write_text("# Materialization Plan\n", encoding="utf-8")
    for name in [
        "collection.json",
        "reproducibility_recipe.json",
        "reproducibility_recipe.md",
        "collections.tsv",
        "collections.jsonl",
        "datasets.tsv",
        "datasets.jsonl",
        "samples.tsv",
        "samples.jsonl",
        "assets.tsv",
        "assets.jsonl",
        "data_access_manifest.tsv",
        "data_access_manifest.jsonl",
        "redistribution_evidence.tsv",
        "redistribution_evidence.jsonl",
        "public_collection_data_body_manifest.json",
        "public_collection_data_body_manifest.md",
        "public_collection_scale_summary.json",
        "public_collection_scale_summary.md",
        "bundle_manifest.json",
        "checksums.json",
        "CITATION.cff",
        "README.md",
    ]:
        (release / name).write_text("{}" if name.endswith(".json") or name.endswith(".jsonl") else "x", encoding="utf-8")
    data_dir = release / "data" / "dataset-a"
    data_dir.mkdir(parents=True)
    (data_dir / "payload.txt").write_text("materialized\n", encoding="utf-8")
    (release / "public_collection_data_body_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "bioframe.public_collection_data_body_manifest.v1",
                "status": "ok",
                "summary": {
                    "materialized_dataset_count": 1,
                    "data_body_dataset_count": 1,
                    "payload_file_count": 1,
                    "payload_bytes": 13,
                    "packaged_source_bytes": 13,
                },
                "data_body": [
                    {
                        "dataset_id": "dataset-a",
                        "errors": [],
                        "payload_file_count": 1,
                        "payload_files": [
                            {
                                "path": "data/dataset-a/payload.txt",
                                "bytes": 13,
                                "sha256": "1" * 64,
                                "role": "canonical_payload",
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (release / "public_collection_data_body_manifest.md").write_text("# Data Body\n", encoding="utf-8")
    (release / "public_collection_scale_summary.json").write_text(
        json.dumps(
            {
                "schema_version": "bioframe.public_collection_scale_summary.v1",
                "status": "small_seed",
                "scale_class": "seed_scale",
                "counts": {
                    "datasets": 2,
                    "samples": 2,
                    "assets": 2,
                    "materialized": 1,
                    "recipe_only": 1,
                    "single_cell_records": 1,
                    "spatial_records": 1,
                },
                "ratios": {"materialized_dataset_ratio": 0.5, "data_body_dataset_ratio": 0.5},
                "data_body_summary": {
                    "data_body_dataset_count": 1,
                    "payload_file_count": 1,
                    "payload_bytes": 13,
                },
            }
        ),
        encoding="utf-8",
    )
    (release / "public_collection_scale_summary.md").write_text("# Scale Summary\n", encoding="utf-8")
    return release


def _write_review_packet(release: Path, *, status: str) -> None:
    packet = {
        "status": status,
        "month": "2026-06",
        "version": release.name,
        "gates": {"audit_ok": status == "ready_for_curator_review"},
        "release_counts": {"datasets": 2, "materialized": 1, "recipe_only": 1},
    }
    (release / "publication_review_packet.json").write_text(json.dumps(packet), encoding="utf-8")


def _write_release_delta_fixture(
    release: Path,
    *,
    version: str,
    datasets: list[dict],
    assets: list[dict],
    samples: list[dict] | None = None,
) -> None:
    samples = samples or []
    materialized = sum(1 for dataset in datasets if dataset.get("release_policy") == "materialize")
    recipe_only = sum(1 for dataset in datasets if dataset.get("release_policy") == "recipe_only")
    (release / "release_summary.json").write_text(
        json.dumps(
            {
                "collection_version": version,
                "counts": {
                    "datasets": len(datasets),
                    "assets": len(assets),
                    "samples": len(samples),
                    "materialized": materialized,
                    "recipe_only": recipe_only,
                },
            }
        ),
        encoding="utf-8",
    )
    (release / "datasets.jsonl").write_text(
        "".join(json.dumps(dataset, sort_keys=True) + "\n" for dataset in datasets),
        encoding="utf-8",
    )
    (release / "assets.jsonl").write_text(
        "".join(json.dumps(asset, sort_keys=True) + "\n" for asset in assets),
        encoding="utf-8",
    )
    (release / "samples.jsonl").write_text(
        "".join(json.dumps(sample, sort_keys=True) + "\n" for sample in samples),
        encoding="utf-8",
    )


def _write_acceptance_decision(release: Path) -> None:
    decision = {
        "schema_version": "bioframe.public_collection_acceptance_decision.v1",
        "status": "accepted",
        "decision": "accepted_for_publication",
        "accepted_at": "2026-06-17T00:00:00Z",
        "reviewer": "curator",
        "notes": "Manual checks complete.",
        "release_dir": str(release),
        "version": release.name,
        "checklist_status": "ready_for_curator_acceptance",
        "checklist_sha256": "0" * 64,
        "completed_manual_items": ["curator_license_review", "source_spot_check"],
        "missing_manual_items": [],
        "automated_gates": {},
    }
    (release / "publication_acceptance_decision.json").write_text(json.dumps(decision), encoding="utf-8")


def _write_release_completion_artifacts(root: Path, *, readiness_status: str) -> dict[str, Path]:
    payloads = {
        "publication_readiness": {
            "status": readiness_status,
            "lifecycle": {"release_version": "2026.07-public"},
            "errors": [],
        },
        "archive_verification": {"status": "ok", "release_version": "2026.07-public", "error_count": 0, "errors": []},
        "public_archive_verification": {
            "status": "ok",
            "release_version": "2026.07-public",
            "error_count": 0,
            "errors": [],
        },
        "public_registry_verification": {"status": "ok", "error_count": 0, "errors": []},
        "handoff_verification": {"status": "ok", "error_count": 0, "errors": []},
        "handoff_archive_verification": {"status": "ok", "error_count": 0, "errors": []},
    }
    paths: dict[str, Path] = {}
    for name, payload in payloads.items():
        path = root / f"{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        paths[name] = path
    return paths


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    unittest.main()
