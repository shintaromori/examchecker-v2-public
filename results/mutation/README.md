# Mutation experiment exports

The saved Mutation experiment has eight cases, two models, ten repetitions per
case/model, and 160 problem-level case runs. The exported transition table has
960 categorical Q/A decisions across M0/M1, cases, replications, and
subquestions.

The included CSVs contain the saved Stage 5A metrics, categorical
per-subquestion M0/M1 outcomes, repetition consistency, model/replication
resource summaries, and stage distributions. They contain no original or
modified exam text, answer text, raw request/response, or free-text rationale.
The case Q and A reference labels were confirmed by mathematics experts; see
`data/public/mutation_labels.csv`.

The public `expected_design_label` values in
`m0_m1_subquestion_transitions.csv` are interpreted according to that latest
expert confirmation. This is not a copy of the complete original record. Stage
2 independent B, Stage 3/4 outputs, and Stage 5B assessments were not
independently expert-evaluated.

The public verifier recalculates the all-subquestion Stage 5A counts/rates and
compares them to `stage5a_metrics.csv`.
