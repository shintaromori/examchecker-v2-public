from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import replace

import pytest

from examchecker_v2 import db
from examchecker_v2.curriculum_assets import load_curriculum_assets
from examchecker_v2.models import ProviderError, StageInputError, StageOutputError
from examchecker_v2.pipeline import run_pipeline, run_stage, start_pipeline_run
from examchecker_v2.profiles import load_stage3_profile
from examchecker_v2.stages.contracts import STAGE3_SCHEMA
from tests.support import FakeClient


def _add_inputs(app_config, scope: bytes = b"scope") -> tuple[str, str, str]:
    db.initialize(app_config.database_path, app_config.pipeline_mode)
    exam_id = db.create_exam(app_config.database_path, "Curriculum profile test")
    question_id = db.add_material(
        app_config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain",
        b"Q",
    )
    scope_id = db.add_material(
        app_config.database_path,
        exam_id,
        "scope",
        "scope.txt",
        "text/plain",
        scope,
    )
    return exam_id, question_id, scope_id


def _asset_root(app_config):
    assert app_config.curriculum_manifest_path is not None
    return app_config.curriculum_manifest_path.parent / "curriculum-assets"


def test_shared_manifest_loads_and_pins_d8_and_scope_assets(app_config) -> None:
    assets = load_curriculum_assets(app_config.curriculum_manifest_path)
    profile = load_stage3_profile(
        app_config.curriculum_profile,
        app_config.curriculum_manifest_path,
    )

    scope_sha256 = hashlib.sha256(b"scope").hexdigest()
    metadata = profile.condition_metadata(
        scope_sha256,
        require_registered_scope=True,
    )
    assert assets.d8_id == "D8-test"
    assert assets.source_entry_count == 1
    assert metadata["d8_reference"]["canonical_sha256"] == assets.d8_reference_sha256
    assert metadata["scope_catalog"]["selected_asset"]["sha256"] == scope_sha256
    assert metadata["scope_catalog"]["selected_asset"]["asset_id"] == "test-scope-5"


def test_manifest_rejects_d8_reference_hash_mismatch(app_config) -> None:
    reference_path = _asset_root(app_config) / "d8_reference.md"
    reference_path.write_bytes(b"modified reference\n")

    with pytest.raises(StageInputError, match="D8 reference Markdown SHA-256 mismatch"):
        load_curriculum_assets(app_config.curriculum_manifest_path)


def test_run_pipeline_rejects_bad_d8_before_provider_calls(app_config) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    reference_path = _asset_root(app_config) / "d8_reference.md"
    reference_path.write_bytes(b"modified reference\n")
    client = FakeClient()

    with pytest.raises(StageInputError, match="SHA-256 mismatch"):
        run_pipeline(app_config, exam_id, client_factory=lambda *_: client)

    assert client.requests == []
    assert db.stage_runs(app_config.database_path, exam_id) == []


def test_run_pipeline_rejects_missing_d8_before_provider_calls(
    app_config, tmp_path
) -> None:
    config = replace(
        app_config,
        curriculum_manifest_path=tmp_path / "missing-curriculum.json",
    )
    exam_id, _, _ = _add_inputs(config)
    client = FakeClient()

    with pytest.raises(StageInputError, match="unable to read curriculum manifest"):
        run_pipeline(config, exam_id, client_factory=lambda *_: client)

    assert client.requests == []
    assert db.stage_runs(config.database_path, exam_id) == []


def test_run_pipeline_rejects_unregistered_scope_before_provider_calls(
    app_config,
) -> None:
    exam_id, _, _ = _add_inputs(app_config, b"unregistered scope")
    client = FakeClient()

    with pytest.raises(StageInputError, match="SCOPE SHA-256 is not registered"):
        run_pipeline(app_config, exam_id, client_factory=lambda *_: client)

    assert client.requests == []
    assert db.stage_runs(app_config.database_path, exam_id) == []


