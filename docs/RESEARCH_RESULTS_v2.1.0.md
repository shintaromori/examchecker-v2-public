# v2.1.0 Research Results: Public Aggregate Summary

This page summarizes the fixed v2.1.0 baseline. The machine-readable
aggregate-only export is [`stage5_aggregate_metrics.csv`](../results/v2.1.0/stage5_aggregate_metrics.csv).
The public package does not include the 640-run SQLite databases, original
question text, per-run decisions, rationales, prompts, or raw provider
responses.

## Study scope and scoring

- 24 normal questions / 60 subquestions and 8 fixed Mutation cases.
- Ten repetitions per condition, with Qwen3.8:27b and GPT-6 Luna.
- 640 Pipeline Runs total: 320 per model; 480 normal and 160 Mutation runs.
- All 640 Pipeline Run records have status `completed` and a saved Stage 6
  record. Stage 6 `execution_status` was Qwen success/partial/failed
  315/1/4 and GPT-6 Luna 318/2/0; a saved Stage 6 record is not equivalent to
  a successful complete run.
- Normal Q and target answer A are evaluated against the approved canonical
  Gold. FPR is `FP / (FP + TN)` among determinate judgments.
- Mutation Q/A results on subquestion 3 use the existing
  `expected_labels.json` design labels, not expert-confirmed truth. Unchanged
  subquestions use approved canonical Gold where applicable. TPR/FNR/FPR are
  conditional on determinate outputs; `uncertain` and missing outputs remain
  separate.
- Valid-output rate counts recognized structured judgments, including
  `uncertain`, over all planned judgment slots.
- Independent answer B has no approved correctness Gold. Its Stage 5B
  accuracy, TPR, FNR, and FPR are not evaluated.

## Normal-problem Stage 5

| Model | Stage | Valid output | FP / TN | Uncertain | Missing | FPR |
|---|---|---:|---:|---:|---:|---:|
| Qwen3.8:27b | 5Q | 595/600 | 1 / 594 | 0 | 5 | 0.17% |
| Qwen3.8:27b | 5QA | 598/600 | 0 / 598 | 0 | 2 | 0% |
| Qwen3.8:27b | 5QB | 598/600 | 3 / 595 | 0 | 2 | 0.50% |
| Qwen3.8:27b | 5A | 600/600 | 1 / 599 | 0 | 0 | 0.17% |
| GPT-6 Luna | 5Q | 600/600 | 0 / 594 | 6 | 0 | 0% |
| GPT-6 Luna | 5QA | 600/600 | 1 / 599 | 0 | 0 | 0.17% |
| GPT-6 Luna | 5QB | 595/600 | 1 / 591 | 3 | 5 | 0.17% |
| GPT-6 Luna | 5A | 600/600 | 0 / 600 | 0 | 0 | 0% |

5B output availability is included in the CSV, but 5B correctness is unassessed
because the generated B lacks approved Gold.

## Mutation Stage 5

The design-labeled positive sets contain 20 Q-defect judgments and 20
target-answer-defect judgments per Stage/model. The full planned set contains
240 judgment slots.

| Model | Stage | TP / TN / FP / FN | Uncertain | Missing | TPR | FNR | FPR |
|---|---|---:|---:|---:|---:|---:|---:|
| Qwen3.8:27b | 5Q | 20 / 217 / 0 / 0 | 0 | 3 | 100% | 0% | 0% |
| Qwen3.8:27b | 5QA | 12 / 201 / 19 / 8 | 0 | 0 | 60% | 40% | 8.64% |
| Qwen3.8:27b | 5QB | 14 / 219 / 1 / 5 | 1 | 0 | 73.68% | 26.32% | 0.45% |
| Qwen3.8:27b | 5A | 17 / 220 / 0 / 3 | 0 | 0 | 85% | 15% | 0% |
| GPT-6 Luna | 5Q | 20 / 220 / 0 / 0 | 0 | 0 | 100% | 0% | 0% |
| GPT-6 Luna | 5QA | 20 / 205 / 15 / 0 | 0 | 0 | 100% | 0% | 6.82% |
| GPT-6 Luna | 5QB | 20 / 220 / 0 / 0 | 0 | 0 | 100% | 0% | 0% |
| GPT-6 Luna | 5A | 20 / 220 / 0 / 0 | 0 | 0 | 100% | 0% | 0% |

On answer-defect cases, 5QA also judged the otherwise normal Q invalid 19/20
times for Qwen and 15/20 times for GPT-6 Luna. This is a fixed-case
cross-judgment observation, not a population estimate. Stage 5B has no
correctness Gold and is omitted from the confusion metrics.

## Interpretation limits

The study contains 24 normal and 8 Mutation case definitions; repeated runs
do not increase the number of unique problems. The Mutation expected labels
are analysis design labels, not expert-confirmed truth for this report.
Stage 3/4 outputs are not scored against a validated accuracy Gold.
Therefore these fixed-study results do not guarantee general examination
review performance or establish causal effects of adding A/B context.
