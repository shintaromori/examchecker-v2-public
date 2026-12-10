from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import replace

import pytest

from examchecker_v2 import db, providers
from examchecker_v2.models import StageInputError
from examchecker_v2.pipeline import run_stage
from examchecker_v2.providers import OllamaClient, OpenAIClient
from examchecker_v2.stages.contracts import STAGE2_SCHEMA
from tests.support import FakeClient


def _add(
    app_config, exam_id: str, role: str, filename: str, content: bytes
) -> str:
    if role == "target_answer":
        filename = "target_answer.tex"
    return db.add_material(
        app_config.database_path,
        exam_id,
        role,
        filename,
        "text/plain; charset=utf-8",
        content,
    )


def _new_exam(app_config, scope: bytes | None = b"Algebra") -> tuple[str, str]:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "Stage 2 SCOPE test")
    question_id = _add(app_config, exam_id, "question", "question.tex", b"Q-INPUT")
    if scope is not None:
        _add(app_config, exam_id, "scope", "scope.txt", scope)
    return exam_id, question_id


def _factory(client: FakeClient):
    return lambda _config, _settings: client


def test_stage2_payload_records_question_scope_and_excludes_other_materials(
    app_config,
) -> None:
    exam_id, question_id = _new_exam(app_config, b"SCOPE-INPUT")
    scope = db.get_material(app_config.database_path, exam_id, "scope")
    assert scope is not None
    _add(app_config, exam_id, "target_answer", "target_answer.tex", b"A-SECRET")
    _add(app_config, exam_id, "grading", "grading.txt", b"GRADING-SECRET")
    with pytest.raises(ValueError, match="unsupported material role"):
        _add(app_config, exam_id, "public_answer", "public.txt", b"PUBLIC-SECRET")
    prior_run_id = db.create_stage_run(
        app_config.database_path, exam_id, "stage1", None, [question_id]
    )
    db.finish_stage_run(
        app_config.database_path,
        prior_run_id,
        "completed",
        output={"prior_result": "PRIOR-STAGE-SECRET"},
    )
    client = FakeClient()

    run_result = run_stage(
        app_config, exam_id, "stage2", client_factory=_factory(client)
    )

    request = json.loads(client.requests[0])
    assert request["body"]["input"] == (
        "CONFIRMED SCOPE (verbatim):\nSCOPE-INPUT\n\n"
        "QUESTION (verbatim):\nQ-INPUT"
    )
    assert "Q-INPUT" in client.requests[0]
    assert "SCOPE-INPUT" in client.requests[0]
    for forbidden in (
        "A-SECRET",
        "GRADING-SECRET",
        "PUBLIC-SECRET",
        "PRIOR-STAGE-SECRET",
    ):
        assert forbidden not in client.requests[0]
    assert request["body"]["schema"] == STAGE2_SCHEMA
    assert STAGE2_SCHEMA == {
        "type": "object",
        "properties": {
            "answer_present": {"type": "boolean"},
            "answer_text": {"type": ["string", "null"]},
        },
        "required": ["answer_present", "answer_text"],
        "additionalProperties": False,
    }

    run = next(
        item
        for item in db.stage_runs(app_config.database_path, exam_id)
        if item["id"] == run_result["stage_run_id"]
    )
    assert run["input_material_ids"] == [question_id, scope.id]
    assert [
        db.material_roles(app_config.database_path, exam_id)[material_id]
        for material_id in run["input_material_ids"]
    ] == ["question", "scope"]
    loaded_question = db.get_material(app_config.database_path, exam_id, "question")
    loaded_scope = db.get_material(app_config.database_path, exam_id, "scope")
    assert loaded_question is not None and loaded_scope is not None
    assert loaded_question.sha256 == hashlib.sha256(b"Q-INPUT").hexdigest()
    assert loaded_scope.sha256 == hashlib.sha256(b"SCOPE-INPUT").hexdigest()
    call = db.llm_call_for_run(app_config.database_path, run_result["stage_run_id"])
    assert call is not None
    assert json.loads(call["request_json"]) == request


@pytest.mark.parametrize(
    "scope_content",
    [b"", b" \t\r\n ", b"\xff", b"scope\x00text"],
)
def test_stage2_rejects_empty_or_invalid_scope_without_calling_llm(
    app_config, scope_content: bytes
) -> None:
    exam_id, question_id = _new_exam(app_config, scope_content)
    client = FakeClient()

    with pytest.raises(StageInputError):
        run_stage(app_config, exam_id, "stage2", client_factory=_factory(client))

    assert client.requests == []
    scope = db.get_material(app_config.database_path, exam_id, "scope")
    assert scope is not None
    stage2_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert stage2_run["input_material_ids"] == [question_id, scope.id]
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


def test_stage2_without_registered_scope_does_not_call_llm(app_config) -> None:
    exam_id, question_id = _new_exam(app_config, scope=None)
    client = FakeClient()

    with pytest.raises(StageInputError):
        run_stage(app_config, exam_id, "stage2", client_factory=_factory(client))

    assert client.requests == []
    stage2_run = db.stage_runs(app_config.database_path, exam_id)[-1]
    assert stage2_run["input_material_ids"] == [question_id]
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


