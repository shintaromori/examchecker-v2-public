# EXAMCHECKER v2.0.3

EXAMCHECKER is a research system that supports review of university mathematics
entrance-examination questions and target answers using large language models
(LLMs). It preserves registered inputs, records provider requests and outputs,
validates structured responses, and aggregates stage results in SQLite.

v2.0.3 remains the Paper 1 reference, based on source commit
`52ef19f3482ff284ebcd5bdcfd900766ac80b8c8`. v2.1.0 and v2.2.0 are incremental
releases; the Paper 1 PDF and existing baseline results are retained. For
v2.1.0 implementation differences, see the
[v2.1.0 delta guide](docs/EXAMCHECKER_v2.1.0_delta.md) and
[release notes](docs/releases/EXAMCHECKER_v2.1.0_release_notes_20261215.md).
For the high-school-mathematics D8 profile and split Stage 3 behavior, see the
[v2.2.0 delta guide](docs/EXAMCHECKER_v2.2.0_delta.md) and
[release notes](docs/releases/EXAMCHECKER_v2.2.0_release_notes_20261217.md).
The GitHub repository is
<https://github.com/shintaromori/examchecker-v2-public>. All rights are
reserved; this repository grants no reuse license.

> **Data and rights notice:** The public-safe exports are derived records, not
> the original experiment databases or complete experiment records. Standalone
> examination inputs, answer files pending review, SQLite databases, raw LLM
> requests/responses, and free-text model rationales are not included. The
> included Japanese paper quotes exam statements; the authors confirmed those
> quotations for inclusion.
> The v2.2.0 release adds application code and documentation only; shared D8
> and SCOPE assets and all v2.2.0 run databases/responses remain excluded.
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
5. **Stage 5 - Answer/question assessment:**
   - **Stage 5A** assesses Q validity and A correctness under M0 and M1.
   - **Stage 5B** independently assesses B from Q and B; it does not receive A
     or Stage 5A judgments.
6. **Stage 6 - Aggregation:** deterministically aggregates saved stage records
   and reports completion and consistency status. It makes no LLM request.

LLM judgments are model outputs, not expert judgments. In particular,
Stage 2's independent answer B, Stage 3/4 outputs, and Stage 5B judgments in
the reported studies were not independently evaluated by experts.

## Pipeline modes

- **Standard mode** uses Stages 1, 2, 3, 4, 5A M0/M1, 5B, and 6.
- **Direct mode** skips independent answer generation and B-dependent checks.
  It uses Stages 1, 3, 4, 5A M0, and 6. Direct mode still requires Q, target
  answer A, and SCOPE for Stage 3.

Use a separate SQLite database for each mode. New databases are locked to a
mode through their SQLite `application_id`. The database schema version is
**4**.

## Stage 5A conditions: M0 and M1

- **M0:** Stage 5A receives Q and target answer A.
- **M1:** Stage 5A receives Q, A, and the current independent answer B.

The two conditions use the same Stage 5A output contract. `compare-m0-m1`
compares saved results; it does not run an LLM. If SCOPE changes, the system
invalidates B and dependent results tied to the previous scope.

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
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID --stage 1
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID --stage 2
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID --stage 3
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID --stage 4
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID \
  --stage 5a --variant M0
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID \
  --stage 5a --variant M1
