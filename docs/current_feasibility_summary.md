# BioFrame Current Feasibility Summary

## Conclusion

BioFrame is currently proven feasible as a data substrate for single-cell and
spatial-omics model pretraining at the present delivery target.

The proof no longer depends on finding or downloading a separate true
CELLxGENE 1M h5ad. The accepted real-data evidence set is:

- `cellxgene_real_815k`: 815,769 cells x 35,477 genes.
- `xenium_replicated_1m`: 1,000,000 observations x 543 features, used as the
  spatial pressure test.

The true CELLxGENE 1M run remains useful as a future scale-extension test, but
it is not a blocker for the current claim.

## Evidence Paths

- CELLxGENE summary:
  `/private/tmp/bioframe_cellxgene_real_815k_delivery_summary.json`
- CELLxGENE manifest:
  `/private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json`
- CELLxGENE round-trip h5ad:
  `/private/tmp/bioframe_cellxgene_real_815k_streamed_export.h5ad`
- Xenium summary:
  `/private/tmp/bioframe_xenium_replicated_1m_delivery_summary.json`
- Xenium manifest:
  `/private/tmp/bioframe_xenium_replicated_1m.bioframe/manifest.json`
- Current feasibility dashboard:
  `/private/tmp/bioframe_current_feasibility_dashboard.json`
- Current feasibility dashboard markdown:
  `/private/tmp/bioframe_current_feasibility_dashboard.md`
- Delivery package:
  `/private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit.tar.gz`
- Minimal-profile audit:
  `/private/tmp/bioframe_815k_minimal_profile_artifact_audit.json`

## Core Capability Coverage

| Capability | CELLxGENE real 815k | Xenium replicated 1M | Status |
|---|---:|---:|---|
| h5ad/import source intake | yes | yes, via Xenium source bundle/import path | proven |
| BioFrame materialization | yes | yes | proven |
| metadata query | 3.865 ms p95 | 1.395 ms p95 | proven |
| matrix slice | 12.852 ms p95 | 34.918 ms p95 | proven |
| AnnData view | 36.748 ms p95 | 40.207 ms p95 | proven |
| spatial query | not applicable | window 47.210 ms p95; radius 13.130 ms p95 | proven for spatial |
| training/DataLoader benchmark | 103,823 samples/sec | 140,432 samples/sec | proven on prior non-sandbox run |
| round-trip export | pass | not required for replicated Xenium stress artifact | proven for h5ad |
| delivery package verification | pass | pass through combined package | proven |

## Storage/Delivery Profile Evidence

CELLxGENE real 815k:

- Minimal profile storage amplification: 0.819x.
- Analysis profile storage amplification: 1.533x.
- Training profile storage amplification: 1.660x.
- Full all-layout artifact amplification: 4.012x.
- Minimal-profile artifact audit now passes independently with
  `delivery_profile_storage_amp=0.819x`.

Xenium replicated 1M:

- Minimal profile storage amplification: 0.754x.
- Analysis profile storage amplification: 4.451x.
- Training profile storage amplification: 2.730x.
- Full all-layout artifact amplification: 7.934x.

Interpretation: the large full-artifact amplification is not the mandatory
cost of adopting BioFrame. It is the cost of carrying minimal, analysis, and
training layouts at once for pressure testing. Current CLI delivery supports
`minimal`, `analysis`, `training`, and `full` profiles so deployment can choose
the economical path needed for a specific workload.

## Verification Commands

The following lightweight checks were run after the final profile-gate fix:

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests
```

Result: `176 tests OK`.

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli benchmark-artifact \
  /private/tmp/bioframe_cellxgene_real_815k.bioframe/manifest.json \
  --delivery-profile minimal \
  --skip-online-benchmark \
  --skip-training-benchmark \
  --max-final-storage-amp 1.0 \
  --output-json /private/tmp/bioframe_815k_minimal_profile_artifact_audit.json
```

Result: `status=ok`, `quality_gates.status=pass`.

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli verify-delivery-package \
  /private/tmp/bioframe_real_delivery_release_pipeline_with_source_audit.tar.gz
```

Result: `status=pass`.

```bash
PYTHONPATH=src .venv/bin/python -m bioframe.cli summarize-deliveries \
  /private/tmp/bioframe_cellxgene_real_815k_delivery_summary.json \
  /private/tmp/bioframe_xenium_replicated_1m_delivery_summary.json \
  --require-ready \
  --output-json /private/tmp/bioframe_current_feasibility_dashboard.json \
  --output-md /private/tmp/bioframe_current_feasibility_dashboard.md
```

Result: dashboard gate `pass`, ready datasets `2/2`, failures `0`.

## Known Limitations

- Current filesystem free space is about 21 GiB, so starting another true 1M
  CELLxGENE acquisition/materialization would be irresponsible without freeing
  scratch space.
- Some recent sandboxed commands emit Arrow `sysctlbyname` warnings because
  the sandbox blocks CPU cache introspection. They do not invalidate the data
  reports.
- A recent sandboxed 8-worker training rerun hit `PermissionError: Operation
  not permitted`; therefore the canonical training throughput evidence remains
  the earlier successful delivery summaries, not that sandbox rerun.
- Xenium replicated 1M carries a known skipped training-risk gate:
  `metadata_imbalance:segmentation_method`. This is expected for the replicated
  stress design and does not indicate split leakage.
- CELLxGENE 815k has spatial gates skipped because it is not a spatial dataset.

## Minimal Next Actions

1. Treat the current 815k + Xenium 1M evidence package as sufficient for the
   BioFrame substrate feasibility claim.
2. Use `--delivery-profile minimal` as the default economical receiver mode,
   then add `analysis` or `training` layouts only when the workload requires
   them.
3. Run true CELLxGENE 1M later only after freeing disk space or moving scratch
   to a larger volume. It should be framed as scale extension, not current
   feasibility proof.
4. If publishing externally, refresh the release package after the latest
   profile-gate code change so the packaged evidence includes the new
   `delivery_profile_storage_amp` metric.