def test_stage3_rejects_mismatched_curriculum_material_before_provider_calls(
    app_config,
) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    db.add_material(
        app_config.database_path,
        exam_id,
        "curriculum",
        "curriculum.txt",
        "text/plain",
        b"not the configured D8 reference",
    )
    client = FakeClient()

    with pytest.raises(StageInputError, match="does not match the D8 reference"):
        run_stage(
            app_config,
            exam_id,
            "stage3",
            client_factory=lambda *_: client,
        )

    assert client.requests == []


def test_condition_records_profile_d8_scope_and_stage_settings(app_config) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    pipeline_run_id = start_pipeline_run(
        app_config,
        exam_id,
        repetition=1,
        selected_stages=["stage3"],
    )
    run = db.pipeline_run(app_config.database_path, pipeline_run_id)
    condition = db.get_condition(app_config.database_path, run["condition_id"])
    spec = json.loads(condition["spec_json"])

    assert spec["curriculum"]["profile"]["id"] == "high_school_math"
    assert spec["curriculum"]["d8_reference"]["id"] == "D8-test"
    assert spec["curriculum"]["scope_catalog"]["selected_asset"]["asset_id"] == (
        "test-scope-5"
    )
    assert spec["stage_settings"]["stage3"]["model"] == "test-model"


def test_stage3_classification_is_separate_and_absent_answers_are_null(
    app_config,
) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    db.add_material(
        app_config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain",
        b"A",
    )
    client = FakeClient()

    result = run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=lambda *_: client,
    )

    classification = result["output"]["curriculum_classification"]
    assert classification["target_answer_A"]["abstain"] is True
    assert classification["independent_answer_B"] is None
    scope_request, d8_request = client.llm_requests
    assert "CONFIRMED SCOPE (verbatim):" in scope_request.user
    assert "TARGET ANSWER A (verbatim):\nA" in scope_request.user
    assert "D8 REFERENCE" not in scope_request.user
    assert "INDEPENDENT ANSWER B" not in scope_request.user
    assert list(scope_request.schema["properties"]) == ["findings", "verdict"]
    assert "A uses out-of-scope knowledge" in scope_request.system
    assert "The verdict applies to Q only" in scope_request.system
    assert "D8 REFERENCE SHA-256:" in d8_request.user
    assert "D8 TEST CURRICULUM" in d8_request.user
    assert "CONFIRMED SCOPE" not in d8_request.user
    assert list(d8_request.schema["properties"]) == ["curriculum_classification"]
    assert "do not produce a verdict" in d8_request.system


def test_stage3_schema_tracks_answer_presence_and_abstention(app_config) -> None:
    profile = load_stage3_profile(
        app_config.curriculum_profile,
        app_config.curriculum_manifest_path,
    )
    schema = profile.output_schema(STAGE3_SCHEMA, {"target_answer"})
    classification_schema = schema["properties"]["curriculum_classification"]
    answer_a_schema = classification_schema["properties"]["target_answer_A"]
    answer_b_schema = classification_schema["properties"]["independent_answer_B"]

    assert answer_b_schema == {"type": "null"}
    assert answer_a_schema["type"] == "object"
    assert answer_a_schema["properties"]["abstain"] == {"type": "boolean"}
    assert answer_a_schema["properties"]["subject_unit_labels"]["type"] == "array"

    classification_only_schema = profile.classification_schema({"target_answer"})
    assert list(classification_only_schema["properties"]) == [
        "curriculum_classification"
    ]
    assert classification_only_schema["required"] == [
        "curriculum_classification"
    ]


def test_stage3_keeps_answer_scope_finding_separate_from_question_verdict(
    app_config,
) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    db.add_material(
        app_config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain",
        b"A uses an out-of-scope method",
    )
    client = FakeClient(
        stage3_outputs={
            "scope": [
                {
                    "findings": [
                        {
                            "role": "target_answer",
                            "text": "Q is within SCOPE; A uses an out-of-scope method.",
                        }
                    ],
                    "verdict": "pass",
                }
            ]
        }
    )

    result = run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=lambda *_: client,
    )

    assert result["output"]["verdict"] == "pass"
    assert result["output"]["findings"] == [
        {
            "role": "target_answer",
            "text": "Q is within SCOPE; A uses an out-of-scope method.",
        }
    ]


