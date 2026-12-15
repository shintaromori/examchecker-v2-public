# EXAMCHECKER v2.1.0: Delta from v2.0.3

This is a change guide, not a replacement for the existing v2.0.3 public
documentation. v2.0.3 remains the Paper 1 reference; the Paper 1 PDF and the
existing baseline documents are retained. For unchanged installation, input,
rights, and system details, start with the [README](../README.md),
[Reproducibility](REPRODUCIBILITY.md), [Experiment data policy](EXPERIMENT_DATA_POLICY.md),
and [Publication decisions](PUBLICATION_CANDIDATES.md).

This guide covers only v2.1.0 implementation differences, comparison with the
existing Paper 1 experiment, and the steps needed to start a new experiment.
It uses saved analysis results only: no experiment was rerun and no new scoring
criterion was introduced.

## What changed

### Conditions, runs, and database

v2.1.0 adds `conditions` and `pipeline_runs` to the existing SQLite records:

```text
exam/materials -> condition -> pipeline run -> stage runs -> LLM calls
```

- A Condition identifies the exam's latest registered materials, pipeline
  mode, selected stages, and stage settings using a normalized fingerprint.
  Repeated runs with the same condition reuse that Condition.
- Every `run-pipeline` invocation creates a distinct Pipeline Run ID.
  `--repetition` records a positive repetition number; it is optional and is
  not constrained to be unique by the database. Use distinct numbers for
  planned repetitions.
- Stage Runs and the Stage 6 aggregate are linked to one Pipeline Run.
  Stage 6 is deterministic, makes no LLM call, and does not combine judgments
  from other repetitions.
- A generated independent answer B belongs to the Pipeline Run that produced
  it. B is excluded from the Condition fingerprint so a new B can be
  generated on each repetition.
- The SQLite schema is version 5. `init-db` applies the included migrations
  from supported schema versions 2–4. Back up an existing database before
  migration. Standard and Direct databases are mode-locked and must be kept
  separate.

The main new relationship is `conditions -> pipeline_runs -> stage_runs`;
other material, validation, and provider records retain their existing roles.
Database files can contain protected input text and provider output. Do not
publish them.

### Independent Stage 5 assessments

Standard mode now runs these separate Stage Runs:

| Stage | Judgment | Inputs |
|---|---|---|
| 5Q | Question validity | Q |
| 5QA | Question validity with target-answer context | Q + A |
| 5QB | Question validity with independent-answer context | Q + B |
| 5A | Target-answer correctness | Q + A |
| 5B | Independent-answer correctness | Q + B |

5Q, 5QA, 5QB, 5A, and 5B do not share a Stage Run or judgment output.
Standard mode generates B in Stage 2. Direct mode has no B and therefore
omits 5QB and 5B. The existing per-stage provider/model settings remain in
`config.example.toml`: `[stages.stage5a]` is shared by 5Q/5QA/5QB/5A, while
`[stages.stage5b]` configures 5B. This is not a separate model setting for
each of the five assessments.

The legacy individual-Stage and M0/M1 entry points remain available. Use
`run-pipeline` for a new repeated end-to-end experiment.

## Comparison with Paper 1 results

The v2.1.0 baseline reuses the same study scale—24 normal questions, 8 fixed
Mutation cases, ten repetitions, and Qwen3.8:27b plus GPT-6 Luna—for 640
Pipeline Runs. Comparisons below use the existing v2.0.3 and v2.1.0 analyses.
They are descriptive: prompts, schemas, and—in some comparisons—input context
differ, so the results do not isolate a causal version effect.

### Improvements, deterioration, and no material change

The closest v2.0.3 counterparts are Stage 5A M0 (Q+A) for 5QA/5A. Mutation
rates below use the existing design labels for v2.1.0 and are not population
estimates.

