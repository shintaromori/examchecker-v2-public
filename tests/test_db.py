from __future__ import annotations

import hashlib
import os
import sqlite3
import stat

import pytest

from examchecker_v2 import db
from examchecker_v2.models import ProviderResponseStorageError


def test_original_material_bytes_and_hash_are_preserved(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    original = b"Question:\n\\int_0^1 x^2 dx\n"

    material_id = db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/x-tex",
        original,
    )
    loaded = db.get_material(app_config.database_path, exam_id, "question")

    assert loaded is not None
    assert loaded.id == material_id
    assert loaded.content == original
    assert loaded.sha256 == hashlib.sha256(original).hexdigest()


def test_cloud_permission_requires_a_reason(app_config) -> None:
    db.initialize(app_config.database_path)
    with pytest.raises(ValueError, match="permission note"):
        db.create_exam(
            app_config.database_path,
            "sample",
            cloud_allowed=True,
            cloud_permission_note="",
        )

    exam_id = db.create_exam(app_config.database_path, "sample")
    db.allow_cloud(app_config.database_path, exam_id, "Published material")
    exam = db.get_exam(app_config.database_path, exam_id)

    assert exam["cloud_allowed"] == 1
    assert exam["cloud_permission_note"] == "Published material"
    db.deny_cloud(app_config.database_path, exam_id)
    exam = db.get_exam(app_config.database_path, exam_id)
    assert exam["cloud_allowed"] == 0
    assert exam["cloud_permission_note"] is None


def test_new_database_schema_version_is_four(app_config) -> None:
    db.initialize(app_config.database_path)
    with sqlite3.connect(app_config.database_path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        application_id = connection.execute("PRAGMA application_id").fetchone()[0]
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(materials)")
        }
        stage_run_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(stage_runs)")
        }
    assert version == 4
    assert application_id == db.APPLICATION_ID_BY_MODE["standard"]
    assert "source_stage_run_id" in columns
    assert "mode" not in stage_run_columns


def test_new_direct_database_is_mode_locked(app_config) -> None:
    path = app_config.database_path.with_name("direct.sqlite3")

    db.initialize(path, "direct")

    assert db.validate_mode(path, "direct") == "direct"
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
        assert connection.execute("PRAGMA application_id").fetchone()[0] == (
            db.APPLICATION_ID_BY_MODE["direct"]
        )


def test_new_database_is_owner_only_on_posix(app_config) -> None:
    db.initialize(app_config.database_path)

    if os.name == "posix":
        assert stat.S_IMODE(app_config.database_path.stat().st_mode) == 0o600


def test_raw_provider_response_body_is_exact_and_immutable(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "raw response")
    stage_run_id = db.create_stage_run(
        app_config.database_path, exam_id, "stage1", None, []
    )
    call_id = db.reserve_llm_call(
        app_config.database_path,
        stage_run_id,
        "ollama",
        "test-model",
        "on",
        "{}",
        None,
        0,
        0,
    )
    body = b'{"output_text":"\\\\frac{a}{b}"}\x00\xff'

    body_id = db.save_provider_response_body(
        app_config.database_path,
        call_id,
        output_attempt=1,
        provider_attempt=1,
        provider="ollama",
        http_status=200,
        received_at="2026-11-12T12:00:00+00:00",
        response_body=body,
    )
    assert db.save_provider_response_body(
        app_config.database_path,
        call_id,
        output_attempt=1,
        provider_attempt=1,
        provider="ollama",
        http_status=200,
        received_at="2026-11-12T12:00:00+00:00",
        response_body=body,
    ) == body_id

    saved = db.provider_response_body(app_config.database_path, call_id)
    assert saved is not None
    assert saved["id"] == body_id
    assert saved["response_body"] == body
    assert saved["byte_length"] == len(body)
    assert saved["sha256"] == hashlib.sha256(body).hexdigest()
    assert saved["http_status"] == 200
    assert saved["output_attempt"] == saved["provider_attempt"] == 1

    with pytest.raises(ProviderResponseStorageError, match="conflicting raw response"):
        db.save_provider_response_body(
            app_config.database_path,
            call_id,
            output_attempt=1,
            provider_attempt=1,
            provider="ollama",
            http_status=200,
            received_at="2026-11-12T12:00:00+00:00",
            response_body=body + b"different",
        )

    with sqlite3.connect(app_config.database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "UPDATE provider_response_bodies SET response_body=? WHERE id=?",
                (b"changed", body_id),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "DELETE FROM provider_response_bodies WHERE id=?", (body_id,)
            )


def test_schema_three_migrates_additive_audit_tables(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "schema v3 copy")
    question_id = db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain",
        b"preserved",
    )
    with sqlite3.connect(app_config.database_path) as connection:
        connection.execute("DROP TABLE m0_m1_comparison_events")
        connection.execute("DROP TABLE stage_run_warning_links")
        connection.execute("DROP TABLE output_validation_events")
        connection.execute("DROP TABLE provider_response_bodies")
        connection.execute("PRAGMA user_version=3")

    db.initialize(app_config.database_path)

    loaded = db.get_material(app_config.database_path, exam_id, "question")
    assert loaded is not None
    assert loaded.id == question_id
    assert loaded.content == b"preserved"
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {
        "provider_response_bodies",
        "output_validation_events",
        "stage_run_warning_links",
        "m0_m1_comparison_events",
    } <= tables


