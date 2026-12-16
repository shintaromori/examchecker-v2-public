from __future__ import annotations

import json
import hashlib
import sqlite3
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from io import BytesIO
from urllib.error import HTTPError

import pytest

from examchecker_v2 import cli, db
from examchecker_v2.models import (
    BudgetError,
    LLMRequest,
    ProviderError,
    ProviderResponseStorageError,
    StageInputError,
    StageOutputError,
    StageSettings,
)
from examchecker_v2.pipeline import (
    _cost_reservation,
    _input_token_upper_bound,
    _is_retryable_provider_error,
    _retry_delay_seconds,
    compare_m0_m1,
    run_stage,
)
from examchecker_v2.profiles import load_stage3_profile
from examchecker_v2.stages import stage1
from examchecker_v2.stages.stage6 import render_markdown
from examchecker_v2.stages.output_instructions import build_system_prompt
from tests.support import FakeClient


def test_qwen_stage3_input_bound_uses_prompt_text_not_json_schema_bytes() -> None:
    request = {
        "applied_settings": {
            "provider": "ollama",
            "model": "qwen3.8:27b",
        },
        "body": {
            "messages": [
                {"role": "system", "content": "数学の範囲を確認する。"},
                {"role": "user", "content": "Q と A を確認する。"},
            ],
            "format": {"schema": "x" * 10_000},
        },
    }
    request_json = json.dumps(request, ensure_ascii=False)
    prompt_bytes = sum(
        len(message["content"].encode("utf-8"))
        for message in request["body"]["messages"]
    )

    assert _input_token_upper_bound(request_json, stage="stage3") == (
        (3 * prompt_bytes + 3) // 4 + 1024
    )
    assert _input_token_upper_bound(request_json, stage="stage3") < (
        len(request_json.encode("utf-8")) + 1024
    )


def test_input_bound_keeps_full_json_guard_for_other_stages() -> None:
    request_json = json.dumps(
        {
            "applied_settings": {
                "provider": "ollama",
                "model": "qwen3.8:27b",
            },
            "body": {"messages": [{"role": "user", "content": "Q"}]},
        }
    )

    assert _input_token_upper_bound(request_json, stage="stage2") == (
        len(request_json.encode("utf-8")) + 1024
    )


def add_text(app_config, exam_id: str, role: str, filename: str, text: str) -> None:
    if role == "target_answer":
        filename = "target_answer.tex"
    if role == "independent_answer":
        question = db.get_material(app_config.database_path, exam_id, "question")
        scope = db.get_material(
            app_config.database_path, exam_id, "scope", required=False
        )
        assert question is not None
        assert scope is not None
        profile = load_stage3_profile(
            app_config.curriculum_profile,
            app_config.curriculum_manifest_path,
        )
        pipeline_run_id = db.ensure_legacy_pipeline_run(
            app_config.database_path,
            exam_id,
            app_config.pipeline_mode,
            condition_metadata={
                "curriculum": profile.condition_metadata(scope.sha256)
            },
        )
        run_id = db.create_stage_run(
            app_config.database_path,
            exam_id,
            "stage2",
            None,
            [question.id, scope.id],
            pipeline_run_id,
        )
        answer = {"answer_present": True, "answer_text": text}
        db.finish_stage_run(
            app_config.database_path, run_id, "completed", output=answer
        )
        call_id = db.reserve_llm_call(
            app_config.database_path,
            run_id,
            "ollama",
            "test-model",
            "on",
            "{}",
            None,
            0,
            0,
        )
        db.finish_llm_call(
            app_config.database_path,
            call_id,
            "completed",
            "{}",
            1,
            1,
            0.0,
            1,
        )
        filename = f"independent_answer_{run_id}.txt"
        db.add_material(
            app_config.database_path,
            exam_id,
            role,
            filename,
            "text/plain; charset=utf-8",
            text.encode("utf-8"),
            source_stage_run_id=run_id,
        )
        return
    db.add_material(
        app_config.database_path,
        exam_id,
        role,
        filename,
        "text/plain; charset=utf-8",
        text.encode("utf-8"),
    )
    if role == "question" and db.get_material(
        app_config.database_path, exam_id, "scope", required=False
    ) is None:
        db.add_material(
            app_config.database_path,
            exam_id,
            "scope",
            "scope.txt",
            "text/plain; charset=utf-8",
            b"Test scope for this question.",
        )


def fake_factory(client: FakeClient):
    return lambda config, settings: client


class TimeoutSequenceClient(FakeClient):
    def __init__(self, timeout_attempts: int) -> None:
        super().__init__()
        self.timeout_attempts = timeout_attempts
        self.attempts = 0

    def complete(self, request, request_json):
        self.attempts += 1
        if self.attempts <= self.timeout_attempts:
            self.requests.append(request_json)
            time.sleep(0.01)
            raise ProviderError(
                "LLM provider request failed: timed out", request_json
            ) from TimeoutError("timed out")
        return super().complete(request, request_json)


class ConnectionErrorClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    def complete(self, request, request_json):
        self.attempts += 1
        self.requests.append(request_json)
        raise ProviderError(
            "LLM provider request failed: connection reset", request_json
        ) from ConnectionResetError("connection reset")


