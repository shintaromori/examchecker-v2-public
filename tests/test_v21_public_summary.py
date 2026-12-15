from __future__ import annotations

import csv
from pathlib import Path


SUMMARY_PATH = (
    Path(__file__).resolve().parents[1]
    / "results"
    / "v2.1.0"
    / "stage5_aggregate_metrics.csv"
)


def _summary_rows() -> list[dict[str, str]]:
    with SUMMARY_PATH.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_v21_aggregate_contains_only_public_summary_fields() -> None:
    rows = _summary_rows()
    assert len(rows) == 44

    fields = set(rows[0])
    assert not fields.intersection(
        {
            "case_id",
            "problem",
            "question_text",
            "answer_text",
            "reason",
            "pipeline_run_id",
            "stage_run_id",
            "request_json",
            "response_json",
        }
    )

    qwen_5qb = next(
        row
        for row in rows
        if row["corpus"] == "normal"
        and row["model"] == "qwen"
        and row["stage"] == "5qb"
        and row["scope"] == "all_subquestions"
    )
    assert qwen_5qb["FP"] == "3"
    assert qwen_5qb["TN"] == "595"
    assert qwen_5qb["FPR_percent"] == "0.5017"


def test_v21_public_summary_does_not_score_generated_answer_b() -> None:
    rows = [row for row in _summary_rows() if row["stage"] == "5b"]
    assert len(rows) == 4
    for row in rows:
        assert row["expected_label_slots"] == "0"
        assert row["unassessed_slots_no_gold"] == row["planned_judgment_slots"]
        assert row["TP"] == row["TN"] == row["FP"] == row["FN"] == ""
        assert row["TPR_percent"] == row["FNR_percent"] == row["FPR_percent"] == ""
        assert "no approved correctness gold" in row["label_basis"].casefold()


def test_v21_mutation_summary_discloses_design_label_basis() -> None:
    rows = [
        row
        for row in _summary_rows()
        if row["corpus"] == "mutation"
        and row["scope"] == "question_defect_subquestions"
        and row["stage"] == "5q"
    ]
    assert {row["model"] for row in rows} == {"qwen", "luna"}
    assert all(
        "not expert-confirmed" in row["label_basis"] for row in rows
    )
