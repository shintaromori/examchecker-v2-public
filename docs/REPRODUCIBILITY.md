# Reproducibility

## v2.1.0 reported baseline

The v2.1.0 baseline contains 640 saved Pipeline Runs: 24 normal questions and
8 fixed Mutation cases, each repeated ten times with Qwen3.8:27b and GPT-6
Luna. The public, aggregate-only export is
[`results/v2.1.0/stage5_aggregate_metrics.csv`](../results/v2.1.0/stage5_aggregate_metrics.csv).
The original SQLite databases, complete per-run decisions, rationales,
prompts, and raw provider responses are not included. The aggregate export
cannot recreate or rerun those requests.

The reported normal-question Stage 5 FPR range is 0–0.50%. For the fixed
Mutation labels, 5Q detected 20/20 Q-defect opportunities for both models;
5A detected 17/20 official-answer A defects for Qwen and 20/20 for GPT-6 Luna.
When defective A was included in 5QA, the otherwise normal Q was marked
invalid in 19/20 trials for Qwen and 15/20 for GPT-6 Luna.

Mutation subquestion-3 labels in this analysis are the existing
`expected_labels.json` design expectations, not expert-confirmed truth.
Unchanged subquestions use approved canonical Gold where applicable. FPR/TPR
exclude `uncertain` and missing judgments; these are reported separately.
Stage 5B output is retained as a descriptive result only: no approved
correctness Gold exists for generated answer B, so 5B accuracy, TPR, FNR, and
FPR are not evaluated. These metrics describe this fixed dataset only and do
not guarantee general examination-review performance.

Stage 6 remains deterministic and makes no LLM request. All 640 runs have
saved Stage 6 records, but some have `partial` or `failed` execution status;
see the release notes and aggregate summary for the distinction.

## Two different reproduction goals

1. **Verify saved results:** use the public CSV exports and run
   `uv run --no-sync python scripts/verify_public_results.py`. This makes no
   LLM requests and does not use a raw experiment database.
2. **Run a new LLM experiment:** install the v2.0.3 source, prepare the required
   Q/A/SCOPE inputs, configure the same model/provider settings, and run the
   pipeline. New model output is not expected to match saved text or judgments
   exactly.

The public package intentionally omits original and mutated question/answer
text, raw SQLite databases, and raw provider requests/responses. Therefore the
public files alone cannot recreate the original input hashes or execute an
identical 24-question or Mutation data run. The saved results remain
independently checkable at the exported judgment/aggregate level.

## Prepare inputs from official sources

Use `data/public/problem_references.csv` to locate the official university PDF,
page, problem number, and internal identifier. The official PDFs are linked in
the root README and are not redistributed here.

For a new review:

1. Prepare a UTF-8 question file from material you are permitted to use.
2. Prepare target answer A independently. For a Paper 1-style normal Gold
   input, A was generated with ChatGPT and its mathematical correctness was
   checked by Mori and Nogata; it is not an official university answer.
3. Prepare the applicable SCOPE from the official admissions guide, then
   verify it. SCOPE is required in Standard Stage 2 and Stage 3.
4. Register Q, A, and SCOPE through the CLI; the system does not accept a PDF
   directly as a stage input.
5. Use a fresh SQLite path and record the actual provider, model identifier,
   settings, and input hashes. Cloud calls require explicit authorisation,
   credentials, and positive budget limits.

Do not include the source question, its translation, or a mutation of it in a
public export unless the relevant rights have been cleared.

## Saved model settings

The precise settings are machine-readable in
[`../data/public/experiment_conditions.json`](../data/public/experiment_conditions.json).
The normal and Mutation studies used different token limits, so they must not
be treated as having identical stage settings.

### Normal-problem experiment

- Mode: Standard; Python 3.12; Ollama model `qwen3.8:27b`, reasoning on.
- Cloud model: `gpt-6-luna`, reasoning high; configured temperature is omitted
  from the API request for this model.
