# EXAMCHECKER v2.1.0

**Release date:** 2026-12-15

v2.0.3 remains the preserved Paper 1 reference. The Paper 1 PDF and existing
v2.0.3 public documents are retained; this release adds the v2.1.0
implementation and a focused change guide rather than rewriting the baseline
documentation.

## Highlights

- Added Conditions, Pipeline Run IDs, repetition metadata, and run-scoped
  Stage 6 aggregation in SQLite schema v5.
- Split Stage 5 into 5Q, 5QA, 5QB, 5A, and 5B independent assessments.
- Added `run-pipeline` for repeated end-to-end runs. Existing standalone Stage
  and M0/M1 entry points remain available.
- Preserved per-stage provider/model configuration and local/cloud provider
  support.
- Published an aggregate-only Stage 5 CSV from the existing 640-Pipeline-Run
  baseline. The experiment databases and per-run free text are not included.

The [v2.1.0 delta guide](https://github.com/shintaromori/examchecker-v2-public/blob/v2.1.0/docs/EXAMCHECKER_v2.1.0_delta.md)
compares the saved Paper 1 and v2.1.0 results, documents the 5B stability
aggregation using the Paper 1 method, and provides the changed commands,
settings, database behavior, and steps for starting a new experiment.

## Validation and limitations

- Full public test suite: **177 passed, 10 skipped**. Skips are limited to
  tests requiring non-public exam fixtures, canonical manifests, or saved
  regression inputs not included in this release.
- Public result verification, CLI help checks, lockfile validation, and package
  build completed successfully.
- Stage 5B stability is descriptive only. No approved correctness Gold exists
  for generated answer B, so 5B accuracy, TPR, FNR, and FPR are not reported.
- The fixed-study metrics do not guarantee general examination-review
  performance. See the delta guide for label and comparison limitations.

The existing all-rights-reserved terms are unchanged. No raw SQLite database,
standalone exam question, official answer, API key, personal data, v2.2.0
material, or unpublished C-P research is included.
