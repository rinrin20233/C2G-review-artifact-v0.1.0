# BioFrame Delivery Quickstart

This guide is the shortest path from a local h5ad or Xenium bundle to a
validated BioFrame artifact.

## Install

```bash
python -m pip install -e ".[interop]"
```

Use `PYTHONPATH=src .venv/bin/python -m bioframe.cli ...` instead of
`bioframe ...` when running directly from this repository without installing the
console script.

## h5ad Artifact

Import the lossless, economical profile first:

```bash
bioframe discover-h5ad ~/Downloads \
  --target-obs 1000000 \
  --target-tolerance 0 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --ignore-invalid

bioframe import input.h5ad atlas.bioframe \
  --dataset-id atlas \
  --profile minimal
```

`discover-h5ad` is a cheap preflight check. It reads only HDF5 metadata and
reports h5ad size, cell count, feature count, X shape, raw/X shape, and common
group keys before any expensive import or benchmark run. Use `--min-vars 10000`
when looking for broad single-cell transcriptome files so panel-style spatial
h5ad files do not satisfy a 1M-cell target by accident. Use
`--min-size-bytes` and `--ignore-invalid` when scanning active download
directories that may contain partial or placeholder `.h5ad` files.
Every discovery record includes the file size and UTC modification time. Add
`--sha256` when the report needs a content fingerprint for handoff or audit;
the hash is computed by streaming the entire h5ad, so it is deliberately not
enabled by default for large files.
Discovery records also include `source_scale_class` and
`source_provenance_kind`. When `--target-obs` is supplied, matching records
include `target_delta_obs`; files that pass the size/minimum filters but miss
the exact target are listed under `target_misses`. This makes strict 1M searches
auditable even when the nearest local file is, for example, an 815k-cell atlas.

Add analysis layouts for interactive work:

```bash
bioframe optimize atlas.bioframe/manifest.json \
  --for analysis \
  --metadata-index online
```

Add training shards:

```bash
bioframe optimize atlas.bioframe/manifest.json \
  --for training \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1
```

Export a round-trip h5ad when you want the delivery audit to include source
compatibility:

```bash
bioframe export-h5ad atlas.bioframe/manifest.json atlas_roundtrip.h5ad
```

For unattended runs, `deliver-h5ad` can do the same work with an explicit
profile:

```bash
bioframe deliver-h5ad ~/Downloads atlas.bioframe \
  --target-obs 815769 \
  --target-tolerance 0 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --delivery-profile minimal \
  --roundtrip-export-path atlas_roundtrip.h5ad \
  --summary-json atlas_summary.json \
  --summary-md atlas_summary.md
```

Profiles are intentionally economical:

| profile | Built layouts | Typical use |
|---|---|---|
| `minimal` | obs/var tables, CSR matrix, raw view, source map | transparent acceleration and lossless round-trip |
| `analysis` | minimal + metadata index, hierarchy tables, CSC companion, spatial index when present | interactive analysis and online services |
| `training` | minimal + RNA sparse-token training shards and split audit | model pretraining/fine-tuning input |
| `full` | minimal + analysis + training | pressure tests and release evidence |

Run the delivery audit:

```bash
bioframe benchmark-artifact atlas.bioframe/manifest.json \
  --source input.h5ad \
  --exported atlas_roundtrip.h5ad \
  --online-filter-column cell_type \
  --max-selected-cells 256 \
  --training-workers 4 \
  --training-batches-per-worker 40 \
  --training-batch-size 64 \
  --training-shuffle-window-shards 4 \
  --training-sampling-mode span \
  --training-local-window-size 256 \
  --max-analysis-storage-amp 1.6 \
  --max-final-storage-amp 5.0 \
  --max-training-storage-amp 2.0 \
  --output-json atlas_artifact_audit.json
```

If `--source` and `--exported` are supplied, `benchmark-artifact` also gates a
backed structural and sampled matrix comparison. Omit those two arguments for a
storage/online/training audit only.

For a fresh local h5ad, `benchmark-e2e` can run the same round-trip gate in one
report:

```bash
bioframe benchmark-e2e input.h5ad atlas.bioframe \
  --metadata-index online \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1 \
  --online-filter-column cell_type \
  --training-workers 4 \
  --training-batches-per-worker 200 \
  --training-batch-size 64 \
  --roundtrip-export-path atlas_roundtrip.h5ad \
  --output-json atlas_e2e_report.json
```

For unattended delivery runs, `deliver-h5ad` first scans one or more
directories and only starts work when a matching h5ad exists. If the target
BioFrame artifact already has a `manifest.json`, it refreshes the round-trip
export and artifact audit without re-importing or rewriting the large matrix
layouts. Add `--force-rebuild` when you intentionally want a clean e2e rebuild.

```bash
bioframe deliver-h5ad ~/Downloads /data/bioframe-runs/atlas.bioframe \
  --target-obs 1000000 \
  --target-tolerance 0 \
  --min-vars 10000 \
  --min-size-bytes 1000000000 \
  --ignore-invalid \
  --sha256 \
  --metadata-index online \
  --metadata-columns cell_type,donor_id \
  --split-columns donor_id \
  --val-fraction 0.1 \
  --test-fraction 0.1 \
  --online-filter-column cell_type \
  --training-workers 4 \
  --training-batches-per-worker 200 \
  --training-batch-size 64 \
  --output-json atlas_delivery_report.json \
  --summary-json atlas_delivery_summary.json \
  --summary-md atlas_delivery_summary.md
```

When no file matches, the command writes a `status: no_candidate` report and
does not create a BioFrame artifact. When a candidate is found, the e2e report
includes `discovery.selected`, `discovery.filters`, and `discovery.roots` so the
audited source file is traceable. Keep `--sha256` off during polling loops and
turn it on for the final delivery run if the dataset is already stable.
Use `benchmark-discovered-h5ad` instead when you explicitly want discovery plus
a mandatory from-scratch e2e benchmark.

Before reusing an existing delivery summary as a baseline, audit that its local
source h5ad still matches the recorded file metadata:

```bash
bioframe audit-delivery-source atlas_delivery_summary.json \
  --output-json atlas_source_audit.json \
  --output-md atlas_source_audit.md
```

This fast audit checks path, name, byte size, modification time, `n_obs`,
`n_vars`, `X` shape, and `raw/X` shape. Add `--sha256` only when the release
needs a full content fingerprint, because large h5ad files must be streamed in
full.

## Xenium Artifact

```bash
bioframe deliver-xenium xenium_outs xenium.bioframe \
  --dataset-id xenium \
  --online-filter-column segmentation_method \
  --max-selected-cells 64 \
  --training-workers 4 \
  --training-batches-per-worker 40 \
  --training-batch-size 64 \
  --training-local-window-size 256 \
  --max-analysis-storage-amp 5.0 \
  --max-final-storage-amp 10.0 \
  --max-training-storage-amp 4.0 \
  --max-spatial-window-p95-ms 60 \
  --allow-training-risk-flags \
  --output-json xenium_delivery_report.json \
  --summary-json xenium_delivery_summary.json \
  --summary-md xenium_delivery_summary.md
```

Panel-style Xenium h5ad files can show high amplification ratios because the
source h5ad is small and compressed. Judge both absolute bytes and profile-level
amplification. For replicated physical stress cohorts, use a wider spatial
window p95 gate such as 60 ms and keep the observed value in the delivery
summary; true biological release benchmarks should tighten this again on
independent public cohorts.

## Delivery Gates

The default artifact audit fails on:

- analysis-profile storage above the requested threshold
- training-profile storage above the requested threshold
- final storage above the requested threshold
- metadata query p95 above threshold
- matrix slice p95 above threshold
- spatial window/radius p95 above threshold when spatial data is present
- training throughput below threshold
- training span-to-payload ratio above threshold
- training benchmark errors
- training audit risk flags
- training split leakage violations
- h5ad round-trip structural mismatch when source/exported paths are supplied

Training risk flags are strict by default. Use
`--allow-training-risk-flags` only for exploratory development runs, not release
or delivery reports.

## Delivery Dashboard

After each dataset writes a `*_delivery_summary.json`, combine summaries into a
single release dashboard:

