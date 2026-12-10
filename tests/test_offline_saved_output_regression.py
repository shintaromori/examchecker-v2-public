from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from examchecker_v2.stages.contracts import validate_output
from examchecker_v2.stages.output_validation import (
    OutputIssue,
    inspect_decoded_output,
    scan_raw_json_strings,
)
from tests.support import require_private_data_files

SOURCE_ROOT = Path(__file__).resolve().parents[1]
EVALUATION_DIR = SOURCE_ROOT / "data/evaluation"
RESULTS_INDEX = EVALUATION_DIR / "validation-results-index-20261112.json"
INPUT_MANIFEST = EVALUATION_DIR / "validation-inputs/input-manifest.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _structured_output(response_json: str | None) -> str | None:
    if not response_json:
        return None
    try:
        response = json.loads(response_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(response, dict):
        return None
    output_text = response.get("output_text")
    if isinstance(output_text, str):
        return output_text
    message = response.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return message["content"]
    chunks: list[str] = []
    for item in response.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if (
                isinstance(content, dict)
                and content.get("type") == "output_text"
                and isinstance(content.get("text"), str)
            ):
                chunks.append(content["text"])
    return "".join(chunks) if chunks else None


def _read_only_database(path: Path):
    uri = f"{path.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _protected_hash_errors() -> list[str]:
    index = json.loads(RESULTS_INDEX.read_text(encoding="utf-8"))
    manifest = json.loads(INPUT_MANIFEST.read_text(encoding="utf-8"))
    errors = []
    for entry in index["database_results"]:
        path = EVALUATION_DIR / entry["path"]
        if not path.is_file() or _sha256(path) != entry["sha256"]:
            errors.append(f"official DB changed: {entry['path']}")
    for entry in manifest:
        path = SOURCE_ROOT / entry["snapshot"]
        if not path.is_file() or _sha256(path) != entry["sha256"]:
            errors.append(f"input snapshot changed: {entry['snapshot']}")
    return errors


def _require_saved_evaluation_data() -> None:
    require_private_data_files(
        SOURCE_ROOT,
        "data/evaluation/validation-results-index-20261112.json",
        "data/evaluation/validation-inputs/input-manifest.json",
    )
    index = json.loads(RESULTS_INDEX.read_text(encoding="utf-8"))
    manifest = json.loads(INPUT_MANIFEST.read_text(encoding="utf-8"))
    database_paths = [
        (Path("data/evaluation") / entry["path"]).as_posix()
        for entry in index["database_results"]
    ]
    input_paths = [entry["snapshot"] for entry in manifest]
    require_private_data_files(SOURCE_ROOT, *database_paths, *input_paths)


def test_offline_saved_outputs_detect_known_anomalies_without_mutation() -> None:
    _require_saved_evaluation_data()
    index = json.loads(RESULTS_INDEX.read_text(encoding="utf-8"))
    manifest = json.loads(INPUT_MANIFEST.read_text(encoding="utf-8"))
    assert len(index["database_results"]) == 18
    assert len(manifest) == 51
    index_hash_before = _sha256(RESULTS_INDEX)
    manifest_hash_before = _sha256(INPUT_MANIFEST)
    assert index["input_manifest_sha256"] == manifest_hash_before
    assert _protected_hash_errors() == []

    final_level_one_count = 0
    rejected_level_one_count = 0
    final_level_two_count = 0
    stage2_final_anomaly_count = 0
    level_two_findings: list[tuple[str, str, OutputIssue]] = []
    final_runs_by_stage: Counter[str] = Counter()
    stage5_invalid_runs: Counter[str] = Counter()
    rejected_final_runs: Counter[str] = Counter()
    accepted_final_count = 0
    warning_count = 0

    for entry in index["database_results"]:
        database_path = EVALUATION_DIR / entry["path"]
        with closing(_read_only_database(database_path)) as connection:
            assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
            runs = connection.execute(
                """
                SELECT id, exam_id, stage, variant, status, output_json
                FROM stage_runs
                ORDER BY created_at, id
                """
            ).fetchall()
            calls = connection.execute(
                """
                SELECT id, stage_run_id, response_json, status
                FROM llm_calls
                ORDER BY created_at, id
                """
            ).fetchall()
        calls_by_run: dict[str, list[dict]] = defaultdict(list)
        for call in calls:
            text = _structured_output(call["response_json"])
            if text is None:
                continue
            try:
                decoded = json.loads(text)
            except json.JSONDecodeError:
                continue
            calls_by_run[call["stage_run_id"]].append(
                {
                    "id": call["id"],
                    "status": call["status"],
                    "text": text,
                    "decoded": decoded,
                }
            )

        stage1_counts: dict[str, int] = {}
        for run in runs:
            if (
                run["stage"] == "stage1"
                and run["status"] == "completed"
                and run["output_json"]
            ):
                output = json.loads(run["output_json"])
                count = output.get("question_count") if isinstance(output, dict) else None
                if type(count) is int:
                    stage1_counts[run["exam_id"]] = count

        selected_final_call_ids: set[str] = set()
        for run in runs:
            if run["status"] != "completed" or not run["output_json"]:
                continue
            candidates = [
                call
                for call in calls_by_run.get(run["id"], [])
                if call["decoded"] == json.loads(run["output_json"])
            ]
            if not candidates:
                assert run["stage"] == "stage6", (
                    f"no saved Structured Output matches completed run "
                    f"{entry['path']}:{run['id']} ({run['stage']})"
                )
                continue
            final_call = candidates[-1]
            selected_final_call_ids.add(final_call["id"])
            final_runs_by_stage[run["stage"]] += 1
            final_issues = inspect_decoded_output(
                run["stage"], scan_raw_json_strings(final_call["text"]), final_call["decoded"]
            )
            final_level_one = [issue for issue in final_issues if issue.level == 1]
            final_level_two = [issue for issue in final_issues if issue.level == 2]
            final_level_one_count += len(final_level_one)
            final_level_two_count += len(final_level_two)
            level_two_findings.extend(
                (entry["path"], run["stage"], issue) for issue in final_level_two
            )
            warning_count += sum(issue.level == 3 for issue in final_issues)
            if run["stage"] == "stage2" and final_level_one:
                stage2_final_anomaly_count += len(final_level_one)
            if final_level_one or final_level_two:
                rejected_final_runs[run["stage"]] += 1
            if run["stage"] in {"stage5a", "stage5b"} and (
                final_level_one or final_level_two
            ):
                stage5_invalid_runs[run["stage"]] += 1
            validate_output(
                run["stage"],
                final_call["decoded"],
                stage1_counts.get(run["exam_id"])
                if run["stage"] in {"stage5a", "stage5b"}
                else None,
            )
            assert final_call["decoded"] == json.loads(run["output_json"])
            accepted_final_count += 1

        for run_id, run_calls in calls_by_run.items():
            for call in run_calls:
                if call["id"] in selected_final_call_ids:
                    continue
                issues = inspect_decoded_output(
                    next(run["stage"] for run in runs if run["id"] == run_id),
                    scan_raw_json_strings(call["text"]),
                    call["decoded"],
                )
                rejected_level_one_count += sum(issue.level == 1 for issue in issues)

    assert final_level_one_count == 72
    assert rejected_level_one_count == 1
    assert final_level_two_count == 2
    assert accepted_final_count == 280
    assert final_runs_by_stage == {
        "stage1": 40,
        "stage2": 40,
        "stage3": 40,
        "stage4": 40,
        "stage5a": 80,
        "stage5b": 40,
    }
    assert stage5_invalid_runs == {"stage5a": 6, "stage5b": 7}
    assert rejected_final_runs == {
        "stage2": 4,
        "stage4": 1,
        "stage5a": 6,
        "stage5b": 7,
    }
    assert warning_count == 0
    assert all(
        database.endswith("validation-mutation-P05-qwen3.8-27b-3600s-20261112.sqlite3")
        and stage == "stage2"
        and issue.code == "high_confidence_latex_escape_collision"
        and issue.candidate_command == r"\right"
        and issue.codepoint == "U+000D"
        for database, stage, issue in level_two_findings
    )
    assert stage2_final_anomaly_count > 0
    assert accepted_final_count > 0
    assert _sha256(RESULTS_INDEX) == index_hash_before
    assert _sha256(INPUT_MANIFEST) == manifest_hash_before
    assert _protected_hash_errors() == []
