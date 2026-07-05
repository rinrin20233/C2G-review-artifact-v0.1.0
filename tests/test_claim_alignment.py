from pathlib import Path

import c2g.workloads as workloads
from c2g.training_shards import benchmark_training_shards


def test_public_docs_state_v011_claim_scope():
    readme = Path("README.md").read_text(encoding="utf-8")
    claim_doc = Path("docs/claim_alignment_v0.1.1.md").read_text(encoding="utf-8")

    assert "C2G v0.1.1" in readme
    assert "not intended to show" in claim_doc
    assert "dominates every primitive scan" in claim_doc
    assert "does not claim to" in readme
    assert "does not claim full" in claim_doc
    assert "model-training speed" in claim_doc


def test_training_workload_is_scoped_to_input_pipeline():
    by_name = {workload.name: workload for workload in workloads.WORKLOADS}

    purpose = by_name["training_shard_read"].purpose
    assert "input-pipeline" in purpose
    assert "DataLoader-like" not in purpose


def test_training_benchmark_reports_scope(monkeypatch, tmp_path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text('{"source_dataset_id": "ds"}', encoding="utf-8")

    class _ImmediateFuture:
        def result(self):
            return {
                "batches": 1,
                "samples": 2,
                "nnz": 3,
                "span_nnz": 3,
                "batch_latencies_seconds": [0.01],
                "errors": [],
                "unique_shards": [0],
            }

    class _FakeExecutor:
        def __init__(self, max_workers):
            self.max_workers = max_workers

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def submit(self, *args, **kwargs):
            return _ImmediateFuture()

    monkeypatch.setattr("c2g.training_shards.ProcessPoolExecutor", _FakeExecutor)
    monkeypatch.setattr("c2g.training_shards.as_completed", lambda futures: futures)

    result = benchmark_training_shards(
        manifest_path,
        num_workers=1,
        batches_per_worker=1,
        batch_size=2,
    )

    assert result["benchmark_scope"].startswith("input_pipeline")
    assert "end-to-end model training speed" in " ".join(result["notes"])
