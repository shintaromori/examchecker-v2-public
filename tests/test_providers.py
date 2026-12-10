from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import replace
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import ProxyHandler, getproxies

import pytest

from examchecker_v2.models import LLMRequest, ProviderError, StageSettings
from examchecker_v2 import db
from examchecker_v2.pipeline import run_stage
from examchecker_v2.providers import OllamaClient, OpenAIClient


def make_request(
    reasoning: str = "low",
    temperature: float | None = None,
    model: str = "test-model",
) -> LLMRequest:
    return LLMRequest(
        stage="stage1",
        model=model,
        system="count",
        user="Question text",
        schema={"type": "object"},
        structured_output="json_schema",
        reasoning=reasoning,
        max_input_tokens=16384,
        max_output_tokens=300,
        temperature=temperature,
    )


def make_settings(
    provider: str,
    temperature: float | None = None,
    model: str = "test-model",
) -> StageSettings:
    return StageSettings(
        provider=provider,
        model=model,
        max_input_tokens=16384,
        max_output_tokens=300,
        structured_output="json_schema",
        reasoning="low" if provider == "openai" else "on",
        input_price_per_million=1.0,
        output_price_per_million=2.0,
        temperature=temperature,
    )


def test_ollama_maps_supported_options_without_cloud_headers() -> None:
    client = OllamaClient(
        "http://127.0.0.1:11434", 10, make_settings("ollama")
    )
    request_record = json.loads(client.request_json(make_request("on")))
    payload = request_record["body"]

    assert request_record["method"] == "POST"
    assert request_record["url"] == "http://127.0.0.1:11434/api/chat"
    assert payload["model"] == "test-model"
    assert payload["format"] == {"type": "object"}
    assert payload["think"] is True
    assert request_record["client_limits"]["max_input_tokens"] == 16384
    assert request_record["client_limits"]["max_output_tokens"] == 300
    assert request_record["client_limits"]["timeout_seconds"] == 10
    assert payload["options"]["num_ctx"] == 16384 + 300
    assert payload["options"]["num_predict"] == 300
    assert "temperature" not in payload["options"]


@pytest.mark.parametrize("temperature", [0.0, 1.0])
def test_ollama_includes_configured_temperature(temperature: float) -> None:
    client = OllamaClient(
        "http://127.0.0.1:11434", 10, make_settings("ollama", temperature)
    )
    request_record = json.loads(
        client.request_json(make_request("on", temperature))
    )

    assert request_record["body"]["options"]["temperature"] == temperature


def test_stage_temperature_reaches_and_is_recorded_in_ollama_request(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "temperature sample")
    db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain",
        b"Q",
    )
    app_config.stages["stage1"] = replace(
        app_config.stages["stage1"], temperature=0.0
    )
    captured: dict[str, object] = {}

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {
                    "message": {"content": '{"question_count":2}'},
                    "prompt_eval_count": 10,
                    "eval_count": 3,
                }
            ).encode()

    class DirectOpener:
        def open(self, request, timeout):
            captured["body"] = json.loads(request.data.decode())
            captured["timeout"] = timeout
            return FakeResponse()

    def fake_build_opener(handler):
        assert isinstance(handler, ProxyHandler)
        assert handler.proxies == {}
        return DirectOpener()

    monkeypatch.setattr("examchecker_v2.providers.build_opener", fake_build_opener)

    result = run_stage(app_config, exam_id, "stage1")

    assert captured["body"]["options"]["temperature"] == 0
    assert result["output"] == {"question_count": 2}
    with sqlite3.connect(app_config.database_path) as connection:
        request_json, response_json = connection.execute(
            "SELECT request_json,response_json FROM llm_calls"
        ).fetchone()
        output_json = connection.execute(
            "SELECT output_json FROM stage_runs WHERE stage='stage1'"
        ).fetchone()[0]
    request_record = json.loads(request_json)
    assert request_record["body"]["options"]["temperature"] == 0
    assert json.loads(response_json)["message"]["content"] == '{"question_count":2}'
    assert json.loads(output_json) == {"question_count": 2}


def test_openai_rejects_configured_temperature() -> None:
    with pytest.raises(ValueError, match="temperature is not supported"):
        OpenAIClient(
            "https://api.openai.com/v1",
            10,
            "OPENAI_API_KEY",
            make_settings("openai", 0.0),
        )
    client = OpenAIClient(
        "https://api.openai.com/v1",
        10,
        "OPENAI_API_KEY",
        make_settings("openai"),
    )
    with pytest.raises(ValueError, match="temperature is not supported"):
        client.request_json(make_request("low", 0.0))


