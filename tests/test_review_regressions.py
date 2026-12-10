from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from examchecker_v2 import db
from examchecker_v2 import cli
from examchecker_v2.models import StageInputError
from examchecker_v2.pipeline import run_stage
from tests.support import FakeClient


def _factory(client: FakeClient):
    return lambda config, settings: client


def _add(
    app_config, exam_id: str, role: str, filename: str, text: str
) -> str:
    return db.add_material(
        app_config.database_path,
        exam_id,
        role,
        filename,
        "text/plain; charset=utf-8",
        text.encode("utf-8"),
    )


def _add_q_and_a(app_config, exam_id: str) -> None:
    _add(app_config, exam_id, "question", "question.tex", "Q-1")
    _add(app_config, exam_id, "target_answer", "target_answer.tex", "A-1")


def _seed_complete_m0(app_config, variant: str | None = "M0") -> str:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    _add_q_and_a(app_config, exam_id)
    _add(app_config, exam_id, "scope", "scope.txt", "scope")
    for stage in ("stage1", "stage3", "stage4"):
        run_stage(app_config, exam_id, stage, client_factory=_factory(FakeClient()))
    run_stage(
        app_config,
        exam_id,
        "stage5a",
        variant,
        client_factory=_factory(FakeClient()),
    )
    return exam_id


def test_cli_rejects_answer_tex_before_material_is_registered(
    app_config, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    public_answer = tmp_path / "answer.tex"
    public_answer.write_text("PUBLIC")
    monkeypatch.setattr(cli, "load_config", lambda _: app_config)
    args = cli.build_parser().parse_args(
        [
            "--config",
            str(app_config.path),
            "material-add",
            "--exam-id",
            exam_id,
            "--role",
            "target_answer",
            "--file",
            str(public_answer),
        ]
    )

    with pytest.raises(ValueError, match="target_answer.tex"):
        cli.run_command(args)
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM materials WHERE exam_id=?", (exam_id,)
        ).fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0

    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(
            [
                "material-add",
                "--exam-id",
                exam_id,
                "--role",
                "independent_answer",
                "--file",
                str(public_answer),
            ]
        )


def test_stage6_does_not_mix_question_generations(app_config) -> None:
    exam_id = _seed_complete_m0(app_config)
    _add(app_config, exam_id, "question", "question.tex", "Q-2")
    run_stage(
        app_config, exam_id, "stage1", client_factory=_factory(FakeClient())
    )

    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "integrity_error"
    assert report["question_validity_summary"]["M0"] is None
    assert any("current material generation" in error for error in report["integrity_errors"])
    stage5a = report["stages"]["stage5a"][0]
    assert stage5a["current_inputs_match"] is False


def test_stage6_does_not_reuse_target_answer_result_after_a_changes(
    app_config,
) -> None:
    exam_id = _seed_complete_m0(app_config)
    _add(app_config, exam_id, "target_answer", "target_answer.tex", "A-2")

    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "integrity_error"
    assert report["target_answer_correctness_summary"]["M0"] is None
    assert report["stages"]["stage5a"][0]["current_inputs_match"] is False


def test_omitted_stage5a_variant_is_saved_and_reported_as_m0(app_config) -> None:
    exam_id = _seed_complete_m0(app_config, variant=None)

    stage5a = [
        run for run in db.stage_runs(app_config.database_path, exam_id)
        if run["stage"] == "stage5a"
    ][0]
    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert stage5a["variant"] == "M0"
    assert report["completion"] == "complete"
    assert report["question_validity_summary"]["M0"] == {
        "valid": 1,
        "invalid": 0,
        "uncertain": 1,
    }
    assert report["m0_m1_comparison"] is None


def test_stage6_requires_current_m0_even_when_m1_succeeds(app_config) -> None:
    exam_id = _seed_complete_m0(app_config)
    run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(FakeClient()),
    )
    run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=_factory(FakeClient()),
    )
    run_stage(
        app_config,
        exam_id,
        "stage5a",
        "M1",
        client_factory=_factory(FakeClient()),
    )
    material_ids = db.latest_material_ids(app_config.database_path, exam_id)
    failed_m0 = db.create_stage_run(
        app_config.database_path,
        exam_id,
        "stage5a",
        "M0",
        [material_ids["question"], material_ids["target_answer"]],
    )
    db.finish_stage_run(
        app_config.database_path, failed_m0, "failed", error="injected M0 failure"
    )

    report = run_stage(app_config, exam_id, "stage6")["output"]

    assert report["completion"] == "incomplete"
    assert "stage5a" in report["missing_required_stages"]
    assert report["m0_m1_comparison"] is None


