from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from examchecker_v2.models import (
    AuditPersistenceError,
    Material,
    ProviderResponseStorageError,
)

MATERIAL_ROLES = {
    "question",
    "target_answer",
    "grading",
    "scope",
    "curriculum",
    "independent_answer",
}
IMPORTABLE_MATERIAL_ROLES = MATERIAL_ROLES - {"independent_answer"}
TARGET_ANSWER_FILENAME = "target_answer.tex"
APPLICATION_ID_BY_MODE = {
    "standard": 0x45585331,
    "direct": 0x45584431,
}
MODE_BY_APPLICATION_ID = {
    application_id: mode for mode, application_id in APPLICATION_ID_BY_MODE.items()
}

_BASE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS exams (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    cloud_allowed INTEGER NOT NULL DEFAULT 0
        CHECK (cloud_allowed IN (0, 1)),
    cloud_permission_note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conditions (
    id TEXT PRIMARY KEY,
    exam_id TEXT NOT NULL REFERENCES exams(id),
    fingerprint TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(exam_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS conditions_by_exam
    ON conditions(exam_id, created_at);
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id TEXT PRIMARY KEY,
    condition_id TEXT NOT NULL REFERENCES conditions(id),
    status TEXT NOT NULL
        CHECK (status IN ('running', 'completed', 'failed')),
    repetition INTEGER,
    error TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS pipeline_runs_by_condition
    ON pipeline_runs(condition_id, created_at);
CREATE TABLE IF NOT EXISTS materials (
    id TEXT PRIMARY KEY,
    exam_id TEXT NOT NULL REFERENCES exams(id),
    role TEXT NOT NULL,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    content BLOB NOT NULL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    source_stage_run_id TEXT REFERENCES stage_runs(id),
    supersedes_material_id TEXT REFERENCES materials(id)
);
CREATE INDEX IF NOT EXISTS materials_by_exam_role
    ON materials(exam_id, role, created_at);
CREATE TRIGGER IF NOT EXISTS materials_no_update
BEFORE UPDATE ON materials
BEGIN
    SELECT RAISE(ABORT, 'source materials are immutable');
END;
CREATE TRIGGER IF NOT EXISTS materials_no_delete
BEFORE DELETE ON materials
BEGIN
    SELECT RAISE(ABORT, 'source materials are immutable');
END;
CREATE TABLE IF NOT EXISTS stage_runs (
    id TEXT PRIMARY KEY,
    exam_id TEXT NOT NULL REFERENCES exams(id),
    pipeline_run_id TEXT REFERENCES pipeline_runs(id),
    stage TEXT NOT NULL,
    variant TEXT,
    status TEXT NOT NULL
        CHECK (status IN ('running', 'completed', 'failed', 'blocked')),
    input_material_ids_json TEXT NOT NULL,
    output_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS stage_runs_by_exam_stage
    ON stage_runs(exam_id, stage, created_at);
CREATE INDEX IF NOT EXISTS stage_runs_by_pipeline
    ON stage_runs(pipeline_run_id, stage, created_at);
CREATE TABLE IF NOT EXISTS llm_calls (
    id TEXT PRIMARY KEY,
    stage_run_id TEXT NOT NULL REFERENCES stage_runs(id),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    reasoning_json TEXT NOT NULL,
    request_json TEXT NOT NULL,
    response_json TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    reserved_cost_usd REAL,
    actual_cost_usd REAL,
    duration_ms INTEGER,
    status TEXT NOT NULL
        CHECK (status IN ('reserved', 'completed', 'failed', 'usage_unknown')),
    error TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS llm_calls_by_provider
    ON llm_calls(provider, created_at);
"""

_AUDIT_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS provider_response_bodies (
        id TEXT PRIMARY KEY,
        llm_call_id TEXT NOT NULL UNIQUE REFERENCES llm_calls(id),
        output_attempt INTEGER NOT NULL CHECK (output_attempt > 0),
        provider_attempt INTEGER NOT NULL CHECK (provider_attempt > 0),
        provider TEXT NOT NULL CHECK (provider IN ('ollama', 'openai')),
        http_status INTEGER CHECK (
            http_status IS NULL OR http_status BETWEEN 100 AND 599
        ),
        received_at TEXT NOT NULL,
        response_body BLOB NOT NULL,
        byte_length INTEGER NOT NULL CHECK (byte_length >= 0),
        sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        CHECK (length(response_body) = byte_length)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS output_validation_events (
        id TEXT PRIMARY KEY,
        llm_call_id TEXT REFERENCES llm_calls(id),
        stage_run_id TEXT NOT NULL REFERENCES stage_runs(id),
        stage TEXT NOT NULL,
        variant TEXT,
        output_attempt INTEGER NOT NULL CHECK (output_attempt > 0),
        raw_output_sha256 TEXT NOT NULL,
        rules_version TEXT NOT NULL,
        level INTEGER CHECK (level IS NULL OR level IN (1, 2, 3)),
        status TEXT NOT NULL CHECK (status IN ('accepted', 'warning', 'rejected')),
        code TEXT NOT NULL,
        message TEXT NOT NULL,
        json_pointer TEXT,
        location_kind TEXT,
        raw_offset_chars INTEGER,
        raw_offset_bytes INTEGER,
        raw_escape TEXT,
        decoded_offset INTEGER,
        codepoint TEXT,
        candidate_command TEXT,
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS output_validation_events_by_stage
        ON output_validation_events(stage_run_id, output_attempt, created_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS stage_run_warning_links (
        source_event_id TEXT NOT NULL
            REFERENCES output_validation_events(id),
        source_material_id TEXT NOT NULL REFERENCES materials(id),
        consumer_stage_run_id TEXT NOT NULL REFERENCES stage_runs(id),
        created_at TEXT NOT NULL,
        PRIMARY KEY (source_event_id, consumer_stage_run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS m0_m1_comparison_events (
        id TEXT PRIMARY KEY,
        exam_id TEXT NOT NULL REFERENCES exams(id),
        m0_run_id TEXT REFERENCES stage_runs(id),
        m1_run_id TEXT REFERENCES stage_runs(id),
        pair_status TEXT NOT NULL
            CHECK (pair_status IN ('eligible', 'eligible_with_warning', 'incomplete')),
        warning_event_ids_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS provider_response_bodies_no_update
    BEFORE UPDATE ON provider_response_bodies
    BEGIN
        SELECT RAISE(ABORT, 'provider response bodies are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS provider_response_bodies_no_delete
    BEFORE DELETE ON provider_response_bodies
    BEGIN
        SELECT RAISE(ABORT, 'provider response bodies are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS output_validation_events_no_update
    BEFORE UPDATE ON output_validation_events
    BEGIN
        SELECT RAISE(ABORT, 'output validation events are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS output_validation_events_no_delete
    BEFORE DELETE ON output_validation_events
    BEGIN
        SELECT RAISE(ABORT, 'output validation events are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS stage_run_warning_links_no_update
    BEFORE UPDATE ON stage_run_warning_links
    BEGIN
        SELECT RAISE(ABORT, 'stage warning links are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS stage_run_warning_links_no_delete
    BEFORE DELETE ON stage_run_warning_links
    BEGIN
        SELECT RAISE(ABORT, 'stage warning links are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS m0_m1_comparison_events_no_update
    BEFORE UPDATE ON m0_m1_comparison_events
    BEGIN
        SELECT RAISE(ABORT, 'comparison events are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS m0_m1_comparison_events_no_delete
    BEFORE DELETE ON m0_m1_comparison_events
    BEGIN
        SELECT RAISE(ABORT, 'comparison events are immutable');
    END
    """,
)

_AUDIT_SCHEMA_SQL = ";\n".join(
    statement.strip() for statement in _AUDIT_SCHEMA_STATEMENTS
) + ";"
_SCHEMA_SQL = _BASE_SCHEMA_SQL + _AUDIT_SCHEMA_SQL + "\nPRAGMA user_version=5;\n"


def _filename_basename(filename: str) -> str:
    return filename.replace("\\", "/").rsplit("/", 1)[-1]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _id() -> str:
    return uuid.uuid4().hex


@contextmanager
def connection(path: str | Path) -> Iterator[sqlite3.Connection]:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate_v2_to_v3(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "ALTER TABLE materials ADD COLUMN source_stage_run_id "
        "TEXT REFERENCES stage_runs(id)"
    )
    conn.execute("PRAGMA user_version=3")


def _migrate_v3_to_v4(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    for statement in _AUDIT_SCHEMA_STATEMENTS:
        conn.execute(statement)
    conn.execute("PRAGMA user_version=4")


def _migrate_v4_to_v5(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS conditions (
            id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(id),
            fingerprint TEXT NOT NULL,
            spec_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(exam_id, fingerprint)
        );
        CREATE INDEX IF NOT EXISTS conditions_by_exam
            ON conditions(exam_id, created_at);
        CREATE TABLE IF NOT EXISTS pipeline_runs (
            id TEXT PRIMARY KEY,
            condition_id TEXT NOT NULL REFERENCES conditions(id),
            status TEXT NOT NULL
                CHECK (status IN ('running', 'completed', 'failed')),
            repetition INTEGER,
            error TEXT,
            created_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS pipeline_runs_by_condition
            ON pipeline_runs(condition_id, created_at);
        PRAGMA user_version=5;
        """
    )
    material_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(materials)")
    }
    if "supersedes_material_id" not in material_columns:
        conn.execute(
            "ALTER TABLE materials ADD COLUMN supersedes_material_id "
            "TEXT REFERENCES materials(id)"
        )
    stage_run_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(stage_runs)")
    }
    if "pipeline_run_id" not in stage_run_columns:
        conn.execute(
            "ALTER TABLE stage_runs ADD COLUMN pipeline_run_id "
            "TEXT REFERENCES pipeline_runs(id)"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS stage_runs_by_pipeline "
        "ON stage_runs(pipeline_run_id, stage, created_at)"
    )


def _stored_mode(
    conn: sqlite3.Connection, allow_uninitialized: bool = False
) -> str | None:
    application_id = conn.execute("PRAGMA application_id").fetchone()[0]
    if application_id in MODE_BY_APPLICATION_ID:
        return MODE_BY_APPLICATION_ID[application_id]
    if application_id != 0:
        raise RuntimeError(
            f"unknown EXAMCHECKER SQLite application_id: 0x{application_id:08x}"
        )

    version = conn.execute("PRAGMA user_version").fetchone()[0]
    has_user_objects = (
        conn.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone()
        is not None
    )
    if version == 0 and not has_user_objects:
        if allow_uninitialized:
            return None
        raise RuntimeError("database has not been initialized")
    return "standard"


def validate_mode(path: str | Path, mode: str) -> str:
    if not isinstance(mode, str) or mode not in APPLICATION_ID_BY_MODE:
        raise ValueError(f"unknown pipeline mode: {mode}")
    db_path = Path(path).expanduser().resolve()
    if not db_path.is_file():
        raise RuntimeError(f"database does not exist: {db_path}")

    database_uri = f"{db_path.as_uri()}?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True, timeout=30)) as conn:
        conn.execute("PRAGMA query_only=ON")
        stored_mode = _stored_mode(conn)
    if stored_mode != mode:
        raise RuntimeError(
            f"database is locked to {stored_mode} mode, not {mode} mode"
        )
    return stored_mode


def initialize(path: str | Path, mode: str = "standard") -> None:
    if not isinstance(mode, str) or mode not in APPLICATION_ID_BY_MODE:
        raise ValueError(f"unknown pipeline mode: {mode}")
    with connection(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        stored_mode = _stored_mode(conn, allow_uninitialized=True)
        if stored_mode is not None and stored_mode != mode:
            raise RuntimeError(
                f"database is locked to {stored_mode} mode, not {mode} mode"
            )
        if version == 2:
            _migrate_v2_to_v3(conn)
            version = 3
        if version == 3:
            _migrate_v3_to_v4(conn)
            version = 4
        if version == 4:
            _migrate_v4_to_v5(conn)
            version = 5
        if version not in (0, 5):
            raise RuntimeError(
                f"unsupported database schema version: {version}; "
                "use a fresh database file"
            )
        if version == 0:
            if stored_mode is None:
                conn.executescript(
                    "BEGIN IMMEDIATE;\n"
                    f"PRAGMA application_id={APPLICATION_ID_BY_MODE[mode]};\n"
                    f"{_SCHEMA_SQL}\n"
                    "COMMIT;"
                )
            else:
                conn.executescript(_SCHEMA_SQL)
    if os.name == "posix":
        os.chmod(Path(path), 0o600)


def create_exam(
    path: str | Path,
    title: str,
    cloud_allowed: bool = False,
    cloud_permission_note: str | None = None,
) -> str:
    if cloud_allowed and not (cloud_permission_note and cloud_permission_note.strip()):
        raise ValueError("Cloud permission requires a non-empty permission note")
    exam_id = _id()
    with connection(path) as conn:
        conn.execute(
            """
            INSERT INTO exams (id, title, cloud_allowed, cloud_permission_note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (exam_id, title, int(cloud_allowed), cloud_permission_note, _now()),
        )
    return exam_id


def get_exam(path: str | Path, exam_id: str) -> sqlite3.Row:
    with connection(path) as conn:
        row = conn.execute("SELECT * FROM exams WHERE id=?", (exam_id,)).fetchone()
    if row is None:
        raise KeyError(f"unknown exam id: {exam_id}")
    return row


def create_condition(
    path: str | Path,
    exam_id: str,
    spec: dict[str, Any],
) -> str:
    spec_json = json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(spec_json.encode("utf-8")).hexdigest()
    condition_id = _id()
    with connection(path) as conn:
        existing = conn.execute(
            "SELECT id FROM conditions WHERE exam_id=? AND fingerprint=?",
            (exam_id, fingerprint),
        ).fetchone()
        if existing is not None:
            return existing["id"]
        conn.execute(
            """
            INSERT INTO conditions (id, exam_id, fingerprint, spec_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (condition_id, exam_id, fingerprint, spec_json, _now()),
        )
    return condition_id


def get_condition(path: str | Path, condition_id: str) -> sqlite3.Row:
    with connection(path) as conn:
        row = conn.execute(
            "SELECT * FROM conditions WHERE id=?", (condition_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f"unknown condition id: {condition_id}")
    return row


def create_pipeline_run(
    path: str | Path,
    condition_id: str,
    repetition: int | None = None,
) -> str:
    if repetition is not None and (type(repetition) is not int or repetition < 1):
        raise ValueError("pipeline repetition must be a positive integer")
    run_id = _id()
    with connection(path) as conn:
        conn.execute(
            """
            INSERT INTO pipeline_runs
                (id, condition_id, status, repetition, created_at)
            VALUES (?, ?, 'running', ?, ?)
            """,
            (run_id, condition_id, repetition, _now()),
        )
    return run_id


def finish_pipeline_run(
    path: str | Path,
    run_id: str,
    status: str,
    error: str | None = None,
) -> None:
    if status not in {"completed", "failed"}:
        raise ValueError(f"invalid pipeline run status: {status}")
    with connection(path) as conn:
        cursor = conn.execute(
            """
            UPDATE pipeline_runs
            SET status=?, error=?, completed_at=?
            WHERE id=? AND status='running'
            """,
            (status, error, _now(), run_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"pipeline run is missing or already finished: {run_id}")


def pipeline_run(path: str | Path, run_id: str) -> sqlite3.Row:
    with connection(path) as conn:
        row = conn.execute(
            "SELECT * FROM pipeline_runs WHERE id=?", (run_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f"unknown pipeline run id: {run_id}")
    return row


def pipeline_runs(path: str | Path, condition_id: str) -> list[dict[str, Any]]:
    with connection(path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM pipeline_runs
            WHERE condition_id=? ORDER BY created_at, id
            """,
            (condition_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def ensure_legacy_pipeline_run(
    path: str | Path,
    exam_id: str,
    mode: str,
    condition_metadata: dict[str, Any] | None = None,
) -> str:
    """Return the open compatibility Run used by the legacy stage API."""
    with connection(path) as conn:
        row = conn.execute(
            """
            SELECT pipeline_runs.id
            FROM pipeline_runs
            JOIN conditions ON conditions.id = pipeline_runs.condition_id
            WHERE conditions.exam_id=? AND pipeline_runs.status='running'
            ORDER BY pipeline_runs.created_at DESC, pipeline_runs.id DESC
            LIMIT 1
            """,
            (exam_id,),
        ).fetchone()
    if row is None:
        spec = {
            "mode": mode,
            "materials": latest_material_ids(path, exam_id),
            "legacy_entrypoint": True,
        }
        if condition_metadata is not None:
            spec.update(condition_metadata)
        condition_id = create_condition(path, exam_id, spec)
        pipeline_run_id = create_pipeline_run(path, condition_id)
    else:
        pipeline_run_id = row["id"]
    with connection(path) as conn:
        conn.execute(
            """
            UPDATE stage_runs
            SET pipeline_run_id=?
            WHERE exam_id=? AND pipeline_run_id IS NULL
            """,
            (pipeline_run_id, exam_id),
        )
    return pipeline_run_id


def allow_cloud(path: str | Path, exam_id: str, permission_note: str) -> None:
    if not permission_note.strip():
        raise ValueError("Cloud permission requires a non-empty permission note")
    with connection(path) as conn:
        cursor = conn.execute(
            """
            UPDATE exams SET cloud_allowed=1, cloud_permission_note=? WHERE id=?
            """,
            (permission_note, exam_id),
        )
        if cursor.rowcount != 1:
            raise KeyError(f"unknown exam id: {exam_id}")


def deny_cloud(path: str | Path, exam_id: str) -> None:
    with connection(path) as conn:
        cursor = conn.execute(
            """
            UPDATE exams
            SET cloud_allowed=0, cloud_permission_note=NULL
            WHERE id=?
            """,
            (exam_id,),
        )
        if cursor.rowcount != 1:
            raise KeyError(f"unknown exam id: {exam_id}")


def add_material(
    path: str | Path,
    exam_id: str,
    role: str,
    filename: str,
    media_type: str,
    content: bytes,
    source_stage_run_id: str | None = None,
    supersedes_material_id: str | None = None,
) -> str:
    if role not in MATERIAL_ROLES:
        raise ValueError(f"unsupported material role: {role}")
    if role == "target_answer" and filename != TARGET_ANSWER_FILENAME:
        raise ValueError(
            f"target_answer materials must be named {TARGET_ANSWER_FILENAME}"
        )
    if role in {"target_answer", "independent_answer"} and _filename_basename(
        filename
    ) == "answer.tex":
        raise ValueError(f"answer.tex cannot be registered as {role}")
    if role == "independent_answer" and source_stage_run_id is None:
        raise ValueError("independent_answer must come from a completed Stage 2 run")
    if role != "independent_answer" and source_stage_run_id is not None:
        raise ValueError("source_stage_run_id is only valid for independent_answer")
    material_id = _id()
    digest = hashlib.sha256(content).hexdigest()
    with connection(path) as conn:
        if role == "independent_answer":
            assert source_stage_run_id is not None
            _validate_independent_answer_source(
                conn, exam_id, source_stage_run_id, content
            )
        conn.execute(
            """
            INSERT INTO materials
                (id, exam_id, role, filename, media_type, content, sha256, created_at,
                  source_stage_run_id, supersedes_material_id)
              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                material_id,
                exam_id,
                role,
                filename,
                media_type,
                sqlite3.Binary(content),
                digest,
                _now(),
                source_stage_run_id,
                supersedes_material_id,
            ),
        )
    return material_id


def _validate_independent_answer_source(
    conn: sqlite3.Connection,
    exam_id: str,
    stage_run_id: str,
    content: bytes,
) -> list[str]:
    run = conn.execute(
        """
        SELECT stage, status, input_material_ids_json, output_json
        FROM stage_runs WHERE id=? AND exam_id=?
        """,
        (stage_run_id, exam_id),
    ).fetchone()
    if run is None or run["stage"] != "stage2" or run["status"] != "completed":
        raise ValueError("independent_answer source must be a completed Stage 2 run")
    output = json.loads(run["output_json"]) if run["output_json"] else None
    if (
        not isinstance(output, dict)
        or output.get("answer_present") is not True
        or not isinstance(output.get("answer_text"), str)
        or output["answer_text"].encode("utf-8") != content
    ):
        raise ValueError("independent_answer must match the Stage 2 output")
    input_ids = json.loads(run["input_material_ids_json"])
    if len(input_ids) != 2:
        raise ValueError("Stage 2 must have exactly one question and one scope input")
    question = conn.execute(
        """
        SELECT role FROM materials
        WHERE id=? AND exam_id=?
        """,
        (input_ids[0], exam_id),
    ).fetchone()
    if question is None or question["role"] != "question":
        raise ValueError("Stage 2 independent_answer source must use a question")
    scope = conn.execute(
        """
        SELECT role FROM materials
        WHERE id=? AND exam_id=?
        """,
        (input_ids[1], exam_id),
    ).fetchone()
    if scope is None or scope["role"] != "scope":
        raise ValueError("Stage 2 independent_answer source must use a scope")
    return input_ids


def get_material(
    path: str | Path, exam_id: str, role: str, required: bool = True
) -> Material | None:
    if role == "independent_answer":
        try:
            question = get_material(path, exam_id, "question")
            assert question is not None
            return get_current_independent_answer(path, exam_id, question.id)
        except KeyError:
            if required:
                raise
            return None
    with connection(path) as conn:
        row = conn.execute(
            """
            SELECT * FROM materials
            WHERE exam_id=? AND role=?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (exam_id, role),
        ).fetchone()
    if row is None:
        if required:
            raise KeyError(f"exam {exam_id} has no material with role {role}")
        return None
    if role == "target_answer" and row["filename"] != TARGET_ANSWER_FILENAME:
        raise ValueError(
            f"target_answer material must be named {TARGET_ANSWER_FILENAME}"
        )
    return _material_from_row(row)


def _material_from_row(row: sqlite3.Row) -> Material:
    content = bytes(row["content"])
    if hashlib.sha256(content).hexdigest() != row["sha256"]:
        raise RuntimeError(f"source material hash mismatch: {row['id']}")
    return Material(
        id=row["id"],
        exam_id=row["exam_id"],
        role=row["role"],
        filename=row["filename"],
        media_type=row["media_type"],
        content=content,
        sha256=row["sha256"],
        created_at=row["created_at"],
    )


def get_current_independent_answer(
    path: str | Path,
    exam_id: str,
    question_material_id: str,
    pipeline_run_id: str | None = None,
) -> Material:
    current_material_ids = latest_material_ids(path, exam_id)
    if current_material_ids.get("question") != question_material_id:
        raise KeyError("question material is not current")
    scope_material_id = current_material_ids.get("scope")
    if scope_material_id is None:
        raise KeyError("no current scope material is available for Stage 2")
    with connection(path) as conn:
        run_filter = "AND pipeline_run_id=?" if pipeline_run_id is not None else ""
        run_params: tuple[Any, ...] = (exam_id,)
        if pipeline_run_id is not None:
            run_params += (pipeline_run_id,)
        latest_run = conn.execute(
            f"""
            SELECT id, status, input_material_ids_json, output_json
            FROM stage_runs
            WHERE exam_id=? AND stage='stage2' {run_filter}
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            run_params,
        ).fetchone()
        if latest_run is None:
            raise KeyError("no Stage 2 run has generated an independent answer")
        if (
            latest_run["status"] != "completed"
            or json.loads(latest_run["input_material_ids_json"])
            != [question_material_id, scope_material_id]
        ):
            raise KeyError(
                "latest Stage 2 run does not match the current question and scope"
            )
        output = json.loads(latest_run["output_json"]) if latest_run["output_json"] else None
        if not isinstance(output, dict) or output.get("answer_present") is not True:
            raise KeyError("latest Stage 2 run did not produce an independent answer")
        material = conn.execute(
            """
            SELECT * FROM materials
            WHERE exam_id=? AND role='independent_answer' AND source_stage_run_id=?
            """,
            (exam_id, latest_run["id"]),
        ).fetchone()
        if material is None:
            raise KeyError("latest Stage 2 run has no stored independent answer")
        if _filename_basename(material["filename"]) == "answer.tex":
            raise ValueError("answer.tex cannot be used as independent_answer")
        _validate_independent_answer_source(
            conn, exam_id, latest_run["id"], bytes(material["content"])
        )
        return _material_from_row(material)


def latest_material_ids(path: str | Path, exam_id: str) -> dict[str, str]:
    with connection(path) as conn:
        rows = conn.execute(
            """
            SELECT role, id FROM materials
            WHERE exam_id=? ORDER BY created_at, id
            """,
            (exam_id,),
        ).fetchall()
    return {row["role"]: row["id"] for row in rows}


def create_stage_run(
    path: str | Path,
    exam_id: str,
    stage: str,
    variant: str | None,
    input_material_ids: list[str],
    pipeline_run_id: str | None = None,
) -> str:
    run_id = _id()
    with connection(path) as conn:
        conn.execute(
            """
            INSERT INTO stage_runs
                (id, exam_id, pipeline_run_id, stage, variant, status,
                 input_material_ids_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                exam_id,
                pipeline_run_id,
                stage,
                variant,
                "running",
                json.dumps(input_material_ids),
                _now(),
            ),
        )
    return run_id


def set_stage_inputs(
    path: str | Path, run_id: str, input_material_ids: list[str]
) -> None:
    with connection(path) as conn:
        cursor = conn.execute(
            """
            UPDATE stage_runs SET input_material_ids_json=?
            WHERE id=? AND status='running'
            """,
            (json.dumps(input_material_ids), run_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"stage run is missing or already finished: {run_id}")


def finish_stage_run(
    path: str | Path,
    run_id: str,
    status: str,
    output: dict[str, Any] | None = None,
    error: str | None = None,
    duration_ms: int | None = None,
) -> None:
    if status not in {"completed", "failed", "blocked"}:
        raise ValueError(f"invalid terminal stage status: {status}")
    with connection(path) as conn:
        cursor = conn.execute(
            """
            UPDATE stage_runs
            SET status=?, output_json=?, error=?, duration_ms=?
            WHERE id=? AND status='running'
            """,
            (
                status,
                json.dumps(output, ensure_ascii=False) if output is not None else None,
                error,
                duration_ms,
                run_id,
            ),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"stage run is missing or already finished: {run_id}")


def reserve_llm_call(
    path: str | Path,
    stage_run_id: str,
    provider: str,
    model: str,
    reasoning: str | None,
    request_json: str,
    reserved_cost_usd: float | None,
    max_cloud_calls: int,
    max_cloud_cost_usd: float,
) -> str:
    call_id = _id()
    with connection(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if provider == "openai":
            rows = conn.execute(
                """
                SELECT status, reserved_cost_usd, actual_cost_usd
                FROM llm_calls WHERE provider='openai'
                """
            ).fetchall()
            call_count = len(rows)
            if call_count >= max_cloud_calls:
                raise RuntimeError(
                    f"Cloud call limit reached ({call_count}/{max_cloud_calls})"
                )
            if any(row["status"] == "usage_unknown" for row in rows):
                raise RuntimeError(
                    "A previous Cloud call has unknown usage; budget is blocked"
                )
            spent = sum(
                row["actual_cost_usd"]
                if row["actual_cost_usd"] is not None
                else (row["reserved_cost_usd"] or 0.0)
                for row in rows
            )
            if reserved_cost_usd is None:
                raise RuntimeError("Cloud call has no cost reservation")
            if spent + reserved_cost_usd > max_cloud_cost_usd:
                raise RuntimeError(
                    "Cloud cost limit would be exceeded by this call"
                )

        conn.execute(
            """
            INSERT INTO llm_calls
                (id, stage_run_id, provider, model, reasoning_json, request_json,
                 reserved_cost_usd, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'reserved', ?)
            """,
            (
                call_id,
                stage_run_id,
                provider,
                model,
                json.dumps(reasoning),
                request_json,
                reserved_cost_usd,
                _now(),
            ),
        )
    return call_id


def finish_llm_call(
    path: str | Path,
    call_id: str,
    status: str,
    response_json: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    actual_cost_usd: float | None,
    duration_ms: int | None,
    error: str | None = None,
) -> None:
    if status not in {"completed", "failed", "usage_unknown"}:
        raise ValueError(f"invalid terminal LLM call status: {status}")
    with connection(path) as conn:
        cursor = conn.execute(
            """
            UPDATE llm_calls
            SET status=?, response_json=?, input_tokens=?, output_tokens=?,
                actual_cost_usd=?, duration_ms=?, error=?
            WHERE id=? AND status='reserved'
            """,
            (
                status,
                response_json,
                input_tokens,
                output_tokens,
                actual_cost_usd,
                duration_ms,
                error,
                call_id,
            ),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"LLM call is missing or already finished: {call_id}")


def save_provider_response_body(
    path: str | Path,
    call_id: str,
    output_attempt: int,
    provider_attempt: int,
    provider: str,
    http_status: int | None,
    received_at: str,
    response_body: bytes,
) -> str:
    if not isinstance(response_body, bytes):
        raise TypeError("provider response body must be bytes")
    if output_attempt < 1 or provider_attempt < 1:
        raise ValueError("provider response attempt numbers must be positive")
    if provider not in {"ollama", "openai"}:
        raise ValueError(f"unsupported provider: {provider}")
    if http_status is not None and type(http_status) is not int:
        raise TypeError("HTTP status must be an integer or None")
    digest = hashlib.sha256(response_body).hexdigest()
    try:
        with connection(path) as conn:
            call = conn.execute(
                "SELECT provider FROM llm_calls WHERE id=?", (call_id,)
            ).fetchone()
            if call is None:
                raise ProviderResponseStorageError(
                    f"cannot store response body for unknown LLM call: {call_id}"
                )
            if call["provider"] != provider:
                raise ProviderResponseStorageError(
                    f"provider mismatch for LLM call: {call_id}"
                )
            existing = conn.execute(
                """
                SELECT id, output_attempt, provider_attempt, provider, http_status,
                       received_at, response_body, byte_length, sha256
                FROM provider_response_bodies WHERE llm_call_id=?
                """,
                (call_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["output_attempt"] == output_attempt
                    and existing["provider_attempt"] == provider_attempt
                    and existing["provider"] == provider
                    and existing["http_status"] == http_status
                    and existing["received_at"] == received_at
                    and bytes(existing["response_body"]) == response_body
                    and existing["byte_length"] == len(response_body)
                    and existing["sha256"] == digest
                ):
                    return existing["id"]
                raise ProviderResponseStorageError(
                    f"conflicting raw response body already stored for LLM call: {call_id}"
                )
            body_id = _id()
            conn.execute(
                """
                INSERT INTO provider_response_bodies
                    (id, llm_call_id, output_attempt, provider_attempt, provider,
                     http_status, received_at, response_body, byte_length, sha256,
                     created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    body_id,
                    call_id,
                    output_attempt,
                    provider_attempt,
                    provider,
                    http_status,
                    received_at,
                    sqlite3.Binary(response_body),
                    len(response_body),
                    digest,
                    _now(),
                ),
            )
    except sqlite3.Error as exc:
        raise ProviderResponseStorageError(
            f"failed to persist raw provider response for LLM call {call_id}"
        ) from exc
    return body_id


def provider_response_body(path: str | Path, call_id: str) -> dict[str, Any] | None:
    with connection(path) as conn:
        row = conn.execute(
            """
            SELECT id, llm_call_id, output_attempt, provider_attempt, provider,
                   http_status, received_at, response_body, byte_length, sha256,
                   created_at
            FROM provider_response_bodies WHERE llm_call_id=?
            """,
            (call_id,),
        ).fetchone()
    if row is None:
        return None
    body = bytes(row["response_body"])
    if len(body) != row["byte_length"]:
        raise RuntimeError(f"raw provider response length mismatch: {call_id}")
    if hashlib.sha256(body).hexdigest() != row["sha256"]:
        raise RuntimeError(f"raw provider response hash mismatch: {call_id}")
    result = dict(row)
    result["response_body"] = body
    return result


def add_output_validation_event(
    path: str | Path,
    *,
    stage_run_id: str,
    llm_call_id: str | None,
    stage: str,
    variant: str | None,
    output_attempt: int,
    raw_output_sha256: str,
    rules_version: str,
    level: int | None,
    status: str,
    code: str,
    message: str,
    json_pointer: str | None = None,
    location_kind: str | None = None,
    raw_offset_chars: int | None = None,
    raw_offset_bytes: int | None = None,
    raw_escape: str | None = None,
    decoded_offset: int | None = None,
    codepoint: str | None = None,
    candidate_command: str | None = None,
    details: dict[str, Any] | None = None,
) -> str:
    event = {
        "stage_run_id": stage_run_id,
        "llm_call_id": llm_call_id,
        "stage": stage,
        "variant": variant,
        "output_attempt": output_attempt,
        "raw_output_sha256": raw_output_sha256,
        "rules_version": rules_version,
        "level": level,
        "status": status,
        "code": code,
        "message": message,
        "json_pointer": json_pointer,
        "location_kind": location_kind,
        "raw_offset_chars": raw_offset_chars,
        "raw_offset_bytes": raw_offset_bytes,
        "raw_escape": raw_escape,
        "decoded_offset": decoded_offset,
        "codepoint": codepoint,
        "candidate_command": candidate_command,
        "details": details or {},
    }
    return add_output_validation_events(path, [event])[0]


def add_output_validation_events(
    path: str | Path, events: list[dict[str, Any]]
) -> list[str]:
    if not events:
        return []
    event_ids: list[str] = []
    rows = []
    for event in events:
        level = event["level"]
        if level not in {None, 1, 2, 3}:
            raise ValueError(f"invalid output validation level: {level}")
        status = event["status"]
        if status not in {"accepted", "warning", "rejected"}:
            raise ValueError(f"invalid output validation status: {status}")
        output_attempt = event["output_attempt"]
        if type(output_attempt) is not int or output_attempt < 1:
            raise ValueError("output attempt number must be positive")
        event_id = _id()
        event_ids.append(event_id)
        rows.append(
            (
                event_id,
                event["llm_call_id"],
                event["stage_run_id"],
                event["stage"],
                event["variant"],
                output_attempt,
                event["raw_output_sha256"],
                event["rules_version"],
                level,
                status,
                event["code"],
                event["message"],
                event.get("json_pointer"),
                event.get("location_kind"),
                event.get("raw_offset_chars"),
                event.get("raw_offset_bytes"),
                event.get("raw_escape"),
                event.get("decoded_offset"),
                event.get("codepoint"),
                event.get("candidate_command"),
                json.dumps(event.get("details", {}), ensure_ascii=False),
                _now(),
            )
        )
    try:
        with connection(path) as conn:
            conn.executemany(
                """
                INSERT INTO output_validation_events
                    (id, llm_call_id, stage_run_id, stage, variant, output_attempt,
                     raw_output_sha256, rules_version, level, status, code, message,
                     json_pointer, location_kind, raw_offset_chars, raw_offset_bytes,
                     raw_escape, decoded_offset, codepoint, candidate_command,
                     details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
    except sqlite3.Error as exc:
        raise AuditPersistenceError("failed to persist output validation events") from exc
    return event_ids


def output_validation_events(
    path: str | Path, stage_run_id: str
) -> list[dict[str, Any]]:
    with connection(path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM output_validation_events
            WHERE stage_run_id=? ORDER BY created_at, id
            """,
            (stage_run_id,),
        ).fetchall()
    results = []
    for row in rows:
        result = dict(row)
        result["details"] = json.loads(result.pop("details_json"))
        results.append(result)
    return results


def link_stage_run_warnings(
    path: str | Path, consumer_stage_run_id: str, material_ids: list[str]
) -> list[str]:
    warning_ids: set[str] = set()
    try:
        with connection(path) as conn:
            for material_id in material_ids:
                material = conn.execute(
                    """
                    SELECT role, source_stage_run_id FROM materials WHERE id=?
                    """,
                    (material_id,),
                ).fetchone()
                if (
                    material is None
                    or material["role"] != "independent_answer"
                    or material["source_stage_run_id"] is None
                ):
                    continue
                events = conn.execute(
                    """
                    SELECT id FROM output_validation_events
                    WHERE stage_run_id=? AND level=3 AND status='warning'
                    ORDER BY created_at, id
                    """,
                    (material["source_stage_run_id"],),
                ).fetchall()
                for event in events:
                    event_id = event["id"]
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO stage_run_warning_links
                            (source_event_id, source_material_id, consumer_stage_run_id,
                             created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (event_id, material_id, consumer_stage_run_id, _now()),
                    )
                    warning_ids.add(event_id)
    except sqlite3.Error as exc:
        raise AuditPersistenceError("failed to persist stage warning links") from exc
    return sorted(warning_ids)


def stage_run_warning_event_ids(
    path: str | Path, stage_run_id: str
) -> list[str]:
    with connection(path) as conn:
        input_warning_rows = conn.execute(
            """
            SELECT DISTINCT source_event_id FROM stage_run_warning_links
            WHERE consumer_stage_run_id=? ORDER BY source_event_id
            """,
            (stage_run_id,),
        ).fetchall()
        output_warning_rows = conn.execute(
            """
            SELECT id FROM output_validation_events
            WHERE stage_run_id=? AND level=3 AND status='warning'
            ORDER BY id
            """,
            (stage_run_id,),
        ).fetchall()
    return sorted(
        {
            row["source_event_id"] for row in input_warning_rows
        }
        | {row["id"] for row in output_warning_rows}
    )


def add_m0_m1_comparison_event(
    path: str | Path,
    exam_id: str,
    m0_run_id: str | None,
    m1_run_id: str | None,
    pair_status: str,
    warning_event_ids: list[str],
) -> str:
    if pair_status not in {"eligible", "eligible_with_warning", "incomplete"}:
        raise ValueError(f"invalid M0/M1 comparison status: {pair_status}")
    event_id = _id()
    try:
        with connection(path) as conn:
            conn.execute(
            """
            INSERT INTO m0_m1_comparison_events
                (id, exam_id, m0_run_id, m1_run_id, pair_status,
                 warning_event_ids_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                exam_id,
                m0_run_id,
                m1_run_id,
                pair_status,
                json.dumps(sorted(set(warning_event_ids))),
                _now(),
                ),
            )
    except sqlite3.Error as exc:
        raise AuditPersistenceError("failed to persist M0/M1 comparison event") from exc
    return event_id


def m0_m1_comparison_events(
    path: str | Path, exam_id: str
) -> list[dict[str, Any]]:
    with connection(path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM m0_m1_comparison_events
            WHERE exam_id=? ORDER BY created_at, id
            """,
            (exam_id,),
        ).fetchall()
    results = []
    for row in rows:
        result = dict(row)
        result["warning_event_ids"] = json.loads(
            result.pop("warning_event_ids_json")
        )
        results.append(result)
    return results


def stage_runs(
    path: str | Path,
    exam_id: str,
    pipeline_run_id: str | None = None,
) -> list[dict[str, Any]]:
    run_filter = "AND pipeline_run_id=?" if pipeline_run_id is not None else ""
    params: tuple[Any, ...] = (exam_id,)
    if pipeline_run_id is not None:
        params += (pipeline_run_id,)
    with connection(path) as conn:
        rows = conn.execute(
            f"""
            SELECT id, pipeline_run_id, stage, variant, status,
                   input_material_ids_json, output_json, error, created_at, duration_ms
            FROM stage_runs
            WHERE exam_id=? {run_filter}
            ORDER BY created_at, id
            """,
            params,
        ).fetchall()
    return [
        {
            "id": row["id"],
            "pipeline_run_id": row["pipeline_run_id"],
            "stage": row["stage"],
            "variant": row["variant"],
            "status": row["status"],
            "input_material_ids": json.loads(row["input_material_ids_json"]),
            "output": json.loads(row["output_json"]) if row["output_json"] else None,
            "error": row["error"],
            "created_at": row["created_at"],
            "duration_ms": row["duration_ms"],
        }
        for row in rows
    ]


def latest_completed_stage_output(
    path: str | Path,
    exam_id: str,
    stage: str,
    pipeline_run_id: str | None = None,
) -> dict[str, Any] | None:
    run_filter = "AND pipeline_run_id=?" if pipeline_run_id is not None else ""
    params: tuple[Any, ...] = (exam_id, stage)
    if pipeline_run_id is not None:
        params += (pipeline_run_id,)
    database_uri = f"{Path(path).expanduser().resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True, timeout=30)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            f"""
            SELECT output_json FROM stage_runs
            WHERE exam_id=? AND stage=? AND status='completed' {run_filter}
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            params,
        ).fetchone()
    if row is None or row["output_json"] is None:
        return None
    value = json.loads(row["output_json"])
    return value if isinstance(value, dict) else None


def material_roles(path: str | Path, exam_id: str) -> dict[str, str]:
    with connection(path) as conn:
        rows = conn.execute(
            "SELECT id, role FROM materials WHERE exam_id=?", (exam_id,)
        ).fetchall()
    return {row["id"]: row["role"] for row in rows}


def llm_call_for_run(path: str | Path, run_id: str) -> dict[str, Any] | None:
    with connection(path) as conn:
        row = conn.execute(
            """
            SELECT provider, model, reasoning_json, request_json
            FROM llm_calls WHERE stage_run_id=?
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (run_id,),
        ).fetchone()
    return dict(row) if row is not None else None
