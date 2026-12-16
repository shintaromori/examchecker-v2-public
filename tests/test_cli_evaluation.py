from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from examchecker_v2 import cli, db
from examchecker_v2.config import load_config
from examchecker_v2.evaluation import validate_experiment_config
from examchecker_v2.providers import OllamaClient, OpenAIClient
from tests.support import FakeClient, require_private_data_files

R7K_03_DATA_FILES = (
    "data/fixed/R7K/R7K-03/question.tex",
    "data/fixed/R7K/R7K-03/target_answer.tex",
)


class FakeOllamaClient(FakeClient):
    def __init__(self, config, settings) -> None:
        super().__init__()
        self.request_builder = OllamaClient(
            config.ollama_url, config.timeout_seconds, settings
        )

    def request_json(self, request) -> str:
        return self.request_builder.request_json(request)


class FakeOpenAIClient(FakeClient):
    def __init__(self, config, settings) -> None:
        super().__init__()
        self.request_builder = OpenAIClient(
            config.openai_url,
            config.timeout_seconds,
            config.openai_api_key_env,
            settings,
        )

    def request_json(self, request) -> str:
        return self.request_builder.request_json(request)


def _user_input(request_json: str) -> str:
    body = json.loads(request_json)["body"]
    if "messages" in body:
        return next(item["content"] for item in body["messages"] if item["role"] == "user")
    return body["input"]


