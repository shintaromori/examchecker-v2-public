# EXAMCHECKER v2.1.0 Release Notes

## Summary

EXAMCHECKER v2.1.0 is the recommended research-development version after the
Paper 1 baseline. v2.0.3 remains the preserved Paper 1 reference version.
Paper 2's C-P network, adversarial Mutation generation, and repeated-review
research use v2.1.0 as their planned baseline. This release does not include
v2.2.0 development.

## Changes

- Added immutable **Condition** records with normalized specifications and
  fingerprints.
- Added **Pipeline Run IDs**, repetition numbers, and run status tracking.
  Stage Runs and Stage 6 reports can be scoped to one Pipeline Run.
- Added five independent Stage 5 assessments:
  - **5Q**: Q validity using Q only.
  - **5QA**: Q validity using Q and target answer A.
  - **5QB**: Q validity using Q and independent answer B.
  - **5A**: A correctness using Q and A.
  - **5B**: B correctness using Q and B.
- Stage 6 deterministically aggregates the saved results for its Pipeline Run.
  It does not call an LLM or vote across judgments.
- Preserved per-Stage provider/model settings and support for local Ollama and
  optional Cloud providers. Cloud calls remain disabled by default and require
  explicit permission, a user-supplied key, current prices, and positive
  budgets.
- Extended the SQLite schema to version 5. Supported existing schema versions
  migrate additively when initialized; unsupported versions fail explicitly.
- Preserved v2.0.3 standalone and M0/M1 workflows for compatibility.

## Research baseline

The completed baseline contains 640 Pipeline Runs: 24 normal questions and 8
fixed Mutation cases, each repeated ten times with Qwen3.8:27b and GPT-6 Luna.
The v2.1.0 addition includes only a sanitized aggregate Stage 5 CSV, not the
experiment databases or per-run free text.
All 640 Pipeline Run records have a Stage 6 record; the saved
`execution_status` totals are Qwen success/partial/failed 315/1/4 and GPT-6
Luna 318/2/0.

On the fixed normal Gold, Stage 5 FPRs ranged from 0% to 0.50%. On the Mutation
design labels, 5Q detected 20/20 Q-defect opportunities for both models, and
5A detected 17/20 official-answer A defects for Qwen and 20/20 for GPT-6 Luna.
When defective A was included in 5QA, the otherwise normal Q was marked
invalid in 19/20 trials for Qwen and 15/20 for GPT-6 Luna. This supports
keeping question and answer assessments separate; it is not a general
performance guarantee.

The v2.1.0 Mutation analysis treats `expected_labels.json` for subquestion 3
as design expectations, not expert-confirmed truth. Unchanged subquestions use
approved canonical Gold where applicable. Independent answer B has no approved
correctness Gold, so 5B accuracy, TPR, FNR, and FPR are not evaluated.

See [the public aggregate interpretation](../RESEARCH_RESULTS_v2.1.0.md) and
[`results/v2.1.0/stage5_aggregate_metrics.csv`](../../results/v2.1.0/stage5_aggregate_metrics.csv).

## Data and license

The existing all-rights-reserved license is unchanged. The v2.1.0 addition
does not include standalone university question text, official answers, raw
experiment databases, complete provider request/response bodies, or per-run
free-text rationales. The previously included Paper 1 PDF and its approved
quotations remain unchanged. v2.1.0 research databases and detailed per-item
analysis remain outside the public package. No v2.2.0 materials, Curriculum
Gold/D8 assets, Paper 2 C-P network results, or adversarial-generation
implementation are included.

## Validation at release preparation

- Full public test suite: **177 passed, 10 skipped**.
- The six CLI evaluation tests requiring the non-public R7K-03 Q/A files were
  skipped by the existing test-data guard. Four more tests requiring the
  non-public canonical manifest/inputs or saved regression index were skipped.
- Existing `scripts/verify_public_results.py` completed successfully for the
  preserved v2.0.3 public exports.
- The v2.1.0 baseline SQLite databases passed `integrity_check`; no model
  calls or experiment reruns were made during release preparation.