class InvalidJsonProviderClient(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    def complete(self, request, request_json):
        self.attempts += 1
        self.requests.append(request_json)
        response_body = b"{"
        received_at = datetime.now(timezone.utc).isoformat()
        self.response_bodies.append(response_body)
        if request.response_body_sink is not None:
            request.response_body_sink(response_body, 200, received_at)
        try:
            json.loads(response_body)
        except json.JSONDecodeError as cause:
            raise ProviderError(
                "LLM provider returned invalid JSON",
                request_json,
                response_json=json.dumps(
                    {"body": response_body.decode("utf-8", errors="replace")},
                    ensure_ascii=False,
                ),
                response_body=response_body,
                http_status=200,
                response_received_at=received_at,
            ) from cause
        raise AssertionError("invalid JSON test fixture unexpectedly parsed")


class HTTPErrorSequenceClient(FakeClient):
    def __init__(
        self, status: int, failures: int, retry_after: str | None = None
    ) -> None:
        super().__init__()
        self.status = status
        self.failures = failures
        self.retry_after = retry_after
        self.attempts = 0

    def complete(self, request, request_json):
        self.attempts += 1
        if self.attempts <= self.failures:
            self.requests.append(request_json)
            headers = Message()
            if self.retry_after is not None:
                headers["Retry-After"] = self.retry_after
            response_body = b'{"error":"temporary"}'
            received_at = datetime.now(timezone.utc).isoformat()
            self.response_bodies.append(response_body)
            if request.response_body_sink is not None:
                request.response_body_sink(
                    response_body, self.status, received_at
                )
            cause = HTTPError(
                "https://api.example.test/v1/responses",
                self.status,
                "temporary failure",
                headers,
                BytesIO(response_body),
            )
            response_json = response_body.decode("utf-8")
            raise ProviderError(
                f"HTTP {self.status} from LLM provider",
                request_json,
                response_json,
                response_body=response_body,
                http_status=self.status,
                response_received_at=received_at,
            ) from cause
        return super().complete(request, request_json)


def fake_openai_config(
    app_config, max_cloud_calls: int = 3, max_cloud_cost_usd: float = 1.0
):
    stage_settings = StageSettings(
        provider="openai",
        model="test-cloud-model",
        max_input_tokens=16384,
        max_output_tokens=128,
        structured_output="json_schema",
        reasoning=None,
        input_price_per_million=1.0,
        output_price_per_million=1.0,
    )
    return replace(
        app_config,
        max_cloud_calls=max_cloud_calls,
        max_cloud_cost_usd=max_cloud_cost_usd,
        stages={**app_config.stages, "stage1": stage_settings},
    )


def recorded_calls(path, run_id: str) -> list[tuple]:
    with sqlite3.connect(path) as connection:
        return connection.execute(
            """
            SELECT status, error, duration_ms, input_tokens, output_tokens,
                   request_json
            FROM llm_calls
            WHERE stage_run_id=?
            ORDER BY created_at, id
            """,
            (run_id,),
        ).fetchall()


def _stage5a_output(
    output_numbers: list[int], content_numbers: list[int] | None = None
) -> dict:
    if content_numbers is None:
        content_numbers = output_numbers
    return {
        "subquestions": [
            {
                "subquestion_number": output_number,
                "question_validity": {
                    "judgment": "valid",
                    "mathematical_reason": (
                        f"Question check for subquestion {content_number}."
                    ),
                },
                "target_answer_correctness": {
                    "judgment": "correct",
                    "mathematical_reason": (
                        f"Answer check for subquestion {content_number}."
                    ),
                },
            }
            for output_number, content_number in zip(
                output_numbers, content_numbers, strict=True
            )
        ]
    }


def _stage5b_output(numbers: list[int]) -> dict:
    return {
        "subquestions": [
            {
                "subquestion_number": number,
                "judgment": "correct",
                "mathematical_reason": f"Answer check for subquestion {number}.",
            }
            for number in numbers
        ]
    }


def _prepare_stage5_case(app_config, stage: str, variant: str | None) -> str:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-COUNT-TEST")
    if stage == "stage5a":
        add_text(app_config, exam_id, "target_answer", "a.tex", "A-COUNT-TEST")
    if stage == "stage5b" or variant == "M1":
        add_text(
            app_config,
            exam_id,
            "independent_answer",
            "b.tex",
            "B-COUNT-TEST",
        )
    run_stage(
        app_config,
        exam_id,
        "stage1",
        client_factory=fake_factory(FakeClient()),
    )
    return exam_id


@pytest.mark.parametrize("mode", ["standard", "direct"])
@pytest.mark.parametrize("timeout_attempts", [1, 2])
def test_ollama_timeout_retry_succeeds_and_records_each_attempt(
    app_config,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    timeout_attempts: int,
) -> None:
    config = replace(app_config, pipeline_mode=mode)
    db.initialize(config.database_path, mode)
    exam_id = db.create_exam(config.database_path, "R7 sample")
    add_text(config, exam_id, "question", "q.tex", "Q-UNIQUE")
    client = TimeoutSequenceClient(timeout_attempts)
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)

    result = run_stage(
        config, exam_id, "stage1", client_factory=fake_factory(client)
    )

    stage_run = db.stage_runs(config.database_path, exam_id)[-1]
    calls = recorded_calls(config.database_path, stage_run["id"])
    assert stage_run["status"] == "completed"
    assert result["output"] == {"question_count": 2}
    assert client.attempts == timeout_attempts + 1
    assert [call[0] for call in calls] == ["failed"] * timeout_attempts + [
        "completed"
    ]
    assert all(call[2] > 0 for call in calls)
    assert all("timed out" in call[1] for call in calls[:-1])
    assert calls[-1][1] is None
    assert calls[-1][3:5] == (12, 7)
    assert len({call[5] for call in calls}) == 1
    assert (
        db.llm_call_for_run(config.database_path, stage_run["id"])["request_json"]
        == calls[-1][5]
    )


def test_ollama_timeout_fails_after_three_recorded_attempts(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    client = TimeoutSequenceClient(timeout_attempts=3)
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)

    with pytest.raises(ProviderError, match="timed out"):
        run_stage(
            app_config, exam_id, "stage1", client_factory=fake_factory(client)
        )

    stage_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    calls = recorded_calls(app_config.database_path, stage_run["id"])
    assert stage_run["status"] == "failed"
    assert client.attempts == 3
    assert len(calls) == 3
    assert all(call[0] == "failed" for call in calls)
    assert all("timed out" in call[1] for call in calls)
    assert all(call[2] > 0 for call in calls)
    assert all(call[3:5] == (None, None) for call in calls)


def test_stage2_timeout_retry_result_is_used_by_stage3(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-UNIQUE")
    stage2_client = TimeoutSequenceClient(timeout_attempts=1)
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)

    run_stage(
        app_config, exam_id, "stage2", client_factory=fake_factory(stage2_client)
    )
    stage2_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    stage2_calls = recorded_calls(app_config.database_path, stage2_run["id"])
    stage3_client = FakeClient()
    run_stage(
        app_config, exam_id, "stage3", client_factory=fake_factory(stage3_client)
    )
    stage3_runs = db.stage_runs(app_config.database_path, exam_id)
    stage3_run = next(run for run in stage3_runs if run["stage"] == "stage3")

    assert stage2_run["status"] == "completed"
    assert [call[0] for call in stage2_calls] == ["failed", "completed"]
    assert "独立答案" in json.loads(stage3_client.requests[1])["body"]["input"]
    roles = db.material_roles(app_config.database_path, exam_id)
    assert any(
        roles[material_id] == "independent_answer"
        for material_id in stage3_run["input_material_ids"]
    )


def test_transient_ollama_connection_error_retries_three_times(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    client = ConnectionErrorClient()
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)

    with pytest.raises(ProviderError, match="connection reset"):
        run_stage(
            app_config, exam_id, "stage1", client_factory=fake_factory(client)
        )

    stage_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    calls = recorded_calls(app_config.database_path, stage_run["id"])
    assert stage_run["status"] == "failed"
    assert client.attempts == 3
    assert len(calls) == 3
    assert all(call[0] == "failed" for call in calls)
    assert all("connection reset" in call[1] for call in calls)