@pytest.mark.parametrize(
    ("mode", "provider", "expected_stages", "expected_calls"),
    [
        (
            "standard",
            "ollama",
            [
                ("stage1", None),
                ("stage2", None),
                ("stage3", None),
                ("stage4", None),
                ("stage5a", "M0"),
                ("stage5a", "M1"),
                ("stage5b", None),
                ("stage6", None),
            ],
            8,
        ),
        (
            "standard",
            "openai",
            [
                ("stage1", None),
                ("stage2", None),
                ("stage3", None),
                ("stage4", None),
                ("stage5a", "M0"),
                ("stage5a", "M1"),
                ("stage5b", None),
                ("stage6", None),
            ],
            8,
        ),
        (
            "direct",
            "ollama",
            [
                ("stage1", None),
                ("stage3", None),
                ("stage4", None),
                ("stage5a", "M0"),
                ("stage6", None),
            ],
            5,
        ),
        (
            "direct",
            "openai",
            [
                ("stage1", None),
                ("stage3", None),
                ("stage4", None),
                ("stage5a", "M0"),
                ("stage6", None),
            ],
            5,
        ),
    ],
)
def test_official_cli_runs_all_mode_provider_combinations_offline(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    provider: str,
    expected_stages: list[tuple[str, str | None]],
    expected_calls: int,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    require_private_data_files(project_root, *R7K_03_DATA_FILES)
    database_path = tmp_path / f"{mode}-{provider}.sqlite3"
    args = [
        "--config",
        str(project_root / "config.example.toml"),
        "evaluate-r7",
        "--database",
        str(database_path),
        "--problems",
        "R7K-03",
        "--mode",
        mode,
        "--provider",
        provider,
        "--model",
        "gpt-6-luna" if provider == "openai" else "qwen3.8:27b",
        "--reasoning",
        "medium" if provider == "openai" else "on",
    ]
    if provider == "openai":
        args.extend(
            [
                "--max-cloud-calls",
                "12",
                "--max-cloud-cost-usd",
                "0.25",
                "--input-price-per-million",
                "0.1",
                "--output-price-per-million",
                "0.5",
                "--cloud-permission-note",
                "Offline Fake Provider end-to-end test",
            ]
        )
    parsed = cli.build_parser().parse_args(args)

    def client_factory(config, settings):
        if settings.provider == "openai":
            return FakeOpenAIClient(config, settings)
        return FakeOllamaClient(config, settings)

    assert cli.run_command(parsed, client_factory=client_factory) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == mode
    assert result["provider"] == provider
    assert result["results"][0]["execution_status"] == "success"
    assert result["results"][0]["completion"] == "complete"
    stage_statuses = result["results"][0]["stage_statuses"]
    assert [
        (item["stage"], item["variant"], item["status"])
        for item in stage_statuses
    ] == [(stage, variant, "completed") for stage, variant in expected_stages]
    assert all(item["error"] is None for item in stage_statuses)
    assert all(
        item["duration_ms"] is not None
        for item in stage_statuses
        if item["stage"] != "stage6"
    )

    with sqlite3.connect(database_path) as connection:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        exam_id = connection.execute(
            "SELECT id FROM exams WHERE title='R7K-03'"
        ).fetchone()[0]
        runs = connection.execute(
            """
            SELECT id, stage, variant, status, input_material_ids_json, output_json
            FROM stage_runs
            WHERE exam_id=? AND stage NOT IN ('stage3_scope', 'stage3_d8')
            ORDER BY created_at, id
            """,
            (exam_id,),
        ).fetchall()
        subcall_stages = connection.execute(
            """
            SELECT stage FROM stage_runs
            WHERE exam_id=? AND stage IN ('stage3_scope', 'stage3_d8')
            ORDER BY stage
            """,
            (exam_id,),
        ).fetchall()
        calls = connection.execute(
            """
            SELECT CASE
                       WHEN stage_runs.stage IN ('stage3_scope', 'stage3_d8')
                       THEN 'stage3'
                       ELSE stage_runs.stage
                   END,
                   stage_runs.variant, llm_calls.provider,
                   llm_calls.model, llm_calls.reasoning_json, llm_calls.status,
                   llm_calls.request_json
            FROM llm_calls JOIN stage_runs ON stage_runs.id=llm_calls.stage_run_id
            WHERE stage_runs.exam_id=? ORDER BY llm_calls.created_at, llm_calls.id
            """,
            (exam_id,),
        ).fetchall()
        materials = connection.execute(
            "SELECT role, content FROM materials WHERE exam_id=?", (exam_id,)
        ).fetchall()

    assert schema_version == 5
    assert app_id == (0x45584431 if mode == "direct" else 0x45585331)
    assert [(row[1], row[2]) for row in runs] == expected_stages
    assert [row[0] for row in subcall_stages] == ["stage3_d8", "stage3_scope"]
    assert len(calls) == expected_calls
    assert all(row[5] == "completed" for row in calls)
    assert all(row[3] == ("gpt-6-luna" if provider == "openai" else "qwen3.8:27b") for row in calls)
    material_texts = {row[0]: row[1].decode("utf-8") for row in materials}
    material_hashes = {
        row[0]: hashlib.sha256(row[1]).hexdigest() for row in materials
    }
    source_problem = project_root / "data" / "fixed" / "R7K" / "R7K-03"
    assert material_hashes["question"] == hashlib.sha256(
        (source_problem / "question.tex").read_bytes()
    ).hexdigest()
    assert material_hashes["target_answer"] == hashlib.sha256(
        (source_problem / "target_answer.tex").read_bytes()
    ).hexdigest()
    b_text = material_texts.get("independent_answer")
    expected_output_limits = {
        "stage1": 2048,
        "stage2": 32768,
        "stage3": 12288,
        "stage4": 16384,
        "stage5a": 16384,
        "stage5b": 32768,
    }
    for call in calls:
        request_record = json.loads(call[6])
        request_text = _user_input(call[6])
        body = request_record["body"]
        expected_output_limit = expected_output_limits[call[0]]
        if provider == "openai":
            assert call[4] == '"medium"'
            assert body["model"] == "gpt-6-luna"
            assert body["reasoning"] == {"effort": "medium"}
            assert "temperature" not in body
            assert body["max_output_tokens"] == expected_output_limit
            assert request_record["applied_settings"]["temperature"] is None
            assert (
                request_record["applied_settings"]["temperature_adjustment"]
                == "omitted_unsupported_by_model"
            )
            authorization_audit = request_record["headers"]["Authorization"]
            assert authorization_audit.startswith("Bearer ")
            assert authorization_audit.endswith("<redacted>")
        else:
            assert call[4] == '"on"'
            assert request_record["applied_settings"]["provider"] == "ollama"
            assert body["options"]["num_predict"] == expected_output_limit
        if call[0] == "stage3":
            if "CONFIRMED SCOPE (verbatim):" in request_text:
                assert "D8 REFERENCE" not in request_text
                assert b_text is None or b_text not in request_text
            else:
                assert "CONFIRMED SCOPE" not in request_text
                if b_text is None:
                    assert "[not supplied]" in request_text
                else:
                    assert b_text in request_text
        elif call[0] == "stage5a" and call[1] == "M0":
            assert b_text is None or b_text not in request_text
        elif call[0] == "stage5a" and call[1] == "M1":
            assert b_text is not None
            assert b_text in request_text
        elif call[0] == "stage5b":
            assert b_text is not None
            assert b_text in request_text

    stage6 = json.loads(runs[-1][5])
    assert stage6["completion"] == "complete"
    assert stage6["execution_status"] == "success"
    assert stage6["integrity_errors"] == []


def test_cli_rejects_provider_model_budget_mismatch_before_database_creation(
    tmp_path: Path,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    database_path = tmp_path / "invalid.sqlite3"
    args = cli.build_parser().parse_args(
        [
            "--config",
            str(project_root / "config.example.toml"),
            "evaluate-r7",
            "--database",
            str(database_path),
            "--problems",
            "R7K-03",
            "--provider",
            "openai",
        ]
    )

    with pytest.raises(ValueError, match="model must be specified"):
        cli.run_command(args)

    assert not database_path.exists()


@pytest.mark.parametrize("mode", ["direct", "standard"])
def test_official_cli_preserves_stage_specific_mixed_provider_settings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    require_private_data_files(project_root, *R7K_03_DATA_FILES)
    lines = (project_root / "config.example.toml").read_text(
        encoding="utf-8"
    ).splitlines()
    stage_name: str | None = None
    transformed: list[str] = []
    for line in lines:
        if line.startswith("[stages.") and line.endswith("]"):
            stage_name = line[len("[stages.") : -1]
        if line == 'mode = "standard"':
            line = f'mode = "{mode}"'
        elif line.startswith("manifest = "):
            manifest_path = (
                project_root.parent
                / "exammaker-curriculum-benchmark"
                / "data/shared/curriculum/high_school_math.json"
            ).resolve()
            line = f'manifest = "{manifest_path}"'
        elif line == "max_calls = 0":
            line = "max_calls = 6"
        elif line == "max_cost_usd = 0.0":
            line = "max_cost_usd = 0.25"
        elif stage_name in {"stage3", "stage5a"} and line == 'provider = "ollama"':
            line = 'provider = "openai"'
        elif stage_name in {"stage3", "stage5a"} and line == 'model = "qwen3.8:27b"':
            line = 'model = "gpt-6-luna"'
        elif stage_name in {"stage3", "stage5a"} and line == 'reasoning = "on"':
            line = 'reasoning = "medium"'
        transformed.append(line)
        if (
            stage_name in {"stage3", "stage5a"}
            and line == 'structured_output = "json_schema"'
        ):
            transformed.extend(
                [
                    "input_price_per_million = 0.1",
                    "output_price_per_million = 0.5",
                ]
            )
    config_path = tmp_path / f"mixed-{mode}.toml"
    config_path.write_text("\n".join(transformed) + "\n", encoding="utf-8")
    database_path = tmp_path / f"mixed-{mode}.sqlite3"
    args = cli.build_parser().parse_args(
        [
            "--config",
            str(config_path),
            "evaluate-r7",
            "--database",
            str(database_path),
            "--problems",
            "R7K-03",
            "--cloud-permission-note",
            "Fake mixed-provider offline test",
        ]
    )

    def client_factory(config, settings):
        if settings.provider == "openai":
            return FakeOpenAIClient(config, settings)
        return FakeOllamaClient(config, settings)

    assert cli.run_command(args, client_factory=client_factory) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["provider"] == "mixed"
    assert result["providers"] == ["ollama", "openai"]
    assert result["results"][0]["execution_status"] == "success"
    expected_stages = (
        ["stage1", "stage3", "stage4", "stage5a"]
        if mode == "direct"
        else ["stage1", "stage2", "stage3", "stage4", "stage5a", "stage5b"]
    )
    assert [
        (stage["stage"], stage["provider"], stage["model"], stage["reasoning"])
        for stage in result["model"]
    ] == [
        (
            stage,
            "openai" if stage in {"stage3", "stage5a"} else "ollama",
            "gpt-6-luna" if stage in {"stage3", "stage5a"} else "qwen3.8:27b",
            "medium" if stage in {"stage3", "stage5a"} else "on",
        )
        for stage in expected_stages
    ]

    with sqlite3.connect(database_path) as connection:
        calls = connection.execute(
            """
            SELECT stage_runs.stage, llm_calls.provider, llm_calls.model
            FROM llm_calls JOIN stage_runs ON stage_runs.id=llm_calls.stage_run_id
            ORDER BY llm_calls.created_at, llm_calls.id
            """
        ).fetchall()
    expected_calls = [("stage1", "ollama", "qwen3.8:27b")]
    if mode == "standard":
        expected_calls.append(("stage2", "ollama", "qwen3.8:27b"))
    expected_calls.extend(
        [
            ("stage3_scope", "openai", "gpt-6-luna"),
            ("stage3_d8", "openai", "gpt-6-luna"),
            ("stage4", "ollama", "qwen3.8:27b"),
            ("stage5a", "openai", "gpt-6-luna"),
        ]
    )
    if mode == "standard":
        expected_calls.extend(
            [
                ("stage5a", "openai", "gpt-6-luna"),
                ("stage5b", "ollama", "qwen3.8:27b"),
            ]
        )
    assert calls == expected_calls


def test_cli_rejects_cloud_budget_below_minimum_before_database_creation(
    tmp_path: Path,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    database_path = tmp_path / "low-budget.sqlite3"
    args = cli.build_parser().parse_args(
        [
            "--config",
            str(project_root / "config.example.toml"),
            "evaluate-r7",
            "--database",
            str(database_path),
            "--problems",
            "R7K-03",
            "--mode",
            "direct",
            "--provider",
            "openai",
            "--model",
            "gpt-6-luna",
            "--reasoning",
            "medium",
            "--max-cloud-calls",
            "3",
            "--max-cloud-cost-usd",
            "0.25",
            "--input-price-per-million",
            "0.1",
            "--output-price-per-million",
            "0.5",
            "--cloud-permission-note",
            "offline test",
        ]
    )

    with pytest.raises(ValueError, match="5 nominal calls"):
        cli.run_command(
            args,
            client_factory=lambda config, settings: FakeOpenAIClient(
                config, settings
            ),
        )

    assert not database_path.exists()


def test_gpt6_openai_config_is_validated_without_rewriting_stage_temperature(
    tmp_path: Path,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text(encoding="utf-8")
    contents = contents.replace('mode = "standard"', 'mode = "direct"', 1)
    contents = contents.replace("max_calls = 0", "max_calls = 12", 1)
    contents = contents.replace("max_cost_usd = 0.0", "max_cost_usd = 0.25", 1)
    contents = contents.replace('provider = "ollama"', 'provider = "openai"')
    contents = contents.replace('model = "qwen3.8:27b"', 'model = "gpt-6-luna"')
    contents = contents.replace('reasoning = "on"', 'reasoning = "medium"')
    contents = contents.replace(
        'structured_output = "json_schema"',
        'structured_output = "json_schema"\n'
        "input_price_per_million = 0.1\n"
        "output_price_per_million = 0.5",
    )
    config_path = tmp_path / "gpt6-direct.toml"
    config_path.write_text(contents, encoding="utf-8")
    config = load_config(config_path)

    provider, reserved_cost = validate_experiment_config(
        config,
        problem_codes=["R7K-03"],
        cloud_permission_note="Approved offline-config validation",
    )

    assert provider == {"openai"}
    assert reserved_cost < config.max_cloud_cost_usd
    assert all(
        settings.temperature is not None
        for settings in config.stages.values()
    )
