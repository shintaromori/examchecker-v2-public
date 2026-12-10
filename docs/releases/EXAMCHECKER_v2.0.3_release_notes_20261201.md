# EXAMCHECKER v2.0.3 Release Notes

**Release date:** 2026-12-01  
**Focus:** Require admissions scope as an independent-answer input in Stage 2.

## Changed

- Stage 2 now builds an independent solution from the question text **and** the registered admissions scope: `B = LLM(Q, SCOPE)`.
- The prompt directs the model to use only mathematics and methods permitted by the supplied scope. It must not force a solution using an out-of-scope method when it cannot produce a valid in-scope solution.
- Target answers, public answer examples, grading materials, and prior-stage results remain prohibited inputs.
- SCOPE is required and must be non-empty, valid UTF-8, and free of disallowed control characters. Missing or invalid SCOPE fails before an LLM call.
- Stage 2 provenance now records both question and scope material IDs. Existing material hashes and saved request/execution settings remain the audit sources; no database schema migration was needed.
- A new scope generation invalidates an old Stage 2 answer and downstream results that depend on that answer.

## Unchanged

- Stage 2 output JSON fields and schema.
- Stage 3/4/5 decision methods and prompts.
- Stage 5A M0/M1 comparison conditions.
- Stage 6 deterministic aggregation.
- Direct-mode behavior.
- Fixed dataset, Paper 1, existing v2.0.2 experiment databases, and the six-stage architecture.

## Validation and limitations

- Focused regression: 128 passed.
- All runnable tests excluding the pre-existing missing-fixture regression: 177 passed.
- The complete suite has one environmental failure because `data/evaluation/validation-results-index-20261112.json` is absent.
- Qwen3.8:27B and GPT-6 Luna each completed Stage 2 for one fixed question from scope group A and one from group B, using new databases. The request payloads and material provenance were verified from SQLite.
- The smoke runs intentionally omitted the other stages. Their Stage 6 reports are incomplete and do not establish end-to-end pipeline success.
- Model output alone does not establish mathematical correctness or admissions-scope compliance. Expert review remains necessary.

See the implementation and validation report for the requirements traceability, test details, experiment record, and known limitations.
