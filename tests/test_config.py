from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from examchecker_v2.config import load_config


def test_sample_config_has_stage_specific_local_settings() -> None:
    project_root = Path(__file__).resolve().parents[1]
    config = load_config(project_root / "config.example.toml")

    assert config.pipeline_mode == "standard"
    assert config.curriculum_profile == "high_school_math"
    assert config.curriculum_manifest_path == (
        project_root.parent
        / "exammaker-curriculum-benchmark"
        / "data/shared/curriculum/high_school_math.json"
    ).resolve()
    assert set(config.stages) == {
        "stage1",
        "stage2",
        "stage3",
        "stage4",
        "stage5a",
        "stage5b",
    }
    assert all(stage.provider == "ollama" for stage in config.stages.values())
    assert {
        stage_name: stage.temperature
        for stage_name, stage in config.stages.items()
    } == {
        "stage1": 0.0,
        "stage2": 1.0,
        "stage3": 1.0,
        "stage4": 1.0,
        "stage5a": 1.0,
        "stage5b": 1.0,
    }
    assert config.stages["stage2"].max_output_tokens == 32768
    assert config.stages["stage4"].max_output_tokens == 16384
    assert config.stages["stage5a"].max_output_tokens == 16384
    assert config.stages["stage3"].model == "qwen3.8:27b"
    assert config.max_cloud_calls == 0
    assert config.max_cloud_cost_usd == 0


def test_legacy_config_defaults_to_standard(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    contents = contents.replace('[pipeline]\nmode = "standard"\n\n', "", 1)
    path = tmp_path / "legacy.toml"
    path.write_text(contents)

    assert load_config(path).pipeline_mode == "standard"


def test_legacy_config_can_omit_curriculum_profile(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    contents = contents.replace(
        '[curriculum]\nprofile = "high_school_math"\n'
        'manifest = "../exammaker-curriculum-benchmark/data/shared/curriculum/high_school_math.json"\n\n',
        "",
        1,
    )
    path = tmp_path / "without-curriculum.toml"
    path.write_text(contents)

    config = load_config(path)

    assert config.curriculum_profile is None
    assert config.curriculum_manifest_path is None


def test_config_rejects_unsupported_curriculum_profile(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    path = tmp_path / "unsupported-profile.toml"
    path.write_text(
        contents.replace(
            'profile = "high_school_math"',
            'profile = "chemistry"',
        )
    )

    with pytest.raises(ValueError, match="curriculum.profile"):
        load_config(path)


def test_direct_mode_is_loaded(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    path = tmp_path / "direct.toml"
    path.write_text(contents.replace('mode = "standard"', 'mode = "direct"', 1))

    assert load_config(path).pipeline_mode == "direct"


@pytest.mark.parametrize("value", ['"experimental"', "true", "1", "[]"])
def test_config_rejects_invalid_pipeline_mode(tmp_path: Path, value: str) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    path = tmp_path / "invalid-mode.toml"
    path.write_text(contents.replace('mode = "standard"', f"mode = {value}", 1))

    with pytest.raises(ValueError, match="pipeline.mode"):
        load_config(path)


def test_temperature_change_is_independent_between_stages(
    tmp_path: Path,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    lines = contents.splitlines()
    stage_name = None
    for index, line in enumerate(lines):
        if line.startswith("[stages.") and line.endswith("]"):
            stage_name = line[len("[stages.") : -1]
        elif stage_name == "stage3" and line == "temperature = 1":
            lines[index] = "temperature = 0.25"
            break
    else:
        raise AssertionError("stage3 temperature setting was not found")
    path = tmp_path / "stage3-temperature.toml"
    path.write_text("\n".join(lines) + "\n")

    config = load_config(path)

    assert config.stages["stage1"].temperature == 0.0
    assert config.stages["stage2"].temperature == 1.0
    assert config.stages["stage3"].temperature == 0.25
    assert config.stages["stage4"].temperature == 1.0
    assert config.stages["stage5a"].temperature == 1.0
    assert config.stages["stage5b"].temperature == 1.0


def test_omitted_temperature_uses_none(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    contents = "\n".join(
        line for line in contents.splitlines() if not line.startswith("temperature = ")
    )
    path = tmp_path / "temperature-omitted.toml"
    path.write_text(contents + "\n")

    config = load_config(path)

    assert all(stage.temperature is None for stage in config.stages.values())


@pytest.mark.parametrize("value", ['"hot"', "true", "nan", "inf"])
def test_config_rejects_invalid_temperature(tmp_path: Path, value: str) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    lines = contents.splitlines()
    stage_name = None
    for index, line in enumerate(lines):
        if line.startswith("[stages.") and line.endswith("]"):
            stage_name = line[len("[stages.") : -1]
        elif stage_name == "stage2" and line == "temperature = 1":
            lines[index] = f"temperature = {value}"
            break
    else:
        raise AssertionError("stage2 temperature setting was not found")
    path = tmp_path / "invalid-temperature.toml"
    path.write_text("\n".join(lines) + "\n")

    with pytest.raises(ValueError, match="stages.stage2.temperature"):
        load_config(path)


def test_config_rejects_non_local_ollama_endpoint(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    path = tmp_path / "remote-ollama.toml"
    path.write_text(contents.replace("127.0.0.1:11434", "llm.example:11434"))

    with pytest.raises(ValueError, match="local loopback"):
        load_config(path)


def test_gitignore_blocks_secrets_databases_results_and_exam_materials() -> None:
    project_root = Path(__file__).resolve().parents[1]
    protected_paths = (
        ".env",
        ".env.local",
        "config.local.toml",
        "credentials.json",
        "data/evaluation/run.sqlite3",
        "private.db",
        "experiments/output.json",
        "results/report.json",
        "test_data/R7Z/problem_1/answer/target_answer.tex",
        "exam_materials/unreleased/problem.tex",
    )
    for path in protected_paths:
        result = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", path],
            cwd=project_root,
            check=False,
        )
        assert result.returncode == 0, f"{path} is not ignored"

    example = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", ".env.example"],
        cwd=project_root,
        check=False,
    )
    assert example.returncode == 1