def test_stage3_retries_profile_contract_failure(app_config) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    db.add_material(
        app_config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain",
        b"A",
    )
    duplicate_label = {
        "subject": "数学Ⅰ",
        "unit": "数と式",
    }
    invalid_output = {
        "curriculum_classification": {
            "target_answer_A": {
                "subject_unit_labels": [duplicate_label],
                "abstain": True,
                "rationale": "The abstain flag is inconsistent with the label.",
            },
            "independent_answer_B": None,
        },
    }
    valid_output = {
        "curriculum_classification": {
            "target_answer_A": {
                "subject_unit_labels": [
                    {"subject": "数学Ⅰ", "unit": "数と式"}
                ],
                "abstain": False,
                "rationale": "The answer uses the named subject and unit.",
            },
            "independent_answer_B": None,
        },
    }
    client = FakeClient(
        stage3_outputs={"d8": [invalid_output, valid_output]}
    )

    result = run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=lambda *_: client,
    )

    assert result["output"]["curriculum_classification"]["target_answer_A"] == (
        valid_output["curriculum_classification"]["target_answer_A"]
    )
    assert len(client.llm_requests) == 3
    assert "previous Stage 3 D8 classification JSON failed" in (
        client.llm_requests[2].system
    )
    stage_run = next(
        run
        for run in db.stage_runs(app_config.database_path, exam_id)
        if run["stage"] == "stage3_d8"
    )
    assert stage_run["status"] == "completed"
    with sqlite3.connect(app_config.database_path) as connection:
        calls = connection.execute(
            """
            SELECT status,error FROM llm_calls
            WHERE stage_run_id=? ORDER BY created_at,id
            """,
            (stage_run["id"],),
        ).fetchall()
        events = connection.execute(
            """
            SELECT output_attempt,status,code FROM output_validation_events
            WHERE stage_run_id=? ORDER BY output_attempt,id
            """,
            (stage_run["id"],),
        ).fetchall()
    assert [row[0] for row in calls] == ["failed", "completed"]
    assert "abstain must agree with subject_unit_labels" in calls[0][1]
    assert [(row[0], row[1], row[2]) for row in events] == [
        (1, "rejected", "schema_contract"),
        (2, "accepted", "output_accepted"),
    ]


def test_stage3_deduplicates_repeated_subject_unit_labels_without_retry(
    app_config,
) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    db.add_material(
        app_config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain",
        b"A",
    )
    first_label = {"subject": "数学Ⅰ", "unit": "数と式"}
    second_label = {"subject": "数学Ⅱ", "unit": "図形と方程式"}
    d8_output = {
        "curriculum_classification": {
            "target_answer_A": {
                "subject_unit_labels": [
                    first_label,
                    first_label,
                    second_label,
                    first_label,
                ],
                "abstain": False,
                "rationale": "The answer uses the named subject and units.",
            },
            "independent_answer_B": None,
        },
    }
    client = FakeClient(stage3_outputs={"d8": [d8_output]})

    result = run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=lambda *_: client,
    )

    labels = result["output"]["curriculum_classification"][
        "target_answer_A"
    ]["subject_unit_labels"]
    assert labels == [first_label, second_label]
    assert len(client.llm_requests) == 2
    d8_stage = next(
        stage
        for stage in db.stage_runs(app_config.database_path, exam_id)
        if stage["stage"] == "stage3_d8"
    )
    assert d8_stage["status"] == "completed"
    with sqlite3.connect(app_config.database_path) as connection:
        calls = connection.execute(
            "SELECT status FROM llm_calls WHERE stage_run_id=?",
            (d8_stage["id"],),
        ).fetchall()
    assert [row[0] for row in calls] == ["completed"]


