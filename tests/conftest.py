from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from examchecker_v2.config import STAGE_NAMES
from examchecker_v2.models import AppConfig, StageSettings


def _write_test_curriculum_manifest(directory: Path) -> Path:
    asset_root = directory / "curriculum-assets"
    asset_root.mkdir()

    gold_bytes = b'{"entry":"test"}\n'
    gold_sha256 = hashlib.sha256(gold_bytes).hexdigest()
    (asset_root / "gold.jsonl").write_bytes(gold_bytes)

    reference_text = "D8 TEST CURRICULUM"
    reference_bytes = (reference_text + "\n").encode("utf-8")
    reference_sha256 = hashlib.sha256(reference_text.encode("utf-8")).hexdigest()
    reference_file_sha256 = hashlib.sha256(reference_bytes).hexdigest()
    (asset_root / "d8_reference.md").write_bytes(reference_bytes)

    prompt_sha256 = hashlib.sha256(b"test D8 generation prompt").hexdigest()
    prompt_bytes = json.dumps(
        {
            "prompt_sha256": prompt_sha256,
            "source_gold_sha256": gold_sha256,
            "generator_model": "test-model",
            "source_entry_count": 1,
            "qa_gold_used": False,
        },
        sort_keys=True,
    ).encode("utf-8")
    (asset_root / "generation_prompt.json").write_bytes(prompt_bytes)

    metadata_bytes = json.dumps(
        {
            "reference_text": reference_text,
            "reference_sha256": reference_sha256,
            "source_gold_sha256": gold_sha256,
            "generation_prompt_sha256": prompt_sha256,
            "generator_model": "test-model",
            "source_entry_count": 1,
            "reference_tokens": 4,
            "qa_gold_used": False,
        },
        sort_keys=True,
    ).encode("utf-8")
    (asset_root / "d8_reference.json").write_bytes(metadata_bytes)

    test_scope_texts = (
        b"Algebra",
        b"SCOPE-INPUT",
        b"HTTP-SCOPE-INPUT",
        b"OLD-SCOPE",
        b"NEW-SCOPE",
        b"scope",
        b"confirmed test scope",
        b"SCOPE-UNIQUE",
        b"SCOPE-SECRET",
        b"SCOPE-DIRECT",
        b"S",
        b"Test scope for this question.",
    )
    scope_assets = [
        {
            "id": f"test-scope-{index}",
            "scope_group": "TEST",
            "label": "test scope",
            "baseline_items": 1,
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        for index, content in enumerate(test_scope_texts)
    ]
    scope_source_manifest_sha256 = hashlib.sha256(
        b"test scope source manifest"
    ).hexdigest()
    scope_input_manifest_sha256 = hashlib.sha256(
        b"test SCOPE input manifest"
    ).hexdigest()
    manifest = {
        "schema_version": 1,
        "manifest_id": "test-high-school-math",
        "manifest_version": "test",
        "asset_root": "curriculum-assets",
        "consumers": ["EXAMCHECKER"],
        "profile": {"id": "high_school_math", "version": "1.0.0"},
        "curriculum_gold": {
            "id": "test-gold",
            "version": "test",
            "path": "gold.jsonl",
            "sha256": gold_sha256,
            "entry_count": 1,
        },
        "d8_reference": {
            "id": "D8-test",
            "canonical_reference_sha256": reference_sha256,
            "source_gold_sha256": gold_sha256,
            "generator_model": "test-model",
            "generation_prompt_sha256": prompt_sha256,
            "source_entry_count": 1,
            "reference_tokens": 4,
            "qa_gold_used": False,
            "files": {
                "reference_markdown": {
                    "path": "d8_reference.md",
                    "sha256": reference_file_sha256,
                },
                "reference_metadata": {
                    "path": "d8_reference.json",
                    "sha256": hashlib.sha256(metadata_bytes).hexdigest(),
                },
                "generation_prompt": {
                    "path": "generation_prompt.json",
                    "sha256": hashlib.sha256(prompt_bytes).hexdigest(),
                },
                "source_gold": {
                    "path": "gold.jsonl",
                    "sha256": gold_sha256,
                },
            },
        },
        "scope_catalog": {
            "id": "test-scopes",
            "version": "test",
            "source_manifest_sha256": scope_source_manifest_sha256,
            "baseline_input_manifest_sha256": scope_input_manifest_sha256,
            "assets": scope_assets,
        },
    }
    manifest_path = directory / "high_school_math.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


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
        curriculum_profile="high_school_math",
        curriculum_manifest_path=_write_test_curriculum_manifest(tmp_path),
    )
