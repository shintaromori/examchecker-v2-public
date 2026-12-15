# EXAMCHECKER v2.1.0 Database Schema

New v2.1.0 databases use SQLite `user_version=5`. Standard and Direct
databases are separately locked using SQLite `application_id`.

## Run and evidence relationships

```text
exams
 ├── materials
 └── conditions
      └── pipeline_runs
           └── stage_runs
                └── llm_calls
                     └── provider_response_bodies

stage_runs ── output_validation_events
materials ─── stage_run_warning_links ─── output_validation_events
```

`stage_runs.pipeline_run_id` scopes every new Stage result to its parent
Pipeline Run. Stage 6 reads only the selected Run's Stage records. It saves a
deterministic aggregate and does not create an LLM call.

## Main tables

| Table | Purpose and important fields |
|---|---|
| `exams` | Exam record, title, recorded Cloud permission, and creation time |
| `materials` | Immutable source bytes, role, filename, media type, SHA-256, source Stage Run for generated B, and optional superseded-material link |
| `conditions` | Normalized condition `spec_json`, stable fingerprint, exam link, and creation time; `(exam_id, fingerprint)` is unique |
| `pipeline_runs` | Condition link, status, repetition number, error, and start/completion times |
| `stage_runs` | Stage/variant, Pipeline Run link, status, input material IDs, structured output, error, and duration |
| `llm_calls` | Provider/model, reasoning settings, request/response JSON, token usage, reserved/actual cost, status, and duration for each call attempt |
| `provider_response_bodies` | Exact provider response body, byte length, HTTP status, and SHA-256 |
| `output_validation_events` | Accepted/warned/rejected output validation findings with rules version and location metadata |
| `stage_run_warning_links` | Link between a warning, its source Material, and the consuming Stage Run |
| `m0_m1_comparison_events` | Legacy Stage 5A M0/M1 comparison eligibility and warning provenance |

`materials` are protected against update and delete. The content hash and
Stage Run input-material IDs make the source of each judgment auditable.
Generated independent answer B is a Run-specific material linked to the Stage
2 run that produced it; it does not split repetitions into different
Conditions.

## Condition and Pipeline Run semantics

- A Condition has an ID, normalized JSON specification, and fingerprint. Its
  specification captures the fixed input materials and selected execution
  settings needed to identify a repeated condition.
- Each repetition creates a new Pipeline Run ID linked to that Condition.
- Stage Runs and LLM call attempts remain linked to that Pipeline Run.
- Stage 6 aggregation is Pipeline-Run-scoped. It cannot combine another
  repetition's results.
- `report --pipeline-run-id` reads a saved aggregate. Running Stage 6 explicitly
  creates/updates an aggregate; neither path makes a Stage 6 LLM request.

## Migration and privacy

`init-db` applies the included additive migrations from supported schema
versions 2–4 through version 5. Unsupported schema versions fail explicitly.
Back up existing databases before running migrations. Do not mix Standard and
Direct databases.

SQLite files may contain protected question/answer materials, request bodies,
raw provider responses, and free-text explanations. The public release does
not include any of the v2.1.0 experiment databases.
