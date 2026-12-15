# v2.1.0 Aggregate Results

[`stage5_aggregate_metrics.csv`](stage5_aggregate_metrics.csv) contains
aggregate Stage 5 counts for the completed v2.1.0 baseline only. It has no
problem IDs, case IDs, run IDs, question/answer text, mathematical reasons,
prompts, or raw provider output.

The dataset consisted of 24 normal questions and 8 fixed Mutation cases, each
repeated ten times with two models. This is a 640-Pipeline-Run study. The
normal Q/A rows use approved canonical Gold. Mutation subquestion 3 uses
`expected_labels.json` design labels, which are not expert-confirmed for the
v2.1.0 analysis. Unchanged Mutation subquestions use the approved canonical
Gold where applicable.

`5B` rows have no approved correctness Gold for generated answer B. Their
accuracy confusion-matrix fields and TPR/FNR/FPR are blank; do not interpret
the recognized-output rate as correctness. TPR/FNR/FPR for labeled rows use
determinate outputs only; uncertain and missing counts remain separate.
The ten-repetition `stable` / `other` / `incomplete` comparison for 5B follows
the Paper 1 method and is documented in
[`EXAMCHECKER_v2.1.0_delta.md`](../../docs/EXAMCHECKER_v2.1.0_delta.md).

The original SQLite databases, individual judgments, rationales, and raw
provider responses are not part of this public package.
