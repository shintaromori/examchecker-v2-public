# EXAMCHECKER v2.1.0

EXAMCHECKER is a research system that supports review of university mathematics
entrance-examination questions and target answers using large language models
(LLMs). It preserves registered inputs, records provider requests and outputs,
validates structured responses, and aggregates stage results in SQLite.

## Version policy and release status

- **v2.0.3** remains the preserved Paper 1 baseline.
- **v2.1.0** is the recommended version for subsequent research, including
  Paper 2's repeated review experiments.
- **v2.2.0 and later** are separate development lines and are not included.

The GitHub repository is public. This `release/v2.1.0` branch is a local
release candidate and has not been pushed or published as a GitHub Release.
Final publication is pending the research lead's instruction. The public
repository's existing `main` branch and v2.0.3 history are not rewritten.
All rights are reserved; this repository grants no reuse license.

> **Data and rights notice:** The public-safe exports are derived records, not
> the original experiment databases or complete experiment records. Standalone
> examination inputs, answer files pending review, SQLite databases, raw LLM
> requests/responses, and free-text model rationales are not included. The
> included Japanese paper quotes exam statements; the authors confirmed those
> quotations for inclusion.
> See [Data policy](docs/EXPERIMENT_DATA_POLICY.md) and
> [Publication decisions](docs/PUBLICATION_CANDIDATES.md).

## System architecture

The pipeline has six stages:

1. **Stage 1 - Structure recognition:** identifies and numbers the question's
   subquestions.
2. **Stage 2 - Independent solution B:** in Standard mode, generates a
   separate solution from the question Q and admissions scope SCOPE. It does
   not receive target answer A, public answer examples, grading material, or
   earlier stage judgments.
3. **Stage 3 - Scope and curriculum review:** reviews the question, scope,
   target answer A, current independent solution B, and the configured
   curriculum reference.
4. **Stage 4 - Clarity review:** reviews Q for possible ambiguity or clarity
   issues; it does not receive A or B.
5. **Stage 5 - Five independent assessments:**
   - **5Q:** question validity from Q only.
   - **5QA:** question validity from Q and target answer A.
   - **5QB:** question validity from Q and independent answer B.
   - **5A:** target-answer A correctness from Q and A.
   - **5B:** independent-answer B correctness from Q and B.
   Each is a separate Stage Run with its own inputs and structured output.
6. **Stage 6 - Aggregation:** deterministically aggregates results from one
   Pipeline Run. It makes no LLM request and does not vote across judgments.

LLM judgments are model outputs, not expert judgments. In particular,
Stage 2's independent answer B, Stage 3/4 outputs, and Stage 5B judgments in
the reported studies were not independently evaluated by experts.

## Pipeline modes

- **Standard mode** runs Stages 1–4, 5Q, 5QA, 5QB, 5A, 5B, and 6.
- **Direct mode** does not generate B and runs Stages 1, 3, 4, 5Q, 5QA, 5A,
  and 6. It does not run B-dependent 5QB or 5B.

Use a separate SQLite database for each mode. New databases are locked to a
mode through their SQLite `application_id`. The database schema version is
**5**.

## Conditions and Pipeline Runs

An immutable **Condition** identifies the normalized input materials, mode,
selected Stage settings, and condition fingerprint. Repeated executions share
a Condition while receiving distinct **Pipeline Run IDs** and repetition
numbers. A Stage Run is linked to exactly one Pipeline Run, so Stage 6 cannot
accidentally aggregate another repetition. Run-specific generated answer B is
preserved with its producing Stage Run.

The existing standalone Stage and M0/M1 entry points remain available for
compatibility. The recommended v2.1.0 repeated-experiment entry point is
`run-pipeline`.

## Installation