class _FakeResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.status = 200

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.content


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_stage2_fake_http_payload_contains_question_and_scope(
    app_config, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    exam_id, _ = _new_exam(app_config, b"HTTP-SCOPE-INPUT")
    _add(app_config, exam_id, "target_answer", "target_answer.tex", b"HTTP-A-SECRET")
    _add(app_config, exam_id, "grading", "grading.txt", b"HTTP-GRADING-SECRET")
    captured: dict[str, object] = {}
    output = {"answer_present": True, "answer_text": "HTTP-B"}

    if provider == "ollama":
        settings = replace(
            app_config.stages["stage2"], provider="ollama", model="test-model"
        )
        client = OllamaClient(app_config.ollama_url, 1, settings)

        class FakeOpener:
            def open(self, request, timeout):
                captured["body"] = json.loads(request.data.decode("utf-8"))
                captured["timeout"] = timeout
                return _FakeResponse(
                    json.dumps(
                        {
                            "message": {
                                "content": json.dumps(output, ensure_ascii=False)
                            },
                            "prompt_eval_count": 12,
                            "eval_count": 3,
                        }
                    ).encode("utf-8")
                )

        monkeypatch.setattr(
            providers,
            "build_opener",
            lambda _handler: FakeOpener(),
        )
    else:
        settings = replace(
            app_config.stages["stage2"],
            provider="openai",
            model="gpt-6-luna",
            reasoning="low",
            input_price_per_million=0.1,
            output_price_per_million=0.5,
        )
        client = OpenAIClient(
            app_config.openai_url,
            1,
            app_config.openai_api_key_env,
            settings,
        )
        monkeypatch.setenv(app_config.openai_api_key_env, "test-key-not-a-secret")
        db.allow_cloud(app_config.database_path, exam_id, "Fake HTTP test only")
        app_config = replace(
            app_config,
            stages={**app_config.stages, "stage2": settings},
            max_cloud_calls=2,
            max_cloud_cost_usd=1.0,
        )

        def fake_urlopen(request, timeout):
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _FakeResponse(
                json.dumps(
                    {
                        "output_text": json.dumps(output, ensure_ascii=False),
                        "usage": {"input_tokens": 12, "output_tokens": 3},
                    }
                ).encode("utf-8")
            )

        monkeypatch.setattr(providers, "urlopen", fake_urlopen)

    result = run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=lambda _config, _stage_settings: client,
    )

    payload = captured["body"]
    if provider == "ollama":
        content_by_role = {
            message["role"]: message["content"] for message in payload["messages"]
        }
        system = content_by_role["system"]
        user = content_by_role["user"]
    else:
        system = payload["instructions"]
        user = payload["input"]
    assert "Q-INPUT" in user
    assert "HTTP-SCOPE-INPUT" in user
    assert "HTTP-A-SECRET" not in user
    assert "HTTP-GRADING-SECRET" not in user
    assert "target answer" in system.lower()
    assert result["output"] == output

    call = db.llm_call_for_run(app_config.database_path, result["stage_run_id"])
    assert call is not None
    assert json.loads(call["request_json"])["body"] == payload
    assert "test-key-not-a-secret" not in call["request_json"]


def test_scope_change_invalidates_old_answer_and_b_dependent_stage_results(
    app_config,
) -> None:
    exam_id, question_id = _new_exam(app_config, b"OLD-SCOPE")
    _add(app_config, exam_id, "target_answer", "target_answer.tex", b"A")
    run_stage(app_config, exam_id, "stage1", client_factory=_factory(FakeClient()))
    run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(
            FakeClient(
                outputs=[{"answer_present": True, "answer_text": "OLD-B"}]
            )
        ),
    )
    run_stage(app_config, exam_id, "stage3", client_factory=_factory(FakeClient()))
    run_stage(app_config, exam_id, "stage4", client_factory=_factory(FakeClient()))
    run_stage(
        app_config,
        exam_id,
        "stage5a",
        "M0",
        client_factory=_factory(FakeClient()),
    )
    run_stage(
        app_config,
        exam_id,
        "stage5a",
        "M1",
        client_factory=_factory(FakeClient()),
    )
    run_stage(app_config, exam_id, "stage5b", client_factory=_factory(FakeClient()))
    old_scope = db.get_material(app_config.database_path, exam_id, "scope")
    assert old_scope is not None

    _add(app_config, exam_id, "scope", "scope.txt", b"NEW-SCOPE")
    with pytest.raises(KeyError, match="question and scope"):
        db.get_current_independent_answer(
            app_config.database_path, exam_id, question_id
        )
    stale_report = run_stage(app_config, exam_id, "stage6")["output"]
    stale_stages = stale_report["stages"]
    assert stale_report["completion"] == "integrity_error"
    assert stale_stages["stage3"][0]["current_inputs_match"] is False
    assert stale_stages["stage5a"][1]["current_inputs_match"] is False
    assert stale_stages["stage5b"][0]["current_inputs_match"] is False

    blocked_client = FakeClient()
    with pytest.raises(StageInputError):
        run_stage(
            app_config,
            exam_id,
            "stage5b",
            client_factory=_factory(blocked_client),
        )
    assert blocked_client.requests == []

    run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(
            FakeClient(
                outputs=[{"answer_present": True, "answer_text": "NEW-B"}]
            )
        ),
    )
    current_answer = db.get_current_independent_answer(
        app_config.database_path, exam_id, question_id
    )
    assert current_answer.text() == "NEW-B"
    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "integrity_error"
    stages = report["stages"]
    assert stages["stage2"][0]["current_inputs_match"] is True
    assert stages["stage3"][0]["current_inputs_match"] is False
    assert stages["stage4"][0]["current_inputs_match"] is True
    assert stages["stage5a"][0]["current_inputs_match"] is True
    assert stages["stage5a"][1]["current_inputs_match"] is False
    assert stages["stage5b"][0]["status"] == "blocked"
    assert report["m0_m1_conditions_match"] is None
    assert report["m0_m1_comparison"] is None
    assert report["question_validity_summary"]["M0"] is not None
    assert report["question_validity_summary"]["M1"] is None
    assert report["independent_answer_summary"] is None
