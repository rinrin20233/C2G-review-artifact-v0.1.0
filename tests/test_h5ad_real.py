import hashlib
import json
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from argparse import Namespace

from bioframe.cli import (
    _benchmark_discovered_h5ad,
    _accept_delivery_release,
    _audit_delivery_acceptance_spec,
    _accept_delivery_release_spec,
    _audit_delivery_baseline,
    _audit_delivery_drift,
    _archive_delivery_evidence,
    _build_delivery_dashboard,
    _build_delivery_acceptance_report,
    _build_delivery_acceptance_spec,
    _build_delivery_acceptance_spec_audit,
    _build_delivery_acceptance_report_from_spec,
    _build_delivery_baseline_promotion,
    _build_delivery_baseline_drift_report,
    _build_delivery_baseline_archive,
    _build_delivery_baseline_archive_verification,
    _build_delivery_package_verification,
    _build_delivery_release_manifest,
    _build_delivery_release_manifest_verification,
    _build_delivery_release_handoff,
    _build_delivery_release_archive,
    _build_delivery_release_archive_verification,
    _build_delivery_release_dir_archive,
    _build_delivery_release_dir_archive_verification,
    _build_delivery_release_index_verification,
    _build_delivery_release_pipeline,
    _build_delivery_release_summary,
    _build_delivery_release_summary_comparison,
    _build_delivery_source_audit,
    _build_delivery_drift_report,
    _build_delivery_evidence_archive,
    _build_delivery_evidence_archive_verification,
    _build_delivery_evidence_index,
    _build_delivery_evidence_verification,
    _deliver_h5ad,
    _verify_delivery_evidence_archive,
    _discover_h5ad,
    _delivery_package_verification_markdown,
    _package_delivery_evidence,
    _promote_delivery_baseline,
    _quick_h5ad_record,
    _verify_delivery_evidence,
    _verify_delivery_package,
    _summarize_deliveries,
    _write_delivery_acceptance_spec,
)
from bioframe.h5ad import inspect_h5ad
from bioframe.roundtrip import check_interop_plan


