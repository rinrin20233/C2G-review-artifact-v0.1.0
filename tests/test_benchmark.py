import unittest
from argparse import Namespace

from bioframe.benchmark import check_benchmark_readiness
from bioframe.cli import _artifact_quality_gates, _e2e_quality_gates, _e2e_summary


class BenchmarkReadinessTest(unittest.TestCase):
    def test_reports_missing_layouts(self):
        report = check_benchmark_readiness(
            {
                "dataset_id": "ds",
                "physical_layouts": [
                    {
                        "layout_id": "matrix",
                        "valid_for_workloads": ["matrix_cell_slice"],
                        "storage_refs": ["matrix.zarr"],
                    }
                ],
            }
        )

        self.assertEqual(report.status, "incomplete")
        by_name = {item.workload: item for item in report.workloads}
        self.assertEqual(by_name["matrix_cell_slice"].status, "ready")
        self.assertEqual(by_name["training_shard_read"].status, "missing_layout")

    def test_e2e_summary_and_gates_use_profile_storage_amplification(self):
        steps = {
            "storage_final": {
                "storage_amplification": 7.0,
                "by_profile": {
                    "minimal": {"storage_amplification": 0.7},
                    "analysis": {"storage_amplification": 1.2},
                    "training": {"storage_amplification": 1.8},
                },
                "by_layout_type": {"analysis_matrix": {"storage_amplification": 1.0}},
            },
            "online_query": {
                "metadata_query_seconds": {"p95": 0.001},
                "matrix_slice_seconds": {"p95": 0.002},
                "spatial_window_seconds": {"p95": 0.015},
                "spatial_radius_query_seconds": {"p95": 0.030},
            },
            "training_benchmark": {
                "samples_per_second": 60_000,
                "span_to_payload_ratio": 3.0,
                "errors": [],
            },
            "training_audit": {"risk_flags": [], "split_audit": {"leakage_violations": []}},
            "roundtrip_compare": {"ok": True},
        }

        summary = _e2e_summary(steps)
        self.assertEqual(summary["final_analysis_profile_storage_amp"], 1.2)
        self.assertEqual(summary["final_training_profile_storage_amp"], 1.8)
        self.assertIs(summary["roundtrip_ok"], True)
        self.assertEqual(summary["training_split_leakage_violations"], [])
        gates = _e2e_quality_gates(
            summary,
            Namespace(
                max_analysis_storage_amp=1.3,
                max_training_storage_amp=2.0,
                max_final_storage_amp=8.0,
                max_metadata_query_p95_ms=10.0,
                max_matrix_slice_p95_ms=50.0,
                max_spatial_window_p95_ms=20.0,
                max_spatial_radius_p95_ms=50.0,
                max_training_span_to_payload_ratio=4.0,
                min_training_samples_per_second=50_000,
                skip_training_benchmark=False,
                allow_training_risk_flags=False,
            ),
        )

        self.assertEqual(gates["status"], "pass")
        gate_names = {gate["name"] for gate in gates["gates"]}
        self.assertIn("final_analysis_profile_storage_amp", gate_names)
        self.assertIn("final_training_profile_storage_amp", gate_names)
        self.assertIn("spatial_window_p95_ms", gate_names)
        self.assertIn("spatial_radius_query_p95_ms", gate_names)
        self.assertIn("training_split_leakage", gate_names)
        self.assertIn("roundtrip_ok", gate_names)

    def test_delivery_profile_storage_amp_counts_minimal_plus_selected_profile(self):
        steps = {
            "delivery_profile": {
                "profile": "analysis",
                "analysis_enabled": True,
                "training_enabled": False,
            },
            "storage_final": {
                "source_total_size_bytes": 1000,
                "storage_amplification": 4.0,
                "local_layout_total_size_bytes": 4000,
                "by_profile": {
                    "minimal": {"local_layout_total_size_bytes": 700, "storage_amplification": 0.7},
                    "analysis": {"local_layout_total_size_bytes": 1200, "storage_amplification": 1.2},
                    "training": {"local_layout_total_size_bytes": 1800, "storage_amplification": 1.8},
                },
            },
            "online_query": {
                "metadata_query_seconds": {"p95": 0.001},
                "matrix_slice_seconds": {"p95": 0.002},
            },
            "training_audit": {"status": "skip"},
            "training_benchmark": {"status": "skip"},
        }
        args = Namespace(
            max_analysis_storage_amp=1.3,
            max_training_storage_amp=2.0,
            max_final_storage_amp=2.0,
            max_metadata_query_p95_ms=10.0,
            max_matrix_slice_p95_ms=50.0,
            max_spatial_window_p95_ms=20.0,
            max_spatial_radius_p95_ms=50.0,
            max_training_span_to_payload_ratio=4.0,
            min_training_samples_per_second=50_000,
            skip_training_benchmark=True,
            allow_training_risk_flags=False,
        )

        summary = _e2e_summary(steps)
        self.assertEqual(summary["delivery_profile_storage_bytes"], 1900)
        self.assertEqual(summary["delivery_profile_storage_amp"], 1.9)
        gates = _e2e_quality_gates(summary, args)
        failed = {gate["name"] for gate in gates["gates"] if gate["status"] == "fail"}
        self.assertEqual(failed, set())
        gate_names = {gate["name"] for gate in gates["gates"]}
        self.assertIn("delivery_profile_storage_amp", gate_names)

    def test_artifact_quality_gates_include_roundtrip_when_requested(self):
        steps = {
            "storage_final": {
                "storage_amplification": 1.5,
                "by_profile": {
                    "analysis": {"storage_amplification": 1.1},
                    "training": {"storage_amplification": 1.2},
                },
            },
            "online_query": {
                "metadata_query_seconds": {"p95": 0.001},
                "matrix_slice_seconds": {"p95": 0.002},
            },
            "training_benchmark": {
                "samples_per_second": 60_000,
                "span_to_payload_ratio": 3.0,
                "errors": [],
            },
            "training_audit": {"risk_flags": [], "split_audit": {"leakage_violations": []}},
            "roundtrip_compare": {"ok": False},
        }
        args = Namespace(
            max_analysis_storage_amp=1.3,
            max_training_storage_amp=2.0,
            max_final_storage_amp=2.0,
            max_metadata_query_p95_ms=10.0,
            max_matrix_slice_p95_ms=50.0,
            max_spatial_window_p95_ms=20.0,
            max_spatial_radius_p95_ms=50.0,
            max_training_span_to_payload_ratio=4.0,
            min_training_samples_per_second=50_000,
            skip_training_benchmark=False,
            allow_training_risk_flags=False,
            source="source.h5ad",
            exported="exported.h5ad",
        )

        gates = _artifact_quality_gates(_e2e_summary(steps), steps, args)

        self.assertEqual(gates["status"], "fail")
        failed = {gate["name"] for gate in gates["gates"] if gate["status"] == "fail"}
        self.assertEqual(failed, {"roundtrip_ok"})
        self.assertEqual(
            [gate["name"] for gate in gates["gates"]].count("roundtrip_ok"),
            1,
        )

    def test_training_risk_flags_fail_quality_gates_by_default(self):
        steps = {
            "storage_final": {
                "storage_amplification": 1.5,
                "by_profile": {
                    "analysis": {"storage_amplification": 1.1},
                    "training": {"storage_amplification": 1.2},
                },
            },
            "online_query": {
                "metadata_query_seconds": {"p95": 0.001},
                "matrix_slice_seconds": {"p95": 0.002},
            },
            "training_benchmark": {
                "samples_per_second": 60_000,
                "span_to_payload_ratio": 3.0,
                "errors": [],
            },
            "training_audit": {"risk_flags": ["uneven_shard_payloads"], "split_audit": {"leakage_violations": []}},
        }
        args = Namespace(
            max_analysis_storage_amp=1.3,
            max_training_storage_amp=2.0,
            max_final_storage_amp=2.0,
            max_metadata_query_p95_ms=10.0,
            max_matrix_slice_p95_ms=50.0,
            max_spatial_window_p95_ms=20.0,
            max_spatial_radius_p95_ms=50.0,
            max_training_span_to_payload_ratio=4.0,
            min_training_samples_per_second=50_000,
            skip_training_benchmark=False,
            allow_training_risk_flags=False,
        )

        gates = _e2e_quality_gates(_e2e_summary(steps), args)

        self.assertEqual(gates["status"], "fail")
        failed = {gate["name"] for gate in gates["gates"] if gate["status"] == "fail"}
        self.assertEqual(failed, {"training_risk_flags"})

        args.allow_training_risk_flags = True
        gates = _e2e_quality_gates(_e2e_summary(steps), args)
        risk_gate = next(gate for gate in gates["gates"] if gate["name"] == "training_risk_flags")
        self.assertEqual(risk_gate["status"], "skip")
        self.assertEqual(gates["status"], "pass")

    def test_split_leakage_fails_even_when_training_risks_are_allowed(self):
        steps = {
            "storage_final": {
                "storage_amplification": 1.5,
                "by_profile": {
                    "analysis": {"storage_amplification": 1.1},
                    "training": {"storage_amplification": 1.2},
                },
            },
            "online_query": {
                "metadata_query_seconds": {"p95": 0.001},
                "matrix_slice_seconds": {"p95": 0.002},
            },
            "training_benchmark": {
                "samples_per_second": 60_000,
                "span_to_payload_ratio": 3.0,
                "errors": [],
            },
            "training_audit": {
                "risk_flags": ["metadata_imbalance:donor_id"],
                "split_audit": {"leakage_violations": ["donor_a:train,val"]},
            },
        }
        args = Namespace(
            max_analysis_storage_amp=1.3,
            max_training_storage_amp=2.0,
            max_final_storage_amp=2.0,
            max_metadata_query_p95_ms=10.0,
            max_matrix_slice_p95_ms=50.0,
            max_spatial_window_p95_ms=20.0,
            max_spatial_radius_p95_ms=50.0,
            max_training_span_to_payload_ratio=4.0,
            min_training_samples_per_second=50_000,
            skip_training_benchmark=False,
            allow_training_risk_flags=True,
        )

        gates = _e2e_quality_gates(_e2e_summary(steps), args)

        self.assertEqual(gates["status"], "fail")
        failed = {gate["name"] for gate in gates["gates"] if gate["status"] == "fail"}
        self.assertEqual(failed, {"training_split_leakage"})

    def test_e2e_spatial_gates_fail_when_online_spatial_latency_regresses(self):
        steps = {
            "storage_final": {
                "storage_amplification": 1.5,
                "by_profile": {
                    "analysis": {"storage_amplification": 1.1},
                    "training": {"storage_amplification": 1.2},
                },
            },
            "online_query": {
                "metadata_query_seconds": {"p95": 0.001},
                "matrix_slice_seconds": {"p95": 0.002},
                "spatial_window_seconds": {"p95": 0.021},
                "spatial_radius_query_seconds": {"p95": 0.060},
            },
            "training_benchmark": {
                "samples_per_second": 60_000,
                "span_to_payload_ratio": 3.0,
                "errors": [],
            },
            "training_audit": {"risk_flags": [], "split_audit": {"leakage_violations": []}},
        }

        gates = _e2e_quality_gates(
            _e2e_summary(steps),
            Namespace(
                max_analysis_storage_amp=1.3,
                max_training_storage_amp=2.0,
                max_final_storage_amp=2.0,
                max_metadata_query_p95_ms=10.0,
                max_matrix_slice_p95_ms=50.0,
                max_spatial_window_p95_ms=20.0,
                max_spatial_radius_p95_ms=50.0,
                max_training_span_to_payload_ratio=4.0,
                min_training_samples_per_second=50_000,
                skip_training_benchmark=False,
                allow_training_risk_flags=False,
            ),
        )

        self.assertEqual(gates["status"], "fail")
        failed = {gate["name"] for gate in gates["gates"] if gate["status"] == "fail"}
        self.assertEqual(failed, {"spatial_window_p95_ms", "spatial_radius_query_p95_ms"})


if __name__ == "__main__":
    unittest.main()