Requirements: Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp config.example.toml config.toml
```

Review `config.toml` before running. The example uses a local Ollama provider
and keeps Cloud limits at zero (disabled). It does not contain a problem,
answer, or scope dataset.

## Local and Cloud LLM providers

### Local Ollama

Install and start Ollama separately, then make sure the configured model is
available. The example uses `qwen3.8:27b`. The exact model digest used in the
experiments is recorded in
[`data/public/experiment_conditions.json`](data/public/experiment_conditions.json).

### OpenAI Cloud

Cloud calls require a user-provided API key and incur provider charges. Set
`OPENAI_API_KEY` in the process environment, select `provider = "openai"` for
the desired stages, choose a currently supported model, configure current
prices, and set explicit positive limits for `max_calls` and `max_cost_usd`.
The default budget is zero. Do not put credentials in configuration files or
commit them. The program does not save API keys to SQLite.

Provider/model support and aliases can change. Unsupported structured-output or
reasoning options fail explicitly; they are not silently downgraded.

## Basic use

Prepare your own UTF-8 input files. For a legally protected exam, do not copy or
redistribute the statement unless you have permission. SCOPE should be prepared
from the applicable official admissions guide and reviewed before use.

```sh
uv run examchecker-v2 --config config.toml init-db
uv run examchecker-v2 --config config.toml exam-create --title "Review sample"
uv run examchecker-v2 --config config.toml material-add \
  --exam-id EXAM_ID --role question --file /path/to/question.tex
uv run examchecker-v2 --config config.toml material-add \
  --exam-id EXAM_ID --role target_answer --file /path/to/target_answer.tex
uv run examchecker-v2 --config config.toml material-add \
  --exam-id EXAM_ID --role scope --file /path/to/scope.txt
uv run examchecker-v2 --config config.toml run-pipeline \
  --exam-id EXAM_ID --repetition 1
uv run examchecker-v2 --config config.toml report \
  --exam-id EXAM_ID --pipeline-run-id PIPELINE_RUN_ID
