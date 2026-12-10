from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter
from itertools import combinations
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[3]
EXP = Path(__file__).resolve().parents[1]
CASE_ORDER = ["C0", "C2b", "C3a", "C3b", "C4", "C5", "C6a", "C7a"]
MODELS = ["qwen", "luna"]
VARIANTS = ["M0", "M1"]
FIELDS = ["question_validity", "target_answer_correctness"]
STAGES = [
    ("stage1", None),
    ("stage2", None),
    ("stage3", None),
    ("stage4", None),
    ("stage5a", "M0"),
    ("stage5a", "M1"),
    ("stage5b", None),
    ("stage6", None),
]
POSITIVE_LABEL = {
    "question_validity": "invalid",
    "target_answer_correctness": "incorrect",
}
NEGATIVE_LABEL = {
    "question_validity": "valid",
    "target_answer_correctness": "correct",
}
ALL_MUTATION_CASES = {"C2b", "C3b", "C5", "C6a"}
QUESTION_DEFECT_CASES = {"C3b", "C6a"}
ANSWER_DEFECT_CASES = {"C2b", "C5"}
MUTATION_SUBQUESTION = 3


def load_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def parse_json(value: str | bytes | None) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def reasoning_tokens(value: Any) -> int | None:
    found: list[int] = []

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                normalized = key.lower().replace("-", "_")
                if "reasoning" in normalized and "token" in normalized and isinstance(child, (int, float)):
                    found.append(int(child))
                else:
                    walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return sum(found) if found else None