| Comparison | v2.0.3 | v2.1.0 | Observed difference |
|---|---:|---:|---|
| Normal Qwen, question validity: M0-Q vs 5QA | 0/600 FP; 600 outputs | 0/598 FP; 598 outputs | FPR unchanged at 0%; two v2.1.0 outputs missing |
| Normal Luna, question validity: M0-Q vs 5QA | 0/600 FP; 600 outputs | 1/600 FP; 600 outputs | One new FP (0.17%) |
| Normal Qwen, answer A: M0-A vs 5A | 0/600 FP; 600 outputs | 1/600 FP; 600 outputs | One new FP (0.17%) |
| Normal Luna, answer A: M0-A vs 5A | 0/600 FP; 600 outputs | 0/600 FP; 600 outputs | No change in FPR; all paired labels agree |
| Mutation Qwen, question: M0-Q vs 5QA | TPR 95%; FPR 0% | TPR 60%; FPR 8.64% | Deterioration in this closest-context comparison |
| Mutation Luna, question: M0-Q vs 5QA | TPR 100%; FPR 0% | TPR 100%; FPR 6.82% | TPR unchanged; FPR increased |
| Mutation Qwen, answer A: M0-A vs 5A | TPR 85%; FPR 0.48%; 10 uncertain | TPR 85%; FPR 0%; none uncertain | TPR unchanged; lower observed FPR and no uncertain outputs |
| Mutation Luna, answer A: M0-A vs 5A | TPR 100%; FPR 0%; 4 uncertain | TPR 100%; FPR 0%; none uncertain | TPR/FPR unchanged; no uncertain outputs |

The v2.1.0 normal Gold analysis found Stage 5 FPRs from 0% to 0.50% across
Gold-evaluable methods. Mutation labels for v2.1.0 subquestion 3 are existing
design expectations, not expert-confirmed truth. Uncertain and missing
outputs remain separate from determinate judgments.

### Newly visible effects of separating question and answer review

On the fixed Mutation cases where A was defective but Q was otherwise valid,
5QA marked Q invalid in 19/20 judgments for Qwen and 15/20 for Luna. On those
same cases, 5Q and 5QB did not produce Q false positives. This is an observed
cross-judgment effect in the saved runs, not a general performance claim.

The exact 5A/5B label agreement on the same question, repetition, and
subquestion was:

| Corpus | Model | Exact label agreement | Issue-flag changes |
|---|---|---:|---:|
| Normal | Qwen | 591/598 (98.83%) | 7 |
| Normal | Luna | 585/595 (98.32%) | 10 |
| Mutation | Qwen | 222/240 (92.50%) | 18 |
| Mutation | Luna | 219/240 (91.25%) | 21 |

5A and 5B judge different answers, and B changes between runs; this is label
agreement, not a comparison of correctness.

### Stage 5B aggregation, following the Paper 1 method

For 5B, use the same ten-repetition stability grouping as the existing Paper 1
analysis: **stable** means all ten outputs are present and agree; **other**
means all ten are present but at least one label differs; **incomplete** means
at least one of the ten labels is missing. Counts below come from the existing
v2.0.3/v2.1.0 stability analysis.

| Corpus (items per model) | Model | v2.0.3 stable / other / incomplete | v2.1.0 stable / other / incomplete |
|---|---|---:|---:|
| Normal (60 subquestions) | Qwen | 52 / 6 / 2 | 54 / 4 / 2 |
| Normal (60 subquestions) | Luna | 48 / 10 / 2 | 49 / 6 / 5 |
| Mutation (24 subquestions) | Qwen | 22 / 2 / 0 | 23 / 1 / 0 |
| Mutation (24 subquestions) | Luna | 23 / 1 / 0 | 23 / 1 / 0 |

These are stability counts of the model's emitted labels, not correctness
scores. Independent answer B has no approved correctness Gold. Do not transfer
A's labels to B or report 5B accuracy, TPR, FNR, or FPR. The public aggregate
CSV therefore leaves 5B confusion-matrix fields blank while retaining its
output availability.

## v2.1.0 configuration and commands

Provider and model selection remain stage-scoped in the TOML configuration.
The example's default model remains local `qwen3.8:27b`; Cloud budgets remain
zero unless explicitly configured and authorized. Compared with the v2.0.3
example, the following limits changed:

