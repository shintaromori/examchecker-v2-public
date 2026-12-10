# Normal-problem experiment exports

The saved study used 24 questions / 60 subquestions from the 2025 and 2026
Hirosaki University mathematics entrance examinations, Standard mode, two
models, and ten replications per model.

`stage5a_judgments_public.csv` contains 4,800 categorical Q/A judgments:
model, replication, problem identifier, subquestion number, M0/M1, model
judgment, reference label, and agreement/false-positive flags. It is a derived
public projection, not the original experiment record. Free-text reasons,
Stage 2 answer B, Stage 3/4 output text, Stage 5B judgments, run identifiers,
prompt hashes, and raw requests/responses are not included.

The remaining CSV files are copies of saved aggregate tables. They contain
numeric or categorical summaries; `stage3_4_verdicts_by_rep.csv` and other
tables with free-text model findings are deliberately omitted.

The reference labels represent the expert-reviewed normal Gold Q/A dataset.
Answer A was generated with ChatGPT and checked for mathematical correctness
by Mori and Nogata. Model judgments remain model outputs, not expert judgments.
Stage 2 B, Stage 3/4 outputs, and Stage 5B judgments were not independently
expert-evaluated.

Run `uv run --no-sync python scripts/verify_public_results.py` from the
repository root to verify the Stage 5A rows against the saved metrics.