def test_report_reads_saved_stage6_without_migrating_or_writing_database(
    app_config, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exam_id = _seed_complete_m0(app_config)
    run_stage(app_config, exam_id, "stage6")
    with sqlite3.connect(app_config.database_path) as connection:
        connection.execute("ALTER TABLE materials DROP COLUMN source_stage_run_id")
        connection.execute("PRAGMA user_version=2")
    before = hashlib.sha256(app_config.database_path.read_bytes()).hexdigest()

    monkeypatch.setattr(cli, "load_config", lambda _: app_config)
    args = cli.build_parser().parse_args(
        [
            "--config",
            str(app_config.path),
            "report",
            "--exam-id",
            exam_id,
        ]
    )
    assert cli.run_command(args) == 0

    assert "Completion: **complete**" in capsys.readouterr().out
    assert hashlib.sha256(app_config.database_path.read_bytes()).hexdigest() == before
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_report_rejects_wrong_mode_without_writing_database(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    exam_id = _seed_complete_m0(app_config)
    run_stage(app_config, exam_id, "stage6")
    direct_config = replace(app_config, pipeline_mode="direct")
    before = hashlib.sha256(app_config.database_path.read_bytes()).hexdigest()

    monkeypatch.setattr(cli, "load_config", lambda _: direct_config)
    args = cli.build_parser().parse_args(
        [
            "--config",
            str(app_config.path),
            "report",
            "--exam-id",
            exam_id,
        ]
    )
    with pytest.raises(RuntimeError, match="locked to standard mode"):
        cli.run_command(args)

    assert hashlib.sha256(app_config.database_path.read_bytes()).hexdigest() == before


def _seed_question_with_b(app_config) -> str:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    _add_q_and_a(app_config, exam_id)
    _add(app_config, exam_id, "scope", "scope.txt", "confirmed test scope")
    run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(
            FakeClient(outputs=[{"answer_present": True, "answer_text": "B-1"}])
        ),
    )
    return exam_id


@pytest.mark.parametrize("stage,variant", [("stage5a", "M1"), ("stage5b", None)])
def test_old_independent_answer_is_rejected_after_question_changes(
    app_config, stage: str, variant: str | None
) -> None:
    exam_id = _seed_question_with_b(app_config)
    _add(app_config, exam_id, "question", "question.tex", "Q-2")
    run_stage(
        app_config, exam_id, "stage1", client_factory=_factory(FakeClient())
    )
    client = FakeClient()

    with pytest.raises(StageInputError):
        run_stage(
            app_config,
            exam_id,
            stage,
            variant,
            client_factory=_factory(client),
        )

    assert client.requests == []
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM materials WHERE role='independent_answer'"
        ).fetchone()[0] == 1


@pytest.mark.parametrize("stage,variant", [("stage5a", "M1"), ("stage5b", None)])
def test_stage2_answer_absence_never_falls_back_to_an_old_b(
    app_config, stage: str, variant: str | None
) -> None:
    exam_id = _seed_question_with_b(app_config)
    _add(app_config, exam_id, "question", "question.tex", "Q-2")
    run_stage(
        app_config,
        exam_id,
        "stage2",
        client_factory=_factory(
            FakeClient(outputs=[{"answer_present": False, "answer_text": None}])
        ),
    )
    client = FakeClient()

    with pytest.raises(StageInputError):
        run_stage(
            app_config,
            exam_id,
            stage,
            variant,
            client_factory=_factory(client),
        )

    assert client.requests == []
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM materials WHERE role='independent_answer'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM stage_runs WHERE stage='stage2'"
        ).fetchone()[0] == 2
        latest_output = connection.execute(
            "SELECT output_json FROM stage_runs WHERE stage='stage2' "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        ).fetchone()[0]
    assert '"answer_present": false' in latest_output