```bash
bioframe summarize-deliveries \
  atlas_delivery_summary.json \
  xenium_delivery_summary.json \
  --output-json delivery_dashboard.json \
  --output-md delivery_dashboard.md
```

The dashboard keeps one row per dataset with shape, quality status, storage
amplification, p95 query metrics, training throughput, round-trip status, and
gate warnings. It is intended as the final human-readable release page plus a
machine-readable handoff artifact. Delivery summaries and dashboards also carry
the runtime environment: Python version, platform, CPU count, and key package
versions for reproducibility and benchmark drift review.

For release automation, add `--require-ready` so failed datasets return a
non-zero exit code. Add `--require-no-warnings` when skipped gates or training
risk flags should also block publication.

Compare a current dashboard against a saved baseline to catch performance or
storage drift:

```bash
bioframe audit-delivery-drift \
  baseline_delivery_dashboard.json \
  delivery_dashboard.json \
  --output-json delivery_drift.json \
  --output-md delivery_drift.md
```

The drift gate treats p95 latency and storage amplification as lower-is-better,
and training throughput as higher-is-better. Runtime differences are reported as
warnings by default; add `--require-same-runtime` when a release must be
compared under the same Python/platform/package environment.

Once a complete delivery release has a compact `delivery_release_summary.json`,
use summary comparison as the lightweight CI gate:

```bash
bioframe compare-delivery-release-summaries \
  baseline_delivery_release_summary.json \
  delivery_release_summary.json \
  --require-same-datasets \
  --output-json delivery_release_summary_comparison.json \
  --output-md delivery_release_summary_comparison.md
```

The GitHub Actions workflow accepts the same check through
`release_summary_baseline`, `release_summary_current`, and
`release_summary_require_same_datasets`. When using the single
`build-delivery-release` CI path, pass `build_release_baseline_summary` to run
the comparison as part of the release build and upload the comparison artifact.
If the baseline summary contains source audit rows, the comparison also fails
when the current summary drops that coverage or changes a previously passing
source audit to a non-passing status.

The compact summary includes dataset identity as well as performance:
`source_shape`, `source_n_obs`, `source_n_vars`, `source_scale_class`, and
`source_provenance_kind`. Summary comparison treats identity drift as a release
failure when both baseline and current summaries contain the fields. This keeps
real h5ad runs, replicated physical stress runs, and synthetic smoke runs
separate in CI.
When baseline and current summaries contain discovery reports, comparison also
gates discovery evidence coverage and target-miss stability. Dropping a prior
strict 1M discovery report, changing its target count, or changing its top
target-miss result is treated as a release failure.

Finally, write a compact evidence index so the release has a single
machine-readable entry point:

```bash
bioframe package-delivery-evidence delivery_dashboard.json \
  --summary atlas_delivery_summary.json \
  --summary xenium_delivery_summary.json \
  --source-audit atlas_source_audit.json \
  --discovery-report atlas_1m_discovery.json \
  --drift-report delivery_drift.json \
  --output-json delivery_evidence.json \
  --output-md delivery_evidence.md \
  --bundle-dir delivery_evidence_bundle
```

The evidence index records dataset status, gate status, source audit status,
optional discovery target-miss evidence, artifact paths, sizes, modification
times, and sha256 digests for the small JSON evidence files. With
`--bundle-dir`, it also copies the small evidence files into
`delivery_evidence_bundle/artifacts/` and writes
`delivery_evidence_bundle/delivery_evidence.json` plus Markdown, a README, and
`delivery_evidence_bundle/delivery_acceptance_spec.json` for bundle-local
handoff or archival.

Verify the evidence index and copied bundle before publication:

```bash
bioframe verify-delivery-evidence delivery_evidence_bundle/delivery_evidence.json \
  --bundle-dir delivery_evidence_bundle \
  --prefer-bundle \
  --output-json delivery_evidence_verification.json \
  --output-md delivery_evidence_verification.md
```

When `delivery_acceptance_spec.json` is present in the bundle, verification also
runs that bundle-local acceptance spec and records `bundle_acceptance_status`.