class RealH5adInspectTest(unittest.TestCase):
    def test_inspect_real_h5ad_fixture(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "fixture.h5ad"
            adata = ad.AnnData(
                X=np.array([[1, 0], [0, 2]], dtype=np.float32),
                obs=pd.DataFrame({"cell_type": ["T", "B"]}, index=["cell_1", "cell_2"]),
                var=pd.DataFrame({"feature_name": ["A", "B"]}, index=["gene_A", "gene_B"]),
            )
            adata.layers["counts"] = np.array([[1, 0], [0, 2]], dtype=np.int32)
            adata.obsm["spatial"] = np.array([[0.0, 1.0], [2.0, 3.0]], dtype=np.float64)
            adata.uns["schema_probe"] = {"value": 1}
            adata.write_h5ad(path)

            plan = inspect_h5ad(path, dataset_id="fixture")
            result = check_interop_plan(plan)

            self.assertFalse(plan.is_blocked)
            self.assertTrue(result.ok, result.failures)
            source_paths = {entry.source_path for entry in plan.source_map}
            self.assertIn("X", source_paths)
            self.assertIn("layers/counts", source_paths)
            self.assertIn("obsm/spatial", source_paths)
            self.assertIn("uns/schema_probe", source_paths)

    def test_discover_h5ad_reports_quick_shape_metadata(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "target_1m_fixture.h5ad"
            adata = ad.AnnData(
                X=np.ones((3, 4), dtype=np.float32),
                obs=pd.DataFrame(index=["cell_1", "cell_2", "cell_3"]),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3", "gene_4"]),
            )
            adata.obsm["X_umap"] = np.ones((3, 2), dtype=np.float32)
            adata.write_h5ad(path)
            output = root / "discover.json"

            with redirect_stdout(StringIO()):
                code = _discover_h5ad(
                    [root],
                    min_size_bytes=0,
                    min_obs=0,
                    min_vars=0,
                    target_obs=3,
                    target_tolerance=0,
                    filename_contains=("target",),
                    ignore_invalid=False,
                    include_sha256=False,
                    output_json=output,
                )

            self.assertEqual(code, 0)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["count"], 1)
            record = report["records"][0]
            self.assertEqual(record["n_obs"], 3)
            self.assertEqual(record["n_vars"], 4)
            self.assertEqual(record["x_shape"], [3, 4])
            self.assertEqual(record["obsm_keys"], ["X_umap"])
            self.assertEqual(record["source_scale_class"], "toy_under_10k")
            self.assertEqual(record["source_provenance_kind"], "local_h5ad")
            self.assertEqual(record["target_delta_obs"], 0)
            self.assertIn("modified_time_ns", record)
            self.assertIn("modified_time_utc", record)
            self.assertNotIn("sha256", record)

    def test_discover_h5ad_reports_target_misses_for_near_scale_files(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "near_target_fixture.h5ad"
            ad.AnnData(
                X=np.ones((3, 4), dtype=np.float32),
                obs=pd.DataFrame(index=["cell_1", "cell_2", "cell_3"]),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3", "gene_4"]),
            ).write_h5ad(path)
            output = root / "discover_target_miss.json"

            with redirect_stdout(StringIO()):
                code = _discover_h5ad(
                    [root],
                    min_size_bytes=0,
                    min_obs=0,
                    min_vars=0,
                    target_obs=5,
                    target_tolerance=0,
                    filename_contains=(),
                    ignore_invalid=False,
                    include_sha256=False,
                    output_json=output,
                )

            self.assertEqual(code, 0)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["count"], 0)
            self.assertEqual(report["target_miss_count"], 1)
            miss = report["target_misses"][0]
            self.assertEqual(miss["n_obs"], 3)
            self.assertEqual(miss["target_obs"], 5)
            self.assertEqual(miss["target_delta_obs"], -2)
            self.assertEqual(miss["target_abs_delta_obs"], 2)
            self.assertEqual(miss["source_provenance_kind"], "local_h5ad")

    def test_discover_h5ad_can_include_sha256_evidence(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "fingerprinted_fixture.h5ad"
            ad.AnnData(
                X=np.ones((2, 3), dtype=np.float32),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3"]),
            ).write_h5ad(path)
            output = root / "discover_sha256.json"

            with redirect_stdout(StringIO()):
                _discover_h5ad(
                    [root],
                    min_size_bytes=0,
                    min_obs=0,
                    min_vars=0,
                    target_obs=None,
                    target_tolerance=0,
                    filename_contains=(),
                    ignore_invalid=False,
                    include_sha256=True,
                    output_json=output,
                )

            report = json.loads(output.read_text(encoding="utf-8"))
            record = report["records"][0]
            expected = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(record["sha256"], expected)
            self.assertTrue(report["filters"]["sha256"])

    def test_audit_delivery_source_matches_summary_without_sha256(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "source_fixture.h5ad"
            ad.AnnData(
                X=np.ones((2, 3), dtype=np.float32),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3"]),
            ).write_h5ad(path)
            source_record = _quick_h5ad_record(path)
            summary = root / "delivery_summary.json"
            summary.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "dataset_id": "fixture",
                        "source": {
                            "path": source_record["path"],
                            "name": source_record["name"],
                            "size_bytes": source_record["size_bytes"],
                            "modified_time_utc": source_record["modified_time_utc"],
                            "n_obs": source_record["n_obs"],
                            "n_vars": source_record["n_vars"],
                            "x_shape": source_record["x_shape"],
                            "raw_x_shape": source_record["raw_x_shape"],
                            "sha256": None,
                        },
                    }
                ),
                encoding="utf-8",
            )

            audit = _build_delivery_source_audit(summary, include_sha256=False)
            self.assertEqual(audit["status"], "pass", audit["failures"])
            self.assertEqual(audit["dataset_id"], "fixture")
            self.assertTrue(any(check["field"] == "sha256" and check["status"] == "skip" for check in audit["checks"]))

            bad_summary = json.loads(summary.read_text(encoding="utf-8"))
            bad_summary["source"]["size_bytes"] = 1
            summary.write_text(json.dumps(bad_summary), encoding="utf-8")
            bad = _build_delivery_source_audit(summary, include_sha256=False)
            self.assertEqual(bad["status"], "fail")
            self.assertIn("size_bytes:mismatch", bad["failures"])

    def test_discover_h5ad_reports_sparse_group_shape_metadata(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
            from scipy import sparse
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "sparse_fixture.h5ad"
            matrix = sparse.csr_matrix(np.eye(5, 7, dtype=np.float32))
            adata = ad.AnnData(
                X=matrix,
                obs=pd.DataFrame(index=[f"cell_{index}" for index in range(5)]),
                var=pd.DataFrame(index=[f"gene_{index}" for index in range(7)]),
            )
            adata.raw = adata
            adata.write_h5ad(path)
            output = root / "discover_sparse.json"

            with redirect_stdout(StringIO()):
                _discover_h5ad(
                    [path],
                    min_size_bytes=0,
                    min_obs=0,
                    min_vars=0,
                    target_obs=None,
                    target_tolerance=0,
                    filename_contains=(),
                    ignore_invalid=False,
                    include_sha256=False,
                    output_json=output,
                )

            report = json.loads(output.read_text(encoding="utf-8"))
            record = report["records"][0]
            self.assertEqual(record["x_shape"], [5, 7])
            self.assertEqual(record["raw_x_shape"], [5, 7])

    def test_discover_h5ad_can_filter_panel_by_feature_count(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            broad = root / "broad.h5ad"
            panel = root / "panel.h5ad"
            ad.AnnData(
                X=np.ones((10, 12), dtype=np.float32),
                obs=pd.DataFrame(index=[f"cell_{index}" for index in range(10)]),
                var=pd.DataFrame(index=[f"gene_{index}" for index in range(12)]),
            ).write_h5ad(broad)
            ad.AnnData(
                X=np.ones((10, 3), dtype=np.float32),
                obs=pd.DataFrame(index=[f"cell_{index}" for index in range(10)]),
                var=pd.DataFrame(index=[f"gene_{index}" for index in range(3)]),
            ).write_h5ad(panel)
            output = root / "discover_min_vars.json"

            with redirect_stdout(StringIO()):
                _discover_h5ad(
                    [root],
                    min_size_bytes=0,
                    min_obs=10,
                    min_vars=10,
                    target_obs=10,
                    target_tolerance=0,
                    filename_contains=(),
                    ignore_invalid=False,
                    include_sha256=False,
                    output_json=output,
                )

            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["count"], 1)
            self.assertEqual(report["records"][0]["name"], "broad.h5ad")

    def test_discover_h5ad_can_skip_tiny_invalid_download_artifacts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            invalid = root / "partial.h5ad"
            invalid.write_bytes(b"not an h5ad")
            output = root / "discover_invalid.json"

            with redirect_stdout(StringIO()):
                _discover_h5ad(
                    [root],
                    min_size_bytes=1024,
                    min_obs=0,
                    min_vars=0,
                    target_obs=None,
                    target_tolerance=0,
                    filename_contains=(),
                    ignore_invalid=True,
                    include_sha256=False,
                    output_json=output,
                )

            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["count"], 0)
            self.assertEqual(report["errors"], [])
            self.assertEqual(report["filters"]["min_size_bytes"], 1024)

    def test_benchmark_discovered_h5ad_reports_no_candidate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            output = root / "no_candidate.json"

            with redirect_stdout(StringIO()):
                code = _benchmark_discovered_h5ad(
                    Namespace(
                        roots=[root],
                        output_dir=root / "out.bioframe",
                        min_size_bytes=0,
                        min_obs=1,
                        min_vars=1,
                        target_obs=1_000_000,
                        target_tolerance=0,
                        filename_contains=[],
                        ignore_invalid=True,
                        sha256=False,
                        dataset_id=None,
                        delivery_profile="full",
                        row_group_size=50_000,
                        metadata_index="online",
                        online_iterations=1,
                        online_warmup=0,
                        online_filter_column=None,
                        feature_count=2,
                        max_selected_cells=2,
                        shard_size=8192,
                        n_length_bins=8,
                        metadata_columns=None,
                        split_columns=None,
                        val_fraction=0.0,
                        test_fraction=0.0,
                        split_seed=1,
                        training_workers=1,
                        training_batches_per_worker=1,
                        training_batch_size=2,
                        training_shuffle_window_shards=1,
                        training_sampling_mode="span",
                        training_local_window_size=None,
                        skip_training_benchmark=True,
                        roundtrip_export_path=None,
                        output_json=output,
                        max_analysis_storage_amp=1.3,
                        max_final_storage_amp=2.0,
                        max_training_storage_amp=2.0,
                        max_metadata_query_p95_ms=10.0,
                        max_matrix_slice_p95_ms=50.0,
                        max_spatial_window_p95_ms=20.0,
                        max_spatial_radius_p95_ms=50.0,
                        min_training_samples_per_second=50_000.0,
                        max_training_span_to_payload_ratio=4.0,
                        allow_training_risk_flags=False,
                    )
                )

            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(report["status"], "no_candidate")
            self.assertEqual(report["discovery"]["count"], 0)

    def test_deliver_h5ad_reports_no_candidate_without_creating_artifact(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            output_dir = root / "out.bioframe"
            output = root / "deliver_no_candidate.json"
            summary_json = root / "deliver_no_candidate_summary.json"
            summary_md = root / "deliver_no_candidate_summary.md"

            with redirect_stdout(StringIO()):
                code = _deliver_h5ad(
                    _delivery_namespace(
                        roots=[root],
                        output_dir=output_dir,
                        min_obs=1,
                        min_vars=1,
                        target_obs=1_000_000,
                        output_json=output,
                        summary_json=summary_json,
                        summary_md=summary_md,
                    )
                )

            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(report["status"], "no_candidate")
            self.assertEqual(report["delivery_mode"], "discovery_only")
            self.assertFalse((output_dir / "manifest.json").exists())
            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "no_candidate")
            self.assertEqual(summary["delivery_mode"], "discovery_only")
            self.assertIn("python_version", summary["runtime_environment"])
            self.assertIn("BioFrame Delivery Summary", summary_md.read_text(encoding="utf-8"))

    def test_deliver_h5ad_refuses_when_min_free_space_is_unmet(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "delivery_fixture.h5ad"
            output_dir = root / "delivery.bioframe"
            report_path = root / "delivery_report.json"
            summary_json = root / "delivery_summary.json"
            ad.AnnData(
                X=np.array([[1, 0], [0, 2]], dtype=np.float32),
                obs=pd.DataFrame(index=["cell_1", "cell_2"]),
                var=pd.DataFrame(index=["gene_1", "gene_2"]),
            ).write_h5ad(source)

            with redirect_stdout(StringIO()):
                code = _deliver_h5ad(
                    _delivery_namespace(
                        roots=[source],
                        output_dir=output_dir,
                        min_obs=2,
                        min_vars=2,
                        min_free_bytes=10**30,
                        output_json=report_path,
                        summary_json=summary_json,
                    )
                )

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(code, 1)
            self.assertEqual(report["status"], "blocked_storage_preflight")
            self.assertEqual(report["storage_preflight"]["status"], "low_space")
            self.assertFalse((output_dir / "manifest.json").exists())
            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "blocked_storage_preflight")
            self.assertEqual(summary["storage_preflight"]["status"], "low_space")

    def test_deliver_h5ad_builds_then_reuses_existing_artifact(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "delivery_fixture.h5ad"
            output_dir = root / "delivery.bioframe"
            report_path = root / "delivery_report.json"
            reuse_report_path = root / "delivery_reuse_report.json"
            summary_json = root / "delivery_summary.json"
            summary_md = root / "delivery_summary.md"
            reuse_summary_json = root / "delivery_reuse_summary.json"
            reuse_summary_md = root / "delivery_reuse_summary.md"
            export_path = root / "delivery_roundtrip.h5ad"
            ad.AnnData(
                X=np.array([[1, 0, 2], [0, 3, 0], [4, 0, 5]], dtype=np.float32),
                obs=pd.DataFrame({"cell_type": ["T", "B", "T"]}, index=["cell_1", "cell_2", "cell_3"]),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3"]),
            ).write_h5ad(source)

            with redirect_stdout(StringIO()):
                code = _deliver_h5ad(
                    _delivery_namespace(
                        roots=[source],
                        output_dir=output_dir,
                        min_obs=3,
                        min_vars=3,
                        dataset_id="delivery_fixture",
                        online_filter_column="cell_type",
                        roundtrip_export_path=export_path,
                        output_json=report_path,
                        summary_json=summary_json,
                        summary_md=summary_md,
                    )
                )
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(code, 0, report)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["delivery_mode"], "build_or_rebuild_artifact")
            self.assertTrue((output_dir / "manifest.json").exists())
            self.assertTrue(export_path.exists())
            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "ok")
            self.assertEqual(summary["source"]["x_shape"], [3, 3])
            self.assertEqual(summary["metrics"]["roundtrip_ok"], True)
            self.assertIn("| shape | 3 x 3 |", summary_md.read_text(encoding="utf-8"))

            with redirect_stdout(StringIO()):
                reuse_code = _deliver_h5ad(
                    _delivery_namespace(
                        roots=[source],
                        output_dir=output_dir,
                        min_obs=3,
                        min_vars=3,
                        dataset_id="delivery_fixture",
                        online_filter_column="cell_type",
                        roundtrip_export_path=export_path,
                        output_json=reuse_report_path,
                        summary_json=reuse_summary_json,
                        summary_md=reuse_summary_md,
                    )
                )
            reuse_report = json.loads(reuse_report_path.read_text(encoding="utf-8"))
            self.assertEqual(reuse_code, 0, reuse_report)
            self.assertEqual(reuse_report["status"], "ok")
            self.assertEqual(reuse_report["delivery_mode"], "reuse_existing_artifact")
            self.assertEqual(reuse_report["discovery"]["candidate_count"], 1)
            reuse_summary = json.loads(reuse_summary_json.read_text(encoding="utf-8"))
            self.assertEqual(reuse_summary["delivery_mode"], "reuse_existing_artifact")
            self.assertEqual(reuse_summary["candidate_count"], 1)
            self.assertIn("reuse_existing_artifact", reuse_summary_md.read_text(encoding="utf-8"))

    def test_deliver_h5ad_minimal_profile_skips_analysis_and_training_layouts(self):
        try:
            import anndata as ad
            import numpy as np
            import pandas as pd
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional interop dependency missing: {exc.name}")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source = root / "minimal_profile_fixture.h5ad"
            output_dir = root / "minimal_profile.bioframe"
            report_path = root / "minimal_profile_report.json"
            summary_json = root / "minimal_profile_summary.json"
            summary_md = root / "minimal_profile_summary.md"
            export_path = root / "minimal_profile_roundtrip.h5ad"
            ad.AnnData(
                X=np.array([[1, 0, 2], [0, 3, 0], [4, 0, 5]], dtype=np.float32),
                obs=pd.DataFrame({"cell_type": ["T", "B", "T"]}, index=["cell_1", "cell_2", "cell_3"]),
                var=pd.DataFrame(index=["gene_1", "gene_2", "gene_3"]),
            ).write_h5ad(source)

            with redirect_stdout(StringIO()):
                code = _deliver_h5ad(
                    _delivery_namespace(
                        roots=[source],
                        output_dir=output_dir,
                        min_obs=3,
                        min_vars=3,
                        dataset_id="minimal_profile_fixture",
                        delivery_profile="minimal",
                        roundtrip_export_path=export_path,
                        output_json=report_path,
                        summary_json=summary_json,
                        summary_md=summary_md,
                    )
                )

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(code, 0, report)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["summary"]["delivery_profile"], "minimal")
            self.assertEqual(report["steps"]["optimize_analysis"]["status"], "skip")
            self.assertEqual(report["steps"]["online_query"]["status"], "skip")
            self.assertEqual(report["steps"]["training_shards"]["status"], "skip")
            self.assertTrue((output_dir / "matrices" / "X.csr.zarr").exists())
            self.assertFalse((output_dir / "matrices" / "X.csc.zarr").exists())
            self.assertFalse((output_dir / "training_shards").exists())
            self.assertTrue(export_path.exists())

            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["delivery_profile"], "minimal")
            self.assertEqual(summary["metrics"]["delivery_profile"], "minimal")
            self.assertIsNone(summary["metrics"]["final_analysis_profile_storage_amp"])
            self.assertIsNone(summary["metrics"]["final_training_profile_storage_amp"])
            self.assertIn("metadata_query_p95_ms", summary["skipped_gates"])
            self.assertIn("training_split_leakage", summary["skipped_gates"])
            self.assertIn("| delivery profile | minimal |", summary_md.read_text(encoding="utf-8"))

    def test_summarize_deliveries_combines_quality_and_metric_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first = root / "first_summary.json"
            second = root / "second_summary.json"
            dashboard_json = root / "dashboard.json"
            dashboard_md = root / "dashboard.md"
            first.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "delivery_mode": "reuse_existing_artifact",
                        "dataset_id": "h5ad_815k",
                        "quality_status": "pass",
                        "failed_gates": [],
                        "skipped_gates": ["spatial_window_p95_ms"],
                        "runtime_environment": {
                            "python_version": "3.12.0",
                            "platform": "testOS",
                            "cpu_count": 8,
                            "packages": {"anndata": "1.0", "numpy": "2.0"},
                        },
                        "source": {"path": "/data/a.h5ad", "x_shape": [815769, 35477]},
                        "metrics": {
                            "metadata_query_p95_ms": 2.5,
                            "matrix_slice_p95_ms": 13.8,
                            "training_samples_per_second": 101000.0,
                            "roundtrip_ok": True,
                            "final_storage_amp": 4.0,
                            "training_risk_flags": [],
                        },
                    }
                ),
                encoding="utf-8",
            )
            second.write_text(
                json.dumps(
                    {
                        "status": "ok",
                        "delivery_mode": "reuse_existing_artifact",
                        "dataset_id": "xenium_1m",
                        "quality_status": "pass",
                        "failed_gates": [],
                        "skipped_gates": ["training_risk_flags"],
                        "source": {"path": "/data/xenium", "n_obs": 1_000_000, "n_vars": 543},
                        "metrics": {
                            "metadata_query_p95_ms": 2.1,
                            "matrix_slice_p95_ms": 35.4,
                            "spatial_window_p95_ms": 56.0,
                            "training_samples_per_second": 253000.0,
                            "roundtrip_ok": None,
                            "final_storage_amp": 7.9,
                            "training_risk_flags": ["metadata_imbalance:segmentation_method"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            dashboard = _build_delivery_dashboard([first, second])
            self.assertEqual(dashboard["dataset_count"], 2)
            self.assertEqual(dashboard["ready_count"], 2)
            self.assertEqual(dashboard["warning_count"], 2)
            self.assertEqual(dashboard["failure_count"], 0)
            self.assertEqual(dashboard["status_counts"], {"ok": 2})
            self.assertEqual(dashboard["datasets"][1]["source_shape"], [1_000_000, 543])
            self.assertEqual(dashboard["datasets"][0]["source_scale_class"], "large_500k_plus")
            self.assertEqual(dashboard["datasets"][0]["source_provenance_kind"], "local_h5ad")
            self.assertEqual(dashboard["datasets"][1]["source_scale_class"], "million_scale")
            self.assertEqual(dashboard["datasets"][0]["runtime_environment"]["python_version"], "3.12.0")

            with redirect_stdout(StringIO()):
                code = _summarize_deliveries(
                    Namespace(
                        summaries=[first, second],
                        output_json=dashboard_json,
                        output_md=dashboard_md,
                        require_ready=False,
                        require_no_warnings=False,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(dashboard_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["gate"]["status"], "not_requested")
            self.assertEqual(rendered["quality_status_counts"], {"pass": 2})
            text = dashboard_md.read_text(encoding="utf-8")
            self.assertIn("BioFrame Delivery Dashboard", text)
            self.assertIn("h5ad_815k", text)
            self.assertIn("xenium_1m", text)
            self.assertIn("## Runtime", text)
            self.assertIn("numpy=2.0", text)

            with redirect_stdout(StringIO()):
                strict_code = _summarize_deliveries(
                    Namespace(
                        summaries=[first, second],
                        output_json=dashboard_json,
                        output_md=dashboard_md,
                        require_ready=True,
                        require_no_warnings=True,
                    )
                )
            self.assertEqual(strict_code, 1)
            strict = json.loads(dashboard_json.read_text(encoding="utf-8"))
            self.assertEqual(strict["gate"]["status"], "fail")
            self.assertIn("h5ad_815k:skipped_gate=spatial_window_p95_ms", strict["gate"]["warnings"])

    def test_audit_delivery_drift_flags_metric_regressions(self):
        baseline = {
            "datasets": [
                {
                    "dataset_id": "h5ad_815k",
                    "metadata_query_p95_ms": 2.0,
                    "matrix_slice_p95_ms": 10.0,
                    "final_storage_amp": 4.0,
                    "final_analysis_profile_storage_amp": 1.5,
                    "final_training_profile_storage_amp": 1.6,
                    "training_samples_per_second": 100000.0,
                    "runtime_environment": {
                        "python_version": "3.12.0",
                        "platform": "testOS",
                        "cpu_count": 8,
                        "packages": {"anndata": "1", "numpy": "2", "pandas": "2", "pyarrow": "1", "scipy": "1", "zarr": "3"},
                    },
                }
            ]
        }
        current = {
            "datasets": [
                {
                    "dataset_id": "h5ad_815k",
                    "metadata_query_p95_ms": 3.0,
                    "matrix_slice_p95_ms": 10.0,
                    "final_storage_amp": 4.1,
                    "final_analysis_profile_storage_amp": 1.5,
                    "final_training_profile_storage_amp": 1.6,
                    "training_samples_per_second": 80000.0,
                    "runtime_environment": {
                        "python_version": "3.12.0",
                        "platform": "testOS",
                        "cpu_count": 8,
                        "packages": {"anndata": "1", "numpy": "2", "pandas": "2", "pyarrow": "1", "scipy": "1", "zarr": "3"},
                    },
                }
            ]
        }

        same = _build_delivery_drift_report(
            baseline,
            baseline,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.05,
            min_throughput_ratio=0.90,
            require_same_runtime=True,
        )
        self.assertEqual(same["status"], "pass")

        drift = _build_delivery_drift_report(
            baseline,
            current,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.05,
            min_throughput_ratio=0.90,
            require_same_runtime=True,
        )
        self.assertEqual(drift["status"], "fail")
        self.assertIn("h5ad_815k:metadata_query_p95_ms:ratio=1.5", drift["failures"])
        self.assertIn("h5ad_815k:training_samples_per_second:ratio=0.8", drift["failures"])

    def test_audit_delivery_drift_cli_writes_report(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            baseline = root / "baseline.json"
            current = root / "current.json"
            output_json = root / "drift.json"
            output_md = root / "drift.md"
            dashboard = {
                "datasets": [
                    {
                        "dataset_id": "fixture",
                        "metadata_query_p95_ms": 1.0,
                        "matrix_slice_p95_ms": 2.0,
                        "final_storage_amp": 3.0,
                        "training_samples_per_second": 50000.0,
                    }
                ]
            }
            baseline.write_text(json.dumps(dashboard), encoding="utf-8")
            current.write_text(json.dumps(dashboard), encoding="utf-8")

            with redirect_stdout(StringIO()):
                code = _audit_delivery_drift(
                    Namespace(
                        baseline_dashboard=baseline,
                        current_dashboard=current,
                        output_json=output_json,
                        output_md=output_md,
                        max_latency_regression_ratio=1.25,
                        max_storage_regression_ratio=1.05,
                        min_throughput_ratio=0.90,
                        require_same_runtime=False,
                    )
                )
            self.assertEqual(code, 0)
            report = json.loads(output_json.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "pass")
            self.assertIn("BioFrame Delivery Drift Audit", output_md.read_text(encoding="utf-8"))

    def test_audit_delivery_baseline_uses_manifest_and_detects_tampering(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_dashboard = root / "dashboard.json"
            current_dashboard = root / "current.json"
            baseline_dir = root / "baseline"
            output_json = root / "baseline_drift.json"
            output_md = root / "baseline_drift.md"
            dashboard = {
                "dataset_count": 1,
                "ready_count": 1,
                "warning_count": 0,
                "failure_count": 0,
                "gate": {"status": "pass"},
                "datasets": [
                    {
                        "dataset_id": "fixture",
                        "metadata_query_p95_ms": 1.0,
                        "matrix_slice_p95_ms": 2.0,
                        "final_storage_amp": 1.1,
                        "training_samples_per_second": 50000.0,
                    }
                ],
            }
            source_dashboard.write_text(json.dumps(dashboard), encoding="utf-8")
            current_dashboard.write_text(json.dumps(dashboard), encoding="utf-8")
            promotion = _build_delivery_baseline_promotion(
                dashboard_path=source_dashboard,
                baseline_dir=baseline_dir,
                acceptance_spec=None,
                release_id="baseline-release",
                replace=False,
                require_no_warnings=False,
            )
            self.assertEqual(promotion["status"], "pass")

            report = _build_delivery_baseline_drift_report(
                baseline_dir=baseline_dir,
                current_dashboard=current_dashboard,
                max_latency_regression_ratio=1.25,
                max_storage_regression_ratio=1.05,
                min_throughput_ratio=0.90,
                require_same_runtime=False,
            )
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["baseline_manifest_status"], "pass")
            self.assertEqual(report["baseline_manifest"]["dataset_ids"], ["fixture"])

            with redirect_stdout(StringIO()):
                code = _audit_delivery_baseline(
                    Namespace(
                        baseline_dir=baseline_dir,
                        current_dashboard=current_dashboard,
                        output_json=output_json,
                        output_md=output_md,
                        max_latency_regression_ratio=1.25,
                        max_storage_regression_ratio=1.05,
                        min_throughput_ratio=0.90,
                        require_same_runtime=False,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(output_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["baseline_manifest_status"], "pass")
            self.assertIn("BioFrame Delivery Drift Audit", output_md.read_text(encoding="utf-8"))

            tampered_dashboard = json.loads((baseline_dir / "delivery_dashboard.json").read_text(encoding="utf-8"))
            tampered_dashboard["dataset_count"] = 2
            (baseline_dir / "delivery_dashboard.json").write_text(json.dumps(tampered_dashboard), encoding="utf-8")
            tampered = _build_delivery_baseline_drift_report(
                baseline_dir=baseline_dir,
                current_dashboard=current_dashboard,
                max_latency_regression_ratio=1.25,
                max_storage_regression_ratio=1.05,
                min_throughput_ratio=0.90,
                require_same_runtime=False,
            )
            self.assertEqual(tampered["status"], "fail")
            self.assertIn("baseline_dashboard_sha256_mismatch", tampered["failures"])

    def test_package_delivery_evidence_indexes_artifacts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary = root / "summary.json"
            source_audit = root / "source_audit.json"
            discovery = root / "discovery.json"
            dashboard = root / "dashboard.json"
            drift = root / "drift.json"
            output_json = root / "evidence.json"
            output_md = root / "evidence.md"
            bundle_dir = root / "bundle"
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "failed_gates": [],
                        "skipped_gates": [],
                        "source": {"x_shape": [10, 20]},
                    }
                ),
                encoding="utf-8",
            )
            dashboard.write_text(
                json.dumps(
                    {
                        "dataset_count": 1,
                        "ready_count": 1,
                        "warning_count": 0,
                        "failure_count": 0,
                        "gate": {"status": "pass"},
                    }
                ),
                encoding="utf-8",
            )
            drift.write_text(json.dumps({"status": "pass", "failures": [], "warnings": []}), encoding="utf-8")
            source_audit.write_text(
                json.dumps(
                    {
                        "schema_version": "bioframe.delivery_source_audit.v1",
                        "dataset_id": "fixture",
                        "status": "pass",
                        "include_sha256": False,
                        "failures": [],
                        "warnings": [],
                    }
                ),
                encoding="utf-8",
            )
            discovery.write_text(
                json.dumps(
                    {
                        "roots": [str(root)],
                        "filters": {"target_obs": 1_000_000, "target_tolerance": 0, "min_obs": 500_000},
                        "count": 0,
                        "target_miss_count": 1,
                        "records": [],
                        "target_misses": [
                            {
                                "name": "near_815k.h5ad",
                                "path": "/data/near_815k.h5ad",
                                "n_obs": 815_769,
                                "n_vars": 35_477,
                                "x_shape": [815_769, 35_477],
                                "source_scale_class": "large_500k_plus",
                                "source_provenance_kind": "local_h5ad",
                                "target_obs": 1_000_000,
                                "target_delta_obs": -184_231,
                                "target_abs_delta_obs": 184_231,
                                "target_delta_fraction": -0.184231,
                            }
                        ],
                        "errors": [],
                    }
                ),
                encoding="utf-8",
            )

            evidence = _build_delivery_evidence_index(
                dashboard_path=dashboard,
                summary_paths=[summary],
                drift_report_path=drift,
                source_audit_paths=[source_audit],
                discovery_report_paths=[discovery],
                release_id="test-release",
                bundle_dir=bundle_dir,
            )
            self.assertEqual(evidence["status"], "pass")
            self.assertEqual(evidence["summaries"][0]["source_shape"], [10, 20])
            self.assertEqual(evidence["source_audits"][0]["status"], "pass")
            self.assertEqual(evidence["discovery_reports"][0]["target_obs"], 1_000_000)
            self.assertEqual(evidence["discovery_reports"][0]["target_miss_count"], 1)
            self.assertEqual(evidence["discovery_reports"][0]["top_target_misses"][0]["target_delta_obs"], -184_231)
            self.assertEqual(len(evidence["artifacts"]), 5)
            self.assertEqual(len(evidence["bundle_artifacts"]), 5)
            self.assertTrue((bundle_dir / "artifacts" / "summary.json").exists())
            self.assertTrue((bundle_dir / "artifacts" / "source_audit.json").exists())
            self.assertTrue((bundle_dir / "artifacts" / "discovery.json").exists())
            self.assertRegex(evidence["artifacts"][0]["sha256"], r"^[0-9a-f]{64}$")

            with redirect_stdout(StringIO()):
                code = _package_delivery_evidence(
                    Namespace(
                        dashboard=dashboard,
                        summary=[summary],
                        source_audit=[source_audit],
                        discovery_report=[discovery],
                        drift_report=drift,
                        output_json=output_json,
                        output_md=output_md,
                        release_id="test-release",
                        bundle_dir=bundle_dir,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(output_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["release_id"], "test-release")
            self.assertEqual(rendered["bundle_artifacts"][0]["bundle_relative_path"], "artifacts/dashboard.json")
            self.assertIn("BioFrame Delivery Evidence Index", output_md.read_text(encoding="utf-8"))
            self.assertTrue((bundle_dir / "delivery_evidence.json").exists())
            self.assertTrue((bundle_dir / "delivery_evidence.md").exists())
            self.assertTrue((bundle_dir / "delivery_acceptance_spec.json").exists())
            bundle_readme = (bundle_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("BioFrame Delivery Evidence Bundle", bundle_readme)
            self.assertIn("verify-delivery-package . --require-no-warnings", bundle_readme)
            self.assertIn("verify-delivery-evidence delivery_evidence.json", bundle_readme)
            self.assertIn("accept-delivery-release-spec delivery_acceptance_spec.json", bundle_readme)
            bundle_acceptance = _build_delivery_acceptance_report_from_spec(bundle_dir / "delivery_acceptance_spec.json")
            self.assertEqual(bundle_acceptance["status"], "pass")
            self.assertEqual(bundle_acceptance["spec"]["artifacts"]["bundle_dir"], str(bundle_dir))

    def test_verify_delivery_evidence_detects_bundle_tampering(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            verification_json = root / "verification.json"
            verification_md = root / "verification.md"
            bundle_dir = root / "bundle"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                package_code = _package_delivery_evidence(
                    Namespace(
                        dashboard=dashboard,
                        summary=[summary],
                        drift_report=None,
                        output_json=evidence_json,
                        output_md=None,
                        release_id="verify-release",
                        bundle_dir=bundle_dir,
                    )
                )
            self.assertEqual(package_code, 0)
            report = _build_delivery_evidence_verification(evidence_json, bundle_dir=bundle_dir, prefer_bundle=True)
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["bundle_acceptance_status"], "pass")
            bundle_report = _build_delivery_evidence_verification(
                bundle_dir / "delivery_evidence.json",
                bundle_dir=bundle_dir,
                prefer_bundle=True,
            )
            self.assertEqual(bundle_report["status"], "pass")
            self.assertEqual(bundle_report["bundle_acceptance_status"], "pass")

            (bundle_dir / "artifacts" / "summary.json").write_text("tampered", encoding="utf-8")
            tampered = _build_delivery_evidence_verification(evidence_json, bundle_dir=bundle_dir, prefer_bundle=True)
            self.assertEqual(tampered["status"], "fail")
            self.assertEqual(tampered["bundle_acceptance_status"], "fail")
            self.assertTrue(any("sha256_mismatch" in item for item in tampered["failures"]))

            with redirect_stdout(StringIO()):
                verify_code = _verify_delivery_evidence(
                    Namespace(
                        evidence_json=evidence_json,
                        bundle_dir=bundle_dir,
                        prefer_bundle=True,
                        output_json=verification_json,
                        output_md=verification_md,
                    )
            )
            self.assertEqual(verify_code, 1)
            self.assertIn("BioFrame Delivery Evidence Verification", verification_md.read_text(encoding="utf-8"))
            self.assertIn("bundle acceptance", verification_md.read_text(encoding="utf-8"))

    def test_archive_delivery_evidence_writes_verified_tarball(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            archive_path = root / "delivery_evidence_bundle.tar.gz"
            archive_json = root / "archive.json"
            archive_md = root / "archive.md"
            bundle_dir = root / "bundle"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                package_code = _package_delivery_evidence(
                    Namespace(
                        dashboard=dashboard,
                        summary=[summary],
                        drift_report=None,
                        output_json=evidence_json,
                        output_md=None,
                        release_id="archive-release",
                        bundle_dir=bundle_dir,
                    )
                )
            self.assertEqual(package_code, 0)

            report = _build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=archive_path)
            self.assertEqual(report["status"], "pass")
            self.assertTrue(archive_path.exists())
            self.assertRegex(report["archive"]["sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(report["verification_status"], "pass")
            self.assertGreaterEqual(report["file_count"], 4)
            with tarfile.open(archive_path, "r:gz") as tar:
                names = set(tar.getnames())
            self.assertIn("bundle/delivery_evidence.json", names)
            self.assertIn("bundle/README.md", names)
            self.assertIn("bundle/artifacts/summary.json", names)

            archive_path.unlink()
            with redirect_stdout(StringIO()):
                archive_code = _archive_delivery_evidence(
                    Namespace(
                        bundle_dir=bundle_dir,
                        archive_path=archive_path,
                        output_json=archive_json,
                        output_md=archive_md,
                    )
                )
            self.assertEqual(archive_code, 0)
            rendered = json.loads(archive_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["status"], "pass")
            self.assertIn("BioFrame Delivery Evidence Archive", archive_md.read_text(encoding="utf-8"))

    def test_verify_delivery_evidence_archive_replays_bundle_verification(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            bundle_dir = root / "bundle"
            archive_path = root / "delivery_evidence_bundle.tar.gz"
            verification_json = root / "archive_verification.json"
            verification_md = root / "archive_verification.md"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    _package_delivery_evidence(
                        Namespace(
                            dashboard=dashboard,
                            summary=[summary],
                            drift_report=None,
                            output_json=evidence_json,
                            output_md=None,
                            release_id="archive-verify-release",
                            bundle_dir=bundle_dir,
                        )
                    ),
                    0,
                )
            archive = _build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=archive_path)
            self.assertEqual(archive["status"], "pass")
            expected_sha = archive["archive"]["sha256"]
            report = _build_delivery_evidence_archive_verification(
                archive_path=archive_path,
                expected_sha256=expected_sha,
            )
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["bundle_verification_status"], "pass")
            self.assertEqual(report["bundle_acceptance_status"], "pass")
            self.assertEqual(report["member_count"], archive["file_count"])

            mismatch = _build_delivery_evidence_archive_verification(
                archive_path=archive_path,
                expected_sha256="0" * 64,
            )
            self.assertEqual(mismatch["status"], "fail")
            self.assertIn("archive_sha256_mismatch", mismatch["failures"])

            with redirect_stdout(StringIO()):
                code = _verify_delivery_evidence_archive(
                    Namespace(
                        archive_path=archive_path,
                        expected_sha256=expected_sha,
                        output_json=verification_json,
                        output_md=verification_md,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(verification_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["status"], "pass")
            self.assertEqual(rendered["bundle_acceptance_status"], "pass")
            self.assertIn("BioFrame Delivery Evidence Archive Verification", verification_md.read_text(encoding="utf-8"))
            self.assertIn("bundle acceptance", verification_md.read_text(encoding="utf-8"))

    def test_verify_delivery_evidence_archive_rejects_unsafe_member_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            archive_path = root / "unsafe.tar.gz"
            payload = root / "payload.txt"
            payload.write_text("unsafe", encoding="utf-8")
            with tarfile.open(archive_path, "w:gz") as tar:
                tar.add(payload, arcname="../payload.txt")
            report = _build_delivery_evidence_archive_verification(
                archive_path=archive_path,
                expected_sha256=None,
            )
            self.assertEqual(report["status"], "fail")
            self.assertTrue(any("archive_read_error" in item for item in report["failures"]))

    def test_accept_delivery_release_combines_dashboard_drift_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            drift = root / "drift.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            bundle_dir = root / "bundle"
            archive_path = root / "delivery_evidence_bundle.tar.gz"
            acceptance_json = root / "acceptance.json"
            acceptance_md = root / "acceptance.md"
            dashboard.write_text(
                json.dumps(
                    {
                        "dataset_count": 1,
                        "ready_count": 1,
                        "warning_count": 0,
                        "failure_count": 0,
                        "gate": {"status": "pass"},
                    }
                ),
                encoding="utf-8",
            )
            drift.write_text(json.dumps({"status": "pass", "failures": [], "warnings": []}), encoding="utf-8")
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    _package_delivery_evidence(
                        Namespace(
                            dashboard=dashboard,
                            summary=[summary],
                            drift_report=drift,
                            output_json=evidence_json,
                            output_md=None,
                            release_id="accept-release",
                            bundle_dir=bundle_dir,
                        )
                    ),
                    0,
                )
            archive = _build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=archive_path)
            self.assertEqual(archive["status"], "pass")
            report = _build_delivery_acceptance_report(
                dashboard_path=dashboard,
                drift_report_path=drift,
                evidence_json=bundle_dir / "delivery_evidence.json",
                bundle_dir=bundle_dir,
                archive_path=archive_path,
                expected_archive_sha256=archive["archive"]["sha256"],
                handoff_package=None,
                expected_handoff_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(report["status"], "pass")
            self.assertEqual([item["name"] for item in report["checks"]], ["dashboard", "drift", "evidence_bundle", "evidence_archive"])
            with redirect_stdout(StringIO()):
                code = _accept_delivery_release(
                    Namespace(
                        dashboard=dashboard,
                        drift_report=drift,
                        evidence_json=bundle_dir / "delivery_evidence.json",
                        bundle_dir=bundle_dir,
                        archive_path=archive_path,
                        expected_archive_sha256=archive["archive"]["sha256"],
                        handoff_package=None,
                        expected_handoff_sha256=None,
                        require_no_warnings=False,
                        output_json=acceptance_json,
                        output_md=acceptance_md,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(acceptance_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["status"], "pass")
            self.assertIn("BioFrame Delivery Acceptance", acceptance_md.read_text(encoding="utf-8"))

            warning_dashboard = root / "warning_dashboard.json"
            warning_dashboard.write_text(
                json.dumps(
                    {
                        "dataset_count": 1,
                        "ready_count": 1,
                        "warning_count": 1,
                        "failure_count": 0,
                        "gate": {"status": "pass"},
                    }
                ),
                encoding="utf-8",
            )
            strict = _build_delivery_acceptance_report(
                dashboard_path=warning_dashboard,
                drift_report_path=None,
                evidence_json=None,
                bundle_dir=None,
                archive_path=None,
                expected_archive_sha256=None,
                handoff_package=None,
                expected_handoff_sha256=None,
                require_no_warnings=True,
            )
            self.assertEqual(strict["status"], "fail")
            self.assertIn("dashboard_warning_count=1", strict["failures"])

    def test_accept_delivery_release_spec_resolves_relative_artifacts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            drift = root / "drift.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            bundle_dir = root / "bundle"
            archive_path = root / "delivery_evidence_bundle.tar.gz"
            acceptance_json = root / "acceptance_from_spec.json"
            acceptance_md = root / "acceptance_from_spec.md"
            spec_json = root / "delivery_acceptance_spec.json"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            drift.write_text(json.dumps({"status": "pass", "failures": [], "warnings": []}), encoding="utf-8")
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    _package_delivery_evidence(
                        Namespace(
                            dashboard=dashboard,
                            summary=[summary],
                            drift_report=drift,
                            output_json=evidence_json,
                            output_md=None,
                            release_id="accept-spec-release",
                            bundle_dir=bundle_dir,
                        )
                    ),
                    0,
                )
            archive = _build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=archive_path)
            self.assertEqual(archive["status"], "pass")
            spec_json.write_text(
                json.dumps(
                    {
                        "schema_version": "bioframe.delivery_acceptance_spec.v1",
                        "release_id": "accept-spec-release",
                        "require_no_warnings": False,
                        "artifacts": {
                            "dashboard": "dashboard.json",
                            "drift_report": "drift.json",
                            "evidence_json": "bundle/delivery_evidence.json",
                            "bundle_dir": "bundle",
                            "archive_path": "delivery_evidence_bundle.tar.gz",
                            "expected_archive_sha256": archive["archive"]["sha256"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            report = _build_delivery_acceptance_report_from_spec(spec_json)
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["spec"]["release_id"], "accept-spec-release")
            self.assertEqual(report["spec"]["artifacts"]["dashboard"], str(dashboard))
            with redirect_stdout(StringIO()):
                code = _accept_delivery_release_spec(
                    Namespace(
                        spec_json=spec_json,
                        output_json=acceptance_json,
                        output_md=acceptance_md,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(acceptance_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["status"], "pass")
            self.assertIn("BioFrame Delivery Acceptance", acceptance_md.read_text(encoding="utf-8"))

            bad_spec = root / "bad_spec.json"
            bad_spec.write_text(json.dumps({"schema_version": "bioframe.delivery_acceptance_spec.v1"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                _build_delivery_acceptance_report_from_spec(bad_spec)

    def test_promote_delivery_baseline_requires_passing_gate_and_replace_for_overwrite(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            spec_json = root / "delivery_acceptance_spec.json"
            baseline_dir = root / "baseline"
            output_json = root / "promotion.json"
            output_md = root / "promotion.md"
            dashboard.write_text(
                json.dumps(
                    {
                        "dataset_count": 1,
                        "ready_count": 1,
                        "warning_count": 0,
                        "failure_count": 0,
                        "gate": {"status": "pass"},
                        "datasets": [{"dataset_id": "cellxgene_real_815k", "quality_status": "pass"}],
                    }
                ),
                encoding="utf-8",
            )
            spec_json.write_text(
                json.dumps(
                    {
                        "schema_version": "bioframe.delivery_acceptance_spec.v1",
                        "release_id": "real-public-pressure",
                        "require_no_warnings": False,
                        "artifacts": {"dashboard": "dashboard.json"},
                    }
                ),
                encoding="utf-8",
            )

            report = _build_delivery_baseline_promotion(
                dashboard_path=dashboard,
                baseline_dir=baseline_dir,
                acceptance_spec=spec_json,
                release_id="real-public-pressure",
                replace=False,
                require_no_warnings=False,
            )
            self.assertEqual(report["status"], "pass")
            self.assertTrue(report["promoted"])
            baseline_dashboard = baseline_dir / "delivery_dashboard.json"
            manifest = json.loads((baseline_dir / "baseline_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], "bioframe.delivery_baseline.v1")
            self.assertEqual(manifest["dataset_ids"], ["cellxgene_real_815k"])
            self.assertEqual(manifest["dashboard_sha256"], hashlib.sha256(baseline_dashboard.read_bytes()).hexdigest())

            duplicate = _build_delivery_baseline_promotion(
                dashboard_path=dashboard,
                baseline_dir=baseline_dir,
                acceptance_spec=spec_json,
                release_id="real-public-pressure",
                replace=False,
                require_no_warnings=False,
            )
            self.assertEqual(duplicate["status"], "fail")
            self.assertIn("baseline_exists_without_replace", duplicate["failures"])

            with redirect_stdout(StringIO()):
                code = _promote_delivery_baseline(
                    Namespace(
                        dashboard=dashboard,
                        baseline_dir=baseline_dir,
                        acceptance_spec=spec_json,
                        release_id="real-public-pressure",
                        replace=True,
                        require_no_warnings=False,
                        output_json=output_json,
                        output_md=output_md,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(output_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["status"], "pass")
            self.assertIn("BioFrame Delivery Baseline Promotion", output_md.read_text(encoding="utf-8"))

            warning_dashboard = root / "warning_dashboard.json"
            warning_dashboard.write_text(
                json.dumps(
                    {
                        "dataset_count": 1,
                        "ready_count": 1,
                        "warning_count": 1,
                        "failure_count": 0,
                        "gate": {"status": "pass"},
                        "datasets": [{"dataset_id": "fixture"}],
                    }
                ),
                encoding="utf-8",
            )
            strict = _build_delivery_baseline_promotion(
                dashboard_path=warning_dashboard,
                baseline_dir=root / "strict_baseline",
                acceptance_spec=None,
                release_id="strict-release",
                replace=False,
                require_no_warnings=True,
            )
            self.assertEqual(strict["status"], "fail")
            self.assertIn("dashboard_warning_count=1", strict["failures"])
            self.assertFalse((root / "strict_baseline" / "baseline_manifest.json").exists())

    def test_write_delivery_acceptance_spec_uses_archive_report_sha(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            drift = root / "drift.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            bundle_dir = root / "bundle"
            archive_path = root / "delivery_evidence_bundle.tar.gz"
            archive_report = root / "delivery_evidence_archive.json"
            spec_json = root / "delivery_acceptance_spec.json"
            generated_spec_json = root / "generated_delivery_acceptance_spec.json"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            drift.write_text(json.dumps({"status": "pass", "failures": [], "warnings": []}), encoding="utf-8")
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    _package_delivery_evidence(
                        Namespace(
                            dashboard=dashboard,
                            summary=[summary],
                            drift_report=drift,
                            output_json=evidence_json,
                            output_md=None,
                            release_id="write-spec-release",
                            bundle_dir=bundle_dir,
                        )
                    ),
                    0,
                )
            archive = _build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=archive_path)
            archive_report.write_text(json.dumps(archive, indent=2, sort_keys=True), encoding="utf-8")
            spec = _build_delivery_acceptance_spec(
                output_json=spec_json,
                dashboard_path=dashboard,
                drift_report_path=drift,
                evidence_json=bundle_dir / "delivery_evidence.json",
                bundle_dir=bundle_dir,
                archive_path=archive_path,
                archive_report=archive_report,
                expected_archive_sha256=None,
                handoff_package=None,
                handoff_report=None,
                expected_handoff_sha256=None,
                release_id="write-spec-release",
                require_no_warnings=False,
            )
            self.assertEqual(spec["artifacts"]["expected_archive_sha256"], archive["archive"]["sha256"])
            self.assertEqual(spec["artifacts"]["dashboard"], "dashboard.json")
            spec_json.write_text(json.dumps(spec, indent=2, sort_keys=True), encoding="utf-8")
            report = _build_delivery_acceptance_report_from_spec(spec_json)
            self.assertEqual(report["status"], "pass")

            with redirect_stdout(StringIO()):
                code = _write_delivery_acceptance_spec(
                    Namespace(
                        output_json=generated_spec_json,
                        dashboard=dashboard,
                        drift_report=drift,
                        evidence_json=bundle_dir / "delivery_evidence.json",
                        bundle_dir=bundle_dir,
                        archive_path=archive_path,
                        archive_report=archive_report,
                        expected_archive_sha256=None,
                        handoff_package=None,
                        handoff_report=None,
                        expected_handoff_sha256=None,
                        release_id="write-spec-release",
                        require_no_warnings=False,
                    )
                )
            self.assertEqual(code, 0)
            generated = json.loads(generated_spec_json.read_text(encoding="utf-8"))
            self.assertEqual(generated["artifacts"]["expected_archive_sha256"], archive["archive"]["sha256"])

    def test_audit_delivery_acceptance_spec_reports_path_and_sha_readiness(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            drift = root / "drift.json"
            archive_report = root / "archive.json"
            spec_json = root / "delivery_acceptance_spec.json"
            audit_json = root / "audit.json"
            audit_md = root / "audit.md"
            dashboard.write_text(json.dumps({"gate": {"status": "pass"}}), encoding="utf-8")
            drift.write_text(json.dumps({"status": "pass"}), encoding="utf-8")
            archive_report.write_text(json.dumps({"archive": {"sha256": "a" * 64}}), encoding="utf-8")
            spec_json.write_text(
                json.dumps(
                    {
                        "schema_version": "bioframe.delivery_acceptance_spec.v1",
                        "release_id": "audit-release",
                        "artifacts": {
                            "dashboard": "dashboard.json",
                            "drift_report": "drift.json",
                            "archive_report": "archive.json",
                            "expected_archive_sha256": "a" * 64,
                        },
                    }
                ),
                encoding="utf-8",
            )
            report = _build_delivery_acceptance_spec_audit(spec_json)
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["release_id"], "audit-release")
            with redirect_stdout(StringIO()):
                code = _audit_delivery_acceptance_spec(
                    Namespace(spec_json=spec_json, output_json=audit_json, output_md=audit_md)
                )
            self.assertEqual(code, 0)
            rendered = json.loads(audit_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["status"], "pass")
            self.assertIn("BioFrame Delivery Acceptance Spec Audit", audit_md.read_text(encoding="utf-8"))

            bad_spec = root / "bad_acceptance_spec.json"
            bad_spec.write_text(
                json.dumps(
                    {
                        "schema_version": "bioframe.delivery_acceptance_spec.v1",
                        "artifacts": {"expected_archive_sha256": "bad"},
                    }
                ),
                encoding="utf-8",
            )
            bad_report = _build_delivery_acceptance_spec_audit(bad_spec)
            self.assertEqual(bad_report["status"], "fail")
            self.assertIn("dashboard_missing", bad_report["failures"])
            self.assertIn("expected_archive_sha256_invalid", bad_report["failures"])

    def test_verify_delivery_package_auto_detects_bundle_archive_and_spec(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            drift = root / "drift.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            bundle_dir = root / "bundle"
            archive_path = root / "delivery_evidence_bundle.tar.gz"
            package_json = root / "package_verification.json"
            package_md = root / "package_verification.md"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            drift.write_text(json.dumps({"status": "pass", "failures": [], "warnings": []}), encoding="utf-8")
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    _package_delivery_evidence(
                        Namespace(
                            dashboard=dashboard,
                            summary=[summary],
                            drift_report=drift,
                            output_json=evidence_json,
                            output_md=None,
                            release_id="package-release",
                            bundle_dir=bundle_dir,
                        )
                    ),
                    0,
                )
            archive = _build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=archive_path)
            expected_sha = archive["archive"]["sha256"]

            bundle_report = _build_delivery_package_verification(path=bundle_dir, expected_sha256=None)
            self.assertEqual(bundle_report["status"], "pass")
            self.assertEqual(bundle_report["package_kind"], "bundle_dir")
            archive_report = _build_delivery_package_verification(path=archive_path, expected_sha256=expected_sha)
            self.assertEqual(archive_report["status"], "pass")
            self.assertEqual(archive_report["package_kind"], "archive")
            archive_without_sha = _build_delivery_package_verification(path=archive_path, expected_sha256=None)
            self.assertEqual(archive_without_sha["status"], "pass")
            self.assertIn("archive_without_expected_sha256", archive_without_sha["warnings"])
            strict_archive_without_sha = _build_delivery_package_verification(
                path=archive_path,
                expected_sha256=None,
                require_no_warnings=True,
            )
            self.assertEqual(strict_archive_without_sha["status"], "fail")
            self.assertIn("warning=archive_without_expected_sha256", strict_archive_without_sha["failures"])
            spec_report = _build_delivery_package_verification(path=bundle_dir / "delivery_acceptance_spec.json", expected_sha256=None)
            self.assertEqual(spec_report["status"], "pass")
            self.assertEqual(spec_report["package_kind"], "acceptance_spec")

            baseline_dir = root / "baseline"
            baseline_report = _build_delivery_baseline_promotion(
                dashboard_path=dashboard,
                baseline_dir=baseline_dir,
                acceptance_spec=bundle_dir / "delivery_acceptance_spec.json",
                release_id="package-release",
                replace=False,
                require_no_warnings=False,
            )
            self.assertEqual(baseline_report["status"], "pass")
            baseline_package = _build_delivery_package_verification(path=baseline_dir, expected_sha256=None)
            self.assertEqual(baseline_package["status"], "pass")
            self.assertEqual(baseline_package["package_kind"], "baseline_dir")
            baseline_markdown = _delivery_package_verification_markdown(baseline_package)
            self.assertIn("dashboard sha256", baseline_markdown)
            self.assertIn("dataset ids", baseline_markdown)

            baseline_archive_path = root / "baseline.tar.gz"
            baseline_archive = _build_delivery_baseline_archive(
                baseline_dir=baseline_dir,
                archive_path=baseline_archive_path,
            )
            self.assertEqual(baseline_archive["status"], "pass")
            self.assertTrue(baseline_archive_path.exists())
            with tarfile.open(baseline_archive_path, "r:gz") as tar:
                names = set(tar.getnames())
            self.assertIn("baseline/baseline_manifest.json", names)
            self.assertIn("baseline/delivery_dashboard.json", names)
            baseline_archive_verification = _build_delivery_baseline_archive_verification(
                archive_path=baseline_archive_path,
                expected_sha256=baseline_archive["archive"]["sha256"],
            )
            self.assertEqual(baseline_archive_verification["status"], "pass")
            self.assertEqual(baseline_archive_verification["baseline_status"], "pass")
            baseline_archive_package = _build_delivery_package_verification(
                path=baseline_archive_path,
                expected_sha256=baseline_archive["archive"]["sha256"],
            )
            self.assertEqual(baseline_archive_package["status"], "pass")
            self.assertEqual(baseline_archive_package["package_kind"], "baseline_archive")
            self.assertIn("dataset ids", _delivery_package_verification_markdown(baseline_archive_package))

            tampered_dashboard = json.loads((baseline_dir / "delivery_dashboard.json").read_text(encoding="utf-8"))
            tampered_dashboard["dataset_count"] = 2
            (baseline_dir / "delivery_dashboard.json").write_text(json.dumps(tampered_dashboard), encoding="utf-8")
            tampered_baseline = _build_delivery_package_verification(path=baseline_dir, expected_sha256=None)
            self.assertEqual(tampered_baseline["status"], "fail")
            self.assertEqual(tampered_baseline["package_kind"], "baseline_dir")
            self.assertIn("baseline_status=fail", tampered_baseline["failures"])
            self.assertIn("baseline_dashboard_sha256_mismatch", tampered_baseline["report"]["failures"])

            with redirect_stdout(StringIO()):
                code = _verify_delivery_package(
                    Namespace(
                        path=archive_path,
                        expected_sha256=expected_sha,
                        require_no_warnings=False,
                        output_json=package_json,
                        output_md=package_md,
                    )
                )
            self.assertEqual(code, 0)
            rendered = json.loads(package_json.read_text(encoding="utf-8"))
            self.assertEqual(rendered["package_kind"], "archive")
            package_rendered = package_md.read_text(encoding="utf-8")
            self.assertIn("BioFrame Delivery Package Verification", package_rendered)
            self.assertIn("Verification Details", package_rendered)
            self.assertIn("bundle acceptance", package_rendered)
            self.assertIn("member count", package_rendered)

    def test_delivery_release_manifest_indexes_and_verifies_packages(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            bundle_dir = root / "bundle"
            evidence_archive_path = root / "evidence_bundle.tar.gz"
            baseline_dir = root / "baseline"
            baseline_archive_path = root / "baseline.tar.gz"
            manifest_json = root / "release_manifest.json"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    _package_delivery_evidence(
                        Namespace(
                            dashboard=dashboard,
                            summary=[summary],
                            drift_report=None,
                            output_json=evidence_json,
                            output_md=None,
                            release_id="manifest-release",
                            bundle_dir=bundle_dir,
                        )
                    ),
                    0,
                )
            evidence_archive = _build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=evidence_archive_path)
            self.assertEqual(evidence_archive["status"], "pass")
            baseline = _build_delivery_baseline_promotion(
                dashboard_path=dashboard,
                baseline_dir=baseline_dir,
                acceptance_spec=bundle_dir / "delivery_acceptance_spec.json",
                release_id="manifest-release",
                replace=False,
                require_no_warnings=False,
            )
            self.assertEqual(baseline["status"], "pass")
            baseline_archive = _build_delivery_baseline_archive(baseline_dir=baseline_dir, archive_path=baseline_archive_path)
            self.assertEqual(baseline_archive["status"], "pass")

            manifest = _build_delivery_release_manifest(
                output_json=manifest_json,
                package_paths=[
                    bundle_dir / "delivery_acceptance_spec.json",
                    evidence_archive_path,
                    baseline_archive_path,
                ],
                release_id="manifest-release",
            )
            self.assertEqual(manifest["status"], "pass")
            self.assertEqual(manifest["package_count"], 3)
            self.assertEqual(
                [package["package_kind"] for package in manifest["packages"]],
                ["acceptance_spec", "archive", "baseline_archive"],
            )
            manifest_json.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
            verification = _build_delivery_release_manifest_verification(
                manifest_json=manifest_json,
                require_no_warnings=False,
            )
            self.assertEqual(verification["status"], "pass")
            self.assertEqual([check["status"] for check in verification["package_checks"]], ["pass", "pass", "pass"])
            package_report = _build_delivery_package_verification(
                path=manifest_json,
                expected_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(package_report["status"], "pass")
            self.assertEqual(package_report["package_kind"], "release_manifest")
            self.assertEqual(package_report["report"]["package_count"], 3)
            self.assertIn("package count", _delivery_package_verification_markdown(package_report))

            tampered = json.loads(manifest_json.read_text(encoding="utf-8"))
            tampered["packages"][1]["sha256"] = "0" * 64
            manifest_json.write_text(json.dumps(tampered, indent=2, sort_keys=True), encoding="utf-8")
            mismatch = _build_delivery_release_manifest_verification(
                manifest_json=manifest_json,
                require_no_warnings=False,
            )
            self.assertEqual(mismatch["status"], "fail")
            self.assertTrue(any("verification_status=fail" in failure for failure in mismatch["failures"]))
            package_mismatch = _build_delivery_package_verification(
                path=manifest_json,
                expected_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(package_mismatch["status"], "fail")
            self.assertIn("release_manifest_status=fail", package_mismatch["failures"])

    def test_package_delivery_release_writes_self_contained_handoff_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dashboard = root / "dashboard.json"
            summary = root / "summary.json"
            evidence_json = root / "evidence.json"
            bundle_dir = root / "bundle"
            evidence_archive_path = root / "evidence_bundle.tar.gz"
            baseline_dir = root / "baseline"
            baseline_archive_path = root / "baseline.tar.gz"
            handoff_dir = root / "handoff"
            dashboard.write_text(
                json.dumps({"dataset_count": 1, "ready_count": 1, "warning_count": 0, "failure_count": 0, "gate": {"status": "pass"}}),
                encoding="utf-8",
            )
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "quality_status": "pass",
                        "source": {"x_shape": [1, 2]},
                        "failed_gates": [],
                        "skipped_gates": [],
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(StringIO()):
                self.assertEqual(
                    _package_delivery_evidence(
                        Namespace(
                            dashboard=dashboard,
                            summary=[summary],
                            drift_report=None,
                            output_json=evidence_json,
                            output_md=None,
                            release_id="handoff-release",
                            bundle_dir=bundle_dir,
                        )
                    ),
                    0,
                )
            self.assertEqual(_build_delivery_evidence_archive(bundle_dir=bundle_dir, archive_path=evidence_archive_path)["status"], "pass")
            self.assertEqual(
                _build_delivery_baseline_promotion(
                    dashboard_path=dashboard,
                    baseline_dir=baseline_dir,
                    acceptance_spec=bundle_dir / "delivery_acceptance_spec.json",
                    release_id="handoff-release",
                    replace=False,
                    require_no_warnings=False,
                )["status"],
                "pass",
            )
            self.assertEqual(_build_delivery_baseline_archive(baseline_dir=baseline_dir, archive_path=baseline_archive_path)["status"], "pass")

            handoff = _build_delivery_release_handoff(
                output_dir=handoff_dir,
                package_paths=[evidence_archive_path, baseline_archive_path],
                release_id="handoff-release",
                replace=False,
            )
            self.assertEqual(handoff["status"], "pass", handoff["failures"])
            self.assertTrue((handoff_dir / "README.md").exists())
            self.assertTrue((handoff_dir / "delivery_release_manifest.json").exists())
            self.assertTrue((handoff_dir / "packages" / evidence_archive_path.name).exists())
            self.assertTrue((handoff_dir / "packages" / baseline_archive_path.name).exists())
            readme = (handoff_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("verify-delivery-package .", readme)
            self.assertIn("verify-delivery-package delivery_release_manifest.json", readme)
            verification = _build_delivery_package_verification(
                path=handoff_dir / "delivery_release_manifest.json",
                expected_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(verification["status"], "pass")
            self.assertEqual(verification["package_kind"], "release_manifest")
            handoff_verification = _build_delivery_package_verification(
                path=handoff_dir,
                expected_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(handoff_verification["status"], "pass")
            self.assertEqual(handoff_verification["package_kind"], "release_handoff_dir")

            handoff_archive_path = root / "handoff.tar.gz"
            handoff_archive = _build_delivery_release_archive(
                handoff_dir=handoff_dir,
                archive_path=handoff_archive_path,
            )
            self.assertEqual(handoff_archive["status"], "pass")
            with tarfile.open(handoff_archive_path, "r:gz") as tar:
                names = set(tar.getnames())
            self.assertIn("handoff/README.md", names)
            self.assertIn("handoff/delivery_release_manifest.json", names)
            self.assertIn("handoff/packages/evidence_bundle.tar.gz", names)
            handoff_archive_verification = _build_delivery_release_archive_verification(
                archive_path=handoff_archive_path,
                expected_sha256=handoff_archive["archive"]["sha256"],
            )
            self.assertEqual(handoff_archive_verification["status"], "pass")
            self.assertEqual(handoff_archive_verification["handoff_status"], "pass")
            handoff_archive_package = _build_delivery_package_verification(
                path=handoff_archive_path,
                expected_sha256=handoff_archive["archive"]["sha256"],
                require_no_warnings=False,
            )
            self.assertEqual(handoff_archive_package["status"], "pass")
            self.assertEqual(handoff_archive_package["package_kind"], "release_handoff_archive")
            handoff_acceptance = _build_delivery_acceptance_report(
                dashboard_path=dashboard,
                drift_report_path=None,
                evidence_json=None,
                bundle_dir=None,
                archive_path=None,
                expected_archive_sha256=None,
                handoff_package=handoff_archive_path,
                expected_handoff_sha256=handoff_archive["archive"]["sha256"],
                require_no_warnings=False,
            )
            self.assertEqual(handoff_acceptance["status"], "pass", handoff_acceptance["failures"])
            self.assertEqual([check["name"] for check in handoff_acceptance["checks"]], ["dashboard", "handoff_package"])
            self.assertEqual(handoff_acceptance["checks"][1]["details"]["package_kind"], "release_handoff_archive")
            handoff_acceptance_mismatch = _build_delivery_acceptance_report(
                dashboard_path=dashboard,
                drift_report_path=None,
                evidence_json=None,
                bundle_dir=None,
                archive_path=None,
                expected_archive_sha256=None,
                handoff_package=handoff_archive_path,
                expected_handoff_sha256="0" * 64,
                require_no_warnings=False,
            )
            self.assertEqual(handoff_acceptance_mismatch["status"], "fail")
            self.assertIn("handoff_package_status=fail", handoff_acceptance_mismatch["failures"])

            duplicate = _build_delivery_release_handoff(
                output_dir=handoff_dir,
                package_paths=[evidence_archive_path],
                release_id="handoff-release",
                replace=False,
            )
            self.assertEqual(duplicate["status"], "fail")
            self.assertIn("output_dir_exists_without_replace", duplicate["failures"])

    def test_build_delivery_release_pipeline_writes_full_handoff_and_acceptance(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            summary = root / "summary.json"
            source_audit = root / "source_audit.json"
            discovery = root / "discovery.json"
            output_dir = root / "release"
            summary.write_text(
                json.dumps(
                    {
                        "dataset_id": "fixture",
                        "status": "ok",
                        "delivery_mode": "reuse_existing_artifact",
                        "quality_status": "pass",
                        "source": {"path": "/data/a.h5ad", "x_shape": [10, 20]},
                        "failed_gates": [],
                        "skipped_gates": [],
                        "metrics": {
                            "metadata_query_p95_ms": 1.0,
                            "matrix_slice_p95_ms": 2.0,
                            "training_samples_per_second": 50_000.0,
                            "roundtrip_ok": True,
                            "final_storage_amp": 1.1,
                            "training_risk_flags": [],
                        },
                    }
                ),
                encoding="utf-8",
            )
            source_audit.write_text(
                json.dumps(
                    {
                        "schema_version": "bioframe.delivery_source_audit.v1",
                        "dataset_id": "fixture",
                        "status": "pass",
                        "include_sha256": False,
                        "failures": [],
                        "warnings": [],
                    }
                ),
                encoding="utf-8",
            )
            discovery.write_text(
                json.dumps(
                    {
                        "roots": ["/data"],
                        "filters": {"target_obs": 1_000_000, "target_tolerance": 0, "min_obs": 500_000},
                        "count": 0,
                        "target_miss_count": 1,
                        "records": [],
                        "target_misses": [
                            {
                                "name": "fixture_815k.h5ad",
                                "path": "/data/fixture_815k.h5ad",
                                "n_obs": 815_769,
                                "n_vars": 35_477,
                                "x_shape": [815_769, 35_477],
                                "source_scale_class": "large_500k_plus",
                                "source_provenance_kind": "local_h5ad",
                                "target_obs": 1_000_000,
                                "target_delta_obs": -184_231,
                                "target_abs_delta_obs": 184_231,
                                "target_delta_fraction": -0.184231,
                            }
                        ],
                        "errors": [],
                    }
                ),
                encoding="utf-8",
            )

            report = _build_delivery_release_pipeline(
                output_dir=output_dir,
                summary_paths=[summary],
                source_audit_paths=[source_audit],
                discovery_report_paths=[discovery],
                release_id="pipeline-release",
                baseline_dashboard=None,
                baseline_release_summary=None,
                replace=False,
                require_no_warnings=False,
                max_latency_regression_ratio=1.25,
                max_storage_regression_ratio=1.10,
                min_throughput_ratio=0.80,
                require_same_runtime=False,
            )
            self.assertEqual(report["status"], "pass", report["failures"])
            self.assertTrue((output_dir / "delivery_dashboard.json").exists())
            self.assertTrue((output_dir / "delivery_evidence_bundle.tar.gz").exists())
            self.assertTrue((output_dir / "baseline.tar.gz").exists())
            self.assertTrue((output_dir / "delivery_handoff.tar.gz").exists())
            self.assertTrue((output_dir / "delivery_acceptance_spec.json").exists())
            self.assertTrue((output_dir / "README.md").exists())
            self.assertTrue((output_dir / "delivery_release_index.json").exists())
            self.assertTrue((output_dir / "delivery_release_summary.json").exists())
            self.assertTrue((output_dir / "delivery_release_summary.md").exists())
            evidence = json.loads((output_dir / "delivery_evidence.json").read_text(encoding="utf-8"))
            self.assertEqual(evidence["source_audits"][0]["dataset_id"], "fixture")
            self.assertEqual(evidence["source_audits"][0]["status"], "pass")
            self.assertEqual(evidence["discovery_reports"][0]["target_miss_count"], 1)
            self.assertTrue((output_dir / "delivery_evidence_bundle" / "artifacts" / "source_audit.json").exists())
            self.assertTrue((output_dir / "delivery_evidence_bundle" / "artifacts" / "discovery.json").exists())
            pipeline_summary = json.loads((output_dir / "delivery_release_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(pipeline_summary["status"], "pass", pipeline_summary["failures"])
            self.assertEqual(pipeline_summary["package_kind"], "release_dir")
            self.assertEqual(pipeline_summary["dataset_count"], 1)
            self.assertEqual(pipeline_summary["source_audits"][0]["dataset_id"], "fixture")
            self.assertEqual(pipeline_summary["source_audits"][0]["status"], "pass")
            self.assertEqual(pipeline_summary["discovery_reports"][0]["target_obs"], 1_000_000)
            self.assertEqual(pipeline_summary["discovery_reports"][0]["target_miss_count"], 1)
            self.assertEqual(pipeline_summary["datasets"][0]["source_shape"], [10, 20])
            self.assertEqual(pipeline_summary["datasets"][0]["source_scale_class"], "toy_under_10k")
            acceptance = json.loads((output_dir / "delivery_acceptance.json").read_text(encoding="utf-8"))
            self.assertEqual(acceptance["status"], "pass")
            self.assertEqual(acceptance["checks"][-1]["name"], "handoff_package")
            self.assertEqual(acceptance["checks"][-1]["status"], "pass")
            spec = json.loads((output_dir / "delivery_acceptance_spec.json").read_text(encoding="utf-8"))
            self.assertIn("expected_handoff_sha256", spec["artifacts"])
            index = json.loads((output_dir / "delivery_release_index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["status"], "pass")
            self.assertTrue(any(item["kind"] == "handoff_archive" for item in index["files"]))
            index_verification = _build_delivery_release_index_verification(
                index_json=output_dir / "delivery_release_index.json",
                require_no_warnings=False,
            )
            self.assertEqual(index_verification["status"], "pass", index_verification["failures"])
            self.assertTrue(any(check["name"] == "handoff_package" for check in index_verification["semantic_checks"]))
            package_index_verification = _build_delivery_package_verification(
                path=output_dir / "delivery_release_index.json",
                expected_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(package_index_verification["status"], "pass", package_index_verification["failures"])
            self.assertEqual(package_index_verification["package_kind"], "release_index")
            index_summary = _build_delivery_release_summary(
                package=output_dir / "delivery_release_index.json",
                expected_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(index_summary["status"], "pass", index_summary["failures"])
            self.assertEqual(index_summary["package_kind"], "release_index")
            self.assertEqual(index_summary["release_id"], "pipeline-release")
            self.assertEqual(index_summary["dataset_count"], 1)
            self.assertEqual(index_summary["datasets"][0]["dataset_id"], "fixture")
            self.assertEqual(index_summary["source_audits"][0]["dataset_id"], "fixture")
            self.assertEqual(index_summary["discovery_reports"][0]["target_miss_count"], 1)
            release_dir_summary = _build_delivery_release_summary(
                package=output_dir,
                expected_sha256=None,
                require_no_warnings=False,
            )
            self.assertEqual(release_dir_summary["status"], "pass", release_dir_summary["failures"])
            self.assertEqual(release_dir_summary["package_kind"], "release_dir")
            self.assertEqual(release_dir_summary["acceptance_status"], "pass")
            self.assertEqual(release_dir_summary["indexed_file_count"], 8)
            self.assertEqual(release_dir_summary["source_audits"][0]["status"], "pass")
            self.assertEqual(release_dir_summary["discovery_reports"][0]["target_miss_count"], 1)
            self.assertIsNone(release_dir_summary["archive_member_count"])
            comparison_output_dir = root / "release_with_summary_comparison"
            comparison_report = _build_delivery_release_pipeline(
                output_dir=comparison_output_dir,
                summary_paths=[summary],
                source_audit_paths=[source_audit],
                discovery_report_paths=[discovery],
                release_id="pipeline-release-comparison",
                baseline_dashboard=None,
                baseline_release_summary=output_dir / "delivery_release_summary.json",
                replace=False,
                require_no_warnings=False,
                max_latency_regression_ratio=1.25,
                max_storage_regression_ratio=1.10,
                min_throughput_ratio=0.80,
                require_same_runtime=False,
            )
            self.assertEqual(comparison_report["status"], "pass", comparison_report["failures"])
            self.assertTrue((comparison_output_dir / "delivery_release_summary_comparison.json").exists())
            self.assertIn("release_summary_comparison", comparison_report["artifacts"])
            comparison = json.loads(
                (comparison_output_dir / "delivery_release_summary_comparison.json").read_text(encoding="utf-8")
            )
            self.assertEqual(comparison["status"], "pass", comparison["failures"])
            self.assertEqual(comparison["datasets"][0]["dataset_id"], "fixture")
            release_dir_archive_path = root / "release_dir.tar.gz"
            release_dir_archive = _build_delivery_release_dir_archive(
                release_dir=output_dir,
                archive_path=release_dir_archive_path,
            )
            self.assertEqual(release_dir_archive["status"], "pass", release_dir_archive["failures"])
            self.assertTrue(release_dir_archive_path.exists())
            release_dir_archive_record = release_dir_archive["archive"]
            self.assertIsInstance(release_dir_archive_record, dict)
            release_dir_archive_sha = release_dir_archive_record["sha256"]
            release_dir_archive_verification = _build_delivery_release_dir_archive_verification(
                archive_path=release_dir_archive_path,
                expected_sha256=release_dir_archive_sha,
                require_no_warnings=False,
            )
            self.assertEqual(release_dir_archive_verification["status"], "pass", release_dir_archive_verification["failures"])
            self.assertEqual(release_dir_archive_verification["release_index_status"], "pass")
            release_dir_package = _build_delivery_package_verification(
                path=release_dir_archive_path,
                expected_sha256=release_dir_archive_sha,
                require_no_warnings=False,
            )
            self.assertEqual(release_dir_package["status"], "pass", release_dir_package["failures"])
            self.assertEqual(release_dir_package["package_kind"], "release_dir_archive")
            release_archive_summary = _build_delivery_release_summary(
                package=release_dir_archive_path,
                expected_sha256=release_dir_archive_sha,
                require_no_warnings=False,
            )
            self.assertEqual(release_archive_summary["status"], "pass", release_archive_summary["failures"])
            self.assertEqual(release_archive_summary["package_kind"], "release_dir_archive")
            self.assertEqual(release_archive_summary["observed_sha256"], release_dir_archive_sha)
            self.assertEqual(release_archive_summary["dataset_count"], 1)
            self.assertEqual(release_archive_summary["indexed_file_count"], 8)
            self.assertEqual(release_archive_summary["source_audits"][0]["dataset_id"], "fixture")
            self.assertEqual(release_archive_summary["discovery_reports"][0]["target_miss_count"], 1)
            self.assertGreater(release_archive_summary["archive_member_count"], release_archive_summary["indexed_file_count"])
            self.assertIsNone(release_archive_summary["release_dir"])
            self.assertTrue(release_archive_summary["release_dir_extracted"])
            self.assertNotIn("path", release_archive_summary["semantic_checks"][0])
            release_dir_bad_sha = _build_delivery_release_dir_archive_verification(
                archive_path=release_dir_archive_path,
                expected_sha256="0" * 64,
                require_no_warnings=False,
            )
            self.assertEqual(release_dir_bad_sha["status"], "fail")
            self.assertIn("archive_sha256_mismatch", release_dir_bad_sha["failures"])
            readme = (output_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("verify-delivery-package delivery_handoff.tar.gz --expected-sha256", readme)
            self.assertIn("accept-delivery-release-spec delivery_acceptance_spec.json", readme)
            (output_dir / "delivery_dashboard.json").write_text('{"tampered": true}\n', encoding="utf-8")
            tampered = _build_delivery_release_index_verification(
                index_json=output_dir / "delivery_release_index.json",
                require_no_warnings=False,
            )
            self.assertEqual(tampered["status"], "fail")
            self.assertTrue(any("dashboard:" in failure for failure in tampered["failures"]))
            duplicate = _build_delivery_release_pipeline(
                output_dir=output_dir,
                summary_paths=[summary],
                source_audit_paths=None,
                discovery_report_paths=None,
                release_id="pipeline-release",
                baseline_dashboard=None,
                baseline_release_summary=None,
                replace=False,
                require_no_warnings=False,
                max_latency_regression_ratio=1.25,
                max_storage_regression_ratio=1.10,
                min_throughput_ratio=0.80,
                require_same_runtime=False,
            )
            self.assertEqual(duplicate["status"], "fail")
            self.assertIn("output_dir_exists_without_replace", duplicate["failures"])

    def test_delivery_release_summary_comparison_gates_regressions(self):
        baseline = {
            "schema_version": "bioframe.delivery_release_summary.v1",
            "release_id": "baseline",
            "observed_sha256": "a" * 64,
            "source_audits": [
                {
                    "dataset_id": "cellxgene_real_815k",
                    "status": "pass",
                    "include_sha256": False,
                    "artifact_sha256": "c" * 64,
                }
            ],
            "discovery_reports": [
                {
                    "target_obs": 1_000_000,
                    "target_tolerance": 0,
                    "min_obs": 500_000,
                    "min_vars": 10_000,
                    "count": 0,
                    "target_miss_count": 1,
                    "artifact_sha256": "d" * 64,
                    "top_target_misses": [
                        {
                            "name": "cellxgene_815k.h5ad",
                            "n_obs": 815_769,
                            "n_vars": 35_477,
                            "x_shape": [815_769, 35_477],
                            "target_delta_obs": -184_231,
                            "source_scale_class": "large_500k_plus",
                            "source_provenance_kind": "local_h5ad",
                        }
                    ],
                }
            ],
            "datasets": [
                {
                    "dataset_id": "cellxgene_real_815k",
                    "status": "ready",
                    "quality_status": "pass",
                    "metrics": {
                        "metadata_query_p95_ms": 4.0,
                        "matrix_slice_p95_ms": 10.0,
                        "training_samples_per_second": 50_000.0,
                        "training_span_to_payload_ratio": 3.0,
                        "final_storage_amp": 1.1,
                    },
                }
            ],
        }
        current = json.loads(json.dumps(baseline))
        current["release_id"] = "current"
        current["observed_sha256"] = "b" * 64

        report = _build_delivery_release_summary_comparison(
            baseline,
            current,
            baseline_path=Path("baseline.json"),
            current_path=Path("current.json"),
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.10,
            min_throughput_ratio=0.80,
            require_same_datasets=True,
        )
        self.assertEqual(report["status"], "pass", report["failures"])
        self.assertEqual(report["baseline_release_id"], "baseline")
        self.assertEqual(report["current_release_id"], "current")
        self.assertEqual(report["datasets"][0]["dataset_id"], "cellxgene_real_815k")
        self.assertEqual(report["source_audit_comparisons"][0]["status"], "pass")
        self.assertEqual(report["discovery_report_comparisons"][0]["status"], "pass")
        self.assertTrue(
            any(
                comparison["field"] == "source_shape" and comparison["status"] == "skip"
                for comparison in report["datasets"][0]["identity_comparisons"]
            )
        )

        slower = json.loads(json.dumps(current))
        slower["datasets"][0]["metrics"]["matrix_slice_p95_ms"] = 13.0
        slower["datasets"][0]["metrics"]["training_samples_per_second"] = 39_000.0
        failed = _build_delivery_release_summary_comparison(
            baseline,
            slower,
            baseline_path=None,
            current_path=None,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.10,
            min_throughput_ratio=0.80,
            require_same_datasets=True,
        )
        self.assertEqual(failed["status"], "fail")
        self.assertTrue(any("matrix_slice_p95_ms" in failure for failure in failed["failures"]))
        self.assertTrue(any("training_samples_per_second" in failure for failure in failed["failures"]))

        missing = json.loads(json.dumps(current))
        missing["datasets"] = []
        missing_report = _build_delivery_release_summary_comparison(
            baseline,
            missing,
            baseline_path=None,
            current_path=None,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.10,
            min_throughput_ratio=0.80,
            require_same_datasets=True,
        )
        self.assertEqual(missing_report["status"], "fail")
        self.assertIn("cellxgene_real_815k:missing_in_current", missing_report["failures"])

        missing_source_audit = json.loads(json.dumps(current))
        missing_source_audit["source_audits"] = []
        source_audit_report = _build_delivery_release_summary_comparison(
            baseline,
            missing_source_audit,
            baseline_path=None,
            current_path=None,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.10,
            min_throughput_ratio=0.80,
            require_same_datasets=True,
        )
        self.assertEqual(source_audit_report["status"], "fail")
        self.assertIn("cellxgene_real_815k:source_audit_missing_in_current", source_audit_report["failures"])

        missing_discovery = json.loads(json.dumps(current))
        missing_discovery["discovery_reports"] = []
        discovery_report = _build_delivery_release_summary_comparison(
            baseline,
            missing_discovery,
            baseline_path=None,
            current_path=None,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.10,
            min_throughput_ratio=0.80,
            require_same_datasets=True,
        )
        self.assertEqual(discovery_report["status"], "fail")
        self.assertIn(
            "discovery:1000000:tol=0:min_obs=500000:min_vars=10000:idx=0:discovery_report_missing_in_current",
            discovery_report["failures"],
        )

        changed_discovery = json.loads(json.dumps(current))
        changed_discovery["discovery_reports"][0]["target_miss_count"] = 0
        changed_discovery_report = _build_delivery_release_summary_comparison(
            baseline,
            changed_discovery,
            baseline_path=None,
            current_path=None,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.10,
            min_throughput_ratio=0.80,
            require_same_datasets=True,
        )
        self.assertEqual(changed_discovery_report["status"], "fail")
        self.assertIn(
            "discovery:1000000:tol=0:min_obs=500000:min_vars=10000:idx=0:target_miss_count:mismatch",
            changed_discovery_report["failures"],
        )

        identity_baseline = json.loads(json.dumps(baseline))
        identity_current = json.loads(json.dumps(baseline))
        identity_baseline["datasets"][0]["source_shape"] = [815_769, 35_477]
        identity_baseline["datasets"][0]["source_scale_class"] = "large_500k_plus"
        identity_baseline["datasets"][0]["source_provenance_kind"] = "local_h5ad"
        identity_current["datasets"][0]["source_shape"] = [1_000_000, 35_477]
        identity_current["datasets"][0]["source_scale_class"] = "million_scale"
        identity_current["datasets"][0]["source_provenance_kind"] = "local_h5ad"
        identity_report = _build_delivery_release_summary_comparison(
            identity_baseline,
            identity_current,
            baseline_path=None,
            current_path=None,
            max_latency_regression_ratio=1.25,
            max_storage_regression_ratio=1.10,
            min_throughput_ratio=0.80,
            require_same_datasets=True,
        )
        self.assertEqual(identity_report["status"], "fail")
        self.assertIn("cellxgene_real_815k:source_shape:mismatch", identity_report["failures"])
        self.assertIn("cellxgene_real_815k:source_scale_class:mismatch", identity_report["failures"])

def _delivery_namespace(**overrides):
    values = {
        "roots": [],
        "output_dir": None,
        "min_size_bytes": 0,
        "min_obs": 0,
        "min_vars": 0,
        "target_obs": None,
        "target_tolerance": 0,
        "filename_contains": [],
        "ignore_invalid": True,
        "sha256": False,
        "force_rebuild": False,
        "force_export": False,
        "min_free_bytes": None,
        "dataset_id": None,
        "delivery_profile": "full",
        "row_group_size": 50_000,
        "metadata_index": "online",
        "online_iterations": 1,
        "online_warmup": 0,
        "online_filter_column": None,
        "feature_count": 2,
        "max_selected_cells": 2,
        "shard_size": 2,
        "n_length_bins": 2,
        "metadata_columns": None,
        "split_columns": None,
        "val_fraction": 0.0,
        "test_fraction": 0.0,
        "split_seed": 1,
        "training_workers": 1,
        "training_batches_per_worker": 1,
        "training_batch_size": 2,
        "training_shuffle_window_shards": 1,
        "training_sampling_mode": "span",
        "training_local_window_size": 2,
        "skip_training_benchmark": True,
        "roundtrip_export_path": None,
        "output_json": None,
        "summary_json": None,
        "summary_md": None,
        "max_analysis_storage_amp": 1_000.0,
        "max_final_storage_amp": 1_000.0,
        "max_training_storage_amp": 1_000.0,
        "max_metadata_query_p95_ms": 1_000.0,
        "max_matrix_slice_p95_ms": 1_000.0,
        "max_spatial_window_p95_ms": 1_000.0,
        "max_spatial_radius_p95_ms": 1_000.0,
        "min_training_samples_per_second": 0.0,
        "max_training_span_to_payload_ratio": 1_000.0,
        "allow_training_risk_flags": True,
    }
    values.update(overrides)
    return Namespace(**values)


if __name__ == "__main__":
    unittest.main()