- Temperature: Stage 1 = 0; other generation stages = 1.
- Timeout: 600 seconds; JSON Schema structured output.
- Stage input/output token limits: Stage 1 16,384/2,048; Stage 2
  24,576/32,768; Stage 3 16,384/12,288; Stage 4 16,384/16,384; Stage 5A
  M0/M1 16,384/16,384; Stage 5B 16,384/32,768.
- The recorded Qwen model digest is
  `aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813`.
  The provider did not expose a backend revision digest for GPT-6 Luna.
- The per-run Luna budget was 200 calls / USD 2.00. The saved experiment
  records the aggregate limits and actual usage separately.

### Mutation experiment

- Mode: Standard; two models and ten repetitions for each of eight cases.
- Timeout: 600 seconds; Stage 1 temperature = 0, other generation stages = 1;
  Qwen reasoning on, GPT-6 Luna reasoning high.
- Stage input/output token limits: Stage 1 16,384/2,048; Stage 2
  24,576/32,768; Stage 3 32,768/12,288; Stage 4 16,384/16,384; Stage 5A
  M0/M1 32,768/16,384; Stage 5B 24,576/32,768.
- Qwen model digest:
  `aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813`.
- The saved Luna safety limit was 8 calls / USD 0.125 per case-run, with a
  maximum aggregate reserve of 640 calls / USD 10 across the full study.

These settings describe the saved experiments. Provider availability, model
aliases, backend versions, pricing, and rate limits may change. Re-check them
before a new run; do not assume that a current alias identifies the same model
revision.

## Verification script and analysis sources

`scripts/verify_public_results.py` recomputes Stage 5A counts and rates from the
published categorical outcomes and checks them against the saved aggregate
tables. It is the reproducibility path supported by this public package.
Here, UCJR is the unconditional correct judgment rate: correct judgments
divided by all planned judgment opportunities, with uncertain or missing
judgments retained in the denominator.

The selected source-side analysis programs in `scripts/analysis/` are included
for research transparency. They require original experiment databases or
intermediate raw records that are not included here; they are not invoked by
the public verification script. Some operate on free-text stage outputs.
Review any generated file for exam text, sensitive information, and rights
before retaining or distributing it.

## Tests

Run the public result checks with:

```bash
uv run --locked --group dev pytest -q tests/test_public_result_exports.py
uv run --locked python scripts/verify_public_results.py
```

The repository also includes the v2.0.3 source tests. The v2.0.3 base suite
reports 170 passed and 10 skipped in this rights-limited checkout. A test is
skipped only when a required non-public file is absent:
the six parameterized CLI cases require the R7K-03 question and target-answer
TeX files; the canonical-manifest test requires the manifest and all listed
question/answer TeX files; the saved-output regression requires its index,
input manifest, and referenced databases/snapshots; the evaluator coverage
test requires the manifest and all 24 question/answer TeX pairs; and the R7
runner test requires the canonical manifest. The missing files are not
replaced with invented inputs.

The test-data guard checks file existence only. If the required files exist,
each original test body runs; unreadable or malformed files, hash mismatches,
and assertion failures are not converted to skips. Running the omitted tests
therefore remains possible when separately prepared, rights-cleared inputs
are available.

## v2.1.0 release-candidate checks

The v2.1.0 release candidate was checked with:

```bash
uv run --locked --group dev pytest -q -rs
uv run --locked --no-sync python scripts/verify_public_results.py
```

The full suite reported **177 passed, 10 skipped**. Six CLI tests were skipped
because the non-public R7K-03 question and target-answer files are absent; four
more were skipped because the non-public canonical manifest/input snapshots or
saved-output regression index are absent. No replacement question or answer
files were invented. The public result verifier completed successfully for the
preserved v2.0.3 exports.

The v2.1.0 Stage 5 aggregate CSV is a sanitized export of the existing
640-Pipeline-Run analysis. It contains aggregate counts and rates only; it is
not a substitute for the private run databases and cannot recreate the
original requests. The v2.1.0 experiment databases and detailed per-run
performance analysis were not copied into this repository.