def test_gpt6_luna_omits_temperature_and_audits_effective_settings() -> None:
    client = OpenAIClient(
        "https://api.openai.com/v1",
        10,
        "OPENAI_API_KEY",
        make_settings("openai", 0.7, model="gpt-6-luna"),
    )
    request_value = json.loads(
        client.request_json(
            make_request("medium", 0.7, model="gpt-6-luna")
        )
    )

    assert request_value["body"]["model"] == "gpt-6-luna"
    assert request_value["body"]["reasoning"] == {"effort": "medium"}
    assert "temperature" not in request_value["body"]
    assert request_value["applied_settings"] == {
        "provider": "openai",
        "model": "gpt-6-luna",
        "reasoning": "medium",
        "configured_temperature": 0.7,
        "temperature": None,
        "temperature_adjustment": "omitted_unsupported_by_model",
        "structured_output": "json_schema",
        "max_input_tokens": 16384,
        "max_output_tokens": 300,
        "input_price_per_million": 1.0,
        "output_price_per_million": 2.0,
    }


def test_ollama_does_not_use_environment_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy_url = "http://127.0.0.1:8123"
    monkeypatch.setenv("http_proxy", proxy_url)
    assert getproxies()["http"] == proxy_url
    opened: list[tuple[str, float]] = []

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {"message": {"content": "{}"}, "prompt_eval_count": 1, "eval_count": 2}
            ).encode()

    class DirectOpener:
        def open(self, request, timeout):
            opened.append((request.full_url, timeout))
            return FakeResponse()

    def fake_build_opener(handler):
        assert isinstance(handler, ProxyHandler)
        assert handler.proxies == {}
        return DirectOpener()

    def unexpected_urlopen(*args, **kwargs):
        raise AssertionError("Ollama must use its proxy-free opener")

    monkeypatch.setattr("examchecker_v2.providers.build_opener", fake_build_opener)
    monkeypatch.setattr("examchecker_v2.providers.urlopen", unexpected_urlopen)

    client = OllamaClient(
        "http://127.0.0.1:11434", 10, make_settings("ollama")
    )
    request = make_request("on")
    result = client.complete(request, client.request_json(request))

    assert opened == [("http://127.0.0.1:11434/api/chat", 10)]
    assert result.text == "{}"


def test_openai_responses_request_keeps_credentials_out_of_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    captured: dict[str, object] = {}

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": '{"ok":true}'}],
                        }
                    ],
                    "usage": {"input_tokens": 20, "output_tokens": 4},
                }
            ).encode()

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["actual_authorization"] = request.get_header("Authorization")
        captured["authorization"] = "******"
        captured["body"] = request.data.decode()
        captured["timeout"] = timeout
        captured["authorization"] = captured["actual_authorization"]
        return FakeResponse()

    monkeypatch.setattr("examchecker_v2.providers.urlopen", fake_urlopen)
    client = OpenAIClient(
        "https://api.openai.com/v1",
        10,
        "OPENAI_API_KEY",
        make_settings("openai"),
    )
    request = make_request()
    request_json = client.request_json(request)
    request_value = json.loads(request_json)
    result = client.complete(request, request_json)

    assert captured["url"] == "https://api.openai.com/v1/responses"
    assert captured["actual_authorization"].startswith("Bearer ")
    assert captured["actual_authorization"].endswith("test-secret")
    assert captured["authorization"] == captured["actual_authorization"]
    assert request_value["method"] == "POST"
    assert request_value["url"] == "https://api.openai.com/v1/responses"
    assert request_value["headers"]["Authorization"] == "Bearer <redacted>"
    assert request_value["client_limits"]["timeout_seconds"] == 10
    payload = request_value["body"]
    assert "test-secret" not in request_json
    assert "test-secret" not in result.response_json
    assert payload["text"]["format"]["type"] == "json_schema"
    assert payload["reasoning"] == {"effort": "low"}
    assert payload["max_output_tokens"] == 300
    assert payload["store"] is False
    assert result.text == '{"ok":true}'
    assert result.input_tokens == 20
    assert result.output_tokens == 4


