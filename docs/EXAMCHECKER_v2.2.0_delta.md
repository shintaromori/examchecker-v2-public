# EXAMCHECKER v2.2.0: Delta from v2.1.0

v2.0.3 remains the preserved Paper 1 reference and v2.1.0 the baseline
implementation. This guide describes only the v2.2.0 changes. The six-stage
architecture, v2.1.0 SQLite schema, and existing Stage 4/5 behavior are
retained.

## High-school-mathematics profile

v2.2.0 adds the `high_school_math` Stage 3 profile. It loads a versioned shared
manifest and validates the referenced Gold, D8, SCOPE catalog, and file hashes
before a provider call. The software does not regenerate D8 or silently fall
back to another reference. The shared manifest and referenced curriculum
assets are not included in this public release; configure
`[curriculum].manifest` to an authorized local copy of the exact shared asset
set before using the profile.

## Stage 3 responsibilities

Stage 3 now makes two independent calls using that Stage's configured provider
and model:

1. `stage3_scope` receives Q, supplied answer A, and the confirmed SCOPE. Its
   `verdict` describes Q; an A-only scope concern is recorded as a
   `target_answer` finding.
2. `stage3_d8` receives Q as context, supplied A, any current independent
   answer B, and D8. It returns separate subject/unit labels for A and B, but
   does not return a scope verdict or assess correctness.

The public Stage 3 result keeps `verdict` and `findings` and adds
`curriculum_classification`. Answer B is used only when it belongs to the same
Pipeline Run; it is not borrowed from another repetition. Each subcall is
recorded separately in SQLite. No database migration or table was added.

The D8 validator removes exact duplicate subject/unit pairs after validating
their shape and content, keeping the first occurrence and preserving distinct
labels. It does not change the prompt, output schema, D8 reference, or label
meaning. Raw provider responses remain auditable in the existing records.

## Configuration and compatibility

- Stage settings remain independent. Stage 3 defaults to local
  `qwen3.8:27b`; an explicitly configured OpenAI model remains supported.
- The fixed final Qwen evaluation used a 32,768 input limit, 12,288 output
  limit, `num_ctx=45056`, and `num_predict=12288`. These are evaluation
  settings, not a change to other Stages.
- Standard/Direct behavior, Stage 5 assessments, and Pipeline-Run-scoped,
  deterministic Stage 6 aggregation remain unchanged.

## Final evaluation and limitations

The final normal-24×10 evaluation used the existing Qwen and GPT-6 Luna
results; no Stage 2 or Luna re-experiment was performed. Qwen completed 238
of 240 parent Stage 3 Runs (237 `pass`, one `issue`, two D8 output-contract
failures). The existing Luna final completed 240 Runs (239 `pass`, one
`issue`). The original Qwen failures remain in the saved experiment record;
the de-duplication change was checked offline against those saved responses
and does not rewrite the historical metrics.

Normal 24 is an operational expected-pass set, not expert-confirmed SCOPE
Gold. The issue rates are therefore not accuracy or confirmed FPR estimates.
The Qwen `issue` output without findings requires expert review. D8
subject/unit classifications have no expert Gold, so their coverage and
repeatability are descriptive only.

The release contains code and documentation only for v2.2.0. It does not
include experiment databases, raw provider requests/responses, run logs,
standalone exam questions, target answers, D8/SCOPE data assets, API keys, or
private development history. All-rights-reserved terms remain unchanged.