For handoff, one auto-detecting command can verify a bundle directory, archive,
acceptance spec, evidence JSON, or promoted baseline directory:

```bash
bioframe verify-delivery-package delivery_evidence_bundle.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 delivery_evidence_archive.json)" \
  --output-json delivery_package_verification.json \
  --output-md delivery_package_verification.md
```

For promoted baselines, it verifies `baseline_manifest.json` and the pinned
dashboard hash:

```bash
bioframe verify-delivery-package baselines/my-release
```

Archive and verify a promoted baseline for portable handoff:

```bash
bioframe archive-delivery-baseline \
  baselines/my-release \
  baselines/my-release.tar.gz \
  --output-json baselines/my-release_archive.json \
  --output-md baselines/my-release_archive.md

bioframe verify-delivery-baseline-archive \
  baselines/my-release.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 baselines/my-release_archive.json)" \
  --output-json baselines/my-release_archive_verification.json \
  --output-md baselines/my-release_archive_verification.md
```

For routine releases, prefer the single pipeline wrapper after the per-dataset
delivery summaries exist:

```bash
bioframe build-delivery-release delivery_release \
  --release-id my-release \
  --summary atlas_delivery_summary.json \
  --summary xenium_delivery_summary.json \
  --source-audit atlas_source_audit.json \
  --discovery-report atlas_1m_discovery.json \
  --baseline-release-summary baseline_delivery_release_summary.json \
  --replace
```

This writes a complete release directory with `delivery_release_report.json`,
`delivery_dashboard.json`, `delivery_drift.json`, `delivery_evidence_bundle/`,
`delivery_evidence_bundle.tar.gz`, `baseline/`, `baseline.tar.gz`,
`delivery_handoff/`, `delivery_handoff.tar.gz`,
`delivery_acceptance_spec.json`, `delivery_acceptance.json`, optional source
audit and discovery records inside the evidence bundle, and
`delivery_release_summary.json`. When `--baseline-release-summary` is supplied,
it also writes `delivery_release_summary_comparison.json` and fails the release
if compact summary metrics regress past the configured thresholds. Pass
`--baseline-dashboard previous_delivery_dashboard.json` to audit regressions
against the prior accepted release instead of using the new dashboard as its
first self-baseline.
The compact `delivery_release_summary.json` also includes `source_audits` rows
when source audit artifacts were supplied, so receivers can see source coverage
and audit status without opening the full evidence index.
When discovery reports are supplied, it also includes `discovery_reports` rows
with target obs, match count, target-miss count, and top target miss summaries.

Verify the generated release index before handoff:

```bash
bioframe verify-delivery-release-index delivery_release/delivery_release_index.json \
  --output-json delivery_release/delivery_release_index_verification.json \
  --output-md delivery_release/delivery_release_index_verification.md
```

Archive the whole release directory when the receiver or auditor should get
the complete dashboard, drift, evidence, baseline, handoff, index, and
acceptance trail as one file:

```bash
bioframe archive-delivery-release-dir \
  delivery_release \
  delivery_release.tar.gz \
  --output-json delivery_release_archive.json \
  --output-md delivery_release_archive.md

bioframe verify-delivery-release-dir-archive \
  delivery_release.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 delivery_release_archive.json)" \
  --output-json delivery_release_archive_verification.json \
  --output-md delivery_release_archive_verification.md

bioframe verify-delivery-package delivery_release.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 delivery_release_archive.json)" \
  --output-json delivery_release_archive_package_verification.json \
  --output-md delivery_release_archive_package_verification.md

bioframe summarize-delivery-release delivery_release.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 delivery_release_archive.json)" \
  --output-json delivery_release_summary.json \
  --output-md delivery_release_summary.md

bioframe compare-delivery-release-summaries \
  baselines/my-release/delivery_release_summary.json \
  delivery_release_summary.json \
  --require-same-datasets \
  --output-json delivery_release_summary_comparison.json \
  --output-md delivery_release_summary_comparison.md
```

Index the full handoff set in a release manifest:

```bash
bioframe write-delivery-release-manifest delivery_release_manifest.json \
  --release-id my-release \
  --package delivery_acceptance_spec.json \
  --package delivery_evidence_bundle.tar.gz \
  --package baselines/my-release.tar.gz \
  --output-md delivery_release_manifest.md

bioframe verify-delivery-release-manifest delivery_release_manifest.json \
  --output-json delivery_release_manifest_verification.json \
  --output-md delivery_release_manifest_verification.md
```

The same release manifest can be handed to the auto-detecting receiver command:

```bash
bioframe verify-delivery-package delivery_release_manifest.json \
  --output-json delivery_release_manifest_package_verification.json \
  --output-md delivery_release_manifest_package_verification.md
```

For a self-contained directory handoff, copy the portable archives and write a
README plus release manifest:

```bash
bioframe package-delivery-release delivery_handoff \
  --release-id my-release \
  --package delivery_evidence_bundle.tar.gz \
  --package baselines/my-release.tar.gz \
  --output-json delivery_handoff_report.json \
  --output-md delivery_handoff_report.md

cd delivery_handoff
bioframe verify-delivery-package .
```

Archive the self-contained handoff when the receiver should get one portable
file:

```bash
bioframe archive-delivery-release \
  delivery_handoff \
  delivery_handoff.tar.gz \
  --output-json delivery_handoff_archive.json \
  --output-md delivery_handoff_archive.md

bioframe verify-delivery-release-archive \
  delivery_handoff.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 delivery_handoff_archive.json)" \
  --output-json delivery_handoff_archive_verification.json \
  --output-md delivery_handoff_archive_verification.md
```

The generic receiver command also accepts that archive:

```bash
bioframe verify-delivery-package delivery_handoff.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 delivery_handoff_archive.json)" \
  --output-json delivery_handoff_archive_package_verification.json \
  --output-md delivery_handoff_archive_package_verification.md
```

For tar.gz archives, omitting `--expected-sha256` leaves the outer archive
digest unpinned; package verification will pass if the extracted bundle is
valid, but the report will include `archive_without_expected_sha256`. Add
`--require-no-warnings` when warning-free verification is required.

Archive the verified bundle into a portable tarball:

```bash
bioframe archive-delivery-evidence \
  delivery_evidence_bundle \
  delivery_evidence_bundle.tar.gz \
  --output-json delivery_evidence_archive.json \
  --output-md delivery_evidence_archive.md
```

Verify a received tarball before trusting the evidence:

```bash
bioframe verify-delivery-evidence-archive \
  delivery_evidence_bundle.tar.gz \
  --expected-sha256 "$(jq -r .archive.sha256 delivery_evidence_archive.json)" \
  --output-json delivery_evidence_archive_verification.json \
  --output-md delivery_evidence_archive_verification.md
```

Use one acceptance command in CI or release handoff:

```bash
bioframe accept-delivery-release delivery_dashboard.json \
  --drift-report delivery_drift.json \
  --evidence-json delivery_evidence_bundle/delivery_evidence.json \
  --bundle-dir delivery_evidence_bundle \
  --archive-path delivery_evidence_bundle.tar.gz \
  --expected-archive-sha256 "$(jq -r .archive.sha256 delivery_evidence_archive.json)" \
  --handoff-package delivery_handoff.tar.gz \
  --expected-handoff-sha256 "$(jq -r .archive.sha256 delivery_handoff_archive.json)" \
  --output-json delivery_acceptance.json \
  --output-md delivery_acceptance.md
```

The same acceptance can be pinned in a JSON spec so CI does not duplicate long
command lines:

```json
{
  "schema_version": "bioframe.delivery_acceptance_spec.v1",
  "release_id": "my-release",
  "require_no_warnings": false,
  "artifacts": {
    "dashboard": "delivery_dashboard.json",
    "drift_report": "delivery_drift.json",
    "evidence_json": "delivery_evidence_bundle/delivery_evidence.json",
    "bundle_dir": "delivery_evidence_bundle",
    "archive_path": "delivery_evidence_bundle.tar.gz",
    "expected_archive_sha256": "...",
    "handoff_package": "delivery_handoff.tar.gz",
    "expected_handoff_sha256": "..."
  }
}
```

Run it with:

```bash
bioframe write-delivery-acceptance-spec delivery_acceptance_spec.json \
  --dashboard delivery_dashboard.json \
  --drift-report delivery_drift.json \
  --evidence-json delivery_evidence_bundle/delivery_evidence.json \
  --bundle-dir delivery_evidence_bundle \
  --archive-path delivery_evidence_bundle.tar.gz \
  --archive-report delivery_evidence_archive.json \
  --handoff-package delivery_handoff.tar.gz \
  --handoff-report delivery_handoff_archive.json

bioframe audit-delivery-acceptance-spec delivery_acceptance_spec.json \
  --output-json delivery_acceptance_spec_audit.json \
  --output-md delivery_acceptance_spec_audit.md

bioframe accept-delivery-release-spec delivery_acceptance_spec.json \
  --output-json delivery_acceptance.json \
  --output-md delivery_acceptance.md
```

After acceptance, promote the passing dashboard into a drift baseline directory:

```bash
bioframe promote-delivery-baseline \
  delivery_dashboard.json \
  baselines/my-release \
  --acceptance-spec delivery_acceptance_spec.json \
  --release-id my-release \
  --output-json baselines/my-release/promotion.json \
  --output-md baselines/my-release/promotion.md
```

The baseline directory contains `delivery_dashboard.json`, which can be used as
the next `audit-delivery-drift` baseline, and `baseline_manifest.json`, which
records the dashboard hash, dataset ids, gate status, acceptance status, and
warning policy. Existing baselines are preserved unless `--replace` is set.

For future runs, prefer the baseline-directory wrapper so the manifest and
dashboard hash are checked before metric comparison:

```bash
bioframe audit-delivery-baseline \
  baselines/my-release \
  delivery_dashboard.json \
  --output-json delivery_drift.json \
  --output-md delivery_drift.md
```

The checked-in `CI` GitHub Actions workflow always runs the unit test suite. On
manual dispatch, prefer `delivery_package`; CI auto-detects bundle directories,
tar.gz archives, acceptance specs, evidence JSON files, release manifests, and
release indexes. Pass
`acceptance_spec` to force spec audit plus acceptance, or `evidence_archive`
plus optional `expected_archive_sha256` to force archive verification. All
generated JSON/Markdown reports are uploaded as CI artifacts. Set
`require_package_no_warnings=true` to fail auto-detected package verification on
warnings. To promote a release baseline in CI, pass `baseline_dashboard` and
`baseline_dir`; optionally pass `baseline_acceptance_spec`,
`baseline_replace=true`, and `baseline_require_no_warnings=true`. To run the
baseline-directory drift audit in CI, pass `drift_baseline_dir` and
`drift_current_dashboard`. To build a full release package during manual CI,
pass `build_release_dir` and newline- or comma-separated
`build_release_summaries`; optionally pass `build_release_id`,
`build_release_baseline_dashboard`, `build_release_replace=true`, and
`build_release_require_no_warnings=true`. The template at
`examples/delivery_acceptance_spec.example.json` shows the expected spec shape.

## Real Evidence

The current local CELLxGENE Discover h5ad pressure artifact is:

```text
/path/to/local/user/Downloads/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad
/private/tmp/bioframe_cellxgene_real_815k.bioframe
/private/tmp/bioframe_cellxgene_real_815k_artifact_audit.json
```

Do not relabel this artifact as a strict 1M run. The public object at
`https://datasets.cellxgene.cziscience.com/30127f02-d0b9-4b56-bf4c-e5b77e4989bd.h5ad`
matches the local file size (`10293731327` bytes) and the inspected h5ad shape
is 815,769 x 35,477. Use a separate CELLxGENE Census export or another local
h5ad for a true 1M-cell benchmark.

Latest audit status:

```text
status: ok
quality_gates: pass
cells x genes: 815,769 x 35,477
metadata query p95: 2.04 ms
matrix slice p95: 12.56 ms
training throughput: 134,140 samples/sec
training split policy: donor_id group split, no leakage
training risk flags: none
round-trip structural comparison: true
```

See [Real Public Pressure Test](real_public_pressure_test.md) for the full
benchmark history and tradeoff notes.
