from __future__ import annotations

import math
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from examchecker_v2.models import AppConfig, StageSettings

STAGE_NAMES = ("stage1", "stage2", "stage3", "stage4", "stage5a", "stage5b")
PROVIDERS = {"ollama", "openai"}
OUTPUT_MODES = {"json_schema", "json", "none"}
PIPELINE_MODES = {"standard", "direct"}
OPENAI_REASONING_LEVELS = {
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
}
GPT6_LUNA_REASONING_LEVELS = {"none", "low", "medium", "high", "xhigh", "max"}


def _positive_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{label} must be a positive number")
    return float(value)


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path).expanduser().resolve()
    with config_path.open("rb") as file:
        raw = tomllib.load(file)

    pipeline_config = raw.get("pipeline", {})
    if not isinstance(pipeline_config, dict):
        raise ValueError("[pipeline] must be a table")
    pipeline_mode = pipeline_config.get("mode", "standard")
    if not isinstance(pipeline_mode, str) or pipeline_mode not in PIPELINE_MODES:
        raise ValueError("pipeline.mode must be standard or direct")

    curriculum_config = raw.get("curriculum", {})
    if not isinstance(curriculum_config, dict):
        raise ValueError("[curriculum] must be a table")
    curriculum_profile = curriculum_config.get("profile")
    curriculum_manifest_value = curriculum_config.get("manifest")
    if curriculum_profile is None and curriculum_manifest_value is None:
        curriculum_manifest_path = None
    else:
        if curriculum_profile != "high_school_math":
            raise ValueError("curriculum.profile must be high_school_math")
        if (
            not isinstance(curriculum_manifest_value, str)
            or not curriculum_manifest_value.strip()
        ):
            raise ValueError("curriculum.manifest must be a non-empty path")
        curriculum_manifest_path = Path(
            curriculum_manifest_value
        ).expanduser()
        if not curriculum_manifest_path.is_absolute():
            curriculum_manifest_path = config_path.parent / curriculum_manifest_path
        curriculum_manifest_path = curriculum_manifest_path.resolve()

    provider_config = raw.get("providers", {})
    ollama = provider_config.get("ollama", {})
    openai = provider_config.get("openai", {})
    ollama_url = str(ollama.get("base_url", "http://127.0.0.1:11434")).rstrip("/")
    openai_url = str(openai.get("base_url", "https://api.openai.com/v1")).rstrip("/")
    for label, url in (
        ("providers.ollama.base_url", ollama_url),
        ("providers.openai.base_url", openai_url),
    ):
        parsed_url = urlsplit(url)
        if (
            parsed_url.scheme not in {"http", "https"}
            or not parsed_url.netloc
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ValueError(f"{label} must be a URL without credentials or query data")
    if urlsplit(openai_url).scheme != "https":
        raise ValueError("providers.openai.base_url must use HTTPS")
    if urlsplit(ollama_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("providers.ollama.base_url must point to a local loopback host")
    budget = raw.get("cloud_budget", {})
    timeout_seconds = _positive_number(
        provider_config.get("timeout_seconds", 120), "providers.timeout_seconds"
    )
    max_cloud_calls = budget.get("max_calls", 0)
    max_cloud_cost_usd = budget.get("max_cost_usd", 0)
    if type(max_cloud_calls) is not int or max_cloud_calls < 0:
        raise ValueError("cloud_budget.max_calls must be a non-negative integer")
    if (
        isinstance(max_cloud_cost_usd, bool)
        or not isinstance(max_cloud_cost_usd, (int, float))
        or not math.isfinite(max_cloud_cost_usd)
        or max_cloud_cost_usd < 0
    ):
        raise ValueError("cloud_budget.max_cost_usd must be non-negative")

    raw_stages = raw.get("stages", {})
    stages: dict[str, StageSettings] = {}
    for stage_name in STAGE_NAMES:
        values = raw_stages.get(stage_name)
        if not isinstance(values, dict):
            raise ValueError(f"missing [stages.{stage_name}] configuration")
        provider = values.get("provider")
        if provider not in PROVIDERS:
            raise ValueError(f"stages.{stage_name}.provider must be ollama or openai")
        model = values.get("model")
        if not isinstance(model, str) or not model.strip():
            raise ValueError(f"stages.{stage_name}.model must be non-empty")
        max_input_tokens = values.get("max_input_tokens")
        if type(max_input_tokens) is not int or max_input_tokens <= 0:
            raise ValueError(
                f"stages.{stage_name}.max_input_tokens must be a positive integer"
            )
        max_output_tokens = values.get("max_output_tokens")
        if type(max_output_tokens) is not int or max_output_tokens <= 0:
            raise ValueError(
                f"stages.{stage_name}.max_output_tokens must be a positive integer"
            )
        structured_output = values.get("structured_output", "json_schema")
        if structured_output not in OUTPUT_MODES:
            raise ValueError(
                f"stages.{stage_name}.structured_output must be one of "
                f"{sorted(OUTPUT_MODES)}"
            )
        reasoning = values.get("reasoning")
        if reasoning is not None and not isinstance(reasoning, str):
            raise ValueError(f"stages.{stage_name}.reasoning must be a string or null")
        if provider == "ollama" and reasoning not in (None, "on", "off"):
            raise ValueError(
                f"stages.{stage_name}.reasoning for Ollama must be on, off, or null"
            )
        openai_reasoning = (
            GPT6_LUNA_REASONING_LEVELS
            if model == "gpt-6-luna"
            else OPENAI_REASONING_LEVELS
        )
        if (
            provider == "openai"
            and reasoning is not None
            and reasoning not in openai_reasoning
        ):
            raise ValueError(
                f"stages.{stage_name}.reasoning is unsupported for OpenAI model {model}"
            )

        temperature = values.get("temperature")
        if temperature is not None and (
            isinstance(temperature, bool)
            or not isinstance(temperature, (int, float))
            or not math.isfinite(temperature)
        ):
            raise ValueError(
                f"stages.{stage_name}.temperature must be a finite number "
                "when specified"
            )

        input_price = values.get("input_price_per_million")
        output_price = values.get("output_price_per_million")
        for price_name, price in (
            ("input_price_per_million", input_price),
            ("output_price_per_million", output_price),
        ):
            if price is not None and (
                isinstance(price, bool)
                or not isinstance(price, (int, float))
                or not math.isfinite(price)
                or price < 0
            ):
                raise ValueError(
                    f"stages.{stage_name}.{price_name} must be non-negative or null"
                )
        stages[stage_name] = StageSettings(
            provider=provider,
            model=model,
            max_input_tokens=max_input_tokens,
            max_output_tokens=max_output_tokens,
            structured_output=structured_output,
            reasoning=reasoning,
            input_price_per_million=(
                float(input_price) if input_price is not None else None
            ),
            output_price_per_million=(
                float(output_price) if output_price is not None else None
            ),
            temperature=(
                float(temperature) if temperature is not None else None
            ),
        )

    database_value = raw.get("database", {}).get("path", "data/examchecker.sqlite3")
    database_path = Path(database_value).expanduser()
    if not database_path.is_absolute():
        database_path = config_path.parent / database_path

    return AppConfig(
        path=config_path,
        database_path=database_path.resolve(),
        ollama_url=ollama_url,
        openai_url=openai_url,
        openai_api_key_env=str(openai.get("api_key_env", "OPENAI_API_KEY")),
        timeout_seconds=timeout_seconds,
        max_cloud_calls=max_cloud_calls,
        max_cloud_cost_usd=float(max_cloud_cost_usd),
        stages=stages,
        pipeline_mode=pipeline_mode,
        curriculum_profile=curriculum_profile,
        curriculum_manifest_path=curriculum_manifest_path,
    )