uv run examchecker-v2 --config config.toml compare-m0-m1 --exam-id EXAM_ID
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID --stage 5b
uv run examchecker-v2 --config config.toml run --exam-id EXAM_ID --stage 6
uv run examchecker-v2 --config config.toml report --exam-id EXAM_ID
```

Replace `EXAM_ID` with the identifier printed by `exam-create`. Stage 2 in
Standard mode requires a non-empty, valid SCOPE before any LLM call. Stage 6
must be run explicitly to save an updated aggregate; `report` displays the
latest saved Stage 6 result without modifying the database.

For Direct mode, set `[pipeline] mode = "direct"` and use a different SQLite
path. Run only Stages 1, 3, 4, 5A M0, and 6; requests for Stage 2, M1, Stage 5B,
or `compare-m0-m1` are rejected.

## Paper 1 experiments

The saved results cover:

### Normal-problem repeated experiment

- 24 mathematics questions and 60 subquestions from Hirosaki University
  entrance examinations for 2025 and 2026.
- Standard mode; Qwen3.8:27B (`qwen3.8:27b`) and GPT-6 Luna (`gpt-6-luna`).
- Ten replications per model.
- The normal Q/A/SCOPE Gold inputs were expert-reviewed. Answer A was generated
  with ChatGPT; its mathematical correctness was checked by Mori and Nogata.

### Mutation repeated experiment

- Eight cases (`C0`, `C2b`, `C3a`, `C3b`, `C4`, `C5`, `C6a`, `C7a`).
- Two models and ten replications per case/model: 160 problem-level case runs.
- The expected Q and A labels were confirmed by mathematics experts.
- The underlying original and mutated problem/answer text is not included.

Machine-readable scope, source provenance, review status, and experiment
settings are in [`data/public/manifest.json`](data/public/manifest.json),
[`data/public/problem_references.csv`](data/public/problem_references.csv),
[`data/public/mutation_labels.csv`](data/public/mutation_labels.csv), and
[`data/public/experiment_conditions.json`](data/public/experiment_conditions.json).
Saved result tables are under [`results/`](results/).

The normal experiment reported Stage 5A false-positive rate (FPR) / unconditional
correct judgment rate (UCJR) of 0% / 100% in M0 for both models. In M1, the
values were 0% / 99.00% for Qwen3.8:27B and 0% / 99.67% for GPT-6 Luna.
The Mutation experiment's main all-subquestion Stage 5A results were:

| Model | Target | M0 TPR / FPR / UCJR | M1 TPR / FPR / UCJR |
|---|---|---:|---:|
| Qwen3.8:27B | Q validity | 95% / 0% / 99.58% | 90% / 0% / 99.17% |
| Qwen3.8:27B | A correctness | 85% / 0.48% / 94.17% | 80% / 0% / 93.75% |
| GPT-6 Luna | Q validity | 100% / 0% / 100% | 100% / 0% / 100% |
| GPT-6 Luna | A correctness | 100% / 0% / 98.33% | 100% / 0% / 95.42% |

These are descriptive results for the fixed experiment data. They are not
population estimates or a causal estimate of M0/M1 effects. Stage 3/4
observations and Stage 5B results are not expert-confirmed accuracy labels.

## Verify saved results and reproduce experiments

To check the published safe exports and recalculate the reported Stage 5A
summary values without an LLM request:

```sh
uv run --no-sync python scripts/verify_public_results.py
```

This recomputes the reported Stage 5A summary values from the published
per-run CSVs and checks them against the saved normal and Mutation aggregate
CSVs. This is re-aggregation/verification of published results; it does not
rerun the original LLM experiments or access or modify an experiment database.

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
  pairs, without the original or modified statements.
- `results/normal/`: safe aggregate tables and a Stage 5A Q/A label export;
  free-text reasons, run identifiers, and prompt hashes are omitted from the
  per-run export.
- `results/mutation/`: saved Stage 5A metrics and per-run M0/M1 categorical
  decisions; no question or answer text is present.
- `papers/paper1/main_ja.pdf`: the latest 36-page Japanese research/technical
  paper. The authors confirmed the quoted exam statements for inclusion. Its
  LaTeX sources are not included.
- `src/`, `tests/`, and `scripts/`: the v2.0.3 implementation and selected
  evaluation/analysis code.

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
not distributed. This repository's public verifier operates only on the
sanitized CSV exports. See the data policy and publication-candidate list
before any public release.

## Papers, technical material, license, and citation

Paper 1 is titled **“Development and Empirical Evaluation of an LLM-Based
Review Support System for University Mathematics Entrance Examinations.”**
The latest 36-page Japanese technical version is included as
[`papers/paper1/main_ja.pdf`](papers/paper1/main_ja.pdf); the authors confirmed
the exam-question quotations in that paper for inclusion. No paper LaTeX
sources are included. The English journal-submission PDF will be added after
the arXiv publication, when its arXiv URL can be listed. The v2.0.3 release
notes are in [`docs/releases/`](docs/releases/).

All rights are reserved by the respective copyright holders for the software,
paper, and experiment data/results. Repository availability is for viewing and
verifying research results only; no license to modify, redistribute, or
commercially use these materials is granted. The Japanese paper PDF is not
covered by a software license, and third-party works remain under their
respective rights. No MIT or other permissive license is adopted.
[`LICENSE`](LICENSE) records this rights notice.
[`CITATION.cff`](CITATION.cff) provides the software citation metadata; DOI
and arXiv identifiers are omitted until they are assigned.

A provisional software reference, pending author approval, is:

> EXAMCHECKER v2.0.3, source commit `52ef19f3482ff284ebcd5bdcfd900766ac80b8c8`
> (2026-12-01). Paper 1: “Development and Empirical Evaluation of an LLM-Based
> Review Support System for University Mathematics Entrance Examinations.”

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