def test_legacy_database_remains_unmarked_and_cannot_be_opened_as_direct(
    app_config,
) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "legacy standard")
    db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain",
        b"preserved",
    )
    with sqlite3.connect(app_config.database_path) as connection:
        connection.execute("PRAGMA application_id=0")
    before = hashlib.sha256(app_config.database_path.read_bytes()).hexdigest()

    with pytest.raises(RuntimeError, match="locked to standard mode"):
        db.initialize(app_config.database_path, "direct")

    assert hashlib.sha256(app_config.database_path.read_bytes()).hexdigest() == before
    db.initialize(app_config.database_path, "standard")
    assert hashlib.sha256(app_config.database_path.read_bytes()).hexdigest() == before
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute("PRAGMA application_id").fetchone()[0] == 0
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
    loaded = db.get_material(app_config.database_path, exam_id, "question")
    assert loaded is not None
    assert loaded.content == b"preserved"


def test_new_database_schema_and_mode_lock_rollback_together(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = app_config.database_path.with_name("incomplete-direct.sqlite3")
    monkeypatch.setattr(
        db,
        "_SCHEMA_SQL",
        "CREATE TABLE partial_table (id INTEGER); "
        "PRAGMA user_version=4; INVALID SQL;",
    )

    with pytest.raises(sqlite3.OperationalError):
        db.initialize(path, "direct")

    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("PRAGMA application_id").fetchone()[0] == 0
        user_tables = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    assert user_tables == []


def test_unknown_application_id_is_rejected_without_writing(app_config) -> None:
    db.initialize(app_config.database_path)
    with sqlite3.connect(app_config.database_path) as connection:
        connection.execute("PRAGMA application_id=123456")
    before = hashlib.sha256(app_config.database_path.read_bytes()).hexdigest()

    with pytest.raises(RuntimeError, match="unknown EXAMCHECKER SQLite application_id"):
        db.initialize(app_config.database_path, "standard")

    assert hashlib.sha256(app_config.database_path.read_bytes()).hexdigest() == before


def test_target_answer_rejects_public_and_legacy_filenames(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")

    for filename in ("answer.tex", "rigorous_answer.tex"):
        with pytest.raises(ValueError):
            db.add_material(
                app_config.database_path,
                exam_id,
                "target_answer",
                filename,
                "text/x-tex",
                b"not an accepted target",
            )

    with pytest.raises(ValueError, match="answer.tex"):
        db.add_material(
            app_config.database_path,
            exam_id,
            "independent_answer",
            "answer.tex",
            "text/x-tex",
            b"public answer",
            source_stage_run_id="nonexistent",
        )
    with sqlite3.connect(app_config.database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM materials WHERE exam_id=?", (exam_id,)
        ).fetchone()[0] == 0


def test_old_interim_database_is_rejected_without_migration(app_config) -> None:
    db.initialize(app_config.database_path)
    with sqlite3.connect(app_config.database_path) as connection:
        connection.execute("PRAGMA user_version=1")

    with pytest.raises(RuntimeError, match="fresh database"):
        db.initialize(app_config.database_path)


def test_schema_two_database_migrates_without_losing_materials(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    material_id = db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain",
        b"preserved",
    )
    stage_run_id = db.create_stage_run(
        app_config.database_path, exam_id, "stage1", None, [material_id]
    )
    db.finish_stage_run(
        app_config.database_path,
        stage_run_id,
        "completed",
        output={"question_count": 2},
    )
    with sqlite3.connect(app_config.database_path) as connection:
        connection.execute("ALTER TABLE materials DROP COLUMN source_stage_run_id")
        connection.execute("PRAGMA user_version=2")

    db.initialize(app_config.database_path)

    loaded = db.get_material(app_config.database_path, exam_id, "question")
    assert loaded is not None
    assert loaded.id == material_id
    assert loaded.content == b"preserved"
    runs = db.stage_runs(app_config.database_path, exam_id)
    assert len(runs) == 1
    assert runs[0]["id"] == stage_run_id
    assert runs[0]["output"] == {"question_count": 2}
    with sqlite3.connect(app_config.database_path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(materials)")
        }
    assert version == 4
    assert "source_stage_run_id" in columns


def test_schema_two_migration_rolls_back_after_failure(
    app_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.initialize(app_config.database_path)
    with sqlite3.connect(app_config.database_path) as connection:
        connection.execute("ALTER TABLE materials DROP COLUMN source_stage_run_id")
        connection.execute("PRAGMA user_version=2")

    migrate = db._migrate_v2_to_v3

    def fail_after_migration(connection: sqlite3.Connection) -> None:
        migrate(connection)
        raise sqlite3.OperationalError("injected migration failure")

    monkeypatch.setattr(db, "_migrate_v2_to_v3", fail_after_migration)
    with pytest.raises(sqlite3.OperationalError, match="injected migration failure"):
        db.initialize(app_config.database_path)

    with sqlite3.connect(app_config.database_path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(materials)")
        }
    assert version == 2
    assert "source_stage_run_id" not in columns


def test_source_material_cannot_be_updated_or_deleted(app_config) -> None:
    db.initialize(app_config.database_path)
    exam_id = db.create_exam(app_config.database_path, "sample")
    material_id = db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "q.txt",
        "text/plain",
        b"immutable",
    )
    with sqlite3.connect(app_config.database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "UPDATE materials SET content=? WHERE id=?",
                (b"changed", material_id),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("DELETE FROM materials WHERE id=?", (material_id,))
