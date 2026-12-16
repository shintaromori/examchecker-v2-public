from __future__ import annotations

import json
import sqlite3

import pytest

from examchecker_v2 import db
from examchecker_v2.models import (
    ProviderResponseStorageError,
    StageInputError,
    StageOutputError,
)
from examchecker_v2.pipeline import compare_m0_m1, run_stage
from tests.support import FakeClient


def _prepare_exam(app_config) -> str:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "output integrity")
    db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain; charset=utf-8",
        b"Find x in $x=1$.",
    )
    db.add_material(
        app_config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain; charset=utf-8",
        b"$x=1$",
    )
    db.add_material(
        app_config.database_path,
        exam_id,
        "scope",
        "scope.txt",
        "text/plain; charset=utf-8",
        b"Algebra",
    )
    return exam_id


def _factory(client: FakeClient):
    return lambda config, settings: client


def _run_stage1(app_config, exam_id: str) -> None:
    run_stage(
        app_config,
        exam_id,
        "stage1",
        client_factory=_factory(FakeClient()),
    )


def test_repeated_level_one_stage2_failure_blocks_consumers_not_m0(
    app_config,
) -> None:
    exam_id = _prepare_exam(app_config)
    _run_stage1(app_config, exam_id)
    run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(FakeClient()),
    )
    previous_answer = db.get_material(
        app_config.database_path, exam_id, "independent_answer"
    )
    assert previous_answer is not None

    corrupted = r'{"answer_present":true,"answer_text":"$\frac{1}{2}$"}'
    stage2_client = FakeClient(outputs=[corrupted, corrupted])
    with pytest.raises(StageOutputError, match="forbidden_control_character"):
        run_stage(
            app_config,
            exam_id,
            "stage2",
            client_factory=_factory(stage2_client),
        )

    with pytest.raises(KeyError, match="latest Stage 2 run"):
        db.get_current_independent_answer(
            app_config.database_path,
            exam_id,
            db.get_material(app_config.database_path, exam_id, "question").id,
        )
    with pytest.raises(StageInputError, match="latest Stage 2 run is failed"):
        run_stage(
            app_config,
            exam_id,
            "stage3",
            client_factory=_factory(FakeClient()),
        )
    with pytest.raises(StageInputError, match="latest Stage 2 run is failed"):
        run_stage(
            app_config,
            exam_id,
            "stage5a",
            variant="M1",
            client_factory=_factory(FakeClient()),
        )
    with pytest.raises(StageInputError, match="latest Stage 2 run is failed"):
        run_stage(
            app_config,
            exam_id,
            "stage5b",
            client_factory=_factory(FakeClient()),
        )

    m0_client = FakeClient()
    run_stage(
        app_config,
        exam_id,
        "stage5a",
        variant="M0",
        client_factory=_factory(m0_client),
    )
    m0_request = json.loads(m0_client.requests[0])["body"]["input"]
    assert "INDEPENDENT ANSWER" not in m0_request
    assert previous_answer.text() not in m0_request

    runs = db.stage_runs(app_config.database_path, exam_id)
    failed_stage2 = [
        run
        for run in runs
        if run["stage"] == "stage2" and run["status"] == "failed"
    ][-1]
    assert failed_stage2["output"] is None
    events = db.output_validation_events(
        app_config.database_path, failed_stage2["id"]
    )
    level_one = [event for event in events if event["level"] == 1]
    assert len(level_one) == 2
    assert all(event["status"] == "rejected" for event in level_one)
    assert all(event["candidate_command"] == r"\frac" for event in level_one)


def test_repeated_level_two_stage2_failure_blocks_stage3(app_config) -> None:
    exam_id = _prepare_exam(app_config)
    _run_stage1(app_config, exam_id)
    corrupted = r'{"answer_present":true,"answer_text":"$x\right)$"}'
    stage2_client = FakeClient(outputs=[corrupted, corrupted])

    with pytest.raises(StageOutputError, match="high_confidence_latex_escape_collision"):
        run_stage(
            app_config,
            exam_id,
            "stage2",
            client_factory=_factory(stage2_client),
        )

    failed_stage2 = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert failed_stage2["status"] == "failed"
    assert db.get_material(
        app_config.database_path, exam_id, "independent_answer", required=False
    ) is None
    events = db.output_validation_events(
        app_config.database_path, failed_stage2["id"]
    )
    level_two = [event for event in events if event["level"] == 2]
    assert len(level_two) == 2
    assert all(event["candidate_command"] == r"\right" for event in level_two)
    with pytest.raises(StageInputError, match="latest Stage 2 run is failed"):
        run_stage(
            app_config,
            exam_id,
            "stage3",
            client_factory=_factory(FakeClient()),
        )