def test_openai_key_loads_from_private_env_file_without_persisting_it(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "env-file-test-key"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    env_file = tmp_path / ".config" / "examchecker" / "openai.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text(f"export OPENAI_API_KEY='{secret}'\n", encoding="utf-8")
    env_file.chmod(0o600)

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {
                    "output_text": '{"question_count":2}',
                    "usage": {"input_tokens": 20, "output_tokens": 4},
                }
            ).encode()

    captured: dict[str, str] = {}

    def fake_urlopen(request, timeout):
        captured["authorization"] = request.get_header("Authorization")
        captured["body"] = request.data.decode()
        return FakeResponse()

    monkeypatch.setattr("examchecker_v2.providers.urlopen", fake_urlopen)
    client = OpenAIClient(
        "https://api.openai.com/v1",
        10,
        "OPENAI_API_KEY",
        make_settings("openai"),
    )
    request = make_request()
    request_json = client.request_json(request)
    result = client.complete(request, request_json)

    assert captured["authorization"] == f"Bearer {secret}"
    assert secret not in captured["body"]
    assert secret not in request_json
    assert secret not in result.response_json
    assert os.environ.get("OPENAI_API_KEY") is None


def test_openai_env_file_rejects_group_or_other_permissions(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    env_file = tmp_path / ".config" / "examchecker" / "openai.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("OPENAI_API_KEY=test-key\n", encoding="utf-8")
    env_file.chmod(0o644)

    client = OpenAIClient(
        "https://api.openai.com/v1",
        10,
        "OPENAI_API_KEY",
        make_settings("openai"),
    )
    with pytest.raises(ValueError, match="permissions"):
        client.validate_credentials()


def test_openai_transport_gets_key_but_database_and_errors_do_not(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "test-key-not-for-storage"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(
        app_config.database_path,
        "published sample",
        cloud_allowed=True,
        cloud_permission_note="test authorization",
    )
    db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain",
        b"Q",
    )
    app_config.stages["stage1"] = StageSettings(
        provider="openai",
        model="test-model",
        max_input_tokens=16384,
        max_output_tokens=300,
        structured_output="json_schema",
        reasoning="low",
        input_price_per_million=1.0,
        output_price_per_million=2.0,
    )
    app_config = replace(
        app_config, max_cloud_calls=2, max_cloud_cost_usd=1.0
    )
    captured: list[tuple[str | None, str]] = []
    actual_authorizations: list[str | None] = []
    responses = 0

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {
                    "output_text": '{"question_count":2}',
                    "usage": {"input_tokens": 20, "output_tokens": 4},
                }
            ).encode()

    def fake_urlopen(request, timeout):
        nonlocal responses
        actual_authorization = request.get_header("Authorization")
        actual_authorizations.append(actual_authorization)
        captured.append(
            ("******" if actual_authorization else None, request.data.decode())
        )
        captured[-1] = (actual_authorization, captured[-1][1])
        responses += 1
        if responses == 1:
            return FakeResponse()
        raise HTTPError(
            request.full_url,
            401,
            "unauthorized",
            hdrs=None,
            fp=BytesIO(f'{{"error":"{secret}"}}'.encode()),
        )

    monkeypatch.setattr("examchecker_v2.providers.urlopen", fake_urlopen)

    run_stage(app_config, exam_id, "stage1")
    with pytest.raises(ProviderError) as error:
        run_stage(app_config, exam_id, "stage1")

    assert actual_authorizations == [
        f"Bearer {secret}",
        f"Bearer {secret}",
    ]
    assert [authorization for authorization, _ in captured] == [
        f"Bearer {secret}",
        f"Bearer {secret}",
    ]
    assert all(secret not in body for _, body in captured)
    assert secret not in str(error.value)
    assert secret not in (error.value.response_json or "")
    with sqlite3.connect(app_config.database_path) as connection:
        persisted = connection.execute(
            "SELECT request_json, response_json, error FROM llm_calls"
        ).fetchall()
        stage_errors = connection.execute(
            "SELECT error FROM stage_runs WHERE error IS NOT NULL"
        ).fetchall()
    assert len(persisted) == 2
    assert all(secret not in str(value) for row in persisted for value in row)
    assert all(secret not in str(row[0]) for row in stage_errors)


def test_unsupported_openai_feature_is_reported_without_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    calls = 0

    def unsupported_urlopen(request, timeout):
        nonlocal calls
        calls += 1
        raise HTTPError(
            request.full_url,
            400,
            "unsupported feature",
            hdrs=None,
            fp=BytesIO(b'{"error":{"code":"unsupported_parameter"}}'),
        )

    monkeypatch.setattr("examchecker_v2.providers.urlopen", unsupported_urlopen)
    client = OpenAIClient(
        "https://api.openai.com/v1",
        10,
        "OPENAI_API_KEY",
        make_settings("openai"),
    )
    request = make_request()

    with pytest.raises(ProviderError, match="HTTP 400") as error:
        client.complete(request, client.request_json(request))

    assert calls == 1
    assert "unsupported_parameter" in error.value.response_json