| Setting | v2.0.3 example | v2.1.0 example |
|---|---:|---:|
| `[providers].timeout_seconds` | 180 | 600 |
| `[stages.stage3].max_input_tokens` | 16384 | 32768 |
| `[stages.stage5a].max_input_tokens` | 16384 | 32768 |
| `[stages.stage5b].max_input_tokens` | 16384 | 24576 |

Use the checked-in [`config.example.toml`](../config.example.toml) as the
current reference. Re-check provider/model aliases, limits, and pricing before
each new experiment; keep credentials out of configuration files and SQLite.

New run-management surfaces:

- `run-pipeline --exam-id ID [--repetition N]` creates a Condition if needed,
  creates a new Pipeline Run, executes the selected mode through Stage 6, and
  prints the Pipeline Run ID.
- `run --stage STAGE --pipeline-run-id ID` attaches an individual diagnostic
  Stage to a selected Pipeline Run.
- `report --exam-id ID --pipeline-run-id ID` displays that Run's saved Stage 6
  report without making an LLM request.
- `init-db` creates schema v5 or migrates supported v2–v4 databases. Back up
  first; do not combine Standard and Direct data in one database.

`pipeline_runs.status = completed` does not mean every Stage succeeded.
Inspect the Run's Stage 6 execution status and individual Stage Runs for
failed, blocked, or missing outputs.

## Starting a new experiment

Before running an LLM, read the baseline [README](../README.md) and
[Reproducibility](REPRODUCIBILITY.md), review the [data policy](EXPERIMENT_DATA_POLICY.md),
and confirm that you may process the input with the selected provider. Prepare
your own permitted Q, target answer A, and—when using Standard mode—verified
SCOPE. The release does not provide exam inputs or the baseline experiment
databases.

```sh
uv sync --locked
cp config.example.toml config.toml
# Edit database.path and the stage provider/model settings in config.toml.

uv run examchecker-v2 --config config.toml init-db
uv run examchecker-v2 --config config.toml exam-create \
  --title "New experiment"
uv run examchecker-v2 --config config.toml material-add \
  --exam-id EXAM_ID --role question --file /path/to/question.tex
uv run examchecker-v2 --config config.toml material-add \
  --exam-id EXAM_ID --role target_answer --file /path/to/answer.tex
uv run examchecker-v2 --config config.toml material-add \
  --exam-id EXAM_ID --role scope --file /path/to/scope.txt

uv run examchecker-v2 --config config.toml run-pipeline \
  --exam-id EXAM_ID --repetition 1
uv run examchecker-v2 --config config.toml run-pipeline \
  --exam-id EXAM_ID --repetition 2
uv run examchecker-v2 --config config.toml report \
  --exam-id EXAM_ID --pipeline-run-id PIPELINE_RUN_ID
```

Use a distinct positive repetition number for every planned repeat and retain
each returned Pipeline Run ID. The same registered materials, mode, and stage
settings resolve to the same Condition. Changing one of them defines a
different condition. Standard mode requires valid, non-empty SCOPE for Stage
2; Direct mode omits Stage 2, 5QB, and 5B and should use its own database path.

For a read-only run inventory, the v5 tables can be queried with SQLite:

```sql
SELECT pr.id, pr.repetition, pr.status, pr.condition_id
FROM pipeline_runs AS pr
JOIN conditions AS c ON c.id = pr.condition_id
WHERE c.exam_id = 'EXAM_ID'
ORDER BY pr.repetition, pr.created_at;
```

The tables are execution records, not an experiment export. Protect the
database, preserve the configuration and input hashes with the run IDs, and
follow the existing [publication decisions](PUBLICATION_CANDIDATES.md) before
sharing any derived result.

## Public result artifact

The [Stage 5 aggregate CSV](../results/v2.1.0/stage5_aggregate_metrics.csv)
contains aggregate counts only. It has no question text, case IDs, run IDs,
free-text rationales, prompts, or raw provider output. The Paper 1 PDF and
existing v2.0.3 documents remain the baseline references.