def test_level_three_stage2_warning_allows_use_and_preserves_pair_eligibility(
    app_config,
) -> None:
    exam_id = _prepare_exam(app_config)
    _run_stage1(app_config, exam_id)
    warning_output = r'{"answer_present":true,"answer_text":"$A\to B$"}'
    stage2_client = FakeClient(outputs=[warning_output])

    result = run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(stage2_client),
    )

    assert result["output"]["answer_text"] == "$A\t" + "o B$"
    stage2_run = next(
        run
        for run in db.stage_runs(app_config.database_path, exam_id)
        if run["id"] == result["stage_run_id"]
    )
    assert stage2_run["status"] == "completed"
    stage2_events = db.output_validation_events(
        app_config.database_path, result["stage_run_id"]
    )
    warning = next(event for event in stage2_events if event["level"] == 3)
    assert warning["status"] == "warning"
    assert warning["candidate_command"] == r"\to"

    stage3_client = FakeClient()
    stage3_result = run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=_factory(stage3_client),
    )
    assert "\t" not in stage3_client.llm_requests[0].user
    assert "\t" in stage3_client.llm_requests[1].user
    assert warning["id"] in db.stage_run_warning_event_ids(
        app_config.database_path, stage3_result["stage_run_id"]
    )

    comparison_client = FakeClient()
    compare_m0_m1(app_config, exam_id, client_factory=_factory(comparison_client))
    stage5a_runs = [
        run
        for run in db.stage_runs(app_config.database_path, exam_id)
        if run["stage"] == "stage5a"
    ]
    m0_run = next(run for run in stage5a_runs if run["variant"] == "M0")
    m1_run = next(run for run in stage5a_runs if run["variant"] == "M1")
    assert warning["id"] not in db.stage_run_warning_event_ids(
        app_config.database_path, m0_run["id"]
    )
    assert warning["id"] in db.stage_run_warning_event_ids(
        app_config.database_path, m1_run["id"]
    )
    m0_request = json.loads(
        db.llm_call_for_run(app_config.database_path, m0_run["id"])["request_json"]
    )["body"]["input"]
    m1_request = json.loads(
        db.llm_call_for_run(app_config.database_path, m1_run["id"])["request_json"]
    )["body"]["input"]
    assert "INDEPENDENT ANSWER" not in m0_request
    assert "\t" in m1_request

    stage5b_client = FakeClient()
    stage5b_result = run_stage(
        app_config,
        exam_id,
        "stage5b",
        client_factory=_factory(stage5b_client),
    )
    assert "\t" in stage5b_client.llm_requests[0].user
    assert warning["id"] in db.stage_run_warning_event_ids(
        app_config.database_path, stage5b_result["stage_run_id"]
    )
    comparison = db.m0_m1_comparison_events(app_config.database_path, exam_id)[-1]
    assert comparison["pair_status"] == "eligible_with_warning"
    assert warning["id"] in comparison["warning_event_ids"]


def test_each_output_attempt_raw_body_is_persisted_exactly(app_config) -> None:
    exam_id = _prepare_exam(app_config)
    corrupted = r'{"answer_present":true,"answer_text":"$\frac{1}{2}$"}'
    valid_latex = r'{"answer_present":true,"answer_text":"$\\frac{1}{2}$"}'
    client = FakeClient(outputs=[corrupted, valid_latex])

    result = run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(client),
    )

    assert result["output"] == {
        "answer_present": True,
        "answer_text": r"$\frac{1}{2}$",
    }
    with sqlite3.connect(app_config.database_path) as connection:
        calls = connection.execute(
            """
            SELECT llm_call_id FROM provider_response_bodies
            JOIN llm_calls ON llm_calls.id=provider_response_bodies.llm_call_id
            WHERE llm_calls.stage_run_id=?
            ORDER BY output_attempt
            """,
            (result["stage_run_id"],),
        ).fetchall()
    assert len(calls) == 2
    saved = [db.provider_response_body(app_config.database_path, row[0]) for row in calls]
    assert [item["response_body"] for item in saved] == client.response_bodies
    assert [item["output_attempt"] for item in saved] == [1, 2]
    assert [item["provider_attempt"] for item in saved] == [1, 1]
    saved_response = json.loads(saved[1]["response_body"])
    assert json.loads(saved_response["output_text"]) == result["output"]


def test_raw_response_storage_failure_fails_closed(app_config, monkeypatch) -> None:
    exam_id = _prepare_exam(app_config)

    def fail_store(*args, **kwargs):
        raise ProviderResponseStorageError("disk unavailable")

    monkeypatch.setattr(db, "save_provider_response_body", fail_store)
    with pytest.raises(StageOutputError, match="could not be stored"):
        run_stage(
            app_config,
            exam_id,
            "stage1",
            client_factory=_factory(FakeClient()),
        )

    stage1_run = db.stage_runs(app_config.database_path, exam_id)[0]
    assert stage1_run["status"] == "failed"
    assert stage1_run["output"] is None