def test_profile_deduplicates_subject_unit_labels_for_both_answers(
    app_config,
) -> None:
    profile = load_stage3_profile(
        app_config.curriculum_profile,
        app_config.curriculum_manifest_path,
    )
    duplicate_label = {"subject": "数学C", "unit": "ベクトル"}
    output = {
        "curriculum_classification": {
            "target_answer_A": {
                "subject_unit_labels": [duplicate_label, duplicate_label],
                "abstain": False,
                "rationale": "A uses vectors.",
            },
            "independent_answer_B": {
                "subject_unit_labels": [duplicate_label, duplicate_label],
                "abstain": False,
                "rationale": "B uses vectors.",
            },
        }
    }

    profile.validate_output(
        output,
        {"target_answer", "independent_answer"},
    )

    classification = output["curriculum_classification"]
    assert classification["target_answer_A"]["subject_unit_labels"] == [
        duplicate_label
    ]
    assert classification["independent_answer_B"]["subject_unit_labels"] == [
        duplicate_label
    ]


@pytest.mark.parametrize("failed_role", ["scope", "d8"])
def test_stage3_subcall_failure_preserves_successful_result(
    app_config, failed_role: str
) -> None:
    exam_id, _, _ = _add_inputs(app_config)
    db.add_material(
        app_config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain",
        b"A",
    )

    class FailingRoleClient(FakeClient):
        def complete(self, request, request_json):
            role = (
                "scope"
                if set(request.schema.get("properties", {}))
                == {"findings", "verdict"}
                else "d8"
            )
            if role == failed_role:
                self.requests.append(request_json)
                self.llm_requests.append(request)
                raise ProviderError("synthetic subcall transport failure", request_json)
            return super().complete(request, request_json)

    client = FailingRoleClient()
    with pytest.raises(ProviderError, match="synthetic subcall transport failure"):
        run_stage(
            app_config,
            exam_id,
            "stage3",
            client_factory=lambda *_: client,
        )

    runs = db.stage_runs(app_config.database_path, exam_id)
    parent = next(run for run in runs if run["stage"] == "stage3")
    subcalls = {
        run["stage"]: run
        for run in runs
        if run["stage"] in {"stage3_scope", "stage3_d8"}
        and run["variant"] == parent["id"]
    }
    assert parent["status"] == "failed"
    assert len(client.llm_requests) == 2
    if failed_role == "scope":
        assert subcalls["stage3_scope"]["status"] == "failed"
        assert subcalls["stage3_d8"]["status"] == "completed"
        assert parent["output"] == subcalls["stage3_d8"]["output"]
        assert "curriculum_classification" in parent["output"]
        assert "verdict" not in parent["output"]
    else:
        assert subcalls["stage3_scope"]["status"] == "completed"
        assert subcalls["stage3_d8"]["status"] == "failed"
        assert parent["output"] == subcalls["stage3_scope"]["output"]
        assert parent["output"]["verdict"] == "pass"
        assert "curriculum_classification" not in parent["output"]

    for subcall in subcalls.values():
        with sqlite3.connect(app_config.database_path) as connection:
            call_rows = connection.execute(
                "SELECT status,response_json FROM llm_calls WHERE stage_run_id=?",
                (subcall["id"],),
            ).fetchall()
        assert len(call_rows) == 1
        if subcall["status"] == "completed":
            assert call_rows[0][0] == "completed"
            assert call_rows[0][1] is not None
        else:
            assert call_rows[0][0] == "failed"


