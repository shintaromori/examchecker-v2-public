# EXAMCHECKER v2.2.0

**Release date:** 2026-12-17

v2.0.3 remains the preserved Paper 1 reference and v2.1.0 the baseline
implementation. This release adds a high-school-mathematics profile using the
shared D8 curriculum reference while retaining the existing six-stage
pipeline and SQLite schema.

## Highlights

- Added pre-provider validation of the shared curriculum manifest, D8
  reference, SCOPE catalog, and asset hashes.
- Split Stage 3 into independent scope-review and D8 subject/unit
  classification calls. Existing `verdict` and `findings` remain; A and B
  classifications are stored separately.
- Preserved per-Stage provider/model settings and current-Pipeline-Run
  isolation for answer B. No Stage 2 re-execution is needed for saved-input
  Stage 3 replays.
- De-duplicated exact repeated subject/unit labels in the D8 validator,
  preserving the first occurrence and all distinct labels. Prompt, schema
  version, D8 reference, and model settings are unchanged.
- No SQLite schema migration or new table was added.

## Final normal-24×10 evaluation

The final evaluation reused saved inputs. No Stage 2 or Luna re-experiment was
performed.

| Model / component | Result |
|---|---|
| Qwen SCOPE | 240 completed; 239 `pass`, 1 `issue`, 0 technical failures |
| Qwen D8 | 238 completed; 2 historical technical failures from repeated identical subject/unit labels |
| Qwen Stage 3 overall | 238 completed; 237 `pass`, 1 `issue`, 2 technical failures |
| Existing GPT-6 Luna final | 240 completed; 239 `pass`, 1 `issue`, 0 technical failures |

The final Qwen evaluation used `max_input_tokens=32768`,
`max_output_tokens=12288`, `num_ctx=45056`, and `num_predict=12288`.
Ollama reported 100% GPU placement in all 602 loaded-model samples. The saved
Luna evaluation was reused without provider calls. The D8 de-duplication
change was verified offline against the four saved failed D8 responses; it
does not retroactively alter the historical run results.

One Qwen `issue` verdict had no findings and remains an expert-review
limitation. Normal 24 is not expert-confirmed SCOPE Gold, so these results do
not establish accuracy or a confirmed false-positive rate. D8 classifications
also have no expert Gold.

## Validation and data policy

- Full public release test suite: **199 passed, 10 skipped**. The skipped tests
  require private exam fixtures or saved regression inputs that are not
  included in the public release.
- Four saved D8 responses from the two failed Runs passed the new de-dup
  validator in read-only offline verification; no provider call was made and
  the experiment database hash was unchanged.
- The existing all-rights-reserved terms are unchanged. This release includes
  code and documentation, not experiment databases, raw requests/responses,
  run logs, standalone exam questions, target answers, or D8/SCOPE assets.
  Supply an authorized shared curriculum manifest separately before using
  the high-school-mathematics profile.
