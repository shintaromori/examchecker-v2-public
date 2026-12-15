# EXAMCHECKER v2.1.0 Usage

This guide covers the public v2.1.0 source. The program does not include
university question files or experiment databases. Prepare only inputs that you
are permitted to use.

## Requirements

- Python 3.12 or later
- [uv](https://docs.astral.sh/uv/)
- For local inference: Ollama and a locally available model, such as
  `qwen3.8:27b`
- For Cloud inference: a supported provider/model, a user-supplied API key,
  current model prices, and explicit Cloud permission

The sample configuration selects Ollama and disables Cloud calls with zero
budgets. Set Cloud secrets in the process environment; do not store them in
configuration files or commit them. API keys are not written to SQLite.

## Install and configure

```sh
uv sync --locked
cp config.example.toml config.toml
```

Each configured pipeline Stage has its own provider/model, reasoning,
temperature, token limits, and structured-output settings. The five Stage 5
assessments use `[stages.stage5a]` for 5Q/5QA/5QB/5A and `[stages.stage5b]` for
5B. Provider/model aliases, price, context limits, and service behavior can
change; re-check them before a new experiment.

Keep the default Cloud budget at zero unless an authorized Cloud run is
intended. To record permission for an exam, create it with an explicit note:

```sh
uv run examchecker-v2 --config config.toml exam-create \
  --title "Review sample" --allow-cloud \
  --permission-note "Approved Cloud processing for this exam"
```

Alternatively, record permission for an existing exam with
`exam-allow-cloud --exam-id EXAM_ID --reason "..."`. Cloud calls still require
positive call and cost limits and current model prices in the configuration.

## Register inputs and run Standard mode

Standard mode requires Q and a non-empty, valid SCOPE for Stage 2; register the
target answer A as a separate immutable material. Stage 2 creates independent
answer B from Q and SCOPE. It does not receive A.

```sh
uv run examchecker-v2 --config config.toml init-db
uv run examchecker-v2 --config config.toml exam-create \
  --title "Review sample"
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

`run-pipeline` returns a Pipeline Run ID. Each repetition is a separate
Pipeline Run and links back to a Condition. The Condition fingerprint covers
the normalized condition; generated B is recorded as Run-specific material
and does not create a new Condition for each repetition.

The Standard pipeline performs Stage 1, Stage 2, Stage 3, Stage 4, 5Q, 5QA,
5QB, 5A, 5B, and Stage 6. If B is unavailable, B-dependent stages are recorded
as blocked; the pipeline retains the independent results that could still run.

## Direct mode

Direct mode omits Stage 2 and B-dependent reviews. Use a separate database
file:

```toml
[pipeline]
mode = "direct"

[database]
path = "data/examchecker-direct.sqlite3"
```

Register Q, A, and SCOPE, then run `run-pipeline`. Direct mode runs Stage 1,
Stage 3, Stage 4, 5Q, 5QA, 5A, and Stage 6. Requests for Stage 2, 5QB, 5B, or
Stage 5A M1 are rejected.

## Stage-level inspection and reports

Individual Stages can be run for diagnosis and linked to an existing Pipeline
Run:

```sh
uv run examchecker-v2 --config config.toml run \
  --exam-id EXAM_ID --stage 5Q --pipeline-run-id PIPELINE_RUN_ID
uv run examchecker-v2 --config config.toml run \
  --exam-id EXAM_ID --stage 6 --pipeline-run-id PIPELINE_RUN_ID
uv run examchecker-v2 --config config.toml report \
  --exam-id EXAM_ID --pipeline-run-id PIPELINE_RUN_ID
```

Stage 6 deterministically aggregates only the selected Pipeline Run and makes
no LLM request. `report` displays the latest saved aggregate without modifying
the database.

## Preserving and protecting data

Material source bytes are immutable and receive SHA-256 hashes. The SQLite
database stores Conditions, Pipeline Runs, Stage Runs, LLM call metadata,
structured outputs, validation events, and provider response bodies. It can
contain user-supplied question/answer text and raw provider output; protect it
accordingly. Back up the database before using an existing v2.0.3 file.

For version-locked result interpretation, see
[the database schema](DB_SCHEMA_v2.1.0.md),
[the v2.1.0 research summary](RESEARCH_RESULTS_v2.1.0.md), and
[the reproducibility notes](REPRODUCIBILITY.md). The public aggregate CSV
does not replace the original experiment database and cannot reproduce the
original LLM requests.