def test_stage3_rejects_inconsistent_abstention_and_missing_answer(
    app_config,
) -> None:
    profile = load_stage3_profile(
        app_config.curriculum_profile,
        app_config.curriculum_manifest_path,
    )
    valid_classification = {
        "subject_unit_labels": [{"subject": "数学Ⅰ", "unit": "数と式"}],
        "abstain": False,
        "rationale": "The answer uses the named subject and unit.",
    }

    profile.validate_output(
        {
            "curriculum_classification": {
                "target_answer_A": valid_classification,
                "independent_answer_B": None,
            }
        },
        {"target_answer"},
    )
    with pytest.raises(StageOutputError, match="abstain must agree"):
        profile.validate_output(
            {
                "curriculum_classification": {
                    "target_answer_A": {
                        **valid_classification,
                        "abstain": True,
                    },
                    "independent_answer_B": None,
                }
            },
            {"target_answer"},
        )
    with pytest.raises(StageOutputError) as error:
        profile.validate_output(
            {
                "curriculum_classification": {
                    "target_answer_A": {
                        "subject_unit_labels": [],
                        "abstain": False,
                        "rationale": "Known labels were omitted.",
                    },
                    "independent_answer_B": {
                        "subject_unit_labels": [],
                        "abstain": False,
                        "rationale": "Known labels were omitted.",
                    },
                }
            },
            {"target_answer", "independent_answer"},
        )
    assert "target_answer_A.abstain must agree" in str(error.value)
    assert "independent_answer_B.abstain must agree" in str(error.value)
    with pytest.raises(StageOutputError, match="must be null"):
        profile.validate_output(
            {
                "curriculum_classification": {
                    "target_answer_A": valid_classification,
                    "independent_answer_B": valid_classification,
                }
            },
            {"target_answer"},
        )


def test_independent_answer_is_not_reused_across_pipeline_runs(app_config) -> None:
    exam_id, question_id, scope_id = _add_inputs(app_config)
    first_run = start_pipeline_run(
        app_config,
        exam_id,
        repetition=1,
        selected_stages=["stage3"],
    )
    stage2_run_id = db.create_stage_run(
        app_config.database_path,
        exam_id,
        "stage2",
        None,
        [question_id, scope_id],
        first_run,
    )
    db.finish_stage_run(
        app_config.database_path,
        stage2_run_id,
        "completed",
        output={"answer_present": True, "answer_text": "FIRST-RUN-B"},
    )
    db.add_material(
        app_config.database_path,
        exam_id,
        "independent_answer",
        "independent_answer_first_run.txt",
        "text/plain",
        b"FIRST-RUN-B",
        source_stage_run_id=stage2_run_id,
    )
    second_run = start_pipeline_run(
        app_config,
        exam_id,
        repetition=2,
        selected_stages=["stage3"],
    )

    first_client = FakeClient()
    run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=lambda *_: first_client,
        pipeline_run_id=first_run,
    )
    second_client = FakeClient()
    second_result = run_stage(
        app_config,
        exam_id,
        "stage3",
        client_factory=lambda *_: second_client,
        pipeline_run_id=second_run,
    )

    assert "FIRST-RUN-B" not in first_client.llm_requests[0].user
    assert "FIRST-RUN-B" in first_client.llm_requests[1].user
    assert all(
        "FIRST-RUN-B" not in request.user
        for request in second_client.llm_requests
    )
    assert second_client.llm_requests[1].user.endswith(
        "INDEPENDENT ANSWER B (verbatim):\n[not supplied]"
    )
    roles = db.material_roles(app_config.database_path, exam_id)
    second_stage = next(
        run
        for run in db.stage_runs(
            app_config.database_path, exam_id, second_run
        )
        if run["stage"] == "stage3"
    )
    assert not any(
        roles[material_id] == "independent_answer"
        for material_id in second_stage["input_material_ids"]
    )


def test_stage3_requires_a_configured_profile(app_config) -> None:
    config = replace(
        app_config,
        curriculum_profile=None,
        curriculum_manifest_path=None,
    )
    exam_id, _, _ = _add_inputs(config)
    client = FakeClient()

    with pytest.raises(StageInputError, match="curriculum.profile is required"):
        run_stage(config, exam_id, "stage3", client_factory=lambda *_: client)

    assert client.requests == []
