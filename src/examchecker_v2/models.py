from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RawResponseBodySink = Callable[[bytes, int | None, str], None]


@dataclass(frozen=True)
class StageSettings:
    provider: str
    model: str
    max_input_tokens: int
    max_output_tokens: int
    structured_output: str
    reasoning: str | None
    input_price_per_million: float | None
    output_price_per_million: float | None
    temperature: float | None = None


@dataclass(frozen=True)
class AppConfig:
    path: Path
    database_path: Path
    ollama_url: str
    openai_url: str
    openai_api_key_env: str
    timeout_seconds: float
    max_cloud_calls: int
    max_cloud_cost_usd: float
    stages: dict[str, StageSettings]
    pipeline_mode: str = "standard"
    curriculum_profile: str | None = None
    curriculum_manifest_path: Path | None = None


@dataclass(frozen=True)
class Material:
    id: str
    exam_id: str
    role: str
    filename: str
    media_type: str
    content: bytes
    sha256: str
    created_at: str

    def text(self) -> str:
        try:
            return self.content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{self.filename} is not valid UTF-8 text") from exc


@dataclass(frozen=True)
class LLMRequest:
    stage: str
    model: str
    system: str
    user: str
    schema: dict[str, Any]
    structured_output: str
    reasoning: str | None
    max_input_tokens: int
    max_output_tokens: int
    temperature: float | None = None
    response_body_sink: RawResponseBodySink | None = field(
        default=None, repr=False, compare=False
    )


@dataclass(frozen=True)
class LLMResult:
    text: str
    request_json: str
    response_json: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int
    finish_reason: str | None = None
    response_body: bytes | None = field(default=None, repr=False)
    http_status: int | None = None
    response_received_at: str | None = None


class StageInputError(ValueError):
    pass


class StageOutputError(ValueError):
    pass


class ProviderError(RuntimeError):
    def __init__(
        self,
        message: str,
        request_json: str,
        response_json: str | None = None,
        response_body: bytes | None = None,
        http_status: int | None = None,
        response_received_at: str | None = None,
    ) -> None:
        super().__init__(message)
        self.request_json = request_json
        self.response_json = response_json
        self.response_body = response_body
        self.http_status = http_status
        self.response_received_at = response_received_at


class AuditPersistenceError(RuntimeError):
    pass


class ProviderResponseStorageError(AuditPersistenceError):
    pass


class BudgetError(RuntimeError):
    pass
