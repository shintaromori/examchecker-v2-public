from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from examchecker_v2 import db
from examchecker_v2 import evaluation
from examchecker_v2.evaluation import (
    CASES,
    _scope,
    _seed_case,
    _source_paths,
    configure_experiment,
    validate_experiment_config,
)
from examchecker_v2.stages import stage3
from scripts.run_r7_evaluation import main
from tests.support import require_private_data_files


def _write_canonical_case(
    dataset_root: Path,
    code: str,
    exam: str,
    problem_number: int,
    *,
    question: str,
    target_answer: str | None,
) -> tuple[Path, Path]:
    problem_root = dataset_root / exam / code
    problem_root.mkdir(parents=True, exist_ok=True)
    question_path = problem_root / "question.tex"
    answer_path = problem_root / "target_answer.tex"
    question_path.write_text(question, encoding="utf-8")
    if target_answer is not None:
        answer_path.write_text(target_answer, encoding="utf-8")
    return question_path, answer_path


def test_r7_evaluator_accepts_direct_mode_without_b_stages(app_config) -> None:
    config = replace(app_config, pipeline_mode="direct")

    provider, reserved_cost = validate_experiment_config(
        config, problem_codes=["R7Z-01"], cloud_permission_note=None
    )
    assert provider == {"ollama"}
    assert reserved_cost == 0.0


