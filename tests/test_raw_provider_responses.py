from __future__ import annotations

import json
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError

import pytest

from examchecker_v2.models import LLMRequest, LLMResult, ProviderError, StageSettings
from examchecker_v2.providers import OllamaClient, OpenAIClient


class FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body = body
        self.status = status

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body

    def getcode(self) -> int:
        return self.status


class FakeOpener:
    def __init__(
        self,
        body: bytes,
        status: int = 200,
        error: bool = False,
    ) -> None:
        self.body = body
        self.status = status
        self.error = error

    def open(self, request, timeout: float) -> FakeHTTPResponse:
        if self.error:
            raise HTTPError(
                request.full_url,
                self.status,
                "provider error",
                Message(),
                BytesIO(self.body),
            )
        return FakeHTTPResponse(self.body, self.status)


def _settings(provider: str) -> StageSettings:
    return StageSettings(
        provider=provider,
        model="test-model",
        max_input_tokens=16384,
        max_output_tokens=128,
        structured_output="json_schema",
        reasoning="on" if provider == "ollama" else None,
        input_price_per_million=1.0 if provider == "openai" else None,
        output_price_per_million=1.0 if provider == "openai" else None,
    )


def _request(provider: str, sink) -> LLMRequest:
    return LLMRequest(
        stage="stage1",
        model="test-model",
        system=r'Keep \frac and \theta in JSON strings.',
        user="Question",
        schema={"type": "object"},
        structured_output="json_schema",
        reasoning="on" if provider == "ollama" else None,
        max_input_tokens=16384,
        max_output_tokens=128,
        response_body_sink=sink,
    )


def _client(
    provider: str,
    opener: FakeOpener,
    monkeypatch: pytest.MonkeyPatch,
):
    settings = _settings(provider)
    if provider == "ollama":
        monkeypatch.setattr(
            "examchecker_v2.providers.build_opener",
            lambda handler: opener,
        )
        return OllamaClient("http://127.0.0.1:11434", 1, settings)

    monkeypatch.setenv("TEST_OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.setattr("examchecker_v2.providers.urlopen", opener.open)
    return OpenAIClient(
        "https://api.openai.com/v1",
        1,
        "TEST_OPENAI_API_KEY",
        settings,
    )


def _valid_body(provider: str) -> bytes:
    structured = json.dumps(
        {"answer_text": r"\frac{a}{b}+\theta+\neq0+\right)"},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    if provider == "ollama":
        value = {
            "message": {"content": structured},
            "prompt_eval_count": 11,
            "eval_count": 7,
        }
    else:
        value = {
            "output_text": structured,
            "usage": {"input_tokens": 11, "output_tokens": 7},
            "status": "completed",
        }
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_provider_preserves_exact_success_body_before_parsing(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_body = _valid_body(provider)
    received: list[tuple[bytes, int | None, str]] = []
    opener = FakeOpener(raw_body, status=200)
    client = _client(provider, opener, monkeypatch)
    request = _request(provider, lambda body, status, at: received.append((body, status, at)))
    request_json = client.request_json(request)

    result = client.complete(request, request_json)

    assert isinstance(result, LLMResult)
    assert result.response_body == raw_body
    assert result.http_status == 200
    assert result.response_received_at is not None
    assert received == [(raw_body, 200, result.response_received_at)]
    output = json.loads(result.text)
    assert output["answer_text"] == r"\frac{a}{b}+\theta+\neq0+\right)"
    assert json.loads(result.response_json) == json.loads(raw_body)
    assert result.response_json.encode("utf-8") != raw_body


@pytest.mark.parametrize(
    ("body", "is_http_error", "status"),
    [
        (b"\xff\x00", False, 200),
        (b"{invalid-json", False, 200),
        (b'{"error":"rate limited"}', True, 429),
    ],
)
@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_provider_preserves_body_on_decode_parse_and_http_errors(
    body: bytes,
    is_http_error: bool,
    status: int,
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[tuple[bytes, int | None, str]] = []
    opener = FakeOpener(body, status=status, error=is_http_error)
    client = _client(provider, opener, monkeypatch)
    request = _request(provider, lambda raw, code, at: received.append((raw, code, at)))
    request_json = client.request_json(request)

    with pytest.raises(ProviderError):
        client.complete(request, request_json)

    assert len(received) == 1
    assert received[0][0] == body
    assert received[0][1] == status
    assert received[0][2]
