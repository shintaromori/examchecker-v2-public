from __future__ import annotations

from dataclasses import replace

from examchecker_v2 import db
from examchecker_v2.pipeline import run_pipeline, run_stage, start_pipeline_run
from tests.support import FakeClient


def _question_review() -> dict:
    return {
        "subquestions": [
            {
                "subquestion_number": 1,
                "question_validity": {
                    "judgment": "valid",
                    "mathematical_reason": "条件は整合している。",
                },
            }
        ]
    }


def _answer_review() -> dict:
    return {
        "subquestions": [
            {
                "subquestion_number": 1,
                "answer_correctness": {
                    "judgment": "correct",
                    "mathematical_reason": "解答は正しい。",
                },
            }
        ]
    }


def test_new_stage5_separates_inputs_and_direct_stage6_aggregates(app_config) -> None:
    config = replace(app_config, pipeline_mode="direct")
    db.initialize(config.database_path, "direct")
    exam_id = db.create_exam(config.database_path, "v2.1 Stage 5")
    db.add_material(
        config.database_path,
        exam_id,
        "question",
        "question.tex",
        "text/plain",
        b"Q",
    )
    db.add_material(
        config.database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/plain",
        b"A",
    )
    db.add_material(
        config.database_path,
        exam_id,
        "scope",
        "scope.txt",
        "text/plain",
        b"scope",
    )
    stage1_client = FakeClient(outputs=[{"question_count": 1}])
    run_stage(config, exam_id, "stage1", client_factory=lambda *_: stage1_client)
    run_stage(config, exam_id, "stage3", client_factory=lambda *_: FakeClient())
    run_stage(config, exam_id, "stage4", client_factory=lambda *_: FakeClient())

    q_client = FakeClient(outputs=[_question_review()])
    qa_client = FakeClient(outputs=[_question_review()])
    a_client = FakeClient(outputs=[_answer_review()])
    run_stage(config, exam_id, "5Q", client_factory=lambda *_: q_client)
    run_stage(config, exam_id, "5QA", client_factory=lambda *_: qa_client)
    run_stage(config, exam_id, "5A", client_factory=lambda *_: a_client)

    assert "TARGET ANSWER" not in q_client.llm_requests[-1].user
    assert "TARGET ANSWER" in qa_client.llm_requests[-1].user
    assert "TARGET ANSWER" in a_client.llm_requests[-1].user
    report = run_stage(config, exam_id, "stage6")["output"]
    assert report["execution_status"] == "success"
    assert set(report["question_reviews"]) == {"5q", "5qa"}
    assert set(report["answer_reviews"]) == {"5a"}
    assert "stage3_scope" not in report["stages"]
    assert "stage3_d8" not in report["stages"]


def test_stage6_scopes_new_results_to_pipeline_run(app_config) -> None:
    config = replace(app_config, pipeline_mode="direct")
    db.initialize(config.database_path, "direct")
    exam_id = db.create_exam(config.database_path, "run scoped")
    first_run = start_pipeline_run(config, exam_id, repetition=1)
    second_run = start_pipeline_run(config, exam_id, repetition=2)
    first_stage = db.create_stage_run(
        config.database_path, exam_id, "5q", None, [], first_run
    )
    second_stage = db.create_stage_run(
        config.database_path, exam_id, "5q", None, [], second_run
    )
    db.finish_stage_run(
        config.database_path, first_stage, "completed", output=_question_review()
    )
    second_output = _question_review()
    second_output["subquestions"][0]["question_validity"]["judgment"] = "invalid"
    db.finish_stage_run(
        config.database_path, second_stage, "completed", output=second_output
    )

    first_report = run_stage(
        config, exam_id, "stage6", pipeline_run_id=first_run
    )["output"]
    assert first_report["pipeline_run_id"] == first_run
    assert first_report["question_reviews"]["5q"]["subquestions"][0][
        "question_validity"
    ]["judgment"] == "valid"
    assert list(first_report["stages"]["5q"]) == [
        next(run for run in db.stage_runs(config.database_path, exam_id, first_run)
             if run["stage"] == "5q")
    ]


def test_repeated_standard_runs_reuse_condition_without_generated_answer(app_config) -> None:
    config = replace(app_config, pipeline_mode="standard")
    db.initialize(config.database_path, "standard")
    exam_id = db.create_exam(config.database_path, "condition reuse")
    question_id = db.add_material(
        config.database_path, exam_id, "question", "question.tex", "text/plain", b"Q"
    )
    scope_id = db.add_material(
        config.database_path, exam_id, "scope", "scope.txt", "text/plain", b"scope"
    )
    first_run = start_pipeline_run(config, exam_id, repetition=1)
    stage2_run = db.create_stage_run(
        config.database_path,
        exam_id,
        "stage2",
        None,
        [question_id, scope_id],
        first_run,
    )
    db.finish_stage_run(
        config.database_path,
        stage2_run,
        "completed",
        output={"answer_present": True, "answer_text": "B"},
    )
    db.add_material(
        config.database_path,
        exam_id,
        "independent_answer",
        "independent_answer.tex",
        "text/plain",
        b"B",
        source_stage_run_id=stage2_run,
    )
    second_run = start_pipeline_run(config, exam_id, repetition=2)

    assert db.pipeline_run(config.database_path, first_run)["condition_id"] == db.pipeline_run(
        config.database_path, second_run
    )["condition_id"]


def test_run_pipeline_completes_direct_v21_flow(app_config) -> None:
    config = replace(app_config, pipeline_mode="direct")
    db.initialize(config.database_path, "direct")
    exam_id = db.create_exam(config.database_path, "v2.1 flow")
    for role, filename, content in (
        ("question", "question.tex", b"Q"),
        ("target_answer", "target_answer.tex", b"A"),
        ("scope", "scope.txt", b"scope"),
    ):
        db.add_material(
            config.database_path,
            exam_id,
            role,
            filename,
            "text/plain",
            content,
        )
    client = FakeClient(
        outputs=[
            {"question_count": 1},
            {"verdict": "pass", "findings": []},
            _question_review(),
            _question_review(),
            _answer_review(),
        ],
        stage3_outputs={
            "scope": [{"findings": [], "verdict": "pass"}],
            "d8": [
                {
                    "curriculum_classification": {
                        "target_answer_A": {
                            "subject_unit_labels": [],
                            "abstain": True,
                            "rationale": "test fixture abstention",
                        },
                        "independent_answer_B": None,
                    }
                }
            ],
        },
    )
    result = run_pipeline(config, exam_id, client_factory=lambda *_: client)
    assert result["report"]["execution_status"] == "success"
    assert result["report"]["pipeline_run_id"] == result["pipeline_run_id"]