def test_evaluator_covers_fixed_r7_r8_manifest_and_confirmed_scope_groups(
    app_config,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    required_fixed_data = [
        "data/fixed/manifest.json",
        *(
            f"data/fixed/{case.exam}/{case.code}/{filename}"
            for case in CASES
            for filename in ("question.tex", "target_answer.tex")
        ),
    ]
    require_private_data_files(project_root, *required_fixed_data)
    manifest = json.loads(
        (project_root / "data/fixed/manifest.json").read_text(encoding="utf-8")
    )
    case_codes = {case.code for case in CASES}

    assert case_codes == {item["id"] for item in manifest["problems"]}
    assert len(CASES) == 24
    assert sum(case.exam.startswith("R7") for case in CASES) == 12
    assert sum(case.exam.startswith("R8") for case in CASES) == 12

    assert manifest["review_status"]["curriculum_scope"] == "confirmed"
    assert all(
        item["scope_status"] == "confirmed" for item in manifest["problems"]
    )
    expected_group_a = {
        "R7Z-01",
        "R7Z-02",
        "R7Z-03",
        "R8Z-01",
        "R8Z-02",
        "R8Z-03",
    }
    problem_groups = {
        item["id"]: item["scope_group"] for item in manifest["problems"]
    }
    assert {code for code, group in problem_groups.items() if group == "A"} == (
        expected_group_a
    )
    assert {code for code, group in problem_groups.items() if group == "B"} == (
        case_codes - expected_group_a
    )

    expected_included = {
        "A": [
            "数学Ⅰ：全範囲",
            "数学Ⅱ：全範囲",
            "数学A：図形の性質、場合の数と確率",
            "数学B：数列",
            "数学C：ベクトル",
        ],
        "B": [
            "数学Ⅰ：全範囲",
            "数学Ⅱ：全範囲",
            "数学Ⅲ：全範囲",
            "数学A：図形の性質、場合の数と確率",
            "数学B：数列",
            "数学C：ベクトル、平面上の曲線と複素数平面",
        ],
    }
    assert manifest["scope_groups"]["A"]["included_subject_areas"] == {
        "数学Ⅰ": ["全範囲"],
        "数学Ⅱ": ["全範囲"],
        "数学A": ["図形の性質", "場合の数と確率"],
        "数学B": ["数列"],
        "数学C": ["ベクトル"],
    }
    assert manifest["scope_groups"]["B"]["included_subject_areas"] == {
        "数学Ⅰ": ["全範囲"],
        "数学Ⅱ": ["全範囲"],
        "数学Ⅲ": ["全範囲"],
        "数学A": ["図形の性質", "場合の数と確率"],
        "数学B": ["数列"],
        "数学C": ["ベクトル", "平面上の曲線と複素数平面"],
    }
    assert manifest["scope_groups"]["A"]["excluded_subjects"] == ["数学Ⅲ"]
    assert manifest["scope_groups"]["A"]["excluded_subject_areas"] == {
        "数学B": ["統計的な推測"],
        "数学C": ["平面上の曲線と複素数平面"],
    }
    assert manifest["scope_groups"]["B"]["excluded_subject_areas"] == {
        "数学B": ["統計的な推測"]
    }

    db.initialize(app_config.database_path)
    scope_texts = {}
    for case in CASES:
        exam_id = _seed_case(app_config.database_path, case)
        _, user_input, _, materials = stage3.build(
            str(app_config.database_path), exam_id
        )
        scope_text = user_input.split("CONFIRMED SCOPE:\n", 1)[1].split(
            "\n\nCURRICULUM REFERENCE:", 1
        )[0]
        scope_texts[case.code] = scope_text
        assert any(material.role == "scope" for material in materials)
        assert "未確認" not in scope_text
        assert "数学Ⅰの「データの分析」は出題範囲に含む。" in scope_text
        assert "数学B「統計的な推測」" in scope_text
        assert "弘前大学公開問題PDFの表紙" in scope_text

        group = problem_groups[case.code]
        included_section = scope_text.split("出題範囲（科目・分野）:\n", 1)[
            1
        ].split("\n対象外", 1)[0]
        for expected_line in expected_included[group]:
            assert expected_line in included_section

        if group == "A":
            assert "対象外科目: 数学Ⅲ" in scope_text
            assert "数学C：ベクトル、平面上の曲線と複素数平面" not in (
                included_section
            )
            assert "数学C「平面上の曲線と複素数平面」" in scope_text
        else:
            assert "数学Ⅲ：全範囲" in included_section
            assert (
                "数学C：ベクトル、平面上の曲線と複素数平面"
                in included_section
            )

    for r7_code, r8_code in (
        ("R7Z-01", "R8Z-01"),
        ("R7Z-04", "R8Z-04"),
        ("R7K-01", "R8K-01"),
    ):
        assert scope_texts[r7_code] == scope_texts[r8_code]

    r8_case = next(case for case in CASES if case.code == "R8Z-01")
    provider, reserved_cost = validate_experiment_config(
        app_config, problem_codes=[r8_case.code], cloud_permission_note=None
    )
    assert provider == {"ollama"}
    assert reserved_cost == 0.0
    assert _source_paths(r8_case) == (
        project_root / "data/fixed/R8Z/R8Z-01/question.tex",
        project_root / "data/fixed/R8Z/R8Z-01/target_answer.tex",
    )


def test_r7_legacy_script_delegates_to_the_official_cli(
    tmp_path: Path,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    config_path = tmp_path / "direct.toml"
    config_path.write_text(contents.replace('mode = "standard"', 'mode = "direct"', 1))
    database_path = tmp_path / "r7.sqlite3"

    with pytest.raises(SystemExit) as error:
        main(["--config", str(config_path), "--help"])

    assert error.value.code == 0
    assert not database_path.exists()


def test_r7_runner_imports_canonical_target_and_preserves_public_answer(
    app_config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset_root = tmp_path / "fixed"
    question_path, answer_path = _write_canonical_case(
        dataset_root,
        "R7Z-01",
        "R7Z",
        1,
        question="CANONICAL QUESTION",
        target_answer="CANONICAL TARGET",
    )
    monkeypatch.setattr(evaluation, "FIXED_DATASET_ROOT", dataset_root)
    project_root = Path(__file__).resolve().parents[1]
    require_private_data_files(project_root, "data/fixed/manifest.json")
    canonical_manifest = project_root / "data/fixed/manifest.json"
    (dataset_root / "manifest.json").write_bytes(canonical_manifest.read_bytes())
    db.initialize(app_config.database_path)

    case = next(case for case in CASES if case.code == "R7Z-01")
    exam_id = _seed_case(app_config.database_path, case)

    target = db.get_material(app_config.database_path, exam_id, "target_answer")
    assert target is not None
    assert target.filename == "target_answer.tex"
    assert target.content == b"CANONICAL TARGET"
    assert target.sha256 == hashlib.sha256(b"CANONICAL TARGET").hexdigest()
    question_material = db.get_material(app_config.database_path, exam_id, "question")
    assert question_material is not None
    assert question_material.content == b"CANONICAL QUESTION"
    assert answer_path.read_text(encoding="utf-8") == "CANONICAL TARGET"
    assert question_path.read_text(encoding="utf-8") == "CANONICAL QUESTION"
    with pytest.raises(KeyError):
        db.get_material(app_config.database_path, exam_id, "public_answer")


def test_r7_runner_requires_canonical_answer_without_old_source_fallback(
    tmp_path: Path,
    app_config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset_root = tmp_path / "fixed"
    _write_canonical_case(
        dataset_root,
        "R7Z-01",
        "R7Z",
        1,
        question="CANONICAL QUESTION",
        target_answer=None,
    )
    monkeypatch.setattr(evaluation, "FIXED_DATASET_ROOT", dataset_root)
    db.initialize(app_config.database_path)

    case = next(case for case in CASES if case.code == "R7Z-01")
    with pytest.raises(FileNotFoundError, match="target_answer.tex"):
        _seed_case(app_config.database_path, case)

    with db.connection(app_config.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM exams").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("max_cloud_calls", "max_cloud_cost_usd", "expected_error"),
    [
        (4, 0.25, "8 nominal calls for direct"),
        (8, 0.01, "Cloud cost limit is below the conservative nominal reservation"),
    ],
)
def test_openai_budget_preflight_scales_with_selected_problems(
    app_config,
    max_cloud_calls: int,
    max_cloud_cost_usd: float,
    expected_error: str,
) -> None:
    config = configure_experiment(
        app_config,
        mode="direct",
        provider="openai",
        model="gpt-6-luna",
        reasoning="medium",
        max_cloud_calls=max_cloud_calls,
        max_cloud_cost_usd=max_cloud_cost_usd,
        input_price_per_million=0.1,
        output_price_per_million=0.5,
    )

    with pytest.raises(ValueError, match=expected_error):
        validate_experiment_config(
            config,
            problem_codes=["R7Z-01", "R7K-03"],
            cloud_permission_note="Offline budget validation",
        )


def test_r7_legacy_script_defaults_to_all_problems_and_delegates_to_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    config_path = project_root / "config.example.toml"
    database_path = tmp_path / "r7.sqlite3"
    cli_calls: list[list[str]] = []
    monkeypatch.setattr(
        "scripts.run_r7_evaluation.cli_main",
        lambda arguments: cli_calls.append(arguments),
    )

    main(
        [
            "--config",
            str(config_path),
            "--database",
            str(database_path),
        ]
    )

    assert cli_calls == [
        [
            "--config",
            str(config_path.resolve()),
            "evaluate-r7",
            "--database",
            str(database_path.resolve()),
            "--problems",
            *[case.code for case in CASES],
            "--mode",
            "standard",
        ]
    ]


@pytest.mark.parametrize(
    ("mode", "provider", "model", "reasoning", "expected_error"),
    [
        ("direct", "ollama", "qwen3.8:27b", "on", "only supports standard mode"),
        ("standard", "openai", "gpt-6-luna", "medium", "local-only"),
    ],
)
def test_r7_legacy_script_rejects_direct_or_cloud_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    provider: str,
    model: str,
    reasoning: str,
    expected_error: str,
) -> None:
    project_root = Path(__file__).resolve().parents[1]
    contents = (project_root / "config.example.toml").read_text()
    contents = contents.replace('mode = "standard"', f'mode = "{mode}"', 1)
    contents = contents.replace('provider = "ollama"', f'provider = "{provider}"')
    contents = contents.replace('model = "qwen3.8:27b"', f'model = "{model}"')
    contents = contents.replace('reasoning = "on"', f'reasoning = "{reasoning}"')
    config_path = tmp_path / "config.toml"
    config_path.write_text(contents)
    database_path = tmp_path / "r7.sqlite3"
    cli_calls: list[list[str]] = []
    monkeypatch.setattr(
        "scripts.run_r7_evaluation.cli_main",
        lambda arguments: cli_calls.append(arguments),
    )

    with pytest.raises(SystemExit) as error:
        main(
            [
                "--config",
                str(config_path),
                "--database",
                str(database_path),
            ]
        )

    assert error.value.code == 2
    assert expected_error in capsys.readouterr().err
    assert cli_calls == []
