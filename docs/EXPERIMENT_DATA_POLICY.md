# Experiment data policy

This document defines the boundary between the preserved research records and
the derivative files prepared for possible public release. The research
repository and its original files are not modified by this package.

All rights in the software, paper, and experiment data/results are reserved by
their respective copyright holders. Repository access is for viewing and
verifying research results only; no license to modify, redistribute, or
commercially use these materials is granted. Third-party works remain subject
to their respective rights.

## Gold review status

- The normal-problem Q, A, and SCOPE for the 24-question / 60-subquestion
  dataset were reviewed by mathematics experts.
- Answer A was generated with ChatGPT; Mori and Nogata checked its mathematical
  correctness. It is not an official university answer.
- The Mutation experiment's Q labels and A correctness labels were confirmed by
  mathematics experts.
- Stage 2 independent answer B was not independently evaluated by experts.
- Stage 3/4 judgments and Stage 5B judgments about B must not be described as
  independently expert-evaluated.
- The v2.1.0 performance analysis treats the existing `expected_labels.json`
  labels for Mutation subquestion 3 as design expectations, not as
  expert-confirmed truth. That conservative analysis status is recorded in the
  v2.1.0 aggregate export and is not inferred from older v2.0.3 public exports.
- No approved correctness Gold exists for generated answer B. Stage 5B
  accuracy, TPR, FNR, and FPR are not published as performance metrics.

`data/public/manifest.json` records these distinctions. It is a public-safe
derivative manifest. The original research manifest, including its historical
review-state fields, is not copied or changed.

## Inclusion matrix

| Material | In this package | Reason / treatment |
|---|---|---|
| v2.1.0 application source, prompts, schemas, integrity checks, Stage 6, tests, configuration | Yes | Release-candidate source from the preserved v2.1.0 implementation snapshot. |
| v2.0.3 Paper 1 baseline | Yes, retained | Existing baseline results and public exports remain under their v2.0.3 paths; no prior tag or history is rewritten. |
| Experiment and statistical-analysis source code | Selected source files | Code is included without the associated private databases or raw result payloads. |
| Normal-problem identifiers and official PDF references | Yes | Identifiers, page/problem numbers, and university URLs only. |
| Normal Stage 5A Q/A decisions and expert-reference labels | Yes, sanitized CSV | Derived projection; free-text rationale, run IDs, prompt hashes, and the B judgments are omitted. |
| Normal aggregate tables | Yes | Copies of saved aggregate tables that contain categorical or numeric summaries only. |
| Mutation Q/A expected labels and Stage 5A M0/M1 outcomes | Yes, sanitized categorical data | No original or mutated question/answer text is included. |
| v2.1.0 Stage 5 aggregate performance summary | Yes, aggregate-only CSV | No case IDs, per-run rows, rationales, prompts, or provider responses; Mutation label basis and the unassessed 5B scope are explicit. |
| v2.1.0 detailed analysis report and per-run analysis CSVs | No | The internal analysis contains item/repetition detail and explanations; only the aggregate public summary is included. |
| v2.1.0 experiment SQLite databases and raw outputs | No | They contain protected input materials and raw provider data. |
| v2.2.0 implementation/design, Curriculum Gold/D8, Paper 2 C-P or adversarial-generation research | No | Outside this v2.1.0 release scope and not authorized for this package. |
| Mutation case definitions and text overlays | No | They contain original or modified exam material; author rights review is pending. |
| `data/fixed/` question TeX | No | The exam-question redistribution permission is not established. |
| Gold target-answer files | No, publication candidate | Research-created answers are intended for release, but the individual files have not been cleared for problem-derived wording/formulas in this package. |
| SQLite databases and raw LLM requests/responses | No | They contain question/answer inputs and may contain generated text derived from them. |
| Free-text Stage 3/4 findings, error explanations, and raw logs | No | They can quote or paraphrase exam content and are not necessary for the published aggregate metrics. |
| Japanese Paper 1 PDF | Yes, latest 36-page version | Authors confirmed the exam-question quotations for inclusion. Its LaTeX sources are excluded. |
| English Paper 1 PDF | No, publication candidate | Add after arXiv publication and include the assigned arXiv URL. |
| Paper LaTeX source files | No | The paper source files are not distributed. |
| API keys, credentials, or private configuration | No | No credentials are included. |

## Derived exports are not original records

The public normal Stage 5A table is a filtered projection of the saved
`subquestion_judgments.csv`: it keeps only Stage 5A Q/A categorical judgments
and reference labels, and drops free-text reasons, internal run IDs, prompt
hashes, and legacy status columns. The original analysis table is not included.

The Mutation transition CSV contains case IDs, subquestion indices, expected
labels, and categorical M0/M1 judgments. It does not contain the underlying
questions, answers, prompts, or free-text model responses. The v2.1.0 Stage 5
summary is a separate aggregate-only table: it contains no case or subquestion
identifiers. Its Mutation design-label basis is not presented as expert
confirmation, and Stage 5B correctness is left unassessed. The research
records remain unchanged.

Do not treat any public export as a complete substitute for the original
database, raw response, or full experiment record.
