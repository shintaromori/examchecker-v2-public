from __future__ import annotations

import csv
import math
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NORMAL_ROWS = ROOT / "results/normal/stage5a_judgments_public.csv"
NORMAL_METRICS = ROOT / "results/normal/stage5a_judgment_metrics.csv"
MUTATION_ROWS = ROOT / "results/mutation/m0_m1_subquestion_transitions.csv"
MUTATION_METRICS = ROOT / "results/mutation/stage5a_metrics.csv"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def is_true(value: str) -> bool:
    return value.strip().lower() in {"true", "1", "yes"}


def as_float(value: str) -> float | None:
    return None if value.strip() == "" else float(value)


def assert_equal(actual: int, expected: str, description: str) -> None:
    if actual != int(expected):
        raise ValueError(f"{description}: expected {expected}, found {actual}")


def assert_rate(actual: float | None, expected: str, description: str) -> None:
    saved = as_float(expected)
    if actual is None or saved is None:
        if actual is not saved:
            raise ValueError(f"{description}: rate availability differs")
    elif not math.isclose(actual, saved, rel_tol=0, abs_tol=0.011):
        raise ValueError(f"{description}: expected {saved}, found {actual}")


def verify_normal() -> int:
    rows = read_csv(NORMAL_ROWS)
    saved_metrics = {
        (row["model"], row["variant"], row["target"]): row
        for row in read_csv(NORMAL_METRICS)
    }
    grouped: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    expected_gold = {
        "question_validity": "valid",
        "target_answer_correctness": "correct",
    }
    for row in rows:
        key = (row["model"], row["variant"], row["target"])
        if key[2] not in expected_gold:
            raise ValueError(f"Unexpected normal target: {key[2]}")
        if row["expert_gold_judgment"] != expected_gold[key[2]]:
            raise ValueError(f"Unexpected expert reference label for {key}")
        grouped[key].append(row)

    if len(rows) != 4800 or len(grouped) != 8:
        raise ValueError(
            f"Expected 4800 normal rows in 8 groups, found {len(rows)} rows "
            f"in {len(grouped)} groups"
        )

    for key, group in grouped.items():
        if key not in saved_metrics:
            raise ValueError(f"Missing normal aggregate row: {key}")
        saved = saved_metrics[key]
        planned = len(group)
        correct = sum(is_true(row["matches_expert_gold"]) for row in group)
        false_positive = sum(is_true(row["false_positive"]) for row in group)
        uncertain = sum(
            row["judgment_bucket"] == "uncertain"
            or row["model_judgment"] == "uncertain"
            for row in group
        )
        missing = sum(
            row["judgment_bucket"] == "missing"
            or row["model_judgment"] == "missing"
            for row in group
        )
        determinate = planned - uncertain - missing
        assert_equal(planned, saved["planned_opportunities"], f"{key} planned")
        assert_equal(correct, saved["correct_judgments"], f"{key} correct")
        assert_equal(
            false_positive,
            saved["incorrect_judgments_false_positives"],
            f"{key} false positives",
        )
        assert_equal(uncertain, saved["uncertain_judgments"], f"{key} uncertain")
        assert_equal(missing, saved["missing_or_failed"], f"{key} missing")
        assert_rate(
            100 * correct / determinate if determinate else None,
            saved["conditional_accuracy_percent"],
            f"{key} conditional accuracy",
        )
        assert_rate(
            100 * false_positive / determinate if determinate else None,
            saved["false_positive_rate_percent"],
            f"{key} false-positive rate",
        )
        assert_rate(
            100 * (planned - missing) / planned,
            saved["output_availability_rate_percent"],
            f"{key} output availability",
        )
        assert_rate(
            100 * determinate / planned,
            saved["determinate_judgment_rate_percent"],
            f"{key} determinate rate",
        )
        assert_rate(
            100 * correct / planned,
            saved["unconditional_correct_judgment_rate_percent"],
            f"{key} unconditional correct rate",
        )
    return len(rows)


def verify_mutation() -> int:
    rows = read_csv(MUTATION_ROWS)
    metrics = {
        (row["model"], row["variant"], row["field"]): row
        for row in read_csv(MUTATION_METRICS)
        if row["scope"] == "all_subquestions"
    }
    grouped: dict[tuple[str, str, str], list[tuple[str, dict[str, str]]]] = defaultdict(list)
    positive_labels = {
        "question_validity": "invalid",
        "target_answer_correctness": "incorrect",
    }
    negative_labels = {
        "question_validity": "valid",
        "target_answer_correctness": "correct",
    }
    for row in rows:
        for variant in ("M0", "M1"):
            grouped[(row["model"], variant, row["field"])].append(
                (row[f"{variant}_judgment"].strip().lower(), row)
            )

    if (
        len(rows) != 960
        or len({row["case_id"] for row in rows}) != 8
        or len(grouped) != 8
    ):
        raise ValueError(
            f"Expected 960 Mutation transition rows, 8 cases, and 8 metric "
            f"groups; found {len(rows)}, {len({row['case_id'] for row in rows})}, "
            f"and {len(grouped)}"
        )

    for key, group in grouped.items():
        if key not in metrics:
            raise ValueError(f"Missing Mutation aggregate row: {key}")
        model, variant, field = key
        positive = positive_labels[field]
        negative = negative_labels[field]
        tp = tn = fp = fn = uncertain = missing = correct = 0
        positive_truth = negative_truth = 0
        for prediction, row in group:
            truth = row["expected_design_label"].strip().lower()
            if truth == positive:
                positive_truth += 1
            elif truth == negative:
                negative_truth += 1
            else:
                raise ValueError(f"Unexpected Mutation reference label for {key}")

            if prediction == positive:
                if truth == positive:
                    tp += 1
                    correct += 1
                else:
                    fp += 1
            elif prediction == negative:
                if truth == positive:
                    fn += 1
                else:
                    tn += 1
                    correct += 1
            elif prediction == "uncertain":
                uncertain += 1
            elif prediction in {"", "missing"}:
                missing += 1
            else:
                raise ValueError(f"Unexpected Mutation judgment for {key}")

        saved = metrics[key]
        planned = len(group)
        determinate_positive = tp + fn
        determinate_negative = fp + tn
        values = {
            "expected_trials": planned,
            "positive_truth_trials": positive_truth,
            "negative_truth_trials": negative_truth,
            "TP": tp,
            "TN": tn,
            "FP": fp,
            "FN": fn,
            "uncertain_count": uncertain,
            "judgment_missing_or_unrecognized_count": missing,
            "definite_judgment_count": planned - uncertain - missing,
            "design_expectation_correct_count": correct,
        }
        for column, actual in values.items():
            assert_equal(actual, saved[column], f"{key} {column}")
        assert_rate(
            tp / determinate_positive if determinate_positive else None,
            saved["TPR"],
            f"{key} TPR",
        )
        assert_rate(
            fp / determinate_negative if determinate_negative else None,
            saved["FPR"],
            f"{key} FPR",
        )
        assert_rate(correct / planned if planned else None, saved["UCJR"], f"{key} UCJR")
    return len(rows)


def main() -> None:
    normal_rows = verify_normal()
    mutation_rows = verify_mutation()
    print(
        "Verified saved public metrics: "
        f"{normal_rows} normal Stage 5A rows and "
        f"{mutation_rows} Mutation M0/M1 transition rows."
    )


if __name__ == "__main__":
    main()