```

Replace `EXAM_ID` with the identifier printed by `exam-create` and
`PIPELINE_RUN_ID` with the run ID returned by `run-pipeline`. Standard Stage 2
requires a non-empty, valid SCOPE before any LLM call. `report` reads the saved
Stage 6 result and does not make an LLM request. Individual Stages can be run
for diagnosis by passing the same `--pipeline-run-id`; see
[v2.1.0 usage](docs/USAGE_v2.1.0.md).

Provider and model settings are configured per pipeline Stage in TOML. The
five Stage 5 assessments use the existing `stage5a` settings for 5Q/5QA/5QB/5A
and `stage5b` settings for 5B. Direct mode must use a separate SQLite file.
Schema tables and run relationships are documented in
[Database schema v5](docs/DB_SCHEMA_v2.1.0.md).

## v2.1.0 research results

The completed baseline contains 640 Pipeline Runs: 24 normal questions and 8
fixed Mutation cases, each run ten times with Qwen3.8:27b and GPT-6 Luna.
The saved SQLite databases and per-run free-text outputs are not included in
this public repository. A sanitized aggregate export is available at
[`results/v2.1.0/stage5_aggregate_metrics.csv`](results/v2.1.0/stage5_aggregate_metrics.csv).

The fixed normal Gold results show Stage 5 FPRs between 0% and 0.50%. On the
Mutation design labels, 5Q detected 20/20 Q defects for both models, and 5A
detected 17/20 official-answer A defects for Qwen and 20/20 for GPT-6 Luna.
When defective A was included in 5QA, it also caused some normal Q text to be
judged invalid: 19/20 such judgments for Qwen and 15/20 for Luna. This supports
keeping question and answer assessments separate; it is not a general
performance guarantee.

The v2.1.0 Mutation summary uses `expected_labels.json` as design expectations
for the mutated subquestion; these labels are not treated here as
expert-confirmed truth. The unchanged subquestions use the approved canonical
Gold where applicable. Independent answer B has no approved correctness Gold:
5B accuracy, TPR, FNR, and FPR are therefore **not evaluated**.

For denominator rules, uncertain/missing handling, Stage-specific execution
failures, v2.0.3 comparisons, and the detailed research interpretation, see
[v2.1.0 research results](docs/RESEARCH_RESULTS_v2.1.0.md). The aggregate CSV
contains no question text, case identifiers, per-run decisions, rationales,
prompts, or raw provider responses.

## v2.0.3 Paper 1 baseline

v2.0.3 remains the preserved Paper 1 baseline. Its previously saved M0/M1
normal and Mutation results are not overwritten or re-run by v2.1.0. Existing
public-safe source provenance and sanitized exports remain in
[`data/public/manifest.json`](data/public/manifest.json),
[`data/public/problem_references.csv`](data/public/problem_references.csv),
[`data/public/mutation_labels.csv`](data/public/mutation_labels.csv), and
[`data/public/experiment_conditions.json`](data/public/experiment_conditions.json).
The v2.0.3 result exports remain under [`results/`](results/).

The v2.0.3 normal experiment reported Stage 5A FPR / UCJR of 0% / 100% in M0
for both models. Its M1 values were 0% / 99.00% for Qwen3.8:27B and 0% /
99.67% for GPT-6 Luna. Its Mutation Stage 5A results were:

| Model | Target | M0 TPR / FPR / UCJR | M1 TPR / FPR / UCJR |
|---|---|---:|---:|
| Qwen3.8:27B | Q validity | 95% / 0% / 99.58% | 90% / 0% / 99.17% |
| Qwen3.8:27B | A correctness | 85% / 0.48% / 94.17% | 80% / 0% / 93.75% |
| GPT-6 Luna | Q validity | 100% / 0% / 100% | 100% / 0% / 100% |
| GPT-6 Luna | A correctness | 100% / 0% / 98.33% | 100% / 0% / 95.42% |

These v2.0.3 results are descriptive for that fixed experiment and are not
population estimates or a causal estimate of M0/M1 effects. Do not mix the
v2.0.3 M0/M1 conditions with the different v2.1.0 Stage 5 inputs. Stage 3/4
observations and Stage 5B results are not expert-confirmed accuracy labels.

## Verify saved results and reproduce experiments

The v2.0.3 public-export verifier recalculates the published Stage 5A summary
values without an LLM request:

```sh
uv run --no-sync python scripts/verify_public_results.py
```

This checks the existing v2.0.3 normal and Mutation exports; it does not rerun
the original LLM experiments or access an experiment database. The v2.1.0
aggregate-only Stage 5 export is
[`results/v2.1.0/stage5_aggregate_metrics.csv`](results/v2.1.0/stage5_aggregate_metrics.csv).
It contains no per-run decisions or free-text explanations. Raw v2.1.0
databases are not part of this public package.

Re-running an LLM experiment is a separate activity requiring the original
question/answer inputs and provider access. Those inputs are not included;
users must obtain and prepare inputs they are permitted to use. The published
CSVs alone cannot recreate the original LLM requests. For input preparation,
saved generation settings, and reproducibility limits, see
[Reproducibility](docs/REPRODUCIBILITY.md). LLM non-determinism, provider
changes, and model aliases mean fresh runs are not expected to reproduce
identical text or judgments.

## Public data layout

- `data/public/manifest.json`: redacted derivative manifest with the current
  expert-approval distinctions.
- `data/public/problem_references.csv`: internal problem identifiers, page and
  problem numbers, and links to the university's official PDFs; it contains no
  problem text.
- `data/public/mutation_labels.csv`: the eight expert-confirmed Q/A label
  pairs used by the existing v2.0.3 public export, without the original or
  modified statements.
- `results/normal/`: v2.0.3 safe aggregate tables and a Stage 5A Q/A label export;
  free-text reasons, run identifiers, and prompt hashes are omitted from the
  per-run export.
- `results/mutation/`: v2.0.3 saved Stage 5A metrics and per-run M0/M1
  categorical decisions; no question or answer text is present.
- `results/v2.1.0/stage5_aggregate_metrics.csv`: sanitized v2.1.0 Stage 5
  aggregate counts and rates. Mutation subquestion 3 uses design expectations,
  not expert-confirmed labels. 5B correctness metrics are blank because no
  approved Gold for generated answer B exists.
- `results/v2.1.0/README.md`: column definitions and aggregation limits for the
  v2.1.0 public result export.
- `papers/paper1/main_ja.pdf`: the latest 36-page Japanese research/technical
  paper. The authors confirmed the quoted exam statements for inclusion. Its
  LaTeX sources are not included.
- `src/`, `tests/`, and `scripts/`: the v2.1.0 implementation, regression
  tests, and public-result verifier.

## Copyright and excluded material

The university's official PDFs are linked, not redistributed. The repository
does not include:

- standalone examination question TeX or university source PDFs;
- target-answer files or Mutation input overlays pending content/rights review;
- SQLite databases, provider request/response bodies, raw LLM outputs, or
  run logs;
- free-text Stage 3/4 findings or free-text explanations that could reproduce
  exam content;
- paper LaTeX source files;
- the English paper PDF, which will be added after its arXiv publication and
  then linked by its arXiv URL; or
- credentials or other secrets.

Some analysis scripts require raw experiment databases that are intentionally
not distributed. This repository's v2.0.3 verifier operates only on the
sanitized CSV exports. The v2.1.0 summary does not contain problem identifiers,
per-run rows, mathematical reasons, prompts, provider responses, or databases.
See the data policy and publication-candidate list before adding any material.

## Papers, technical material, license, and citation

Paper 1 is titled **“Development and Empirical Evaluation of an LLM-Based
Review Support System for University Mathematics Entrance Examinations.”**
The latest 36-page Japanese technical version is included as
[`papers/paper1/main_ja.pdf`](papers/paper1/main_ja.pdf); the authors confirmed
the exam-question quotations in that paper for inclusion. No paper LaTeX
sources are included. The English journal-submission PDF will be added after
the arXiv publication, when its arXiv URL can be listed. Release notes are in
[`docs/releases/EXAMCHECKER_v2.1.0_release_notes_20261215.md`](docs/releases/EXAMCHECKER_v2.1.0_release_notes_20261215.md);
the v2.0.3 Paper 1 baseline notes remain
[`here`](docs/releases/EXAMCHECKER_v2.0.3_release_notes_20261201.md).

All rights are reserved by the respective copyright holders for the software,
paper, and experiment data/results. Repository availability is for viewing and
verifying research results only; no license to modify, redistribute, or
commercially use these materials is granted. The Japanese paper PDF is not
covered by a software license, and third-party works remain under their
respective rights. No MIT or other permissive license is adopted.
[`LICENSE`](LICENSE) records this rights notice.
`CITATION.cff` identifies v2.1.0. DOI and arXiv identifiers remain omitted
until assigned.

## Official examination sources

The university's PDFs are identified in `data/public/problem_references.csv`.
The official source PDFs include:

- 2025 first-period mathematics: [Problems 1-3](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2025/06/02-R7ze-su1.pdf),
  [Problems 4-6](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2025/06/03-R7ze-su2.pdf),
  [Problems 7-9](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2025/06/04-R7ze-su3.pdf).
- 2025 second-period mathematics:
  [official PDF](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2025/06/10-R7ko-su.pdf).
- 2026 first-period mathematics: [Problems 1-3](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2026/06/02-R8ze-math1.pdf),
  [Problems 4-6](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2026/06/03-R8ze-math2.pdf),
  [Problems 7-9](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2026/06/04-R8ze-math3.pdf).
- 2026 second-period mathematics:
  [official PDF](https://nyushi.hirosaki-u.ac.jp/wp-content/uploads/2026/06/10-R8ko-math.pdf).

Access to an official PDF does not by itself grant permission to redistribute
its contents.
