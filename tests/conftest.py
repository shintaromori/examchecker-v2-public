from __future__ import annotations

from pathlib import Path

import pytest

from examchecker_v2.config import STAGE_NAMES
from examchecker_v2.models import AppConfig, StageSettings


@pytest.fixture
def app_config(tmp_path: Path) -> AppConfig:
    settings = {
        stage: StageSettings(
            provider="ollama",
            model="test-model",
            max_input_tokens=16384,
            max_output_tokens=128,
            structured_output="json_schema",
            reasoning="on",
            input_price_per_million=None,
            output_price_per_million=None,
        )
        for stage in STAGE_NAMES
    }
    return AppConfig(
        path=tmp_path / "config.toml",
        database_path=tmp_path / "exam.sqlite3",
        ollama_url="http://127.0.0.1:11434",
        openai_url="https://api.openai.com/v1",
        openai_api_key_env="OPENAI_API_KEY",
        timeout_seconds=1,
        max_cloud_calls=0,
        max_cloud_cost_usd=0.0,
        stages=settings,
    )