def test_invalid_provider_json_is_not_retried(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    client = InvalidJsonProviderClient()

    with pytest.raises(ProviderError, match="invalid JSON"):
        run_stage(
            app_config, exam_id, "stage1", client_factory=fake_factory(client)
        )

    stage_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    calls = recorded_calls(app_config.database_path, stage_run["id"])
    assert client.attempts == 1
    assert len(calls) == 1
    assert calls[0][0] == "failed"
    assert "invalid JSON" in calls[0][1]
    with sqlite3.connect(app_config.database_path) as connection:
        body = connection.execute(
            """
            SELECT response_body FROM provider_response_bodies
            JOIN llm_calls ON llm_calls.id=provider_response_bodies.llm_call_id
            WHERE llm_calls.stage_run_id=?
            """,
            (stage_run["id"],),
        ).fetchone()
    assert body is not None
    assert bytes(body[0]) == client.response_bodies[0]


def test_retry_classifier_accepts_only_recoverable_provider_errors() -> None:
    def wrap(cause: BaseException) -> ProviderError:
        try:
            raise ProviderError("provider failure", "{}") from cause
        except ProviderError as error:
            return error

    assert _is_retryable_provider_error(wrap(TimeoutError("timed out")))
    assert _is_retryable_provider_error(
        wrap(ConnectionResetError("connection reset"))
    )
    assert _is_retryable_provider_error(
        wrap(
            HTTPError(
                "https://api.example.test",
                429,
                "rate limited",
                Message(),
                BytesIO(b"{}"),
            )
        )
    )
    assert _is_retryable_provider_error(
        wrap(
            HTTPError(
                "https://api.example.test",
                503,
                "unavailable",
                Message(),
                BytesIO(b"{}"),
            )
        )
    )
    assert not _is_retryable_provider_error(
        wrap(
            HTTPError(
                "https://api.example.test",
                400,
                "bad request",
                Message(),
                BytesIO(b"{}"),
            )
        )
    )
    assert not _is_retryable_provider_error(
        wrap(json.JSONDecodeError("invalid", "{", 0))
    )
    assert not _is_retryable_provider_error(ProviderError("timed out", "{}"))


def test_retry_after_http_date_is_respected() -> None:
    headers = Message()
    headers["Retry-After"] = format_datetime(
        datetime.now(timezone.utc) + timedelta(seconds=15), usegmt=True
    )
    cause = HTTPError(
        "https://api.example.test",
        503,
        "unavailable",
        headers,
        BytesIO(b"{}"),
    )
    try:
        raise ProviderError("HTTP 503", "{}") from cause
    except ProviderError as error:
        delay = _retry_delay_seconds(error, attempt=1)

    assert 14 <= delay <= 15


@pytest.mark.parametrize(
    ("status", "retry_after", "expected_delay"),
    [(429, "3", 3.0), (503, None, 1.0)],
)
def test_openai_retries_transient_http_errors_and_records_each_attempt(
    app_config, monkeypatch: pytest.MonkeyPatch, status, retry_after, expected_delay
) -> None:
    config = fake_openai_config(app_config)
    db.initialize(config.database_path)
    exam_id = db.create_exam(
        config.database_path,
        "released",
        cloud_allowed=True,
        cloud_permission_note="Fake Provider offline test",
    )
    add_text(config, exam_id, "question", "q.tex", "Q-OPENAI")
    client = HTTPErrorSequenceClient(status, failures=1, retry_after=retry_after)
    waits: list[float] = []
    monkeypatch.setattr(
        "examchecker_v2.pipeline._wait_for_retry", waits.append
    )

    result = run_stage(
        config, exam_id, "stage1", client_factory=fake_factory(client)
    )

    stage_run = db.stage_runs(config.database_path, exam_id)[-1]
    with sqlite3.connect(config.database_path) as connection:
        calls = connection.execute(
            """
            SELECT provider, status, reserved_cost_usd, actual_cost_usd,
                   duration_ms, error, request_json
            FROM llm_calls WHERE stage_run_id=? ORDER BY created_at, id
            """,
            (stage_run["id"],),
        ).fetchall()
        stored_bodies = connection.execute(
            """
            SELECT response_body, output_attempt, provider_attempt
            FROM provider_response_bodies
            JOIN llm_calls ON llm_calls.id=provider_response_bodies.llm_call_id
            WHERE llm_calls.stage_run_id=?
            ORDER BY llm_calls.created_at, llm_calls.id
            """,
            (stage_run["id"],),
        ).fetchall()
    assert result["output"] == {"question_count": 2}
    assert stage_run["status"] == "completed"
    assert client.attempts == 2
    assert waits == [expected_delay]
    assert [call[1] for call in calls] == ["failed", "completed"]
    assert all(call[0] == "openai" for call in calls)
    assert all(call[2] is not None and call[2] > 0 for call in calls)
    assert calls[0][3] is None
    assert calls[0][4] is not None and calls[0][4] >= 0
    assert "retry scheduled after" in calls[0][5]
    assert calls[-1][3] is not None
    assert calls[0][6] == calls[1][6]
    assert sum(call[2] for call in calls) <= config.max_cloud_cost_usd
    assert [bytes(row[0]) for row in stored_bodies] == client.response_bodies
    assert [row[1] for row in stored_bodies] == [1, 1]
    assert [row[2] for row in stored_bodies] == [1, 2]


def test_openai_timeout_retries_and_reserves_each_attempt(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = fake_openai_config(app_config)
    db.initialize(config.database_path)
    exam_id = db.create_exam(
        config.database_path,
        "released",
        cloud_allowed=True,
        cloud_permission_note="Fake Provider timeout test",
    )
    add_text(config, exam_id, "question", "q.tex", "Q-OPENAI")
    client = TimeoutSequenceClient(timeout_attempts=1)
    waits: list[float] = []
    monkeypatch.setattr(
        "examchecker_v2.pipeline._wait_for_retry", waits.append
    )

    run_stage(config, exam_id, "stage1", client_factory=fake_factory(client))

    stage_run = db.stage_runs(config.database_path, exam_id)[-1]
    with sqlite3.connect(config.database_path) as connection:
        calls = connection.execute(
            """
            SELECT provider, status, reserved_cost_usd
            FROM llm_calls WHERE stage_run_id=? ORDER BY created_at, id
            """,
            (stage_run["id"],),
        ).fetchall()
    assert stage_run["status"] == "completed"
    assert client.attempts == 2
    assert waits == [1.0]
    assert [call[:2] for call in calls] == [
        ("openai", "failed"),
        ("openai", "completed"),
    ]
    assert all(call[2] is not None and call[2] > 0 for call in calls)
    assert sum(call[2] for call in calls) <= config.max_cloud_cost_usd


def test_openai_retry_stops_at_cloud_cost_reservation_limit(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = fake_openai_config(app_config)
    db.initialize(config.database_path)
    exam_id = db.create_exam(
        config.database_path,
        "released",
        cloud_allowed=True,
        cloud_permission_note="Fake Provider budget test",
    )
    add_text(config, exam_id, "question", "q.tex", "Q-OPENAI")
    client = HTTPErrorSequenceClient(429, failures=3, retry_after="0")
    system, user, schema, _ = stage1.build(str(config.database_path), exam_id)
    system = build_system_prompt("stage1", system)
    settings = config.stages["stage1"]
    request = LLMRequest(
        stage="stage1",
        model=settings.model,
        system=system,
        user=user,
        schema=schema,
        structured_output=settings.structured_output,
        reasoning=settings.reasoning,
        max_input_tokens=settings.max_input_tokens,
        max_output_tokens=settings.max_output_tokens,
        temperature=settings.temperature,
    )
    single_call_reservation = _cost_reservation(
        client.request_json(request), settings, config
    )
    config = replace(
        config, max_cloud_cost_usd=single_call_reservation * 1.5
    )
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)

    with pytest.raises(BudgetError, match="cost limit would be exceeded"):
        run_stage(
            config, exam_id, "stage1", client_factory=fake_factory(client)
        )

    stage_run = db.stage_runs(config.database_path, exam_id)[-1]
    with sqlite3.connect(config.database_path) as connection:
        calls = connection.execute(
            """
            SELECT status, reserved_cost_usd
            FROM llm_calls WHERE stage_run_id=?
            """,
            (stage_run["id"],),
        ).fetchall()
    assert stage_run["status"] == "blocked"
    assert client.attempts == 1
    assert len(calls) == 1
    assert calls[0][0] == "failed"
    assert calls[0][1] == pytest.approx(single_call_reservation)


def test_openai_retry_respects_cloud_call_limit(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = fake_openai_config(app_config, max_cloud_calls=1)
    db.initialize(config.database_path)
    exam_id = db.create_exam(
        config.database_path,
        "released",
        cloud_allowed=True,
        cloud_permission_note="Fake Provider call-limit test",
    )
    add_text(config, exam_id, "question", "q.tex", "Q-OPENAI")
    client = HTTPErrorSequenceClient(429, failures=3, retry_after="0")
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)

    with pytest.raises(BudgetError, match="call limit reached"):
        run_stage(
            config, exam_id, "stage1", client_factory=fake_factory(client)
        )

    stage_run = db.stage_runs(config.database_path, exam_id)[-1]
    calls = recorded_calls(config.database_path, stage_run["id"])
    assert stage_run["status"] == "blocked"
    assert client.attempts == 1
    assert len(calls) == 1
    assert calls[0][0] == "failed"


def test_stage2_never_receives_target_answer_and_persists_independent_answer(
    app_config,
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "TARGET-SECRET")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-SECRET")
    add_text(app_config, exam_id, "grading", "grading.tex", "GRADING-SECRET")
    question = db.get_material(app_config.database_path, exam_id, "question")
    assert question is not None
    prior_stage_run = db.create_stage_run(
        app_config.database_path, exam_id, "stage1", None, [question.id]
    )
    db.finish_stage_run(
        app_config.database_path,
        prior_stage_run,
        "completed",
        output={"private_prior_result": "PRIOR-STAGE-SECRET"},
    )
    with pytest.raises(ValueError, match="unsupported material role"):
        add_text(app_config, exam_id, "public_answer", "public.tex", "PUBLIC-SECRET")
    client = FakeClient()

    result = run_stage(
        app_config, exam_id, "stage2", client_factory=fake_factory(client)
    )
    request_text = client.requests[0]
    request = json.loads(request_text)
    independent = db.get_material(
        app_config.database_path, exam_id, "independent_answer"
    )

    assert "Q-UNIQUE" in request_text
    assert "SCOPE-SECRET" in request_text
    assert "TARGET-SECRET" not in request_text
    assert "GRADING-SECRET" not in request_text
    assert "PUBLIC-SECRET" not in request_text
    assert "PRIOR-STAGE-SECRET" not in request_text
    assert request["body"]["input"] == (
        "CONFIRMED SCOPE (verbatim):\nSCOPE-SECRET\n\n"
        "QUESTION (verbatim):\nQ-UNIQUE"
    )
    assert result["output"] == {"answer_present": True, "answer_text": "独立答案"}
    assert independent is not None
    assert independent.text() == "独立答案"
    stage_run = next(
        run
        for run in db.stage_runs(app_config.database_path, exam_id)
        if run["id"] == result["stage_run_id"]
    )
    material_roles = db.material_roles(app_config.database_path, exam_id)
    assert {
        material_roles[material_id]
        for material_id in stage_run["input_material_ids"]
    } == {"question", "scope"}
    assert stage_run["input_material_ids"] == [
        question.id,
        db.get_material(app_config.database_path, exam_id, "scope").id,
    ]

    with sqlite3.connect(app_config.database_path) as connection:
        row = connection.execute(
            "SELECT provider, model, reasoning_json, request_json, response_json, "
            "input_tokens, output_tokens, duration_ms, actual_cost_usd "
            "FROM llm_calls"
        ).fetchone()
    assert row[:3] == ("ollama", "test-model", '"on"')
    assert "Q-UNIQUE" in row[3]
    assert "output_text" in row[4]
    assert row[5:8] == (12, 7, 25)
    assert row[8] == 0.0


def test_m0_m1_share_contract_and_differ_only_by_independent_answer(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(
        app_config, exam_id, "independent_answer", "b.tex", "B-UNIQUE"
    )
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )
    client = FakeClient()

    result = compare_m0_m1(
        app_config, exam_id, client_factory=fake_factory(client)
    )
    m0_request, m1_request = [
        json.loads(item)["body"] for item in client.requests
    ]

    expected_subquestions = [
        {
            "subquestion_number": 1,
            "question_validity": {
                "judgment": "valid",
                "mathematical_reason": "条件に矛盾はない。",
            },
            "target_answer_correctness": {
                "judgment": "correct",
                "mathematical_reason": "式変形が正しい。",
            },
        },
        {
            "subquestion_number": 2,
            "question_validity": {
                "judgment": "uncertain",
                "mathematical_reason": "条件の解釈が一意に定まらない。",
            },
            "target_answer_correctness": {
                "judgment": "uncertain",
                "mathematical_reason": "結論を確認できる根拠が不足している。",
            },
        },
    ]
    assert result["M0"] == result["M1"] == {"subquestions": expected_subquestions}
    assert "Q-UNIQUE" in m0_request["input"]
    assert "A-UNIQUE" in m0_request["input"]
    assert "B-UNIQUE" not in m0_request["input"]
    assert "B-UNIQUE" in m1_request["input"]
    assert "Do not use A or B as evidence" in m0_request["system"]
    assert "If Q is invalid" in m0_request["system"]
    assert "do not let b affect question_validity" in m1_request["system"].lower()
    assert "do not assume b is correct" in m1_request["system"].lower()
    assert "completed Stage 1 result counted 2 subquestions" in m0_request["system"]
    for key in ("model", "stage", "system", "schema", "reasoning", "max_output_tokens"):
        assert m0_request[key] == m1_request[key]

    runs = db.stage_runs(app_config.database_path, exam_id)
    assert [(run["stage"], run["variant"], run["status"]) for run in runs] == [
        ("stage2", None, "completed"),
        ("stage1", None, "completed"),
        ("stage5a", "M0", "completed"),
        ("stage5a", "M1", "completed"),
    ]
    report = run_stage(app_config, exam_id, "stage6")["output"]
    assert report["m0_m1_conditions_match"] is True
    assert report["question_count"] == 2
    assert report["question_validity_summary"]["M0"] == {
        "valid": 1,
        "invalid": 0,
        "uncertain": 1,
    }
    assert report["target_answer_correctness_summary"]["M0"] == {
        "correct": 1,
        "incorrect": 0,
        "uncertain": 1,
    }
    assert report["m0_m1_comparison"] == {
        "compared_subquestions": 2,
        "question_validity": {
            "same_judgment": 2,
            "changed_judgment": 0,
            "changed_numbers": [],
        },
        "target_answer_correctness": {
            "same_judgment": 2,
            "changed_judgment": 0,
            "changed_numbers": [],
        },
    }
    assert report["integrity_errors"] == []
    assert report["historical_integrity_warnings"] == []


def test_direct_mode_skips_b_stages_and_reports_m0_read_only(
    app_config, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = replace(app_config, pipeline_mode="direct")
    db.initialize(config.database_path, config.pipeline_mode)
    exam_id = db.create_exam(config.database_path, "Direct sample")
    add_text(config, exam_id, "question", "q.tex", "Q-DIRECT")
    add_text(config, exam_id, "target_answer", "a.tex", "A-DIRECT")
    add_text(config, exam_id, "scope", "scope.txt", "SCOPE-DIRECT")
    client = FakeClient()

    for stage, variant in (
        ("stage2", None),
        ("stage5a", "M1"),
        ("stage5b", None),
    ):
        with pytest.raises(StageInputError, match="unavailable in direct mode"):
            run_stage(
                config,
                exam_id,
                stage,
                variant,
                client_factory=fake_factory(client),
            )
    with pytest.raises(StageInputError, match="unavailable in direct mode"):
        compare_m0_m1(config, exam_id, client_factory=fake_factory(client))

    run_stage(config, exam_id, "stage1", client_factory=fake_factory(client))
    run_stage(config, exam_id, "stage3", client_factory=fake_factory(client))
    run_stage(config, exam_id, "stage4", client_factory=fake_factory(client))
    m0 = run_stage(
        config, exam_id, "stage5a", "M0", client_factory=fake_factory(client)
    )
    report = run_stage(config, exam_id, "stage6")["output"]

    assert len(client.requests) == 5
    assert m0["output"]["subquestions"][0]["question_validity"]["judgment"] == "valid"
    assert (
        m0["output"]["subquestions"][0]["target_answer_correctness"]["judgment"]
        == "correct"
    )
    stage_runs = db.stage_runs(config.database_path, exam_id)
    assert {run["stage"] for run in stage_runs} == {
        "stage1",
        "stage3",
        "stage3_scope",
        "stage3_d8",
        "stage4",
        "stage5a",
        "stage6",
    }
    stage3_run = next(run for run in stage_runs if run["stage"] == "stage3")
    roles = db.material_roles(config.database_path, exam_id)
    stage3_roles = {roles[item] for item in stage3_run["input_material_ids"]}
    stage3_scope_request = json.loads(client.requests[1])["body"]["input"]
    stage3_d8_request = json.loads(client.requests[2])["body"]["input"]
    assert stage3_roles == {"question", "scope", "target_answer"}
    assert "B-DIRECT" not in stage3_scope_request
    assert "B-DIRECT" not in stage3_d8_request
    assert "B-DIRECT" not in client.requests[3]
    assert report["mode"] == "direct"
    assert report["completion"] == "complete"
    assert report["execution_status"] == "success"
    assert "stage3_scope" not in report["stages"]
    assert "stage3_d8" not in report["stages"]
    assert report["execution_status_reasons"]
    markdown = render_markdown(report)
    assert "Execution status: **success**" in markdown
    legacy_report = dict(report)
    legacy_report.pop("execution_status")
    legacy_report.pop("execution_status_reasons")
    legacy_report.pop("mode")
    assert "Execution status:" not in render_markdown(legacy_report)
    assert "Mode: **standard**" in render_markdown(legacy_report)
    assert report["question_validity_summary"]["M0"]["valid"] == 1
    assert report["target_answer_correctness_summary"]["M0"]["correct"] == 1
    assert report["subquestion_results"][0]["question_validity"]["M0"] == {
        "judgment": "valid",
        "mathematical_reason": "条件に矛盾はない。",
    }
    assert report["subquestion_results"][0]["target_answer_correctness"]["M0"] == {
        "judgment": "correct",
        "mathematical_reason": "式変形が正しい。",
    }
    assert report["question_validity_summary"]["M1"] is None
    assert report["independent_answer_summary"] is None

    monkeypatch.setattr(cli, "load_config", lambda _: config)
    args = cli.build_parser().parse_args(
        [
            "--config",
            str(config.path),
            "report",
            "--exam-id",
            exam_id,
        ]
    )
    before = hashlib.sha256(config.database_path.read_bytes()).hexdigest()
    assert cli.run_command(args) == 0
    output = capsys.readouterr().out
    assert "Mode: **direct**" in output
    assert "Completion: **complete**" in output
    assert "Execution status: **success**" in output
    assert hashlib.sha256(config.database_path.read_bytes()).hexdigest() == before


def test_direct_mode_rejects_standard_database_for_direct_run(app_config) -> None:
    db.initialize(app_config.database_path, "standard")
    exam_id = db.create_exam(app_config.database_path, "Standard sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-UNIQUE")
    direct_config = replace(app_config, pipeline_mode="direct")
    client = FakeClient()
    before = hashlib.sha256(app_config.database_path.read_bytes()).hexdigest()

    with pytest.raises(RuntimeError, match="locked to standard mode"):
        run_stage(
            direct_config,
            exam_id,
            "stage3",
            client_factory=fake_factory(client),
        )

    assert client.requests == []
    assert hashlib.sha256(app_config.database_path.read_bytes()).hexdigest() == before


def test_stage6_compares_question_validity_and_answer_correctness_separately(
    app_config,
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(app_config, exam_id, "independent_answer", "b.tex", "B-UNIQUE")
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )
    m0 = {
        "subquestions": [
            {
                "subquestion_number": 1,
                "question_validity": {
                    "judgment": "valid",
                    "mathematical_reason": "条件が整合している。",
                },
                "target_answer_correctness": {
                    "judgment": "correct",
                    "mathematical_reason": "計算が正しい。",
                },
            },
            {
                "subquestion_number": 2,
                "question_validity": {
                    "judgment": "valid",
                    "mathematical_reason": "解が存在する。",
                },
                "target_answer_correctness": {
                    "judgment": "incorrect",
                    "mathematical_reason": "符号を誤っている。",
                },
            },
        ]
    }
    m1 = {
        "subquestions": [
            {
                "subquestion_number": 1,
                "question_validity": {
                    "judgment": "invalid",
                    "mathematical_reason": "与条件が互いに矛盾する。",
                },
                "target_answer_correctness": {
                    "judgment": "uncertain",
                    "mathematical_reason": "問題が不成立のため正誤を判定できない。",
                },
            },
            {
                "subquestion_number": 2,
                "question_validity": {
                    "judgment": "valid",
                    "mathematical_reason": "解が存在する。",
                },
                "target_answer_correctness": {
                    "judgment": "incorrect",
                    "mathematical_reason": "符号を誤っている。",
                },
            },
        ]
    }
    client = FakeClient(outputs=[m0, m1])
    compare_m0_m1(app_config, exam_id, client_factory=fake_factory(client))

    report = run_stage(app_config, exam_id, "stage6")["output"]

    comparison = report["m0_m1_comparison"]
    assert comparison["question_validity"] == {
        "same_judgment": 1,
        "changed_judgment": 1,
        "changed_numbers": [1],
    }
    assert comparison["target_answer_correctness"] == {
        "same_judgment": 1,
        "changed_judgment": 1,
        "changed_numbers": [1],
    }
    first = report["subquestion_results"][0]
    assert first["question_validity"]["M0"]["judgment"] == "valid"
    assert first["question_validity"]["M1"]["judgment"] == "invalid"
    assert first["target_answer_correctness"]["M0"]["judgment"] == "correct"
    assert first["target_answer_correctness"]["M1"]["judgment"] == "uncertain"


def test_stage6_rejects_mismatched_m0_m1_model_conditions(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(app_config, exam_id, "independent_answer", "b.tex", "B-UNIQUE")
    client = FakeClient()
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )
    compare_m0_m1(app_config, exam_id, client_factory=fake_factory(client))

    with sqlite3.connect(app_config.database_path) as connection:
        m1_run = connection.execute(
            "SELECT id FROM stage_runs WHERE exam_id=? AND stage='stage5a' "
            "AND variant='M1'",
            (exam_id,),
        ).fetchone()[0]
        request = connection.execute(
            "SELECT request_json FROM llm_calls WHERE stage_run_id=?", (m1_run,)
        ).fetchone()[0]
        request_value = json.loads(request)
        request_value["body"]["options"]["num_ctx"] += 1
        connection.execute(
            "UPDATE llm_calls SET request_json=? WHERE stage_run_id=?",
            (json.dumps(request_value), m1_run),
        )

    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["m0_m1_conditions_match"] is False
    assert report["completion"] == "integrity_error"
    assert any("M0/M1" in error for error in report["integrity_errors"])


def test_stage5a_rejects_count_mismatch_with_stage1(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )
    incomplete_output = {
        "subquestions": [
            {
                "subquestion_number": 1,
                "question_validity": {
                    "judgment": "valid",
                    "mathematical_reason": "問題文は整合している。",
                },
                "target_answer_correctness": {
                    "judgment": "correct",
                    "mathematical_reason": "一つ目は正しい。",
                },
            }
        ]
    }
    client = FakeClient(
        outputs=[incomplete_output, _stage5a_output([1, 2])]
    )
    result = run_stage(
        app_config,
        exam_id,
        "stage5a",
        "M0",
        client_factory=fake_factory(client),
    )
    completed_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert completed_run["status"] == "completed"
    assert len(recorded_calls(app_config.database_path, completed_run["id"])) == 2
    assert client.completed == 2
    assert result["output"]["subquestions"] == _stage5a_output([1, 2])["subquestions"]


def test_stage5b_is_independent_of_target_and_stage5a(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-SECRET")
    add_text(
        app_config, exam_id, "independent_answer", "b.tex", "B-UNIQUE"
    )
    client = FakeClient()
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )

    run_stage(app_config, exam_id, "stage5b", client_factory=fake_factory(client))
    request_text = client.requests[0]

    assert "Q-UNIQUE" in request_text
    assert "B-UNIQUE" in request_text
    assert "A-SECRET" not in request_text
    assert "A-SECRET" not in client.requests[0]
    request = json.loads(request_text)["body"]
    assert "AI INDEPENDENT ANSWER (verbatim):\nB-UNIQUE" in request["input"]


def test_stage5b_contract_remains_per_subquestion_and_checks_stage1_count(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "independent_answer", "b.tex", "B-UNIQUE")
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )
    incomplete_output = {
        "subquestions": [
            {
                "subquestion_number": 1,
                "judgment": "correct",
                "mathematical_reason": "一つ目は正しい。",
            }
        ]
    }

    client = FakeClient(outputs=[incomplete_output])
    run_stage(
        app_config,
        exam_id,
        "stage5b",
        client_factory=fake_factory(client),
    )

    completed_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert completed_run["status"] == "completed"
    assert len(recorded_calls(app_config.database_path, completed_run["id"])) == 2
    assert client.completed == 2


@pytest.mark.parametrize(
    ("stage", "variant", "invalid_output", "valid_output", "expected_numbers"),
    [
        pytest.param(
            "stage5a",
            "M1",
            _stage5a_output([1, 2, 3], [1, 2, 1]),
            _stage5a_output([1, 2]),
            [1, 2],
            id="r7z01-m1-extra-duplicate",
        ),
        pytest.param(
            "stage5a",
            "M0",
            _stage5a_output([1, 2, 3, 4], [1, 2, 1, 2]),
            _stage5a_output([1, 2]),
            [1, 2],
            id="r7k02-m0-duplicate-pairs",
        ),
        pytest.param(
            "stage5b",
            None,
            _stage5b_output([1]),
            _stage5b_output([1, 2]),
            [1, 2],
            id="mutation-p04-stage5b-omitted-second",
        ),
    ],
)
def test_stage5_retries_actual_subquestion_alignment_patterns_and_audits_attempts(
    app_config,
    stage: str,
    variant: str | None,
    invalid_output: dict,
    valid_output: dict,
    expected_numbers: list[int],
) -> None:
    exam_id = _prepare_stage5_case(app_config, stage, variant)
    client = FakeClient(outputs=[invalid_output, valid_output])

    if variant is None:
        result = run_stage(
            app_config,
            exam_id,
            stage,
            client_factory=fake_factory(client),
        )
    else:
        result = run_stage(
            app_config,
            exam_id,
            stage,
            variant,
            client_factory=fake_factory(client),
        )

    stage_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert stage_run["status"] == "completed"
    assert result["output"] == valid_output
    assert client.completed == 2
    assert len(client.requests) == 2
    assert len(client.llm_requests) == 2
    request_values = [json.loads(value)["body"] for value in client.requests]
    original_count_instruction = (
        f"Return exactly {len(expected_numbers)} subquestion judgments, numbered "
        f"1 through {len(expected_numbers)}."
    )
    assert all(
        original_count_instruction in request["system"]
        for request in request_values
    )
    assert (
        "Previous Stage 5 output failed subquestion alignment"
        in request_values[1]["system"]
    )
    assert str(expected_numbers) in request_values[1]["system"]
    actual_numbers = [
        item["subquestion_number"]
        for item in invalid_output["subquestions"]
    ]
    assert str(actual_numbers) in request_values[1]["system"]
    if stage == "stage5a" and variant == "M0":
        assert all("B-COUNT-TEST" not in request["input"] for request in request_values)
    elif stage == "stage5a" and variant == "M1":
        assert all("B-COUNT-TEST" in request["input"] for request in request_values)
    else:
        assert all("B-COUNT-TEST" in request["input"] for request in request_values)
        assert all("A-COUNT-TEST" not in request["input"] for request in request_values)
    request_settings = {
        (
            request.model,
            request.reasoning,
            request.temperature,
            request.max_input_tokens,
            request.max_output_tokens,
            request.structured_output,
        )
        for request in client.llm_requests
    }
    assert len(request_settings) == 1

    with sqlite3.connect(app_config.database_path) as connection:
        calls = connection.execute(
            """
            SELECT status,error,request_json,response_json,input_tokens,output_tokens
            FROM llm_calls WHERE stage_run_id=? ORDER BY created_at,id
            """,
            (stage_run["id"],),
        ).fetchall()
    assert len(calls) == 2
    assert [call[0] for call in calls] == ["failed", "completed"]
    assert "expected subquestion numbers" in calls[0][1]
    assert calls[1][1] is None
    assert all(call[3] is not None for call in calls)
    assert all(call[4:] == (12, 7) for call in calls)


def test_stage5_alignment_retry_stops_after_three_attempts_and_persists_all(
    app_config,
) -> None:
    exam_id = _prepare_stage5_case(app_config, "stage5b", None)
    invalid_output = _stage5b_output([1])
    client = FakeClient(outputs=[invalid_output, invalid_output, invalid_output])

    with pytest.raises(StageOutputError, match="after 3 output attempts"):
        run_stage(
            app_config,
            exam_id,
            "stage5b",
            client_factory=fake_factory(client),
        )

    failed_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert failed_run["status"] == "failed"
    assert client.completed == 3
    with sqlite3.connect(app_config.database_path) as connection:
        calls = connection.execute(
            """
            SELECT status,error,request_json,response_json
            FROM llm_calls WHERE stage_run_id=? ORDER BY created_at,id
            """,
            (failed_run["id"],),
        ).fetchall()
    assert len(calls) == 3
    assert [call[0] for call in calls] == ["failed"] * 3
    assert all("expected subquestion numbers" in call[1] for call in calls)
    assert all(call[3] is not None for call in calls)
    assert "Previous Stage 5 output failed" in json.loads(calls[2][2])["body"]["system"]


def test_stage5_does_not_retry_non_alignment_output_errors(app_config) -> None:
    exam_id = _prepare_stage5_case(app_config, "stage5a", "M0")
    invalid_output = _stage5a_output([1, 2])
    invalid_output["subquestions"][0]["question_validity"]["mathematical_reason"] = ""
    client = FakeClient(outputs=[invalid_output, _stage5a_output([1, 2])])

    with pytest.raises(StageOutputError, match="mathematical_reason must be non-empty"):
        run_stage(
            app_config,
            exam_id,
            "stage5a",
            "M0",
            client_factory=fake_factory(client),
        )

    failed_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert failed_run["status"] == "failed"
    assert client.completed == 1
    assert len(recorded_calls(app_config.database_path, failed_run["id"])) == 1


def test_stage3_receives_full_materials_and_scope_roles(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(
        app_config, exam_id, "independent_answer", "b.tex", "B-UNIQUE"
    )
    add_text(
        app_config,
        exam_id,
        "curriculum",
        "d8_reference.md",
        "D8 TEST CURRICULUM\n",
    )
    client = FakeClient()

    result = run_stage(
        app_config, exam_id, "stage3", client_factory=fake_factory(client)
    )
    scope_request = json.loads(client.requests[0])["body"]["input"]
    d8_request = json.loads(client.requests[1])["body"]["input"]

    for text in ("Q-UNIQUE", "SCOPE-UNIQUE", "A-UNIQUE"):
        assert text in scope_request
    assert "B-UNIQUE" not in scope_request
    assert "CURRICULUM" not in scope_request
    for text in ("Q-UNIQUE", "A-UNIQUE", "B-UNIQUE", "CURRICULUM"):
        assert text in d8_request
    assert "SCOPE-UNIQUE" not in d8_request

    runs = db.stage_runs(app_config.database_path, exam_id)
    parent = next(run for run in runs if run["id"] == result["stage_run_id"])
    child_runs = {
        run["stage"]: run
        for run in runs
        if run["variant"] == parent["id"]
    }
    roles_by_material = db.material_roles(app_config.database_path, exam_id)
    child_inputs = {
        run["stage"]: {
            roles_by_material[material_id]
            for material_id in run["input_material_ids"]
        }
        for run in child_runs.values()
    }
    assert child_inputs["stage3_scope"] == {
        "question",
        "scope",
        "target_answer",
    }
    assert child_inputs["stage3_d8"] == {
        "question",
        "target_answer",
        "independent_answer",
        "curriculum",
    }
    assert len(
        recorded_calls(
            app_config.database_path,
            child_runs["stage3_scope"]["id"],
        )
    ) == 1
    assert len(
        recorded_calls(
            app_config.database_path,
            child_runs["stage3_d8"]["id"],
        )
    ) == 1


def test_stage4_receives_the_complete_question_without_answers(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "R7 sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-SECRET")
    client = FakeClient()

    run_stage(app_config, exam_id, "stage4", client_factory=fake_factory(client))
    request = json.loads(client.requests[0])["body"]

    assert "Q-UNIQUE" in request["input"]
    assert "A-SECRET" not in request["input"]


def test_unpermitted_cloud_exam_is_blocked_before_provider_call(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "unreleased")
    add_text(app_config, exam_id, "question", "q.tex", "UNRELEASED-QUESTION")
    app_config.stages["stage1"] = StageSettings(
        provider="openai",
        model="test-cloud-model",
        max_input_tokens=16384,
        max_output_tokens=128,
        structured_output="json_schema",
        reasoning=None,
        input_price_per_million=1.0,
        output_price_per_million=1.0,
    )
    client = FakeClient()

    with pytest.raises(BudgetError, match="not explicitly permitted"):
        run_stage(
            app_config, exam_id, "stage1", client_factory=fake_factory(client)
        )

    assert client.completed == 0
    runs = db.stage_runs(app_config.database_path, exam_id)
    assert runs[-1]["status"] == "blocked"
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


def test_cloud_cost_and_call_caps_block_without_reservation(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(
        app_config.database_path,
        "released",
        cloud_allowed=True,
        cloud_permission_note="Published exam",
    )
    add_text(app_config, exam_id, "question", "q.tex", "Q")
    app_config.stages["stage1"] = StageSettings(
        provider="openai",
        model="test-cloud-model",
        max_input_tokens=16384,
        max_output_tokens=128,
        structured_output="json_schema",
        reasoning=None,
        input_price_per_million=1.0,
        output_price_per_million=1.0,
    )
    client = FakeClient()

    with pytest.raises(BudgetError, match="budget is disabled"):
        run_stage(
            app_config, exam_id, "stage1", client_factory=fake_factory(client)
        )

    assert client.completed == 0
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


def test_cloud_call_records_usage_cost_and_enforces_call_cap(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(
        app_config.database_path,
        "released",
        cloud_allowed=True,
        cloud_permission_note="Published exam",
    )
    add_text(app_config, exam_id, "question", "q.tex", "Q")
    app_config.stages["stage1"] = StageSettings(
        provider="openai",
        model="test-cloud-model",
        max_input_tokens=16384,
        max_output_tokens=128,
        structured_output="json_schema",
        reasoning="low",
        input_price_per_million=1.0,
        output_price_per_million=2.0,
    )
    app_config = replace(
        app_config, max_cloud_calls=1, max_cloud_cost_usd=1.0
    )
    client = FakeClient()

    run_stage(app_config, exam_id, "stage1", client_factory=fake_factory(client))
    with pytest.raises(BudgetError, match="call limit reached"):
        run_stage(app_config, exam_id, "stage1", client_factory=fake_factory(client))

    assert client.completed == 1
    with sqlite3.connect(app_config.database_path) as connection:
        row = connection.execute(
            "SELECT provider, model, input_tokens, output_tokens, "
            "reserved_cost_usd, actual_cost_usd, duration_ms, status "
            "FROM llm_calls"
        ).fetchone()
    assert row[:4] == ("openai", "test-cloud-model", 12, 7)
    assert row[4] is not None and row[4] > 0
    assert row[5] == pytest.approx((12 + 14) / 1_000_000)
    assert row[6:] == (25, "completed")


def test_configured_input_limit_blocks_before_any_provider_call(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    app_config.stages["stage1"] = StageSettings(
        provider="ollama",
        model="test-model",
        max_input_tokens=1,
        max_output_tokens=128,
        structured_output="json_schema",
        reasoning=None,
        input_price_per_million=None,
        output_price_per_million=None,
    )
    client = FakeClient()

    with pytest.raises(BudgetError, match="input token bound"):
        run_stage(app_config, exam_id, "stage1", client_factory=fake_factory(client))

    assert client.completed == 0
    assert db.stage_runs(app_config.database_path, exam_id)[-1]["status"] == "blocked"
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


def test_output_limit_is_recorded_with_usage_and_explicit_stage_error(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    client = FakeClient(finish_reason="length")

    with pytest.raises(StageOutputError, match="output token limit"):
        run_stage(app_config, exam_id, "stage1", client_factory=fake_factory(client))

    with sqlite3.connect(app_config.database_path) as connection:
        call = connection.execute(
            "SELECT input_tokens, output_tokens, status FROM llm_calls"
        ).fetchone()
    assert call == (12, 7, "completed")
    assert db.stage_runs(app_config.database_path, exam_id)[-1]["status"] == "failed"


def test_stage6_reports_missing_required_stages_without_math_fallback(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    client = FakeClient()
    run_stage(app_config, exam_id, "stage1", client_factory=fake_factory(client))

    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "incomplete"
    assert report["missing_required_stages"] == ["stage3", "stage4", "stage5a"]
    assert report["stages"]["stage2"] == []
    assert report["integrity_errors"] == []
    assert report["execution_status"] == "failed"


def test_stage6_execution_status_standard_success(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "Standard success")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-UNIQUE")
    client = FakeClient()

    for stage in ("stage1", "stage2", "stage3", "stage4"):
        run_stage(
            app_config, exam_id, stage, client_factory=fake_factory(client)
        )
    run_stage(
        app_config, exam_id, "stage5a", "M0", client_factory=fake_factory(client)
    )
    run_stage(
        app_config, exam_id, "stage5a", "M1", client_factory=fake_factory(client)
    )
    run_stage(app_config, exam_id, "stage5b", client_factory=fake_factory(client))
    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "complete"
    assert report["execution_status"] == "success"
    assert any("current independent answer B" in reason for reason in report[
        "execution_status_reasons"
    ])


def test_stage6_execution_status_is_partial_after_all_stage2_retries_fail(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "Standard partial")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-UNIQUE")
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )
    stage2_client = TimeoutSequenceClient(timeout_attempts=3)
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)
    with pytest.raises(ProviderError, match="timed out"):
        run_stage(
            app_config,
            exam_id,
            "stage2",
            client_factory=fake_factory(stage2_client),
        )
    for stage in ("stage3", "stage4"):
        run_stage(
            app_config, exam_id, stage, client_factory=fake_factory(FakeClient())
        )
    run_stage(
        app_config, exam_id, "stage5a", "M0", client_factory=fake_factory(FakeClient())
    )
    report = run_stage(app_config, exam_id, "stage6")["output"]
    stage2_run = next(
        run for run in db.stage_runs(app_config.database_path, exam_id)
        if run["stage"] == "stage2"
    )
    calls = recorded_calls(app_config.database_path, stage2_run["id"])

    assert report["completion"] == "complete"
    assert report["execution_status"] == "partial"
    assert len(calls) == 3
    assert all(call[0] == "failed" for call in calls)
    assert any("Stage 2 did not complete" in reason for reason in report[
        "execution_status_reasons"
    ])
    assert any(
        "no current independent answer b" in reason.lower()
        for reason in report["execution_status_reasons"]
    )
    assert report["stages"]["stage5a"][0]["variant"] == "M0"
    assert report["stages"]["stage5b"] == []


def test_stage6_normal_retry_success_keeps_failed_attempt_and_reports_success(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "Standard retry success")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-UNIQUE")
    client = FakeClient()
    run_stage(app_config, exam_id, "stage1", client_factory=fake_factory(client))
    stage2_client = TimeoutSequenceClient(timeout_attempts=1)
    monkeypatch.setattr("examchecker_v2.pipeline._wait_for_retry", lambda _: None)
    run_stage(
        app_config, exam_id, "stage2", client_factory=fake_factory(stage2_client)
    )
    for stage in ("stage3", "stage4"):
        run_stage(app_config, exam_id, stage, client_factory=fake_factory(client))
    run_stage(
        app_config, exam_id, "stage5a", "M0", client_factory=fake_factory(client)
    )
    run_stage(
        app_config, exam_id, "stage5a", "M1", client_factory=fake_factory(client)
    )
    run_stage(app_config, exam_id, "stage5b", client_factory=fake_factory(client))
    report = run_stage(app_config, exam_id, "stage6")["output"]
    stage2_run = next(
        run for run in db.stage_runs(app_config.database_path, exam_id)
        if run["stage"] == "stage2"
    )
    calls = recorded_calls(app_config.database_path, stage2_run["id"])

    assert report["completion"] == "complete"
    assert report["execution_status"] == "success"
    assert [call[0] for call in calls] == ["failed", "completed"]
    assert "retry scheduled after" in calls[0][1]


def test_stage6_standard_answer_absent_is_partial_not_success(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "Standard without B")
    add_text(app_config, exam_id, "question", "q.tex", "Q-UNIQUE")
    add_text(app_config, exam_id, "target_answer", "a.tex", "A-UNIQUE")
    add_text(app_config, exam_id, "scope", "scope.txt", "SCOPE-UNIQUE")
    run_stage(
        app_config, exam_id, "stage1", client_factory=fake_factory(FakeClient())
    )
    run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=fake_factory(
            FakeClient(outputs=[{"answer_present": False, "answer_text": None}])
        ),
    )
    for stage in ("stage3", "stage4"):
        run_stage(
            app_config, exam_id, stage, client_factory=fake_factory(FakeClient())
        )
    run_stage(
        app_config, exam_id, "stage5a", "M0", client_factory=fake_factory(FakeClient())
    )
    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "complete"
    assert report["execution_status"] == "partial"
    assert any("answer_present=false" in reason for reason in report[
        "execution_status_reasons"
    ])


def test_stage6_detects_answer_role_leakage(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    target_id = db.add_material(
        app_config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain",
        b"target",
    )
    run_id = db.create_stage_run(
        app_config.database_path, exam_id, "stage5b", None, [target_id]
    )
    db.finish_stage_run(
        app_config.database_path,
        run_id,
        "completed",
        output={"verdict": "pass", "findings": []},
    )

    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "integrity_error"
    assert any(
        "forbidden input roles: target_answer" in error
        for error in report["integrity_errors"]
    )


def test_stage6_detects_public_answer_in_any_stage3_input(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    question_id = db.add_material(
        app_config.database_path, exam_id, "question", "q.tex", "text/x-tex", b"Q"
    )
    scope_id = db.add_material(
        app_config.database_path, exam_id, "scope", "scope.txt", "text/plain", b"S"
    )
    with db.connection(app_config.database_path) as connection:
        public_id = uuid.uuid4().hex
        connection.execute(
            "INSERT INTO materials (id,exam_id,role,filename,media_type,content,sha256,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                public_id,
                exam_id,
                "public_answer",
                "answer.tex",
                "text/x-tex",
                b"public",
                hashlib.sha256(b"public").hexdigest(),
                "2026-11-09T00:00:00+00:00",
            ),
        )
    run_id = db.create_stage_run(
        app_config.database_path,
        exam_id,
        "stage3",
        None,
        [question_id, scope_id, public_id],
    )
    db.finish_stage_run(
        app_config.database_path,
        run_id,
        "completed",
        output={"verdict": "pass", "findings": []},
    )

    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "integrity_error"
    assert any(
        "forbidden input roles: public_answer" in error
        for error in report["integrity_errors"]
    )