def read_run(model: str, replication: int, case_id: str) -> dict[str, Any]:
    rep_dir = f"rep{replication:02d}"
    db_path = EXP / "runs" / model / rep_dir / case_id / "run.sqlite3"
    meta_path = EXP / "results" / "run_meta" / model / rep_dir / f"{case_id}.json"
    meta = load_json(meta_path) or {}
    result: dict[str, Any] = {
        "model": model,
        "replication": replication,
        "case_id": case_id,
        "database": str(db_path.relative_to(EXP)),
        "database_present": db_path.is_file(),
        "metadata_present": meta_path.is_file(),
        "metadata": meta,
        "database_sha256": sha256(db_path) if db_path.is_file() else None,
        "integrity_check": [],
        "foreign_key_issues": [],
        "materials": {},
        "stages": {},
        "calls": [],
        "validation_event_count": 0,
        "validation_events_by_stage": {},
        "validation_events": [],
        "m0_m1_comparison_event_count": 0,
        "db_read_error": None,
    }
    if not db_path.is_file():
        return result

    try:
        con = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        try:
            result["integrity_check"] = [
                row[0] for row in con.execute("PRAGMA integrity_check")
            ]
            result["foreign_key_issues"] = [
                list(row) for row in con.execute("PRAGMA foreign_key_check")
            ]
            for row in con.execute("SELECT role, content, sha256 FROM materials"):
                content = row["content"]
                if isinstance(content, str):
                    content = content.encode("utf-8")
                result["materials"][row["role"]] = {
                    "sha256": row["sha256"],
                    "content_sha256": hashlib.sha256(content).hexdigest(),
                    "bytes": len(content),
                }

            for row in con.execute(
                """SELECT stage, variant, status, output_json, error, duration_ms
                   FROM stage_runs ORDER BY created_at, rowid"""
            ):
                label = f"{row['stage']}_{row['variant']}" if row["variant"] else row["stage"]
                result["stages"][label] = {
                    "stage": row["stage"],
                    "variant": row["variant"],
                    "status": row["status"],
                    "output": parse_json(row["output_json"]),
                    "error": row["error"],
                    "duration_ms": row["duration_ms"],
                }

            for row in con.execute(
                """SELECT l.id, s.stage, s.variant, l.provider, l.model,
                          l.request_json, l.response_json, l.input_tokens, l.output_tokens,
                          l.reserved_cost_usd, l.actual_cost_usd, l.duration_ms,
                          l.status, l.error
                   FROM llm_calls l JOIN stage_runs s ON s.id=l.stage_run_id
                   ORDER BY l.created_at, l.rowid"""
            ):
                response = parse_json(row["response_json"])
                result["calls"].append(
                    {
                        "call_id": row["id"],
                        "stage": row["stage"],
                        "variant": row["variant"],
                        "provider": row["provider"],
                        "model": row["model"],
                        "request": parse_json(row["request_json"]),
                        "response": response,
                        "input_tokens": row["input_tokens"],
                        "output_tokens": row["output_tokens"],
                        "reasoning_tokens": reasoning_tokens(response),
                        "reserved_cost_usd": row["reserved_cost_usd"],
                        "actual_cost_usd": row["actual_cost_usd"],
                        "duration_ms": row["duration_ms"],
                        "status": row["status"],
                        "error": row["error"],
                    }
                )

            table_names = {
                row[0]
                for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "output_validation_events" in table_names:
                result["validation_events"] = [
                    dict(row)
                    for row in con.execute(
                        """SELECT stage, variant, output_attempt, level, status, code, message
                           FROM output_validation_events ORDER BY created_at, rowid"""
                    )
                ]
                result["validation_event_count"] = len(result["validation_events"])
                for event in result["validation_events"]:
                    label = f"{event['stage']}_{event['variant']}" if event["variant"] else event["stage"]
                    result["validation_events_by_stage"][label] = (
                        result["validation_events_by_stage"].get(label, 0) + 1
                    )
            if "m0_m1_comparison_events" in table_names:
                result["m0_m1_comparison_event_count"] = con.execute(
                    "SELECT COUNT(*) FROM m0_m1_comparison_events"
                ).fetchone()[0]
        finally:
            con.close()
    except (OSError, sqlite3.DatabaseError) as exc:
        result["db_read_error"] = f"{type(exc).__name__}: {exc}"
    return result


def expected_label(case_expectation: dict[str, Any], subquestion: int, field: str) -> str:
    field_prefix = (
        "expected_question_validity"
        if field == "question_validity"
        else "expected_target_answer_correctness"
    )
    suffix = "subquestion_3" if subquestion == 3 else "subquestions_1_2"
    return str(case_expectation[f"{field_prefix}_{suffix}"]).lower()


def normalize_judgment(value: Any, field: str) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    allowed = {
        "question_validity": {"valid", "invalid", "uncertain"},
        "target_answer_correctness": {"correct", "incorrect", "uncertain"},
    }[field]
    return normalized if normalized in allowed else None


def get_judgment(run: dict[str, Any], variant: str, subquestion: int, field: str) -> str | None:
    stage = run["stages"].get(f"stage5a_{variant}", {})
    output = stage.get("output")
    if not isinstance(output, dict):
        return None
    for item in output.get("subquestions", []):
        try:
            number = int(item.get("subquestion_number"))
        except (TypeError, ValueError):
            continue
        if number == subquestion:
            value = item.get(field, {})
            return normalize_judgment(
                value.get("judgment") if isinstance(value, dict) else None,
                field,
            )
    return None


def judgment_state(actual: str | None, expected: str) -> str:
    if actual is None:
        return "missing"
    if actual == "uncertain":
        return "uncertain"
    return "correct" if actual == expected else "incorrect"


def decision_scope(scope: str, row: dict[str, Any]) -> bool:
    case_id = row["case_id"]
    subquestion = row["subquestion"]
    if scope == "all_subquestions":
        return True
    if scope == "non_mutated_subquestions":
        return not (case_id in ALL_MUTATION_CASES and subquestion == MUTATION_SUBQUESTION)
    if scope == "all_mutation_subquestions":
        return case_id in ALL_MUTATION_CASES and subquestion == MUTATION_SUBQUESTION
    if scope == "question_defect_subquestions":
        return case_id in QUESTION_DEFECT_CASES and subquestion == MUTATION_SUBQUESTION
    if scope == "answer_defect_subquestions":
        return case_id in ANSWER_DEFECT_CASES and subquestion == MUTATION_SUBQUESTION
    if scope.startswith("case:"):
        return case_id == scope.split(":", 1)[1]
    if scope.startswith("case_mutated:"):
        return case_id == scope.split(":", 1)[1] and subquestion == MUTATION_SUBQUESTION
    return False


def metric_row(
    model: str,
    variant: str,
    field: str,
    scope: str,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    tp = tn = fp = fn = uncertain = missing = correct = 0
    for row in records:
        actual = row["judgment"]
        expected = row["expected_design_label"]
        positive = POSITIVE_LABEL[field]
        negative = NEGATIVE_LABEL[field]
        if actual == "uncertain":
            uncertain += 1
            continue
        if actual is None:
            missing += 1
            continue
        if actual == expected:
            correct += 1
        truth_positive = expected == positive
        predicted_positive = actual == positive
        predicted_negative = actual == negative
        if truth_positive and predicted_positive:
            tp += 1
        elif truth_positive and predicted_negative:
            fn += 1
        elif not truth_positive and predicted_positive:
            fp += 1
        elif not truth_positive and predicted_negative:
            tn += 1
        else:
            missing += 1

    positive_denominator = tp + fn
    negative_denominator = fp + tn
    trial_count = len(records)
    return {
        "model": model,
        "variant": variant,
        "field": field,
        "scope": scope,
        "expected_trials": trial_count,
        "positive_truth_trials": sum(
            row["expected_design_label"] == POSITIVE_LABEL[field] for row in records
        ),
        "negative_truth_trials": sum(
            row["expected_design_label"] == NEGATIVE_LABEL[field] for row in records
        ),
        "TP": tp,
        "TN": tn,
        "FP": fp,
        "FN": fn,
        "uncertain_count": uncertain,
        "judgment_missing_or_unrecognized_count": missing,
        "definite_judgment_count": tp + tn + fp + fn,
        "design_expectation_correct_count": correct,
        "TPR": tp / positive_denominator if positive_denominator else None,
        "FPR": fp / negative_denominator if negative_denominator else None,
        "UCJR": correct / trial_count if trial_count else None,
        "metric_note": "TPR/FPR exclude uncertain and missing; UCJR denominator includes every expected trial.",
    }


def pair_transition(m0: str, m1: str) -> str:
    if "missing" in {m0, m1}:
        return "comparison_impossible_missing"
    if m0 == "uncertain" and m1 == "uncertain":
        return "uncertain_to_uncertain"
    if m1 == "uncertain":
        return "to_uncertain"
    if m0 == "uncertain":
        return "from_uncertain"
    return f"{m0}_to_{m1}"


def pairwise_agreement(values: list[str | None]) -> tuple[int, int]:
    comparable = [value for value in values if value is not None]
    pairs = list(combinations(comparable, 2))
    return sum(left == right for left, right in pairs), len(pairs)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    if not fieldnames:
        fieldnames = ["no_rows"]
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def sum_value(values: list[Any]) -> float:
    return sum(float(value or 0) for value in values)


def summarize(
    max_replication: int,
    output_dir: Path,
) -> dict[str, Any]:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"refusing to overwrite analysis outputs in {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    expectations = {
        case_id: load_json(EXP / "mutations" / f"{case_id}.json")
        for case_id in CASE_ORDER
    }
    if any(value is None for value in expectations.values()):
        raise FileNotFoundError("one or more frozen mutation expectation files are missing or invalid")

    sequence_timing: dict[tuple[str, int, str], float] = {}
    for model in MODELS:
        sequence_records = EXP / "results" / "sequences" / f"{model}.jsonl"
        if not sequence_records.is_file():
            continue
        for line in sequence_records.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("kind") == "case_run":
                sequence_timing[
                    (model, int(record["replication"]), str(record["case_id"]))
                ] = float(record.get("elapsed_seconds") or 0)

    runs = {
        (model, replication, case_id): read_run(model, replication, case_id)
        for model in MODELS
        for replication in range(1, max_replication + 1)
        for case_id in CASE_ORDER
    }
    audits = {
        (model, replication): load_json(
            EXP
            / "results"
            / "audits"
            / model
            / f"rep{replication:02d}.json"
        )
        for model in MODELS
        for replication in range(1, max_replication + 1)
    }

    decisions: list[dict[str, Any]] = []
    for (model, replication, case_id), run in runs.items():
        expectation = expectations[case_id]
        for variant in VARIANTS:
            for subquestion in (1, 2, 3):
                for field in FIELDS:
                    expected = expected_label(expectation, subquestion, field)
                    actual = get_judgment(run, variant, subquestion, field)
                    decisions.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "subquestion": subquestion,
                            "variant": variant,
                            "field": field,
                            "expected_design_label": expected,
                            "judgment": actual,
                            "judgment_state": judgment_state(actual, expected),
                            "database_present": run["database_present"],
                            "stage_present": f"stage5a_{variant}" in run["stages"],
                            "expert_confirmed_label": False,
                        }
                    )

    metric_rows: list[dict[str, Any]] = []
    scopes = [
        "all_subquestions",
        "non_mutated_subquestions",
        "all_mutation_subquestions",
        "question_defect_subquestions",
        "answer_defect_subquestions",
    ]
    scopes.extend(f"case:{case_id}" for case_id in CASE_ORDER)
    scopes.extend(f"case_mutated:{case_id}" for case_id in sorted(ALL_MUTATION_CASES))
    for model in MODELS:
        for variant in VARIANTS:
            for field in FIELDS:
                model_records = [
                    row
                    for row in decisions
                    if row["model"] == model
                    and row["variant"] == variant
                    and row["field"] == field
                ]
                for scope in scopes:
                    selected = [row for row in model_records if decision_scope(scope, row)]
                    if selected:
                        metric_rows.append(metric_row(model, variant, field, scope, selected))

    indexed_decisions = {
        (
            row["model"],
            row["replication"],
            row["case_id"],
            row["subquestion"],
            row["field"],
            row["variant"],
        ): row
        for row in decisions
    }
    transition_details: list[dict[str, Any]] = []
    for model in MODELS:
        for replication in range(1, max_replication + 1):
            for case_id in CASE_ORDER:
                for subquestion in (1, 2, 3):
                    for field in FIELDS:
                        m0 = indexed_decisions[
                            (model, replication, case_id, subquestion, field, "M0")
                        ]
                        m1 = indexed_decisions[
                            (model, replication, case_id, subquestion, field, "M1")
                        ]
                        transition_details.append(
                            {
                                "model": model,
                                "replication": replication,
                                "case_id": case_id,
                                "subquestion": subquestion,
                                "field": field,
                                "expected_design_label": m0["expected_design_label"],
                                "M0_judgment": m0["judgment"],
                                "M1_judgment": m1["judgment"],
                                "M0_state": m0["judgment_state"],
                                "M1_state": m1["judgment_state"],
                                "transition": pair_transition(
                                    m0["judgment_state"], m1["judgment_state"]
                                ),
                            }
                        )

    transition_columns = [
        "correct_to_correct",
        "incorrect_to_correct",
        "correct_to_incorrect",
        "incorrect_to_incorrect",
        "to_uncertain",
        "from_uncertain",
        "uncertain_to_uncertain",
        "comparison_impossible_missing",
    ]
    transition_rows: list[dict[str, Any]] = []
    transition_scopes = ["all_subquestions", *scopes[1:]]
    for model in MODELS:
        for field in FIELDS:
            model_records = [
                row
                for row in transition_details
                if row["model"] == model and row["field"] == field
            ]
            for scope in transition_scopes:
                selected = [
                    row for row in model_records if decision_scope(scope, row)
                ]
                if not selected:
                    continue
                counts = Counter(row["transition"] for row in selected)
                transition_rows.append(
                    {
                        "model": model,
                        "field": field,
                        "scope": scope,
                        "paired_trials": len(selected),
                        **{column: counts[column] for column in transition_columns},
                        "improved_incorrect_to_correct": counts["incorrect_to_correct"],
                        "deteriorated_correct_to_incorrect": counts["correct_to_incorrect"],
                        "interpretation": "Correct/incorrect is agreement with the Mutation design expectation, not expert-confirmed truth.",
                    }
                )

    stability_units: list[dict[str, Any]] = []
    for model in MODELS:
        for variant in VARIANTS:
            for field in FIELDS:
                for case_id in CASE_ORDER:
                    for subquestion in (1, 2, 3):
                        unit = [
                            indexed_decisions[
                                (model, replication, case_id, subquestion, field, variant)
                            ]
                            for replication in range(1, max_replication + 1)
                        ]
                        values = [row["judgment"] for row in unit]
                        agreements, comparisons = pairwise_agreement(values)
                        present = [value for value in values if value is not None]
                        counts = Counter(present)
                        modal_count = max(counts.values(), default=0)
                        stability_units.append(
                            {
                                "model": model,
                                "variant": variant,
                                "field": field,
                                "case_id": case_id,
                                "subquestion": subquestion,
                                "replications_planned": max_replication,
                                "replications_with_judgment": len(present),
                                "missing_judgments": max_replication - len(present),
                                "pairwise_agreements": agreements,
                                "pairwise_comparisons": comparisons,
                                "pairwise_agreement_rate": agreements / comparisons if comparisons else None,
                                "modal_judgment": (
                                    sorted(key for key, count in counts.items() if count == modal_count)[0]
                                    if modal_count
                                    else None
                                ),
                                "modal_share_of_observed": modal_count / len(present) if present else None,
                                "all_planned_repetitions_unanimous": (
                                    len(present) == max_replication and len(counts) == 1
                                ),
                            }
                        )

    stability_rows: list[dict[str, Any]] = []
    stability_scopes = ["all_subquestions", *scopes[1:]]
    for model in MODELS:
        for variant in VARIANTS:
            for field in FIELDS:
                model_units = [
                    row
                    for row in stability_units
                    if row["model"] == model
                    and row["variant"] == variant
                    and row["field"] == field
                ]
                for scope in stability_scopes:
                    selected = [
                        row for row in model_units if decision_scope(scope, row)
                    ]
                    if not selected:
                        continue
                    pair_count = sum(row["pairwise_comparisons"] for row in selected)
                    agree_count = sum(row["pairwise_agreements"] for row in selected)
                    stability_rows.append(
                        {
                            "model": model,
                            "variant": variant,
                            "field": field,
                            "scope": scope,
                            "decision_units": len(selected),
                            "units_unanimous_across_all_repetitions": sum(
                                row["all_planned_repetitions_unanimous"] for row in selected
                            ),
                            "pairwise_agreements": agree_count,
                            "pairwise_comparisons": pair_count,
                            "pairwise_agreement_rate": agree_count / pair_count if pair_count else None,
                            "planned_judgments": len(selected) * max_replication,
                            "missing_judgments": sum(row["missing_judgments"] for row in selected),
                            "agreement_note": "Pairwise denominator excludes missing judgments; uncertain is a valid judgment category.",
                        }
                    )

    stage_execution_rows: list[dict[str, Any]] = []
    stage_performance_rows: list[dict[str, Any]] = []
    failure_rows: list[dict[str, Any]] = []
    stage5b_rows: list[dict[str, Any]] = []
    stage34_rows: list[dict[str, Any]] = []
    replication_rows: list[dict[str, Any]] = []
    for model in MODELS:
        for replication in range(1, max_replication + 1):
            rep_runs = [
                runs[(model, replication, case_id)]
                for case_id in CASE_ORDER
            ]
            rep_total_calls = 0
            rep_input_tokens = 0
            rep_output_tokens = 0
            rep_reasoning_tokens = 0
            rep_actual_cost = 0.0
            rep_reserved_cost = 0.0
            rep_api_duration = 0
            rep_elapsed = 0.0
            rep_stage_records = 0
            rep_complete_stage6 = 0
            rep_b_success = 0
            rep_stage1_recognized_items = 0
            rep_stage1_three_item_cases = 0
            rep_failed_stages = 0
            rep_validation_events = 0
            rep_m0_m1_conditions_match: Counter[str] = Counter()
            audit = audits[(model, replication)] or {}

            for case_id, run in zip(CASE_ORDER, rep_runs, strict=True):
                case_expectation = expectations[case_id]
                meta = run["metadata"]
                timing = sequence_timing.get(
                    (model, replication, case_id),
                    float(meta.get("elapsed_seconds") or 0),
                )
                rep_elapsed += timing
                rep_validation_events += run["validation_event_count"]
                if not run["database_present"]:
                    failure_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": None,
                            "failure_type": "database_missing",
                            "detail": meta.get("technical_stop") or run["db_read_error"],
                        }
                    )
                if not run["metadata_present"]:
                    failure_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": None,
                            "failure_type": "run_metadata_missing",
                            "detail": None,
                        }
                    )
                if run["database_present"]:
                    if run["integrity_check"] != ["ok"]:
                        failure_rows.append(
                            {
                                "model": model,
                                "replication": replication,
                                "case_id": case_id,
                                "stage": None,
                                "failure_type": "sqlite_integrity_check",
                                "detail": json.dumps(run["integrity_check"], ensure_ascii=False),
                            }
                        )
                    if run["foreign_key_issues"]:
                        failure_rows.append(
                            {
                                "model": model,
                                "replication": replication,
                                "case_id": case_id,
                                "stage": None,
                                "failure_type": "sqlite_foreign_key_check",
                                "detail": json.dumps(run["foreign_key_issues"], ensure_ascii=False),
                            }
                        )
                    expected_db_hash = meta.get("database_sha256")
                    if expected_db_hash and expected_db_hash != run["database_sha256"]:
                        failure_rows.append(
                            {
                                "model": model,
                                "replication": replication,
                                "case_id": case_id,
                                "stage": None,
                                "failure_type": "database_sha256_mismatch",
                                "detail": f"metadata={expected_db_hash}; actual={run['database_sha256']}",
                            }
                        )
                if run["db_read_error"]:
                    failure_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": None,
                            "failure_type": "database_read_error",
                            "detail": run["db_read_error"],
                        }
                    )

                technical_stop = meta.get("technical_stop")
                if technical_stop:
                    failure_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": None,
                            "failure_type": "runner_technical_stop",
                            "detail": json.dumps(technical_stop, ensure_ascii=False),
                        }
                    )
                if meta.get("run_error"):
                    failure_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": None,
                            "failure_type": "runner_exception",
                            "detail": json.dumps(meta["run_error"], ensure_ascii=False),
                        }
                    )

                stage6 = run["stages"].get("stage6", {}).get("output")
                if isinstance(stage6, dict) and stage6.get("completion") == "complete":
                    rep_complete_stage6 += 1
                if isinstance(stage6, dict):
                    rep_m0_m1_conditions_match[str(stage6.get("m0_m1_conditions_match"))] += 1
                else:
                    rep_m0_m1_conditions_match["missing"] += 1
                stage2 = run["stages"].get("stage2", {}).get("output")
                stage1 = run["stages"].get("stage1", {}).get("output")
                if isinstance(stage1, dict) and isinstance(stage1.get("question_count"), int):
                    rep_stage1_recognized_items += stage1["question_count"]
                    if stage1["question_count"] == 3:
                        rep_stage1_three_item_cases += 1
                has_b_material = "independent_answer" in run["materials"]
                if (
                    isinstance(stage2, dict)
                    and stage2.get("answer_present") is True
                    and has_b_material
                ):
                    rep_b_success += 1

                for stage, variant in STAGES:
                    label = f"{stage}_{variant}" if variant else stage
                    stage_record = run["stages"].get(label)
                    status = stage_record.get("status") if stage_record else "not_created"
                    if stage_record:
                        rep_stage_records += 1
                        if status != "completed":
                            rep_failed_stages += 1
                            failure_rows.append(
                                {
                                    "model": model,
                                    "replication": replication,
                                    "case_id": case_id,
                                    "stage": label,
                                    "failure_type": "stage_not_completed",
                                    "detail": stage_record.get("error"),
                                }
                            )
                    else:
                        failure_rows.append(
                            {
                                "model": model,
                                "replication": replication,
                                "case_id": case_id,
                                "stage": label,
                                "failure_type": "stage_not_created",
                                "detail": None,
                            }
                        )

                    output = stage_record.get("output") if stage_record else None
                    calls = [
                        call
                        for call in run["calls"]
                        if call["stage"] == stage and call["variant"] == variant
                    ]
                    input_tokens = sum_value([call["input_tokens"] for call in calls])
                    output_tokens = sum_value([call["output_tokens"] for call in calls])
                    reasoning = sum_value([call["reasoning_tokens"] for call in calls])
                    actual_cost = sum_value([call["actual_cost_usd"] for call in calls])
                    reserved_cost = sum_value([call["reserved_cost_usd"] for call in calls])
                    api_duration = sum_value([call["duration_ms"] for call in calls])
                    rep_total_calls += len(calls)
                    rep_input_tokens += int(input_tokens)
                    rep_output_tokens += int(output_tokens)
                    rep_reasoning_tokens += int(reasoning)
                    rep_actual_cost += actual_cost
                    rep_reserved_cost += reserved_cost
                    rep_api_duration += int(api_duration)

                    stage_execution_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": stage,
                            "variant": variant,
                            "database_present": run["database_present"],
                            "status": status,
                            "duration_ms": stage_record.get("duration_ms") if stage_record else None,
                            "error": stage_record.get("error") if stage_record else None,
                            "stage6_completion": (
                                output.get("completion")
                                if stage == "stage6" and isinstance(output, dict)
                                else None
                            ),
                            "stage1_question_count": (
                                output.get("question_count")
                                if stage == "stage1" and isinstance(output, dict)
                                else None
                            ),
                            "stage2_answer_present": (
                                output.get("answer_present")
                                if stage == "stage2" and isinstance(output, dict)
                                else None
                            ),
                            "stage_verdict": (
                                output.get("verdict")
                                if stage in {"stage3", "stage4"} and isinstance(output, dict)
                                else None
                            ),
                            "LLM_call_count": len(calls),
                            "validation_event_count": run["validation_events_by_stage"].get(label, 0),
                        }
                    )
                    stage_performance_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": stage,
                            "variant": variant,
                            "stage_status": status,
                            "stage_duration_ms": stage_record.get("duration_ms") if stage_record else None,
                            "LLM_call_count": len(calls),
                            "input_tokens": int(input_tokens),
                            "output_tokens": int(output_tokens),
                            "reasoning_tokens": int(reasoning),
                            "API_duration_ms": int(api_duration),
                            "actual_cost_usd": actual_cost,
                            "reserved_cost_usd": reserved_cost,
                            "call_errors": sum(call["status"] != "completed" for call in calls),
                            "validation_event_count": run["validation_events_by_stage"].get(label, 0),
                        }
                    )

                    if stage in {"stage3", "stage4"} and isinstance(output, dict):
                        for index, finding in enumerate(output.get("findings", []), 1):
                            stage34_rows.append(
                                {
                                    "model": model,
                                    "replication": replication,
                                    "case_id": case_id,
                                    "stage": stage,
                                    "verdict": output.get("verdict"),
                                    "finding_number": index,
                                    "finding_json": json.dumps(finding, ensure_ascii=False),
                                    "expert_review_required": True,
                                }
                            )

                    if stage == "stage5b" and isinstance(output, dict):
                        for item in output.get("subquestions", []):
                            stage5b_rows.append(
                                {
                                    "model": model,
                                    "replication": replication,
                                    "case_id": case_id,
                                    "subquestion": item.get("subquestion_number"),
                                    "B_judgment": item.get("judgment"),
                                    "mathematical_reason": item.get("mathematical_reason"),
                                    "expert_review_required": True,
                                }
                            )

                    for call in calls:
                        if call["status"] != "completed":
                            failure_rows.append(
                                {
                                    "model": model,
                                    "replication": replication,
                                    "case_id": case_id,
                                    "stage": label,
                                    "failure_type": "LLM_call_not_completed",
                                    "detail": call.get("error") or call.get("status"),
                                }
                            )

                for key in ("stage3", "stage4"):
                    stage_record = run["stages"].get(key)
                    output = stage_record.get("output") if stage_record else None
                    if isinstance(output, dict) and output.get("verdict") not in {"pass", "issue", "uncertain"}:
                        failure_rows.append(
                            {
                                "model": model,
                                "replication": replication,
                                "case_id": case_id,
                                "stage": key,
                                "failure_type": "stage_verdict_missing_or_unrecognized",
                                "detail": str(output.get("verdict")),
                            }
                        )
                for event in run["validation_events"]:
                    if event.get("status") != "accepted":
                        failure_rows.append(
                            {
                                "model": model,
                                "replication": replication,
                                "case_id": case_id,
                                "stage": (
                                    f"{event['stage']}_{event['variant']}"
                                    if event.get("variant")
                                    else event.get("stage")
                                ),
                                "failure_type": "output_validation_not_accepted",
                                "detail": f"{event.get('code')}: {event.get('message')}",
                            }
                        )
                if not (
                    isinstance(stage6, dict)
                    and stage6.get("completion") == "complete"
                ):
                    failure_rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "case_id": case_id,
                            "stage": "stage6",
                            "failure_type": "stage6_not_complete",
                            "detail": stage6.get("completion") if isinstance(stage6, dict) else None,
                        }
                    )

            replication_rows.append(
                {
                    "model": model,
                    "replication": replication,
                    "case_runs_planned": len(CASE_ORDER),
                    "databases_present": sum(run["database_present"] for run in rep_runs),
                    "run_metadata_present": sum(run["metadata_present"] for run in rep_runs),
                    "stage_records": rep_stage_records,
                    "stages_not_completed": rep_failed_stages,
                    "stage1_recognized_question_items": rep_stage1_recognized_items,
                    "stage1_three_question_cases": rep_stage1_three_item_cases,
                    "stage6_complete_cases": rep_complete_stage6,
                    "stage2_B_generation_successes": rep_b_success,
                    "M0_M1_conditions_match_counts": json.dumps(
                        rep_m0_m1_conditions_match, ensure_ascii=False, sort_keys=True
                    ),
                    "LLM_calls": rep_total_calls,
                    "input_tokens": rep_input_tokens,
                    "output_tokens": rep_output_tokens,
                    "reasoning_tokens": rep_reasoning_tokens,
                    "API_duration_ms": rep_api_duration,
                    "case_elapsed_seconds_sum": round(rep_elapsed, 3),
                    "output_validation_events": rep_validation_events,
                    "actual_cost_usd": rep_actual_cost,
                    "reserved_cost_usd": rep_reserved_cost,
                    "audit_report_present": bool(audit),
                    "audit_cases_present": audit.get("cases_present", 0),
                    "audit_critical_issue_count": len(audit.get("critical_issues", [])),
                    "audit_product_source_unchanged": audit.get("product_source_unchanged"),
                }
            )

    audit_rows: list[dict[str, Any]] = []
    for (model, replication), audit in audits.items():
        if not audit:
            audit_rows.append(
                {
                    "model": model,
                    "replication": replication,
                    "audit_present": False,
                    "cases_present": 0,
                    "stage_records": 0,
                    "LLM_requests": 0,
                    "product_source_unchanged": None,
                    "critical_issues": "audit_report_missing",
                }
            )
            failure_rows.append(
                {
                    "model": model,
                    "replication": replication,
                    "case_id": None,
                    "stage": None,
                    "failure_type": "replication_audit_missing",
                    "detail": None,
                }
            )
            continue
        critical_issues = audit.get("critical_issues", [])
        audit_rows.append(
            {
                "model": model,
                "replication": replication,
                "audit_present": True,
                "cases_present": audit.get("cases_present"),
                "stage_records": audit.get("stage_records"),
                "LLM_requests": audit.get("llm_requests"),
                "product_source_unchanged": audit.get("product_source_unchanged"),
                "critical_issues": json.dumps(critical_issues, ensure_ascii=False),
            }
        )
        for issue in critical_issues:
            failure_rows.append(
                {
                    "model": model,
                    "replication": replication,
                    "case_id": None,
                    "stage": None,
                    "failure_type": "replication_audit_critical_issue",
                    "detail": str(issue),
                }
            )

    stage_distribution_rows: list[dict[str, Any]] = []
    for model in MODELS:
        model_stage_rows = [row for row in stage_execution_rows if row["model"] == model]
        for stage, variant in STAGES:
            label = f"{stage}_{variant}" if variant else stage
            selected = [
                row
                for row in model_stage_rows
                if row["stage"] == stage and row["variant"] == variant
            ]
            categories: Counter[str] = Counter()
            for row in selected:
                categories[f"execution_status:{row['status']}"] += 1
                if stage == "stage1":
                    count = row["stage1_question_count"]
                    categories[f"question_count:{count if count is not None else 'missing'}"] += 1
                if stage == "stage2":
                    answer_present = row["stage2_answer_present"]
                    categories[
                        f"answer_present:{answer_present if answer_present is not None else 'missing'}"
                    ] += 1
                if stage in {"stage3", "stage4"}:
                    verdict = row["stage_verdict"] or "missing"
                    categories[f"verdict:{verdict}"] += 1
                if stage == "stage6":
                    completion = row["stage6_completion"] or "missing"
                    categories[f"completion:{completion}"] += 1
            if stage == "stage2":
                for replication in range(1, max_replication + 1):
                    for case_id in CASE_ORDER:
                        run = runs[(model, replication, case_id)]
                        output = run["stages"].get("stage2", {}).get("output")
                        success = (
                            isinstance(output, dict)
                            and output.get("answer_present") is True
                            and "independent_answer" in run["materials"]
                        )
                        categories[f"B_generation:{'success' if success else 'missing_or_failed'}"] += 1
            if stage == "stage5b":
                stage5b_subset = [
                    row for row in stage5b_rows
                    if row["model"] == model
                ]
                for row in stage5b_subset:
                    categories[f"B_judgment:{row['B_judgment'] or 'missing'}"] += 1
            for category, count in sorted(categories.items()):
                stage_distribution_rows.append(
                    {
                        "model": model,
                        "stage": stage,
                        "variant": variant,
                        "stage_label": label,
                        "category": category,
                        "count": count,
                        "planned_case_runs": max_replication * len(CASE_ORDER),
                    }
                )

    summary = {
        "experiment_id": EXP.name,
        "repetitions_included": max_replication,
        "rep1_reused_from": "EXAMCHECKER-v2.0.3-Mutation-Pilot-20261201",
        "models": MODELS,
        "cases": CASE_ORDER,
        "expected_case_runs": max_replication * len(MODELS) * len(CASE_ORDER),
        "stage5a_expected_question_judgments": (
            max_replication * len(MODELS) * len(CASE_ORDER) * 3 * len(VARIANTS)
        ),
        "stage5a_expected_answer_judgments": (
            max_replication * len(MODELS) * len(CASE_ORDER) * 3 * len(VARIANTS)
        ),
        "metric_label_source": "Mutation design expectation; not expert-confirmed truth.",
        "metric_definitions": {
            "positive_Q": "invalid",
            "positive_A": "incorrect",
            "TPR_FPR": "Calculated over definite valid/invalid or correct/incorrect judgments only; uncertain and missing excluded.",
            "UCJR": "Design-expectation matches divided by all planned judgments, including uncertain and missing in the denominator.",
            "consistency": "Pairwise agreement among observed repetition judgments for the same model/case/subquestion/variant/field; uncertain is a category, missing is excluded from pairwise denominator.",
            "M0_M1": "Correct/incorrect categories refer to agreement with the Mutation design expectation, not expert-confirmed truth.",
        },
        "stage5a_metrics": metric_rows,
        "stage5a_repetition_consistency": stability_rows,
        "M0_M1_transition_summary": transition_rows,
        "replication_summary": replication_rows,
        "failure_count": len(failure_rows),
        "audit_reports_present": sum(bool(audit) for audit in audits.values()),
        "audit_critical_issue_count": sum(
            len(audit.get("critical_issues", []))
            for audit in audits.values()
            if audit
        ),
        "database_integrity_failures": sum(
            row["failure_type"] in {"sqlite_integrity_check", "sqlite_foreign_key_check", "database_sha256_mismatch", "database_read_error"}
            for row in failure_rows
        ),
        "output_directory": str(output_dir),
    }

    write_csv(output_dir / "stage5a_subquestion_decisions.csv", decisions)
    write_csv(output_dir / "stage5a_metrics.csv", metric_rows)
    write_csv(output_dir / "stage5a_repetition_consistency_by_item.csv", stability_units)
    write_csv(output_dir / "stage5a_repetition_consistency_summary.csv", stability_rows)
    write_csv(output_dir / "m0_m1_subquestion_transitions.csv", transition_details)
    write_csv(output_dir / "m0_m1_comparison_summary.csv", transition_rows)
    write_csv(output_dir / "stage_execution.csv", stage_execution_rows)
    write_csv(output_dir / "stage_performance.csv", stage_performance_rows)
    write_csv(output_dir / "stage_distribution.csv", stage_distribution_rows)
    write_csv(output_dir / "replication_summary.csv", replication_rows)
    write_csv(output_dir / "audit_summary.csv", audit_rows)
    write_csv(output_dir / "failure_analysis.csv", failure_rows)
    write_csv(output_dir / "stage5b_B_judgments.csv", stage5b_rows)
    write_csv(output_dir / "stage3_4_findings.csv", stage34_rows)
    write_csv(output_dir / "summary.csv", metric_rows)
    write_csv(output_dir / "audit_failure_analysis.csv", failure_rows)
    summary_path = output_dir / "statistics.json"
    with summary_path.open("x", encoding="utf-8") as file:
        json.dump(summary, file, ensure_ascii=False, indent=2)
        file.write("\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-replication", type=int, choices=range(1, 11), default=10)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=EXP / "results" / "analysis",
    )
    args = parser.parse_args()
    summary = summarize(args.max_replication, args.output_dir.resolve())
    print(
        json.dumps(
            {
                "output_directory": summary["output_directory"],
                "repetitions_included": summary["repetitions_included"],
                "expected_case_runs": summary["expected_case_runs"],
                "failure_count": summary["failure_count"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
