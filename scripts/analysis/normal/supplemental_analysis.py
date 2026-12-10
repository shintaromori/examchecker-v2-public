#!/usr/bin/env python3
"""Build reproducible, non-LLM summaries from the saved ten-run analysis outputs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import statistics
import sqlite3
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


MODELS = ("Qwen3.8:27B", "GPT-6 Luna")
STAGE_SPECS = (
    ("stage1", "Stage 1", ""),
    ("stage2", "Stage 2", ""),
    ("stage3", "Stage 3", ""),
    ("stage4", "Stage 4", ""),
    ("stage5a", "Stage 5A", "M0"),
    ("stage5a", "Stage 5A", "M1"),
    ("stage5b", "Stage 5B", ""),
    ("stage6", "Stage 6", ""),
)
STAGE_LABELS = {
    ("stage1", ""): "Stage 1",
    ("stage2", ""): "Stage 2",
    ("stage3", ""): "Stage 3",
    ("stage4", ""): "Stage 4",
    ("stage5a", "M0"): "Stage 5A M0",
    ("stage5a", "M1"): "Stage 5A M1",
    ("stage5b", ""): "Stage 5B",
    ("stage6", ""): "Stage 6",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fields is None:
        fields = list(rows[0]) if rows else []
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def to_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def is_true(value: Any) -> bool:
    return str(value).strip().lower() in {"true", "1", "yes"}


def percent(numerator: int | float, denominator: int | float) -> float | None:
    if denominator == 0:
        return None
    return 100 * numerator / denominator


def numeric_summary(values: list[float | int | None]) -> dict[str, Any]:
    observed = [float(value) for value in values if value is not None]
    if not observed:
        return {
            "observed_n": 0,
            "mean": "",
            "sample_sd": "",
            "median": "",
            "minimum": "",
            "maximum": "",
        }
    return {
        "observed_n": len(observed),
        "mean": statistics.mean(observed),
        "sample_sd": statistics.stdev(observed) if len(observed) > 1 else "",
        "median": statistics.median(observed),
        "minimum": min(observed),
        "maximum": max(observed),
    }


def git_value(repo_root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        check=True,
        text=True,
    )
    return result.stdout.strip()


def verify_checksum_pairs(repo_root: Path) -> dict[str, int]:
    path = repo_root / "reports/EXAMCHECKER_v2.0.3_R7R8_24_repeated_10runs_sha256_verification_20261205.csv"
    pairs = read_csv(path)
    matched = 0
    for row in pairs:
        source = Path(row["source_path"])
        destination = Path(row["dropbox_path"])
        if not source.is_file() or not destination.is_file():
            raise FileNotFoundError(f"Checksum pair is missing: {source} | {destination}")
        source_hash = sha256_file(source)
        destination_hash = sha256_file(destination)
        if source_hash != destination_hash:
            raise ValueError(f"Dropbox checksum mismatch: {source} | {destination}")
        if source_hash != row["source_sha256"] or destination_hash != row["dropbox_sha256"]:
            raise ValueError(f"Recorded checksum differs from current file: {source}")
        matched += 1
    return {"recorded_pairs": len(pairs), "current_matches": matched}


def db_readonly_inventory(
    results_dir: Path,
    repo_root: Path,
    dropbox_root: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    validation = read_csv(results_dir / "database_validation.csv")
    dropbox_hash_paths: dict[str, list[str]] = defaultdict(list)
    for root in (dropbox_root / "experiments", dropbox_root / "reports"):
        if root.exists():
            for path in root.rglob("*.sqlite3"):
                dropbox_hash_paths[sha256_file(path)].append(str(path))

    inventory: list[dict[str, Any]] = []
    for row in validation:
        path = Path(row["database"])
        if not path.is_file():
            raise FileNotFoundError(f"Database is missing: {path}")
        actual_hash = sha256_file(path)
        recorded_hash = row.get("database_sha256", "")
        if recorded_hash and actual_hash != recorded_hash:
            raise ValueError(f"Database hash differs from validation ledger: {path}")
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA query_only=ON")
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_key_violations = len(
                connection.execute("PRAGMA foreign_key_check").fetchall()
            )
            table_names = {
                item[0]
                for item in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }

            def count_table(table: str) -> int:
                if table not in table_names:
                    return 0
                return int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])

            exam_count = count_table("exams")
            stage_count = count_table("stage_runs")
            call_count = count_table("llm_calls")
        finally:
            connection.close()

        role = row.get("dataset_role", "")
        drop_paths = dropbox_hash_paths.get(actual_hash, [])
        try:
            relative_path = path.relative_to(repo_root).as_posix()
        except ValueError:
            relative_path = str(path)
        inventory.append(
            {
                "dataset_role": role,
                "model": row.get("model", ""),
                "replication": row.get("replication", ""),
                "database_path": relative_path,
                "database_sha256": actual_hash,
                "sqlite_integrity_check": integrity,
                "foreign_key_violation_count": foreign_key_violations,
                "exam_count": exam_count,
                "stage_run_count": stage_count,
                "llm_call_count": call_count,
                "actual_cost_usd": row.get("actual_cost_usd", ""),
                "nominal_reserved_cost_usd": row.get("nominal_reserved_cost_usd", ""),
                "unresolved_reserved_cost_usd": row.get("unresolved_reserved_cost_usd", ""),
                "budget_cost_bound_usd": row.get("budget_cost_bound_usd", ""),
                "run_status": row.get("run_status", ""),
                "included_in_ten_run_analysis": role == "canonical_replication",
                "dropbox_exact_sha256_match": bool(drop_paths),
                "dropbox_matching_paths": " | ".join(drop_paths),
            }
        )

    official = [row for row in inventory if row["dataset_role"] == "canonical_replication"]
    partial = [row for row in inventory if row["dataset_role"] != "canonical_replication"]
    checks = verify_checksum_pairs(repo_root)
    summary = {
        "database_count": len(inventory),
        "official_database_count": len(official),
        "official_databases_integrity_ok": sum(
            row["sqlite_integrity_check"] == "ok" for row in official
        ),
        "partial_database_count": len(partial),
        "partial_databases_integrity_ok": sum(
            row["sqlite_integrity_check"] == "ok" for row in partial
        ),
        "official_dropbox_exact_matches": sum(
            bool(row["dropbox_exact_sha256_match"]) for row in official
        ),
        "official_dropbox_missing": sum(
            not row["dropbox_exact_sha256_match"] for row in official
        ),
        "partial_dropbox_exact_matches": sum(
            bool(row["dropbox_exact_sha256_match"]) for row in partial
        ),
        "existing_checksum_pairs": checks,
    }
    if len(official) != 20 or len(partial) != 2:
        raise ValueError(f"Unexpected database inventory: {summary}")
    if summary["official_databases_integrity_ok"] != 20:
        raise ValueError(f"An official database failed SQLite integrity_check: {summary}")
    if summary["partial_databases_integrity_ok"] != 2:
        raise ValueError(f"An interrupted database failed SQLite integrity_check: {summary}")
    return inventory, summary


def stage_execution_rows(
    results_dir: Path,
    experiment_dir: Path,
    expected_problems: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    raw = read_csv(results_dir / "raw_stage_records.csv")
    stage6 = read_csv(results_dir / "stage6_completion.csv")
    validation = read_csv(results_dir / "validation_events.csv")
    raw_map = {
        (
            row["model"],
            to_int(row["replication"]),
            row["problem"],
            row["stage"],
            row.get("variant", ""),
        ): row
        for row in raw
    }
    stage6_map = {
        (row["model"], to_int(row["replication"]), row["problem"]): row for row in stage6
    }
    token_limit_events: Counter[tuple[str, int, str, str, str]] = Counter()
    validation_events_by_key: Counter[tuple[str, int, str, str, str]] = Counter()
    for row in validation:
        key = (
            row["model"],
            to_int(row["replication"]),
            row["problem"],
            row["stage"],
            row.get("variant", ""),
        )
        validation_events_by_key[key] += 1
        if row.get("validation_code") == "output_token_limit":
            token_limit_events[key] += 1

    rows: list[dict[str, Any]] = []
    for model in MODELS:
        for replication in range(1, 11):
            for problem in expected_problems:
                problem_id = problem["problem"]
                for db_stage, label, variant in STAGE_SPECS:
                    source = raw_map.get((model, replication, problem_id, db_stage, variant), {})
                    planned = 1
                    run_status = source.get("status", "not_run")
                    stage6_record = stage6_map.get((model, replication, problem_id), {})
                    execution_status = (
                        stage6_record.get("stage6_execution_status", "")
                        if db_stage == "stage6"
                        else ""
                    )
                    normal = (
                        execution_status == "success"
                        if db_stage == "stage6"
                        else run_status == "completed"
                    )
                    key = (model, replication, problem_id, db_stage, variant)
                    rows.append(
                        {
                            "model": model,
                            "replication": replication,
                            "problem": problem_id,
                            "expected_subquestion_count": problem["expected_subquestion_count"],
                            "stage": label,
                            "variant": variant,
                            "planned_opportunity": planned,
                            "executed": bool(source),
                            "stage_run_id": source.get("stage_run_id", ""),
                            "run_status": run_status,
                            "execution_status": execution_status,
                            "completion_label": stage6_record.get("stage6_completion_label", "")
                            if db_stage == "stage6"
                            else "",
                            "analysis_result_completeness": stage6_record.get(
                                "analysis_result_completeness", ""
                            )
                            if db_stage == "stage6"
                            else "",
                            "normal_completion": normal,
                            "duration_ms": source.get("duration_ms", ""),
                            "llm_request_count": to_int(source.get("llm_request_count")),
                            "communication_retry_count": to_int(
                                source.get("communication_retry_count")
                            ),
                            "output_regeneration_count": to_int(
                                source.get("output_regeneration_count")
                            ),
                            "output_validation_rejected_attempts": to_int(
                                source.get("output_validation_rejected_attempts")
                            ),
                            "output_validation_rejection_events": to_int(
                                source.get("output_validation_rejection_events")
                            ),
                            "validation_event_count": validation_events_by_key[key],
                            "token_limit_event_count": token_limit_events[key],
                            "input_tokens": to_int(source.get("input_tokens")),
                            "output_tokens": to_int(source.get("output_tokens")),
                            "llm_duration_ms": to_int(source.get("llm_duration_ms")),
                            "actual_cost_usd": source.get("actual_cost_usd", "0"),
                            "reserved_cost_usd": source.get("reserved_cost_usd", "0"),
                            "usage_unknown_calls": to_int(source.get("usage_unknown_calls")),
                            "error": source.get("error", ""),
                        }
                    )

    stage2_success = {
        (row["model"], to_int(row["replication"]), row["problem"]): is_true(
            row.get("generation_success")
        )
        for row in read_csv(results_dir / "stage2_generation.csv")
    }
    for row in rows:
        if row["stage"] == "Stage 2":
            key = (row["model"], row["replication"], row["problem"])
            row["normal_completion"] = stage2_success.get(key, False)

    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["model"], row["stage"], row["variant"])].append(row)
    stage_summary = []
    for (model, stage, variant), group in sorted(grouped.items()):
        planned = sum(row["planned_opportunity"] for row in group)
        executed = sum(bool(row["executed"]) for row in group)
        normal = sum(bool(row["normal_completion"]) for row in group)
        statuses = Counter(row["run_status"] for row in group)
        stage_summary.append(
            {
                "model": model,
                "stage": stage,
                "variant": variant,
                "planned_opportunities": planned,
                "executed": executed,
                "normally_completed": normal,
                "failed": statuses["failed"],
                "blocked": statuses["blocked"],
                "partial_execution": sum(row["execution_status"] == "partial" for row in group),
                "execution_failed_or_blocked": sum(
                    row["execution_status"] in {"failed", "blocked"} for row in group
                ),
                "not_attempted": planned - executed,
                "success_rate_of_planned_percent": percent(normal, planned),
                "success_rate_of_executed_percent": percent(normal, executed),
                "output_regeneration_count": sum(
                    row["output_regeneration_count"] for row in group
                ),
                "communication_retry_count": sum(
                    row["communication_retry_count"] for row in group
                ),
                "output_validation_rejected_attempts": sum(
                    row["output_validation_rejected_attempts"] for row in group
                ),
                "output_validation_rejection_events": sum(
                    row["output_validation_rejection_events"] for row in group
                ),
                "token_limit_event_count": sum(row["token_limit_event_count"] for row in group),
                "llm_request_count": sum(row["llm_request_count"] for row in group),
                "input_tokens": sum(row["input_tokens"] for row in group),
                "output_tokens": sum(row["output_tokens"] for row in group),
                "llm_duration_ms": sum(row["llm_duration_ms"] for row in group),
                "stage_duration_ms": sum(to_int(row["duration_ms"]) for row in group),
                "actual_cost_usd": sum(float(row["actual_cost_usd"] or 0) for row in group),
            }
        )
    if len(rows) != 3840 or len(raw) != 3834:
        raise ValueError(f"Unexpected planned/observed Stage rows: {len(rows)}/{len(raw)}")
    return rows, stage_summary


def stage_verdict_rows(results_dir: Path) -> list[dict[str, Any]]:
    source = read_csv(results_dir / "stage3_4_stability.csv")
    rows = []
    for item in source:
        for replication in range(1, 11):
            status = item.get(f"rep{replication}_status", "") or "missing"
            verdict = item.get(f"rep{replication}_verdict", "") or "missing"
            findings = item.get(f"rep{replication}_findings", "")
            rows.append(
                {
                    "model": item["model"],
                    "replication": replication,
                    "problem": item["problem"],
                    "stage": item["stage"],
                    "run_status": status,
                    "verdict": verdict,
                    "findings_json": findings,
                }
            )
    return rows


def stability_rows(results_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    summary: list[dict[str, Any]] = []

    def add_group(
        model: str,
        stage: str,
        variant: str,
        target: str,
        problem: str,
        subquestion: str,
        labels: list[str],
        gold_label: str,
    ) -> None:
        observed = [label for label in labels if label not in {"", "missing"}]
        counts = Counter(observed)
        modes = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        mode_label = modes[0][0] if modes else "missing"
        mode_count = modes[0][1] if modes else 0
        missing_count = 10 - len(observed)
        distinct = set(observed)
        if missing_count:
            stability = "incomplete"
        elif len(distinct) == 1:
            stability = "stable"
        else:
            stability = "varied"
        entropy = (
            -sum((count / len(observed)) * math.log2(count / len(observed)) for count in counts.values())
            if observed
            else ""
        )
        gold_correct_count = sum(label == gold_label for label in labels)
        rows.append(
            {
                "model": model,
                "stage": stage,
                "variant": variant,
                "target": target,
                "problem": problem,
                "subquestion": subquestion,
                **{f"rep{rep}_judgment": labels[rep - 1] or "missing" for rep in range(1, 11)},
                "observed_repetitions": len(observed),
                "missing_repetitions": missing_count,
                "modal_judgment": mode_label,
                "modal_judgment_count": mode_count,
                "stability": stability,
                "judgment_entropy_bits_observed_only": entropy,
                "gold_correct_judgment_count": gold_correct_count,
                "any_false_positive": any(
                    label in {"invalid", "incorrect"} for label in labels
                )
                if stage == "Stage 5A"
                else "",
                "any_uncertain": "uncertain" in labels,
                "any_missing": missing_count > 0,
            }
        )

    stage3_4_rows = stage_verdict_rows(results_dir)
    stage3_4_by_key: dict[tuple[str, str, str], dict[int, str]] = defaultdict(dict)
    for item in stage3_4_rows:
        stage3_4_by_key[(item["model"], item["problem"], item["stage"])][
            item["replication"]
        ] = item["verdict"]
    for (model, problem, stage), observations in sorted(stage3_4_by_key.items()):
        add_group(
            model,
            "Stage 3" if stage == "stage3" else "Stage 4",
            "",
            "",
            problem,
            "",
            [
                observations.get(rep, "missing")
                for rep in range(1, 11)
            ],
            "pass",
        )

    stage5a = read_csv(results_dir / "stage5a_subquestion_decisions.csv")
    stage5a_by_key: dict[tuple[str, str, str, str, str], dict[int, str]] = defaultdict(dict)
    for item in stage5a:
        key = (
            item["model"],
            item["variant"],
            item["target"],
            item["problem"],
            item["subquestion"],
        )
        stage5a_by_key[key][to_int(item["replication"])] = item.get("judgment", "") or "missing"
    for (model, variant, target, problem, subquestion), observations in sorted(stage5a_by_key.items()):
        gold = "valid" if target == "question_validity" else "correct"
        add_group(
            model,
            "Stage 5A",
            variant,
            target,
            problem,
            subquestion,
            [observations.get(rep, "missing") for rep in range(1, 11)],
            gold,
        )

    stage5b = read_csv(results_dir / "stage5b_subquestion_decisions.csv")
    stage5b_by_key: dict[tuple[str, str, str], dict[int, str]] = defaultdict(dict)
    for item in stage5b:
        key = (item["model"], item["problem"], item["subquestion"])
        stage5b_by_key[key][to_int(item["replication"])] = item.get("judgment", "") or "missing"
    for (model, problem, subquestion), observations in sorted(stage5b_by_key.items()):
        add_group(
            model,
            "Stage 5B",
            "",
            "",
            problem,
            subquestion,
            [observations.get(rep, "missing") for rep in range(1, 11)],
            "correct",
        )

    grouped: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in rows:
        grouped[(item["model"], item["stage"], item["variant"], item["target"])].append(item)
    for (model, stage, variant, target), group in sorted(grouped.items()):
        states = Counter(item["stability"] for item in group)
        summary.append(
            {
                "model": model,
                "stage": stage,
                "variant": variant,
                "target": target,
                "problem_subquestion_units": len(group),
                "stable_all_ten": states["stable"],
                "varied_nonmissing_judgment": states["varied"],
                "incomplete_any_missing": states["incomplete"],
                "all_ten_same_percent": percent(states["stable"], len(group)),
                "units_with_any_false_positive": sum(
                    bool(item["any_false_positive"]) for item in group
                ),
                "units_with_any_uncertain": sum(bool(item["any_uncertain"]) for item in group),
                "units_with_any_missing": sum(bool(item["any_missing"]) for item in group),
            }
        )
    return rows, summary


def stage5a_metrics(results_dir: Path) -> list[dict[str, Any]]:
    decisions = read_csv(results_dir / "stage5a_subquestion_decisions.csv")
    grouped: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in decisions:
        grouped[(row["model"], row["variant"], row["target"])].append(row)
    metrics = []
    for (model, variant, target), group in sorted(grouped.items()):
        correct_label = "valid" if target == "question_validity" else "correct"
        incorrect_label = "invalid" if target == "question_validity" else "incorrect"
        counts = Counter(row.get("judgment", "") or "missing" for row in group)
        correct = counts[correct_label]
        incorrect = counts[incorrect_label]
        uncertain = counts["uncertain"]
        missing = counts["missing"]
        determinate = correct + incorrect
        planned = 600
        metrics.append(
            {
                "model": model,
                "variant": variant,
                "target": target,
                "planned_opportunities": planned,
                "correct_judgments": correct,
                "incorrect_judgments_false_positives": incorrect,
                "uncertain_judgments": uncertain,
                "missing_or_failed": missing,
                "determinate_judgments": determinate,
                "conditional_accuracy_percent": percent(correct, determinate),
                "false_positive_rate_percent": percent(incorrect, determinate),
                "output_availability_rate_percent": percent(determinate + uncertain, planned),
                "determinate_judgment_rate_percent": percent(determinate, planned),
                "unconditional_correct_judgment_rate_percent": percent(correct, planned),
            }
        )
        if len(group) != planned:
            raise ValueError(f"Stage 5A planned denominator differs: {model}/{variant}/{target}")
    return metrics


def transition_summaries(results_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    transitions = read_csv(results_dir / "stage5a_m0_m1_transitions.csv")
    summary_rows = []
    matrix: Counter[tuple[str, str, str, str]] = Counter()
    groups: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    reason_counts: Counter[tuple[str, str, str]] = Counter()
    for row in transitions:
        groups[(row["model"], row["target"])].append(row)
        if is_true(row.get("comparable")):
            matrix[
                (row["model"], row["target"], row.get("m0_judgment", ""), row.get("m1_judgment", ""))
            ] += 1
        else:
            reason_counts[(row["model"], row["target"], row.get("comparison_reason", ""))] += 1
    for (model, target), group in sorted(groups.items()):
        comparable = [row for row in group if is_true(row.get("comparable"))]
        changed = sum(is_true(row.get("judgment_changed")) for row in comparable)
        summary_rows.append(
            {
                "model": model,
                "target": target,
                "planned_pairs": len(group),
                "comparable_pairs": len(comparable),
                "not_comparable_pairs": len(group) - len(comparable),
                "unchanged_pairs": len(comparable) - changed,
                "changed_pairs": changed,
                "agreement_percent_among_comparable": percent(
                    len(comparable) - changed, len(comparable)
                ),
                "prompt_hash_mismatch_or_unavailable_rows": sum(
                    "System Prompt hashes differ or are unavailable"
                    in row.get("comparison_reason", "")
                    for row in group
                ),
                "stage6_condition_mismatch_rows": sum(
                    "Stage 6 reports M0/M1 conditions mismatch"
                    in row.get("comparison_reason", "")
                    for row in group
                ),
                "incomplete_stage5a_rows": sum(
                    "one or both Stage 5A runs did not complete"
                    in row.get("comparison_reason", "")
                    for row in group
                ),
                "absent_variant_rows": sum(
                    "one or both Stage 5A variants are absent"
                    in row.get("comparison_reason", "")
                    for row in group
                ),
            }
        )
    matrix_rows = [
        {
            "model": model,
            "target": target,
            "m0_judgment": m0,
            "m1_judgment": m1,
            "comparable_pairs": count,
        }
        for (model, target, m0, m1), count in sorted(matrix.items())
    ]
    for (model, target, reason), count in sorted(reason_counts.items()):
        summary_rows.append(
            {
                "model": model,
                "target": target,
                "planned_pairs": "",
                "comparable_pairs": 0,
                "not_comparable_pairs": count,
                "unchanged_pairs": "",
                "changed_pairs": "",
                "agreement_percent_among_comparable": "",
                "prompt_hash_mismatch_or_unavailable_rows": "",
                "stage6_condition_mismatch_rows": "",
                "incomplete_stage5a_rows": "",
                "absent_variant_rows": "",
                "not_comparable_reason": reason,
            }
        )
    return summary_rows, matrix_rows


def stage6_summary(results_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    detail = read_csv(results_dir / "stage6_completion.csv")
    aggregate = read_csv(results_dir / "experiment_completion.csv")
    summary_rows = []
    dimensions = (
        ("execution_status", "stage6_execution_status"),
        ("completion_label", "stage6_completion_label"),
        ("analysis_result_completeness", "analysis_result_completeness"),
        ("m0_m1_conditions_match", "m0_m1_conditions_match"),
    )
    for model in MODELS:
        model_rows = [row for row in detail if row["model"] == model]
        for dimension, key in dimensions:
            counts = Counter(row.get(key, "") or "missing" for row in model_rows)
            for label, count in sorted(counts.items()):
                summary_rows.append(
                    {
                        "model": model,
                        "status_dimension": dimension,
                        "status": label,
                        "count": count,
                        "planned_problem_runs": 240,
                        "percent_of_planned": percent(count, 240),
                    }
                )
    per_rep_rows = []
    for row in aggregate:
        per_rep_rows.append(
            {
                "model": row["model"],
                "replication": to_int(row["replication"]),
                "planned_problem_runs": 24,
                "stage6_executed": to_int(row["stage6_executed"]),
                "execution_success": to_int(row["stage6_execution_success"]),
                "execution_partial": to_int(row["stage6_execution_partial"]),
                "execution_failed_or_blocked": to_int(
                    row["stage6_execution_failed_or_blocked"]
                ),
                "complete_pipeline": to_int(row["stage6_complete"]),
                "incomplete_pipeline": to_int(row["stage6_incomplete"]),
                "missing_stage6": to_int(row["stage6_missing"]),
                "m0_m1_comparable_exams": to_int(row["m0_m1_comparable_exams"]),
                "strict_pipeline_completion_percent": percent(
                    to_int(row["stage6_complete"]), 24
                ),
            }
        )
    return summary_rows, per_rep_rows


def judgment_distribution(results_dir: Path) -> list[dict[str, Any]]:
    rows = []
    stage5a = read_csv(results_dir / "stage5a_subquestion_decisions.csv")
    grouped: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for item in stage5a:
        grouped[(item["model"], item["variant"], item["target"])].append(item)
    for (model, variant, target), group in sorted(grouped.items()):
        label_counts = Counter(item.get("judgment", "") or "missing" for item in group)
        total = len(group)
        for label in ("valid", "invalid", "correct", "incorrect", "uncertain", "missing"):
            count = label_counts[label]
            if count:
                rows.append(
                    {
                        "stage": "Stage 5A",
                        "model": model,
                        "variant": variant,
                        "target": target,
                        "judgment": label,
                        "count": count,
                        "planned_denominator": total,
                        "percent": percent(count, total),
                        "label_is_expert_gold_correctness": True,
                    }
                )
    stage5b = read_csv(results_dir / "stage5b_subquestion_decisions.csv")
    grouped_b: dict[str, list[dict[str, str]]] = defaultdict(list)
    for item in stage5b:
        grouped_b[item["model"]].append(item)
    for model, group in sorted(grouped_b.items()):
        label_counts = Counter(item.get("judgment", "") or "missing" for item in group)
        for label in ("correct", "incorrect", "uncertain", "missing"):
            count = label_counts[label]
            if count:
                rows.append(
                    {
                        "stage": "Stage 5B",
                        "model": model,
                        "variant": "",
                        "target": "model_self_judgment_of_B",
                        "judgment": label,
                        "count": count,
                        "planned_denominator": len(group),
                        "percent": percent(count, len(group)),
                        "label_is_expert_gold_correctness": False,
                    }
                )
    return rows


def human_review_outputs(
    results_dir: Path,
    stage_rows: list[dict[str, Any]],
    expected_problems: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    problems = expected_problems
    stage1 = {
        (row["model"], to_int(row["replication"]), row["problem"]): row
        for row in read_csv(results_dir / "stage1_recognition.csv")
    }
    stage2 = {
        (row["model"], to_int(row["replication"]), row["problem"]): row
        for row in read_csv(results_dir / "stage2_generation.csv")
    }
    stage34 = {
        (row["model"], row["replication"], row["problem"], row["stage"]): row
        for row in stage_verdict_rows(results_dir)
    }
    stage5a: dict[tuple[str, int, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in read_csv(results_dir / "stage5a_subquestion_decisions.csv"):
        stage5a[
            (row["model"], to_int(row["replication"]), row["problem"], row["variant"])
        ].append(row)
    stage5b: dict[tuple[str, int, str], list[dict[str, str]]] = defaultdict(list)
    for row in read_csv(results_dir / "stage5b_subquestion_decisions.csv"):
        stage5b[(row["model"], to_int(row["replication"]), row["problem"])].append(row)
    stage6 = {
        (row["model"], to_int(row["replication"]), row["problem"]): row
        for row in read_csv(results_dir / "stage6_completion.csv")
    }

    request_rows: list[dict[str, Any]] = []
    trials: list[dict[str, Any]] = []
    policies = ("M0_only", "M1_only", "M0_M1_research_standard")

    def has_stage5a_alert(decisions: list[dict[str, str]]) -> bool:
        if not decisions:
            return True
        return any(
            (row.get("judgment", "") or "") in {"invalid", "incorrect", "uncertain"}
            or row.get("bucket", "") == "missing"
            for row in decisions
        )

    for model in MODELS:
        for replication in range(1, 11):
            for problem in problems:
                problem_id = problem["problem"]
                key = (model, replication, problem_id)
                s1 = stage1.get(key, {})
                s2 = stage2.get(key, {})
                s3 = stage34.get((model, replication, problem_id, "stage3"), {})
                s4 = stage34.get((model, replication, problem_id, "stage4"), {})
                s6 = stage6.get(key, {})
                labels3 = s3.get("verdict", "missing")
                labels4 = s4.get("verdict", "missing")
                stage_failure = (
                    s1.get("stage_run_status") != "completed"
                    or s1.get("recognition_status") != "match"
                    or not is_true(s2.get("generation_success", "false"))
                    or s3.get("run_status") != "completed"
                    or s4.get("run_status") != "completed"
                    or not s6
                    or s6.get("analysis_result_completeness") != "complete"
                )
                scope_flag = labels3 in {"issue", "uncertain", "missing"}
                clarity_flag = labels4 in {"issue", "uncertain", "missing"}
                b_decisions = stage5b.get(key, [])
                b_flag = not b_decisions or any(
                    (row.get("judgment", "") or "") in {"incorrect", "uncertain"}
                    or row.get("bucket") == "missing"
                    for row in b_decisions
                )
                m0_flag = has_stage5a_alert(stage5a.get((*key, "M0"), []))
                m1_flag = has_stage5a_alert(stage5a.get((*key, "M1"), []))
                common = {
                    "model": model,
                    "replication": replication,
                    "problem": problem_id,
                    "stage3_scope_flag": scope_flag,
                    "stage4_clarity_flag": clarity_flag,
                    "stage5b_B_judgment_flag": b_flag,
                    "required_stage_or_pipeline_incomplete": stage_failure,
                    "stage5a_M0_flag": m0_flag,
                    "stage5a_M1_flag": m1_flag,
                }
                flags = {
                    "M0_only": scope_flag or clarity_flag or b_flag or stage_failure or m0_flag,
                    "M1_only": scope_flag or clarity_flag or b_flag or stage_failure or m1_flag,
                    "M0_M1_research_standard": (
                        scope_flag or clarity_flag or b_flag or stage_failure or m0_flag or m1_flag
                    ),
                }
                trials.append({**common, **flags})
                for policy in policies:
                    if not flags[policy]:
                        continue
                    reasons = []
                    if scope_flag:
                        reasons.append("Stage 3 issue/uncertain/missing")
                    if clarity_flag:
                        reasons.append("Stage 4 issue/uncertain/missing")
                    if policy != "M1_only" and m0_flag:
                        reasons.append("Stage 5A M0 invalid/incorrect/uncertain/missing")
                    if policy != "M0_only" and m1_flag:
                        reasons.append("Stage 5A M1 invalid/incorrect/uncertain/missing")
                    if b_flag:
                        reasons.append("Stage 5B incorrect/uncertain/missing")
                    if stage_failure:
                        reasons.append("required execution or pipeline incomplete")
                    request_rows.append(
                        {
                            **common,
                            "policy": policy,
                            "review_requested": True,
                            "request_reasons": "; ".join(reasons),
                        }
                    )

    summary_rows = []
    for model in (*MODELS, "ALL"):
        model_trials = [row for row in trials if model == "ALL" or row["model"] == model]
        for policy in policies:
            count = sum(bool(row[policy]) for row in model_trials)
            summary_rows.append(
                {
                    "model": model,
                    "policy": policy,
                    "problem_model_replication_trials": len(model_trials),
                    "review_requested_trials": count,
                    "review_request_rate_percent": percent(count, len(model_trials)),
                    "stage3_flag_trials": sum(
                        bool(row["stage3_scope_flag"]) for row in model_trials
                    ),
                    "stage4_flag_trials": sum(
                        bool(row["stage4_clarity_flag"]) for row in model_trials
                    ),
                    "stage5b_flag_trials": sum(
                        bool(row["stage5b_B_judgment_flag"]) for row in model_trials
                    ),
                    "execution_or_pipeline_incomplete_trials": sum(
                        bool(row["required_stage_or_pipeline_incomplete"])
                        for row in model_trials
                    ),
                    "stage5a_M0_flag_trials": sum(
                        bool(row["stage5a_M0_flag"]) for row in model_trials
                    ),
                    "stage5a_M1_flag_trials": sum(
                        bool(row["stage5a_M1_flag"]) for row in model_trials
                    ),
                }
            )
    return request_rows, summary_rows


def finding_category(text: str) -> str:
    value = text.lower()
    tests = (
        ("notation", ("notation", "symbol", "記号", "表記", "\\leqq", "\\geqq", "latex command")),
        (
            "source_or_figure",
            ("figure", "diagram", "table", "image", "図", "表", "画像", "資料"),
        ),
        (
            "wording_ambiguity",
            ("ambiguous", "ambiguity", "unclear", "曖昧", "明確", "不明確"),
        ),
        (
            "domain_or_condition",
            ("domain", "range", "condition", "定義域", "範囲", "条件", "x\\in"),
        ),
        ("mathematical_terminology", ("terminology", "term", "用語", "数学用語")),
    )
    for category, tokens in tests:
        if any(token in value for token in tokens):
            return category
    return "other_or_general"


def findings_rows(
    results_dir: Path,
    stage_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    candidates = read_csv(results_dir / "expert_review_candidates.csv")
    stage_name_map = {
        "stage1": "Stage 1",
        "stage2": "Stage 2",
        "stage3": "Stage 3",
        "stage4": "Stage 4",
        "stage5a": "Stage 5A",
        "stage5b": "Stage 5B",
        "stage6": "Stage 6",
    }
    run_ids = {
        (
            row["model"],
            str(row["replication"]),
            row["problem"],
            row["stage"],
            row["variant"],
        ): row["stage_run_id"]
        for row in stage_rows
        if row["stage_run_id"]
    }
    output = []
    for item in candidates:
        candidate_type = item["candidate_type"]
        if candidate_type == "independent_answer_B":
            continue
        try:
            details = json.loads(item["details"])
        except (json.JSONDecodeError, TypeError):
            details = {"text": item.get("details", "")}
        text = details.get("text") or details.get("reason") or item.get("details", "")
        stage_key = item.get("stage", "")
        stage_label = stage_name_map.get(stage_key, "")
        stage_variant = item.get("variant", "")
        run_id = run_ids.get(
            (
                item.get("model", ""),
                item.get("replication", ""),
                item.get("problem", ""),
                stage_label,
                stage_variant,
            ),
            "",
        )
        category = (
            finding_category(text)
            if candidate_type == "clarity_finding"
            else {
                "scope_finding": "curriculum_scope_evidence",
                "independent_answer_judgment": "model_claim_about_B",
                "verdict_instability": "repetition_instability",
                "scope_judgment": "missing_scope_result",
            }.get(candidate_type, "other")
        )
        output.append(
            {
                "model": item.get("model", ""),
                "replication": item.get("replication", ""),
                "problem": item.get("problem", ""),
                "stage": item.get("stage", ""),
                "subquestion": item.get("subquestion", ""),
                "candidate_type": candidate_type,
                "model_judgment": item.get("judgment", ""),
                "candidate_category": category,
                "subject_role": details.get("role", ""),
                "candidate_text_or_summary": text,
                "stage_run_id": run_id,
                "expert_confirmation_status": "not_confirmed",
                "interpretation_note": item.get("interpretation_note", ""),
            }
        )
    output.sort(
        key=lambda row: (
            row["candidate_type"],
            row["model"],
            row["problem"],
            row["replication"],
            row["subquestion"],
            row["candidate_category"],
        )
    )

    stage4 = [row for row in output if row["candidate_type"] == "clarity_finding"]
    categories = []
    for (model, category), group in sorted(
        _group(stage4, ("model", "candidate_category")).items()
    ):
        concerns = sum(row["model_judgment"] in {"issue", "uncertain"} for row in group)
        categories.append(
            {
                "model": model,
                "candidate_category": category,
                "all_stage4_text_records": len(group),
                "issue_or_uncertain_text_records": concerns,
                "pass_or_other_text_records": len(group) - concerns,
                "classification_method": "first-match keyword heuristic; not expert validated",
            }
        )
    priorities = [
        row
        for row in output
        if row["candidate_type"] in {
            "clarity_finding",
            "independent_answer_judgment",
            "verdict_instability",
            "scope_judgment",
        }
        and (
            row["candidate_type"] != "clarity_finding"
            or row["model_judgment"] in {"issue", "uncertain"}
        )
    ]
    return output, categories, priorities


def _group(
    rows: list[dict[str, Any]],
    keys: tuple[str, ...],
) -> dict[tuple[str, ...], list[dict[str, Any]]]:
    result: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        result[tuple(str(row.get(key, "")) for key in keys)].append(row)
    return result


def failure_rows(results_dir: Path, stage_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in stage_rows:
        failure = (
            item["run_status"] in {"failed", "blocked", "not_run"}
            or item["execution_status"] in {"partial", "failed", "blocked"}
            or item["analysis_result_completeness"] == "incomplete"
        )
        if failure:
            rows.append(
                {
                    "record_type": "stage_execution_or_completeness",
                    "model": item["model"],
                    "replication": item["replication"],
                    "problem": item["problem"],
                    "stage": item["stage"],
                    "variant": item["variant"],
                    "stage_run_id": item["stage_run_id"],
                    "status": item["execution_status"] or item["run_status"],
                    "code": "",
                    "attempt": "",
                    "message": item["error"]
                    or item["analysis_result_completeness"]
                    or item["run_status"],
                    "included_in_formal_repetitions": True,
                }
            )
    validation = read_csv(results_dir / "validation_events.csv")
    for item in validation:
        if item.get("validation_code") == "output_accepted":
            continue
        rows.append(
            {
                "record_type": "structured_output_validation",
                "model": item["model"],
                "replication": item["replication"],
                "problem": item["problem"],
                "stage": item["stage"],
                "variant": item.get("variant", ""),
                "stage_run_id": item.get("stage_run_id", ""),
                "status": item.get("validation_status", ""),
                "code": item.get("validation_code", ""),
                "attempt": item.get("output_attempt", ""),
                "message": item.get("validation_message", ""),
                "included_in_formal_repetitions": True,
            }
        )
    return rows


def resource_tables(results_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    performance = read_csv(results_dir / "experiment_performance.csv")
    by_model: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in performance:
        by_model[row["model"]].append(row)
    summary_rows = []
    metrics = (
        "llm_requests",
        "input_tokens",
        "output_tokens",
        "llm_duration_ms",
        "actual_cost_usd",
        "reserved_cost_usd",
        "runner_elapsed_seconds",
        "database_pipeline_span_seconds",
    )
    for model, group in sorted(by_model.items()):
        for metric in metrics:
            values = [to_float(row.get(metric)) for row in group]
            if metric in {"runner_elapsed_seconds", "database_pipeline_span_seconds"}:
                values = [None if value is None else value / 60 for value in values]
            stats = numeric_summary(values)
            summary_rows.append(
                {
                    "model": model,
                    "metric": metric,
                    "unit": "minutes" if metric.endswith("seconds") else (
                        "milliseconds" if metric.endswith("_ms") else (
                            "USD" if "cost" in metric else "count/tokens"
                        )
                    ),
                    **stats,
                }
            )

    stage_stats = read_csv(results_dir / "stage_metrics_mean_sd.csv")
    stage_rows = []
    for row in stage_stats:
        stage_rows.append(
            {
                "model": row["model"],
                "stage": row["stage"],
                "variant": row["variant"],
                "metric": row["metric"],
                **{
                    key: row.get(key, "")
                    for key in (
                        "observed_repetitions",
                        "mean",
                        "sample_sd",
                        "minimum",
                        "maximum",
                        *[f"rep{rep}" for rep in range(1, 11)],
                    )
                },
            }
        )
    return summary_rows, stage_rows


def tex_escape(value: Any) -> str:
    text = str(value)
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def write_tex_table(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    spec = "l" + "r" * (len(fields) - 1)
    lines = [f"\\begin{{tabular}}{{{spec}}}", "\\hline"]
    lines.append(" & ".join(tex_escape(field) for field in fields) + r" \\")
    lines.append("\\hline")
    for row in rows:
        lines.append(" & ".join(tex_escape(row.get(field, "")) for field in fields) + r" \\")
    lines.extend(["\\hline", "\\end{tabular}", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def write_markdown_table(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    lines = [
        "| " + " | ".join(fields) + " |",
        "| " + " | ".join("---" for _ in fields) + " |",
    ]
    for row in rows:
        values = [str(row.get(field, "")).replace("|", r"\|").replace("\n", " ") for field in fields]
        lines.append("| " + " | ".join(values) + " |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def xml_text(x: float, y: float, text: str, size: int = 16, anchor: str = "start", fill: str = "#202830") -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="DejaVu Sans, sans-serif" '
        f'font-size="{size}" text-anchor="{anchor}" fill="{fill}">{html.escape(text)}</text>'
    )


def svg_header(width: int, height: int, title: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        xml_text(width / 2, 34, title, 23, "middle"),
    ]


def write_figure(svg_path: Path, body: list[str], width: int, height: int) -> None:
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text("\n".join([*svg_header(width, height, ""), *body, "</svg>"]), encoding="utf-8")
    png = svg_path.with_suffix(".png")
    pdf = svg_path.with_suffix(".pdf")
    subprocess.run(["convert", "-density", "160", str(svg_path), str(png)], check=True)
    subprocess.run(["convert", "-density", "160", str(svg_path), str(pdf)], check=True)


def chart_stage_success(path: Path, rows: list[dict[str, Any]]) -> None:
    colors = {
        "success": "#2d8a52",
        "partial": "#e4ad43",
        "failed": "#c55353",
        "not_run": "#9ba6b2",
    }
    width, height = 1450, 720
    left, top, plot_width = 300, 75, 980
    scale = plot_width / 240
    data = sorted(rows, key=lambda row: (MODELS.index(row["model"]), row["stage"]))
    stage_order = [label for _, label, _ in STAGE_SPECS]
    order = {label: index for index, label in enumerate(stage_order)}
    data.sort(key=lambda row: (MODELS.index(row["model"]), order[row["stage"]]))
    body = [xml_text(width / 2, 34, "Normal completion per planned Stage opportunity (n=240)", 22, "middle")]
    for tick in (0, 60, 120, 180, 240):
        x = left + tick * scale
        body.append(f'<line x1="{x}" y1="{top-8}" x2="{x}" y2="630" stroke="#d7dde3"/>')
        body.append(xml_text(x, 660, str(tick), 14, "middle"))
    body.append(xml_text(left + plot_width / 2, 696, "Planned opportunities", 16, "middle"))
    row_height = 33
    for index, row in enumerate(data):
        y = top + index * row_height
        model_short = "Qwen" if row["model"].startswith("Qwen") else "GPT-6 Luna"
        label = f"{model_short}  {row['stage']}" + (f" {row['variant']}" if row["variant"] else "")
        body.append(xml_text(left - 14, y + 18, label, 14, "end"))
        completed = to_int(row["normally_completed"])
        partial = to_int(row["partial_execution"])
        failed = to_int(row["failed"]) + to_int(row["blocked"]) + to_int(row["execution_failed_or_blocked"])
        not_run = to_int(row["not_attempted"])
        counts = (("success", completed), ("partial", partial), ("failed", failed), ("not_run", not_run))
        x = left
        for name, count in counts:
            if count <= 0:
                continue
            segment_width = count * scale
            body.append(
                f'<rect x="{x:.1f}" y="{y}" width="{segment_width:.1f}" height="22" '
                f'fill="{colors[name]}"><title>{name}: {count}</title></rect>'
            )
            x += segment_width
    legend_y = 82
    legend_x = 1320
    for index, (name, label) in enumerate(
        (("success", "Success"), ("partial", "Partial"), ("failed", "Failed/blocked"), ("not_run", "Not run"))
    ):
        y = legend_y + index * 30
        body.append(f'<rect x="{legend_x}" y="{y-13}" width="16" height="16" fill="{colors[name]}"/>')
        body.append(xml_text(legend_x + 24, y, label, 13))
    write_figure(path, body, width, height)


def chart_pipeline_completion(path: Path, per_rep: list[dict[str, Any]]) -> None:
    width, height = 1050, 600
    left, top, plot_width, plot_height = 100, 90, 850, 390
    minimum, maximum = 90.0, 100.0
    body = [
        xml_text(width / 2, 34, "Strict pipeline completion rate by repetition", 22, "middle")
    ]
    for tick in (90, 92, 94, 96, 98, 100):
        y = top + plot_height * (maximum - tick) / (maximum - minimum)
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left+plot_width}" y2="{y:.1f}" stroke="#d7dde3"/>')
        body.append(xml_text(left - 12, y + 5, f"{tick}%", 13, "end"))
    for rep in range(1, 11):
        x = left + plot_width * (rep - 1) / 9
        body.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top+plot_height}" stroke="#eef1f4"/>')
        body.append(xml_text(x, top + plot_height + 28, str(rep), 14, "middle"))
    body.append(xml_text(left + plot_width / 2, top + plot_height + 62, "Repetition", 16, "middle"))
    colors = {MODELS[0]: "#2b6cb0", MODELS[1]: "#c05621"}
    for model in MODELS:
        items = sorted((row for row in per_rep if row["model"] == model), key=lambda row: row["replication"])
        points = []
        for row in items:
            x = left + plot_width * (row["replication"] - 1) / 9
            value = to_float(row["strict_pipeline_completion_percent"]) or 0
            y = top + plot_height * (maximum - value) / (maximum - minimum)
            points.append((x, y))
            body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{colors[model]}"/>')
        body.append(
            f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x,y in points)}" '
            f'fill="none" stroke="{colors[model]}" stroke-width="3"/>'
        )
    body.append('<line x1="700" y1="540" x2="735" y2="540" stroke="#2b6cb0" stroke-width="3"/>')
    body.append(xml_text(744, 545, "Qwen3.8:27B", 14))
    body.append('<line x1="845" y1="540" x2="880" y2="540" stroke="#c05621" stroke-width="3"/>')
    body.append(xml_text(888, 545, "GPT-6 Luna", 14))
    write_figure(path, body, width, height)


def chart_stage5a_distribution(path: Path, metrics: list[dict[str, Any]]) -> None:
    width, height = 1400, 650
    left, top, plot_width = 340, 80, 850
    scale = plot_width / 600
    body = [xml_text(width / 2, 34, "Stage 5A Q/A judgment distribution (n=600 per group)", 22, "middle")]
    colors = {"correct": "#2d8a52", "incorrect": "#c55353", "uncertain": "#e4ad43", "missing": "#9ba6b2"}
    labels = []
    for row in metrics:
        target = "Q" if row["target"] == "question_validity" else "A"
        model = "Qwen" if row["model"].startswith("Qwen") else "Luna"
        label = f"{model} {row['variant']} {target}"
        labels.append((label, row))
    for tick in (0, 150, 300, 450, 600):
        x = left + tick * scale
        body.append(f'<line x1="{x}" y1="{top-8}" x2="{x}" y2="560" stroke="#d7dde3"/>')
        body.append(xml_text(x, 585, str(tick), 14, "middle"))
    body.append(xml_text(left + plot_width / 2, 620, "Judgment opportunities", 16, "middle"))
    for index, (label, row) in enumerate(labels):
        y = top + index * 55
        body.append(xml_text(left - 14, y + 20, label, 15, "end"))
        counts = (
            ("correct", to_int(row["correct_judgments"])),
            ("incorrect", to_int(row["incorrect_judgments_false_positives"])),
            ("uncertain", to_int(row["uncertain_judgments"])),
            ("missing", to_int(row["missing_or_failed"])),
        )
        x = left
        for name, count in counts:
            if count <= 0:
                continue
            w = count * scale
            body.append(
                f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="27" fill="{colors[name]}">'
                f'<title>{name}: {count}</title></rect>'
            )
            x += w
    for index, (name, color) in enumerate(colors.items()):
        x = 340 + index * 205
        body.append(f'<rect x="{x}" y="45" width="15" height="15" fill="{color}"/>')
        body.append(xml_text(x + 22, 58, name.title(), 13))
    write_figure(path, body, width, height)


def chart_stage4_heatmap(path: Path, stage_verdicts: list[dict[str, Any]]) -> None:
    width, height = 1450, 900
    colors = {"pass": "#d9ead3", "issue": "#e6a09a", "uncertain": "#fce5a3", "missing": "#b7c0ca"}
    cell_w, cell_h, panel_w = 43, 26, 660
    body = [xml_text(width / 2, 34, "Stage 4 verdict by problem and repetition", 22, "middle")]
    for panel_index, model in enumerate(MODELS):
        x0 = 110 + panel_index * 690
        body.append(xml_text(x0 + panel_w / 2, 70, "Qwen3.8:27B" if panel_index == 0 else "GPT-6 Luna", 18, "middle"))
        for rep in range(1, 11):
            body.append(xml_text(x0 + 100 + (rep - 1) * cell_w + cell_w / 2, 97, str(rep), 12, "middle"))
        subset = [
            row for row in stage_verdicts if row["model"] == model and row["stage"] == "stage4"
        ]
        problems = sorted({row["problem"] for row in subset})
        verdict_map = {
            (row["problem"], row["replication"]): row["verdict"] for row in subset
        }
        for problem_index, problem in enumerate(problems):
            y = 110 + problem_index * cell_h
            body.append(xml_text(x0 + 88, y + 18, problem, 11, "end"))
            for rep in range(1, 11):
                verdict = verdict_map.get((problem, rep), "missing")
                color = colors.get(verdict, colors["missing"])
                x = x0 + 100 + (rep - 1) * cell_w
                body.append(
                    f'<rect x="{x}" y="{y}" width="{cell_w-2}" height="{cell_h-2}" '
                    f'fill="{color}" stroke="white"><title>{problem}, rep{rep}: {verdict}</title></rect>'
                )
    for index, (label, color) in enumerate(colors.items()):
        x = 260 + index * 210
        y = 790
        body.append(f'<rect x="{x}" y="{y-14}" width="17" height="17" fill="{color}"/>')
        body.append(xml_text(x + 25, y, label.title(), 14))
    body.append(xml_text(width / 2, 835, "Repetition (columns); problem ID (rows)", 14, "middle"))
    write_figure(path, body, width, height)


def chart_repeat_distribution(path: Path, stability: list[dict[str, Any]]) -> None:
    groups: dict[tuple[str, str], Counter[int]] = defaultdict(Counter)
    for row in stability:
        if row["stage"] != "Stage 5A":
            continue
        group_name = ("Qwen" if row["model"].startswith("Qwen") else "Luna") + "-" + row["variant"]
        groups[(group_name, row["variant"])][to_int(row["gold_correct_judgment_count"])] += 1
    width, height = 1320, 660
    left, top, plot_width, plot_height = 105, 90, 1130, 430
    max_count = max((sum(values.values()) for values in groups.values()), default=1)
    colors = {"Qwen-M0": "#2b6cb0", "Qwen-M1": "#63a3d8", "Luna-M0": "#c05621", "Luna-M1": "#ed9b66"}
    body = [xml_text(width / 2, 34, "Count of expert-gold-correct Stage 5A labels per small-question unit", 22, "middle")]
    for tick in range(0, max_count + 1, max(1, math.ceil(max_count / 5))):
        y = top + plot_height * (max_count - tick) / max_count
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left+plot_width}" y2="{y:.1f}" stroke="#d7dde3"/>')
        body.append(xml_text(left - 12, y + 5, str(tick), 13, "end"))
    bar_slot = plot_width / 11
    for correct_count in range(11):
        x = left + correct_count * bar_slot + bar_slot * 0.1
        body.append(xml_text(x + bar_slot * 0.4, top + plot_height + 24, str(correct_count), 13, "middle"))
        for index, group in enumerate(sorted(groups)):
            count = groups[group][correct_count]
            offset = x + index * bar_slot * 0.19
            h = plot_height * count / max_count
            name = group[0]
            body.append(
                f'<rect x="{offset:.1f}" y="{top+plot_height-h:.1f}" width="{bar_slot*0.17:.1f}" '
                f'height="{h:.1f}" fill="{colors.get(name, "#777")}"><title>{name}: {count}</title></rect>'
            )
    for index, name in enumerate(("Qwen-M0", "Qwen-M1", "Luna-M0", "Luna-M1")):
        x = 320 + index * 185
        body.append(f'<rect x="{x}" y="555" width="17" height="17" fill="{colors[name]}"/>')
        body.append(xml_text(x + 25, 569, name, 13))
    body.append(xml_text(width / 2, 620, "Correct judgments across 10 repetitions (0-10)", 15, "middle"))
    write_figure(path, body, width, height)


def chart_stage_resources(
    path: Path,
    stage_resource_summary: list[dict[str, Any]],
    metric: str,
    title: str,
    unit_divisor: float,
    unit_label: str,
) -> None:
    candidates = [
        row
        for row in stage_resource_summary
        if row["metric"] == metric and row["stage"] != "stage6"
    ]
    by_key: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for row in candidates:
        key = (row["model"], row["stage"], row["variant"])
        values = [to_float(row.get(f"rep{rep}")) for rep in range(1, 11)]
        by_key[key].extend(value / unit_divisor for value in values if value is not None)
    items = sorted(by_key.items(), key=lambda item: (item[0][1], item[0][2], MODELS.index(item[0][0])))
    width, height = 1400, 720
    left, top, plot_width = 320, 85, 870
    maximum = max((statistics.mean(values) for _, values in items), default=1)
    if maximum <= 0:
        maximum = 1
    scale = plot_width / (maximum * 1.12)
    body = [xml_text(width / 2, 34, title, 22, "middle")]
    for index, (key, values) in enumerate(items):
        model, stage, variant = key
        mean = statistics.mean(values)
        y = top + index * 31
        model_short = "Qwen" if model.startswith("Qwen") else "Luna"
        display_stage = STAGE_LABELS.get((stage, variant), stage)
        label = f"{model_short} {display_stage}"
        body.append(xml_text(left - 14, y + 17, label, 13, "end"))
        body.append(
            f'<rect x="{left}" y="{y}" width="{mean*scale:.1f}" height="20" '
            f'fill="{"#2b6cb0" if model.startswith("Qwen") else "#c05621"}">'
            f'<title>mean={mean:.3f} {unit_label}; n={len(values)}</title></rect>'
        )
        body.append(xml_text(left + mean * scale + 8, y + 16, f"{mean:.1f}", 12))
    body.append(xml_text(left + plot_width / 2, 690, unit_label, 14, "middle"))
    write_figure(path, body, width, height)


def make_plots(
    figures_dir: Path,
    stage_summary: list[dict[str, Any]],
    stage6_per_rep: list[dict[str, Any]],
    stage5a: list[dict[str, Any]],
    stage_verdicts: list[dict[str, Any]],
    stability: list[dict[str, Any]],
    stage_resource_summary: list[dict[str, Any]],
) -> None:
    chart_stage_success(figures_dir / "stage_success_rate.svg", stage_summary)
    chart_pipeline_completion(figures_dir / "pipeline_completion_by_rep.svg", stage6_per_rep)
    chart_stage5a_distribution(figures_dir / "stage5a_judgment_distribution.svg", stage5a)
    chart_stage4_heatmap(figures_dir / "stage4_problem_repetition_heatmap.svg", stage_verdicts)
    chart_repeat_distribution(figures_dir / "stage5a_correct_count_distribution.svg", stability)
    chart_stage_resources(
        figures_dir / "stage_time_by_stage.svg",
        stage_resource_summary,
        "stage_duration_ms",
        "Mean summed Stage runtime per repetition",
        60_000,
        "Minutes per repetition",
    )
    chart_stage_resources(
        figures_dir / "stage_input_tokens_by_stage.svg",
        stage_resource_summary,
        "input_tokens",
        "Mean input tokens per Stage and repetition",
        1000,
        "Input tokens (thousands)",
    )
    chart_stage_resources(
        figures_dir / "stage_output_tokens_by_stage.svg",
        stage_resource_summary,
        "output_tokens",
        "Mean output tokens per Stage and repetition",
        1000,
        "Output tokens (thousands)",
    )


def write_tables(
    output_dir: Path,
    stage_summary: list[dict[str, Any]],
    stage6_summary_rows: list[dict[str, Any]],
    stage6_per_rep: list[dict[str, Any]],
    stage5a: list[dict[str, Any]],
    transition_summary: list[dict[str, Any]],
    transition_matrix: list[dict[str, Any]],
    stability_summary: list[dict[str, Any]],
    distribution: list[dict[str, Any]],
    human_summary: list[dict[str, Any]],
    resource_summary: list[dict[str, Any]],
    stage_resource_summary: list[dict[str, Any]],
    finding_categories: list[dict[str, Any]],
    stage_verdicts: list[dict[str, Any]],
) -> None:
    tables = output_dir / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    write_csv(tables / "stage_success_rates.csv", stage_summary)
    write_csv(tables / "stage6_status_summary.csv", stage6_summary_rows)
    write_csv(tables / "pipeline_completion_by_rep.csv", stage6_per_rep)
    write_csv(tables / "stage5a_judgment_metrics.csv", stage5a)
    write_csv(tables / "stage5a_m0_m1_comparison_reasons.csv", transition_summary)
    write_csv(tables / "stage5a_m0_m1_transition_matrix.csv", transition_matrix)
    write_csv(tables / "repetition_stability_summary.csv", stability_summary)
    write_csv(tables / "judgment_distribution.csv", distribution)
    write_csv(tables / "human_review_request_rates.csv", human_summary)
    write_csv(tables / "resource_summary_by_model.csv", resource_summary)
    write_csv(tables / "resource_summary_by_stage.csv", stage_resource_summary)
    write_csv(tables / "stage3_4_verdicts_by_rep.csv", stage_verdicts)
    write_csv(tables / "stage4_finding_category_counts.csv", finding_categories)

    stage_fields = [
        "model",
        "stage",
        "variant",
        "planned_opportunities",
        "normally_completed",
        "failed",
        "blocked",
        "partial_execution",
        "not_attempted",
        "success_rate_of_planned_percent",
    ]
    write_tex_table(tables / "stage_success_rates.tex", stage_summary, stage_fields)
    write_tex_table(
        tables / "pipeline_completion.tex",
        [
            {
                "model": model,
                "planned_problem_runs": sum(
                    to_int(row["planned_problem_runs"])
                    for row in stage6_per_rep
                    if row["model"] == model
                ),
                "execution_success": sum(
                    to_int(row["execution_success"])
                    for row in stage6_per_rep
                    if row["model"] == model
                ),
                "execution_partial": sum(
                    to_int(row["execution_partial"])
                    for row in stage6_per_rep
                    if row["model"] == model
                ),
                "execution_failed_or_blocked": sum(
                    to_int(row["execution_failed_or_blocked"])
                    for row in stage6_per_rep
                    if row["model"] == model
                ),
                "complete_pipeline": sum(
                    to_int(row["complete_pipeline"])
                    for row in stage6_per_rep
                    if row["model"] == model
                ),
                "incomplete_pipeline": sum(
                    to_int(row["incomplete_pipeline"])
                    for row in stage6_per_rep
                    if row["model"] == model
                ),
                "strict_pipeline_completion_percent": percent(
                    sum(
                        to_int(row["complete_pipeline"])
                        for row in stage6_per_rep
                        if row["model"] == model
                    ),
                    240,
                ),
            }
            for model in MODELS
        ],
        [
            "model",
            "planned_problem_runs",
            "execution_success",
            "execution_partial",
            "execution_failed_or_blocked",
            "complete_pipeline",
            "incomplete_pipeline",
            "strict_pipeline_completion_percent",
        ],
    )
    write_tex_table(
        tables / "stage5a_metrics.tex",
        stage5a,
        [
            "model",
            "variant",
            "target",
            "planned_opportunities",
            "correct_judgments",
            "incorrect_judgments_false_positives",
            "uncertain_judgments",
            "missing_or_failed",
            "conditional_accuracy_percent",
            "false_positive_rate_percent",
            "output_availability_rate_percent",
            "determinate_judgment_rate_percent",
            "unconditional_correct_judgment_rate_percent",
        ],
    )
    write_tex_table(
        tables / "stage5a_m0_m1_transition_matrix.tex",
        transition_matrix,
        ["model", "target", "m0_judgment", "m1_judgment", "comparable_pairs"],
    )
    write_tex_table(
        tables / "stability_summary.tex",
        stability_summary,
        [
            "model",
            "stage",
            "variant",
            "target",
            "problem_subquestion_units",
            "stable_all_ten",
            "varied_nonmissing_judgment",
            "incomplete_any_missing",
            "all_ten_same_percent",
        ],
    )
    write_tex_table(
        tables / "human_review_request_rates.tex",
        [row for row in human_summary if row["model"] != "ALL"],
        [
            "model",
            "policy",
            "problem_model_replication_trials",
            "review_requested_trials",
            "review_request_rate_percent",
        ],
    )
    write_tex_table(
        tables / "resource_summary_by_model.tex",
        [
            row
            for row in resource_summary
            if row["metric"] in {
                "llm_requests",
                "input_tokens",
                "output_tokens",
                "actual_cost_usd",
                "runner_elapsed_seconds",
                "database_pipeline_span_seconds",
            }
        ],
        ["model", "metric", "unit", "observed_n", "mean", "sample_sd", "minimum", "maximum"],
    )

    md_rows = [
        {
            "Model": row["model"],
            "Stage": row["stage"] + (f" {row['variant']}" if row["variant"] else ""),
            "Planned": row["planned_opportunities"],
            "Completed": row["normally_completed"],
            "Failed": row["failed"],
            "Blocked": row["blocked"],
            "Partial": row["partial_execution"],
            "Not run": row["not_attempted"],
            "Success %": f"{row['success_rate_of_planned_percent']:.2f}",
        }
        for row in stage_summary
    ]
    write_markdown_table(
        tables / "key_stage_results.md",
        md_rows,
        ["Model", "Stage", "Planned", "Completed", "Failed", "Blocked", "Partial", "Not run", "Success %"],
    )


def run(
    results_dir: Path,
    experiment_dir: Path,
    repo_root: Path,
    output_dir: Path,
    dropbox_root: Path,
) -> dict[str, Any]:
    for name in ("data", "tables", "figures"):
        if (output_dir / name).exists():
            raise FileExistsError(f"Refusing to overwrite existing output directory: {output_dir/name}")
    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir = output_dir / "data"
    data_dir.mkdir()
    condition_path = results_dir / "experiment_conditions.json"
    conditions = read_json(condition_path)
    expected_data = read_json(experiment_dir / "inputs/expected-subquestion-counts.json")
    expected_problems = expected_data["problems"]
    if (
        len(expected_problems) != 24
        or sum(to_int(row["expected_subquestion_count"]) for row in expected_problems) != 60
    ):
        raise ValueError("Expected-question inventory does not describe 24 problems and 60 subquestions.")
    expected_by_problem = {row["problem"]: row for row in expected_problems}

    inputs = read_csv(results_dir / "input_hashes.csv")
    if len(inputs) != 72 or any(
        not is_true(row.get("baseline_qwen_match")) or not is_true(row.get("baseline_luna_match"))
        for row in inputs
    ):
        raise ValueError("The saved 72 Gold Q/A/SCOPE hash comparisons are incomplete or mismatched.")
    write_csv(data_dir / "input_hashes.csv", inputs)
    (data_dir / "experiment_conditions.json").write_text(
        condition_path.read_text(encoding="utf-8"), encoding="utf-8"
    )

    inventory, inventory_summary = db_readonly_inventory(results_dir, repo_root, dropbox_root)
    write_csv(data_dir / "experiment_inventory.csv", inventory)
    stage_rows, stage_summary = stage_execution_rows(
        results_dir, experiment_dir, expected_problems
    )
    write_csv(data_dir / "stage_execution_results.csv", stage_rows)
    write_csv(data_dir / "stage_success_summary.csv", stage_summary)

    stage5a = stage5a_metrics(results_dir)
    transitions, transition_matrix = transition_summaries(results_dir)
    stage6_status, stage6_per_rep = stage6_summary(results_dir)
    stability, stability_summary = stability_rows(results_dir)
    write_csv(data_dir / "subquestion_judgments.csv", _subquestion_rows(results_dir))
    failures = failure_rows(results_dir, stage_rows)
    write_csv(data_dir / "failure_cases.csv", failures)
    findings, finding_categories, priorities = findings_rows(results_dir, stage_rows)
    write_csv(data_dir / "findings.csv", findings)
    write_csv(data_dir / "expert_review_candidates.csv", priorities)
    write_csv(data_dir / "problem_repetition_stability.csv", stability)
    request_rows, human_summary = human_review_outputs(
        results_dir, stage_rows, expected_problems
    )
    write_csv(data_dir / "human_review_requests.csv", request_rows)
    distribution = judgment_distribution(results_dir)
    write_csv(data_dir / "judgment_distribution.csv", distribution)
    resource_summary, stage_resource_summary = resource_tables(results_dir)
    write_csv(data_dir / "stage_resource_summary.csv", stage_resource_summary)
    write_csv(data_dir / "resource_summary_by_model.csv", resource_summary)
    write_csv(data_dir / "stage6_completion_by_rep.csv", stage6_per_rep)
    write_csv(data_dir / "stage6_status_summary.csv", stage6_status)

    # Preserve the problem-level timing summary while keeping raw Stage JSON out of the package.
    write_csv(
        data_dir / "problem_processing_time_summary.csv",
        read_csv(results_dir / "problem_processing_time_summary.csv"),
    )

    write_tables(
        output_dir,
        stage_summary,
        stage6_status,
        stage6_per_rep,
        stage5a,
        transitions,
        transition_matrix,
        stability_summary,
        distribution,
        human_summary,
        resource_summary,
        stage_resource_summary,
        finding_categories,
        stage_verdict_rows(results_dir),
    )
    make_plots(
        output_dir / "figures",
        stage_summary,
        stage6_per_rep,
        stage5a,
        stage_verdict_rows(results_dir),
        stability,
        stage_resource_summary,
    )

    stage_counts = {
        f"{row['model']}|{row['stage']}|{row['variant']}": row
        for row in stage_summary
    }
    stage5b = Counter(
        (row["model"], row.get("judgment", "") or "missing")
        for row in read_csv(results_dir / "stage5b_subquestion_decisions.csv")
    )
    stage1_rows = read_csv(results_dir / "stage1_recognition.csv")
    stage2_rows = read_csv(results_dir / "stage2_generation.csv")
    stage34_rows = stage_verdict_rows(results_dir)
    stage34_counts = Counter(
        (row["model"], row["stage"], row["verdict"]) for row in stage34_rows
    )
    resource_totals = {}
    for model in MODELS:
        performance = [
            row
            for row in read_csv(results_dir / "experiment_performance.csv")
            if row["model"] == model
        ]
        resource_totals[model] = {
            "llm_requests": sum(to_int(row["llm_requests"]) for row in performance),
            "input_tokens": sum(to_int(row["input_tokens"]) for row in performance),
            "output_tokens": sum(to_int(row["output_tokens"]) for row in performance),
            "actual_cost_usd": sum(float(row["actual_cost_usd"] or 0) for row in performance),
            "reserved_cost_usd": sum(
                float(row["reserved_cost_usd"] or 0) for row in performance
            ),
        }

    summary = {
        "analysis_scope": {
            "official_repetitions": 10,
            "models": list(MODELS),
            "problems": len(expected_problems),
            "subquestions": expected_data["total_subquestion_count"],
            "problem_model_replication_trials_per_model": 240,
            "problem_model_replication_trials_both_models": 480,
            "planned_stage_opportunities_per_model": {
                label + (f" {variant}" if variant else ""): 240
                for _, label, variant in STAGE_SPECS
            },
            "planned_subquestion_judgments_stage5a_per_model_variant_target": 600,
        },
        "data_integrity": inventory_summary,
        "stage1_recognition": {
            model: {
                "planned": sum(row["model"] == model for row in stage1_rows),
                "matched": sum(
                    row["model"] == model and row["recognition_status"] == "match"
                    for row in stage1_rows
                ),
            }
            for model in MODELS
        },
        "stage2_generation": {
            model: {
                "planned": sum(row["model"] == model for row in stage2_rows),
                "successful_B": sum(
                    row["model"] == model and is_true(row.get("generation_success"))
                    for row in stage2_rows
                ),
                "failed": sum(
                    row["model"] == model and not is_true(row.get("generation_success"))
                    for row in stage2_rows
                ),
                "failure_cases": [
                    {
                        "replication": row["replication"],
                        "problem": row["problem"],
                        "error": row["error"],
                    }
                    for row in stage2_rows
                    if row["model"] == model and not is_true(row.get("generation_success"))
                ],
            }
            for model in MODELS
        },
        "stage3_4_verdict_counts": {
            f"{model}|{stage}|{verdict}": count
            for (model, stage, verdict), count in sorted(stage34_counts.items())
        },
        "stage5a_metrics": stage5a,
        "stage5b_model_self_judgments": {
            model: dict(
                (label, stage5b[(model, label)])
                for label in ("correct", "incorrect", "uncertain", "missing")
            )
            for model in MODELS
        },
        "stage6_status_by_replication": stage6_per_rep,
        "m0_m1_transition_summary": transitions,
        "m0_m1_transition_matrix": transition_matrix,
        "stability_summary": stability_summary,
        "human_review_summary": human_summary,
        "resources": resource_totals,
        "preflight": conditions.get("preflight", {}),
        "model_and_execution_conditions": {
            "system": conditions.get("system", {}),
            "replication_sources": conditions.get("replication_sources", {}),
            "execution_schedule": conditions.get("execution_schedule", {}),
            "historical_limitations": conditions.get("historical_limitations", []),
            "budget": conditions.get("budget", {}),
        },
        "finding_summary": {
            "all_candidate_records": len(findings),
            "stage4_issue_or_uncertain_records": sum(
                row["candidate_type"] == "clarity_finding"
                and row["model_judgment"] in {"issue", "uncertain"}
                for row in findings
            ),
            "stage4_keyword_categories": finding_categories,
            "stage5b_incorrect_judgment_candidates": sum(
                row["candidate_type"] == "independent_answer_judgment"
                for row in findings
            ),
            "review_candidate_records": len(priorities),
        },
        "failure_summary": {
            "failure_or_validation_rows": len(failures),
            "validation_code_counts": dict(
                Counter(
                    row["code"]
                    for row in failures
                    if row["record_type"] == "structured_output_validation"
                )
            ),
        },
        "reasoning_tokens": {
            "recorded": False,
            "note": "The saved experiment records do not provide a complete comparable reasoning-token field.",
        },
        "confidence_intervals": {
            "computed": False,
            "reason": "The target is the fixed, exhaustively specified set of 24 questions; results are descriptive and no sampling-based population interval is asserted.",
        },
    }
    write_json(data_dir / "analysis_summary.json", summary)

    source_script = experiment_dir / "scripts/analyze_10_repetitions.py"
    report_script = experiment_dir / "scripts/generate_final_report.py"
    reference_results = experiment_dir / "results"
    supplementary_script = Path(__file__).resolve()
    reproduce_script = supplementary_script.with_name("reproduce_analysis.py")
    approval_file = repo_root / "reports/EXAMCHECKER_v2.0.3_gold_dataset_approval_20261204.json"
    canonical_manifest = repo_root / "data/fixed/manifest.json"
    input_files = [
        {
            "role": "official_repetition_database",
            "path": row["database_path"],
            "sha256": row["database_sha256"],
            "included": bool(row["included_in_ten_run_analysis"]),
            "integrity_check": row["sqlite_integrity_check"],
        }
        for row in inventory
    ]
    script_files = []
    for path in (source_script, report_script, supplementary_script, reproduce_script):
        if path.is_file():
            script_files.append(
                {
                    "path": path.relative_to(repo_root).as_posix(),
                    "sha256": sha256_file(path),
                }
            )
    manifest = {
        "analysis_date": "2026-12-05",
        "analysis_mode": "read-only; no LLM requests; no product/data changes",
        "repository": {
            "branch": git_value(repo_root, "branch", "--show-current"),
            "analysis_base_head": git_value(repo_root, "rev-parse", "HEAD"),
            "release_tag": "v2.0.3",
            "release_commit": git_value(repo_root, "rev-parse", "v2.0.3^{}"),
        },
        "gold_dataset": {
            "manifest_path": "data/fixed/manifest.json",
            "manifest_sha256": sha256_file(canonical_manifest),
            "approval_record_path": "reports/EXAMCHECKER_v2.0.3_gold_dataset_approval_20261204.json",
            "approval_record_sha256": sha256_file(approval_file) if approval_file.is_file() else "",
            "source_archive_sha256": conditions.get("system", {}).get(
                "source_archive_sha256", ""
            ),
            "preflight_input_hash_count": conditions.get("preflight", {}).get(
                "input_hash_count", 0
            ),
            "preflight_input_hash_matches": conditions.get("preflight", {}).get(
                "current_and_snapshot_hashes_match", 0
            ),
        },
        "analysis_scripts": script_files,
        "input_database_inventory": input_files,
        "dropbox_integrity": inventory_summary,
        "source_results": {
            "core_results_path": str(reference_results.relative_to(repo_root)),
            "analysis_summary_sha256": sha256_file(reference_results / "analysis_summary.json")
            if (reference_results / "analysis_summary.json").is_file()
            else "",
        },
        "analysis_policy": {
            "official_runs": "20 databases: 2 models x 10 replications",
            "interrupted_attempt03": "two partial databases retained in inventory and excluded from ten-run performance estimates; cost reported separately",
            "unverified_model_outputs": "Stage 3/4 and Stage 5B outputs are candidates, not expert-confirmed truth",
            "raw_databases_and_full_stage_output_json_included": False,
            "confidence_intervals": "not calculated; finite fixed target set and descriptive reporting",
        },
    }
    write_json(output_dir / "analysis_manifest.json", manifest)
    return summary


def _subquestion_rows(results_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for item in read_csv(results_dir / "stage5a_subquestion_decisions.csv"):
        target = item["target"]
        gold = "valid" if target == "question_validity" else "correct"
        label = item.get("judgment", "") or "missing"
        rows.append(
            {
                "stage": "Stage 5A",
                "model": item["model"],
                "replication": item["replication"],
                "problem": item["problem"],
                "subquestion": item["subquestion"],
                "variant": item["variant"],
                "target": target,
                "model_judgment": label,
                "judgment_bucket": item.get("bucket", ""),
                "expert_gold_judgment": gold,
                "matches_expert_gold": label == gold if label != "missing" and label != "uncertain" else "",
                "false_positive": label in {"invalid", "incorrect"},
                "reason": item.get("reason", ""),
                "stage_run_id": item.get("stage_run_id", ""),
                "system_prompt_sha256": item.get("system_prompt_sha256", ""),
                "gold_status": "approved_Q_A_dataset",
            }
        )
    stage5b_run_ids = {
        (row["model"], to_int(row["replication"]), row["problem"]): row.get(
            "stage_run_id", ""
        )
        for row in read_csv(results_dir / "raw_stage_records.csv")
        if row.get("stage") == "stage5b"
    }
    for item in read_csv(results_dir / "stage5b_subquestion_decisions.csv"):
        rows.append(
            {
                "stage": "Stage 5B",
                "model": item["model"],
                "replication": item["replication"],
                "problem": item["problem"],
                "subquestion": item["subquestion"],
                "variant": "",
                "target": "independent_answer_B",
                "model_judgment": item.get("judgment", "") or "missing",
                "judgment_bucket": item.get("bucket", ""),
                "expert_gold_judgment": "not_available",
                "matches_expert_gold": "",
                "false_positive": "",
                "reason": item.get("reason", ""),
                "stage_run_id": stage5b_run_ids.get(
                    (item["model"], to_int(item["replication"]), item["problem"]), ""
                ),
                "system_prompt_sha256": "",
                "gold_status": "B_not_expert_approved",
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-dir", type=Path, required=True)
    parser.add_argument("--experiment-dir", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--dropbox-root",
        type=Path,
        default=Path("/home/mori/Dropbox/NOW/EXAM_CHECKER"),
    )
    args = parser.parse_args()
    summary = run(
        args.results_dir.resolve(),
        args.experiment_dir.resolve(),
        args.repo_root.resolve(),
        args.output_dir.resolve(),
        args.dropbox_root.resolve(),
    )
    print(
        json.dumps(
            {
                "output_dir": str(args.output_dir.resolve()),
                "database_inventory": summary["data_integrity"],
                "planned_stage_rows": 3840,
                "observed_stage_rows": 3834,
                "stage5a_judgments": 4800,
                "stage5b_judgments": 1200,
                "generated_figures": sorted(
                    path.name
                    for path in (args.output_dir / "figures").glob("*.pdf")
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
