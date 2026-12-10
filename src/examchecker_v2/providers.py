from __future__ import annotations

import json
import os
import shlex
import stat
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import OpenerDirector, ProxyHandler, Request, build_opener, urlopen
from typing import Protocol

from examchecker_v2.models import (
    AppConfig,
    LLMRequest,
    LLMResult,
    ProviderError,
    RawResponseBodySink,
    StageSettings,
)


class LLMClient(Protocol):
    def request_json(self, request: LLMRequest) -> str: ...

    def validate_credentials(self) -> None: ...

    def complete(self, request: LLMRequest, request_json: str) -> LLMResult: ...


def _serialize(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _redact(value: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret:
            value = value.replace(secret, "******")
    return value


def _resolve_api_key(env_name: str) -> str:
    value = os.environ.get(env_name, "").strip()
    if value:
        return value

    env_path = Path.home() / ".config" / "examchecker" / "openai.env"
    try:
        file_stat = env_path.stat()
    except FileNotFoundError:
        raise ValueError(
            f"{env_name} is not set and the OpenAI env file is missing"
        ) from None
    except OSError:
        raise ValueError("OpenAI env file cannot be accessed") from None
    if os.name == "posix" and stat.S_IMODE(file_stat.st_mode) & 0o077:
        raise ValueError(
            "OpenAI env file permissions must restrict access to its owner"
        )

    found: str | None = None
    try:
        with env_path.open(encoding="utf-8") as file:
            for line_number, line in enumerate(file, start=1):
                assignment = line.strip()
                if not assignment or assignment.startswith("#"):
                    continue
                if assignment.startswith("export "):
                    assignment = assignment[7:].lstrip()
                name, separator, raw_value = assignment.partition("=")
                if not separator or name.strip() != env_name:
                    continue
                if found is not None:
                    raise ValueError(
                        f"OpenAI env file contains duplicate {env_name} entries"
                    )
                try:
                    values = shlex.split(raw_value, comments=True, posix=True)
                except ValueError:
                    raise ValueError(
                        f"OpenAI env file has invalid quoting on line {line_number}"
                    ) from None
                if len(values) != 1 or not values[0].strip():
                    raise ValueError(
                        f"OpenAI env file has an empty or invalid {env_name} value"
                    )
                found = values[0].strip()
    except UnicodeError:
        raise ValueError("OpenAI env file must use UTF-8 encoding") from None
    except OSError:
        raise ValueError("OpenAI env file cannot be read") from None

    if found is None:
        raise ValueError(f"{env_name} is not set in the OpenAI env file")
    return found


def _read_json_response(
    url: str,
    body: bytes,
    headers: dict[str, str],
    timeout: float,
    request_json: str,
    secrets: tuple[str, ...] = (),
    opener: OpenerDirector | None = None,
    response_body_sink: RawResponseBodySink | None = None,
) -> tuple[dict, str, int, bytes, int | None, str]:
    http_request = Request(url, data=body, headers=headers, method="POST")
    started = time.perf_counter()
    response_body: bytes | None = None
    http_status: int | None = None
    received_at: str | None = None
    try:
        open_request = opener.open if opener is not None else urlopen
        with open_request(http_request, timeout=timeout) as response:
            response_body = response.read()
            if not isinstance(response_body, bytes):
                raise ProviderError(
                    "LLM provider response body was not bytes", request_json
                )
            status = getattr(response, "status", None)
            if type(status) is not int:
                getcode = getattr(response, "getcode", None)
                status = getcode() if callable(getcode) else None
            http_status = status if type(status) is int else None
            received_at = datetime.now(UTC).isoformat()
            if response_body_sink is not None:
                response_body_sink(response_body, http_status, received_at)
    except HTTPError as exc:
        response_body = exc.read()
        if not isinstance(response_body, bytes):
            raise ProviderError(
                "LLM provider HTTP error body was not bytes",
                request_json,
                http_status=exc.code,
            )
        http_status = exc.code
        received_at = datetime.now(UTC).isoformat()
        if response_body_sink is not None:
            response_body_sink(response_body, http_status, received_at)
        response_text = _redact(
            response_body.decode("utf-8", errors="replace"), secrets
        )
        try:
            response_json = _serialize(json.loads(response_text))
        except json.JSONDecodeError:
            response_json = _serialize({"body": response_text})
        raise ProviderError(
            f"HTTP {exc.code} from LLM provider",
            request_json,
            response_json,
            response_body=response_body,
            http_status=http_status,
            response_received_at=received_at,
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ProviderError(
            f"LLM provider request failed: {_redact(str(exc), secrets)}",
            request_json,
        ) from exc

    duration_ms = round((time.perf_counter() - started) * 1000)
    if response_body is None or received_at is None:
        raise ProviderError(
            "LLM provider response metadata was not captured",
            request_json,
        )
    try:
        response_text = _redact(
            response_body.decode("utf-8", errors="strict"), secrets
        )
    except UnicodeDecodeError as exc:
        diagnostic_text = _redact(
            response_body.decode("utf-8", errors="replace"), secrets
        )
        raise ProviderError(
            "LLM provider returned a response body that is not valid UTF-8",
            request_json,
            _serialize({"body": diagnostic_text}),
            response_body=response_body,
            http_status=http_status,
            response_received_at=received_at,
        ) from exc
    try:
        response_value = json.loads(response_text)
    except json.JSONDecodeError as exc:
        raise ProviderError(
            "LLM provider returned invalid JSON",
            request_json,
            _serialize({"body": response_text}),
            response_body=response_body,
            http_status=http_status,
            response_received_at=received_at,
        ) from exc
    if not isinstance(response_value, dict):
        raise ProviderError(
            "LLM provider returned a non-object JSON response",
            request_json,
            _serialize(response_value),
            response_body=response_body,
            http_status=http_status,
            response_received_at=received_at,
        )
    return (
        response_value,
        _serialize(response_value),
        duration_ms,
        response_body,
        http_status,
        received_at,
    )


class OllamaClient:
    def __init__(
        self, base_url: str, timeout_seconds: float, settings: StageSettings
    ) -> None:
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.settings = settings

    def validate_credentials(self) -> None:
        return None

    def request_json(self, request: LLMRequest) -> str:
        options: dict[str, int | float] = {
            "num_ctx": request.max_input_tokens + request.max_output_tokens,
            "num_predict": request.max_output_tokens,
        }
        if request.temperature is not None:
            options["temperature"] = request.temperature
        payload: dict[str, object] = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "stream": False,
            "options": options,
        }
        if request.reasoning in {"on", "off"}:
            payload["think"] = request.reasoning == "on"
        if request.structured_output == "json_schema":
            payload["format"] = request.schema
        elif request.structured_output == "json":
            payload["format"] = "json"
        return _serialize(
            {
                "method": "POST",
                "url": f"{self.base_url}/api/chat",
                "headers": {"Content-Type": "application/json"},
                "applied_settings": {
                    "provider": "ollama",
                    "model": request.model,
                    "reasoning": request.reasoning,
                    "temperature": request.temperature,
                    "structured_output": request.structured_output,
                    "max_input_tokens": request.max_input_tokens,
                    "max_output_tokens": request.max_output_tokens,
                },
                "client_limits": {
                    "max_input_tokens": request.max_input_tokens,
                    "max_output_tokens": request.max_output_tokens,
                    "timeout_seconds": self.timeout_seconds,
                },
                "body": payload,
            }
        )

    def complete(self, request: LLMRequest, request_json: str) -> LLMResult:
        request_record = json.loads(request_json)
        body_json = _serialize(request_record["body"])
        (
            response,
            response_json,
            duration_ms,
            response_body,
            http_status,
            received_at,
        ) = _read_json_response(
            request_record["url"],
            body_json.encode("utf-8"),
            {"Content-Type": "application/json"},
            self.timeout_seconds,
            request_json,
            opener=build_opener(ProxyHandler({})),
            response_body_sink=request.response_body_sink,
        )
        message = response.get("message")
        if not isinstance(message, dict) or not isinstance(
            message.get("content"), str
        ):
            raise ProviderError(
                "Ollama response has no message.content",
                request_json,
                response_json,
                response_body=response_body,
                http_status=http_status,
                response_received_at=received_at,
            )
        input_tokens = response.get("prompt_eval_count")
        output_tokens = response.get("eval_count")
        return LLMResult(
            text=message["content"],
            request_json=request_json,
            response_json=response_json,
            input_tokens=input_tokens if type(input_tokens) is int else None,
            output_tokens=output_tokens if type(output_tokens) is int else None,
            duration_ms=duration_ms,
            finish_reason=(
                response.get("done_reason")
                if isinstance(response.get("done_reason"), str)
                else None
            ),
            response_body=response_body,
            http_status=http_status,
            response_received_at=received_at,
        )


class OpenAIClient:
    def __init__(
        self,
        base_url: str,
        timeout_seconds: float,
        api_key_env: str,
        settings: StageSettings,
    ) -> None:
        if settings.temperature is not None and settings.model != "gpt-6-luna":
            raise ValueError(
                "temperature is not supported by the OpenAI client; omit the "
                "stage temperature to use the provider default"
            )
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.api_key_env = api_key_env
        self.settings = settings
        self._api_key: str | None = None

    def validate_credentials(self) -> None:
        self._api_key = _resolve_api_key(self.api_key_env)

    def request_json(self, request: LLMRequest) -> str:
        if request.temperature is not None and request.model != "gpt-6-luna":
            raise ValueError(
                "temperature is not supported by the OpenAI client; omit the "
                "request temperature to use the provider default"
            )
        payload: dict[str, object] = {
            "model": request.model,
            "instructions": request.system,
            "input": request.user,
            "max_output_tokens": request.max_output_tokens,
            "store": False,
        }
        if request.reasoning is not None:
            payload["reasoning"] = {"effort": request.reasoning}
        if request.structured_output == "json_schema":
            payload["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": request.stage.replace("-", "_"),
                    "strict": True,
                    "schema": request.schema,
                }
            }
        elif request.structured_output == "json":
            payload["text"] = {"format": {"type": "json_object"}}
        return _serialize(
            {
                "method": "POST",
                "url": f"{self.base_url}/responses",
                "headers": {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer <redacted>",
                },
                "client_limits": {
                    "max_input_tokens": request.max_input_tokens,
                    "max_output_tokens": request.max_output_tokens,
                    "timeout_seconds": self.timeout_seconds,
                },
                "applied_settings": {
                    "provider": "openai",
                    "model": request.model,
                    "reasoning": request.reasoning,
                    "configured_temperature": request.temperature,
                    "temperature": None,
                    "temperature_adjustment": (
                        "omitted_unsupported_by_model"
                        if request.model == "gpt-6-luna"
                        and request.temperature is not None
                        else None
                    ),
                    "structured_output": request.structured_output,
                    "max_input_tokens": request.max_input_tokens,
                    "max_output_tokens": request.max_output_tokens,
                    "input_price_per_million": self.settings.input_price_per_million,
                    "output_price_per_million": self.settings.output_price_per_million,
                },
                "body": payload,
            }
        )

    def complete(self, request: LLMRequest, request_json: str) -> LLMResult:
        self.validate_credentials()
        api_key = self._api_key
        if api_key is None:
            raise RuntimeError("OpenAI credentials were not initialized")
        request_record = json.loads(request_json)
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        headers["Authorization"] = "Bearer " + api_key
        (
            response,
            response_json,
            duration_ms,
            response_body,
            http_status,
            received_at,
        ) = _read_json_response(
            request_record["url"],
            _serialize(request_record["body"]).encode("utf-8"),
            headers,
            self.timeout_seconds,
            request_json,
            (api_key,),
            response_body_sink=request.response_body_sink,
        )
        output_text = response.get("output_text")
        if not isinstance(output_text, str):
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
            output_text = "".join(chunks)
        if not isinstance(output_text, str):
            output_text = ""
        usage = response.get("usage")
        input_tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
        output_tokens = usage.get("output_tokens") if isinstance(usage, dict) else None
        finish_reason = response.get("status")
        incomplete = response.get("incomplete_details")
        if isinstance(incomplete, dict) and isinstance(incomplete.get("reason"), str):
            finish_reason = incomplete["reason"]
        return LLMResult(
            text=output_text,
            request_json=request_json,
            response_json=response_json,
            input_tokens=input_tokens if type(input_tokens) is int else None,
            output_tokens=output_tokens if type(output_tokens) is int else None,
            duration_ms=duration_ms,
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
            response_body=response_body,
            http_status=http_status,
            response_received_at=received_at,
        )


def create_client(config: AppConfig, settings: StageSettings) -> LLMClient:
    if settings.provider == "ollama":
        return OllamaClient(config.ollama_url, config.timeout_seconds, settings)
    if settings.provider == "openai":
        return OpenAIClient(
            config.openai_url,
            config.timeout_seconds,
            config.openai_api_key_env,
            settings,
        )
    raise ValueError(f"unsupported provider: {settings.provider}")
