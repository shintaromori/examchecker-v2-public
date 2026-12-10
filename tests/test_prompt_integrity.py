from __future__ import annotations

import json
import unicodedata
from dataclasses import replace

from examchecker_v2 import db
from examchecker_v2.models import StageSettings
from examchecker_v2.pipeline import run_stage
from examchecker_v2.providers import OllamaClient, OpenAIClient
from examchecker_v2.stages.output_instructions import (
    COMMON_OUTPUT_INSTRUCTIONS,
    build_system_prompt,
)
from tests.support import FakeClient


def _add_material(
    app_config, exam_id: str, role: str, filename: str, text: str
) -> None:
    if role == "target_answer":
        filename = "target_answer.tex"
    db.add_material(
        app_config.database_path,
        exam_id,
        role,
        filename,
        "text/plain; charset=utf-8",
        text.encode("utf-8"),
    )


def test_prompt_module_preserves_json_latex_examples_and_normal_newlines() -> None:
    for stage in (
        "stage1",
        "stage2",
        "stage3",
        "stage4",
        "stage5a",
        "stage5b",
    ):
        prompt = build_system_prompt(stage, "Base stage prompt.")

        assert r'"frac":"\\frac{a}{b}"' in prompt
        assert r'"square":"\\blacksquare"' in prompt
        assert r'"theta":"\\theta"' in prompt
        assert r'"neq":"\\neq"' in prompt
        assert r'"right":"\\right)"' in prompt
        assert r'"\frac"' in prompt
        assert r'"\blacksquare"' in prompt
        assert "\n" in prompt
        assert not any(
            unicodedata.category(char) == "Cc" and char != "\n"
            for char in prompt
        )

    source = (
        r'{"frac":"\\frac{a}{b}","square":"\\blacksquare",'
        r'"theta":"\\theta","neq":"\\neq","right":"\\right)"}'
    )
    assert json.loads(source) == {
        "frac": r"\frac{a}{b}",
        "square": r"\blacksquare",
        "theta": r"\theta",
        "neq": r"\neq",
        "right": r"\right)",
    }
    assert "\x0c" not in COMMON_OUTPUT_INSTRUCTIONS
    assert "\x08" not in COMMON_OUTPUT_INSTRUCTIONS
    assert "\x1b" not in COMMON_OUTPUT_INSTRUCTIONS


def test_effective_prompts_reach_all_stages_and_provider_payloads(
    app_config,
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "prompt integrity")
    _add_material(
        app_config,
        exam_id,
        "question",
        "question.tex",
        r"Find x in $x=\frac{1}{2}$.",
    )
    _add_material(
        app_config,
        exam_id,
        "target_answer",
        "target_answer.tex",
        r"$x=\frac{1}{2}$",
    )
    _add_material(app_config, exam_id, "scope", "scope.txt", "Algebra")
    fake = FakeClient()
    factory = lambda config, settings: fake

    for stage, variant in (
        ("stage1", None),
        ("stage2", None),
        ("stage3", None),
        ("stage4", None),
        ("stage5a", "M0"),
        ("stage5a", "M1"),
        ("stage5b", None),
    ):
        run_stage(
            app_config,
            exam_id,
            stage,
            client_factory=factory,
            variant=variant,
        )

    sent_by_stage = {request.stage for request in fake.llm_requests}
    assert sent_by_stage == {
        "stage1",
        "stage2",
        "stage3",
        "stage4",
        "stage5a",
        "stage5b",
    }
    for request in fake.llm_requests:
        assert "Return exactly one JSON object" in request.system
        assert r'"frac":"\\frac{a}{b}"' in request.system
        assert r'"theta":"\\theta"' in request.system
        assert r'"neq":"\\neq"' in request.system
        assert r'"right":"\\right)"' in request.system

        openai_settings = replace(
            app_config.stages[request.stage],
            provider="openai",
            input_price_per_million=1.0,
            output_price_per_million=1.0,
        )
        openai_payload = json.loads(
            OpenAIClient(
                app_config.openai_url,
                app_config.timeout_seconds,
                app_config.openai_api_key_env,
                openai_settings,
            ).request_json(request)
        )
        assert openai_payload["body"]["instructions"] == request.system

        ollama_payload = json.loads(
            OllamaClient(
                app_config.ollama_url,
                app_config.timeout_seconds,
                app_config.stages[request.stage],
            ).request_json(request)
        )
        assert ollama_payload["body"]["messages"][0]["content"] == request.system
