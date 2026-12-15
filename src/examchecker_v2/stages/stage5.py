from __future__ import annotations

from dataclasses import dataclass

from examchecker_v2 import db
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.stages.contracts import (
    ANSWER_REVIEW_SCHEMA,
    QUESTION_REVIEW_SCHEMA,
)


@dataclass(frozen=True)
class ReviewSpec:
    target_role: str
    reference_roles: tuple[str, ...]
    result_key: str
    purpose: str


REVIEW_SPECS: dict[str, ReviewSpec] = {
    "5q": ReviewSpec(
        target_role="question",
        reference_roles=("question",),
        result_key="question_validity",
        purpose="Assess the mathematical validity of Q using Q alone.",
    ),
    "5qa": ReviewSpec(
        target_role="question",
        reference_roles=("question", "target_answer"),
        result_key="question_validity",
        purpose="Assess the mathematical validity of Q with A as comparison context.",
    ),
    "5qb": ReviewSpec(
        target_role="question",
        reference_roles=("question", "independent_answer"),
        result_key="question_validity",
        purpose="Assess the mathematical validity of Q with B as comparison context.",
    ),
    "5a": ReviewSpec(
        target_role="target_answer",
        reference_roles=("question", "target_answer"),
        result_key="answer_correctness",
        purpose="Assess the mathematical correctness of A against Q.",
    ),
    "5b": ReviewSpec(
        target_role="independent_answer",
        reference_roles=("question", "independent_answer"),
        result_key="answer_correctness",
        purpose="Assess the mathematical correctness of B against Q.",
    ),
}


def _system_prompt(spec: ReviewSpec) -> str:
    if spec.result_key == "question_validity":
        judgment_values = "valid, invalid, or uncertain"
    else:
        judgment_values = "correct, incorrect, or uncertain"
    return (
        f"{spec.purpose} Do not use any material not shown in this request. "
        "Keep the review target separate from comparison context. "
        f"For every explicit subquestion, return one {spec.result_key} result "
        f"with judgment {judgment_values} and a concise mathematical reason in Japanese. "
        "Number subquestions sequentially from 1. Do not return an overall verdict."
    )


def build(
    path: str,
    exam_id: str,
    stage: str,
    pipeline_run_id: str | None = None,
) -> tuple[str, str, dict, list[Material]]:
    try:
        spec = REVIEW_SPECS[stage]
    except KeyError as exc:
        raise StageInputError(f"unknown new Stage 5 variant: {stage}") from exc

    materials: list[Material] = []
    texts: list[str] = []
    for role in spec.reference_roles:
        if role == "independent_answer":
            question = db.get_material(path, exam_id, "question")
            assert question is not None
            material = db.get_current_independent_answer(
                path, exam_id, question.id, pipeline_run_id
            )
        else:
            material = db.get_material(path, exam_id, role)
        assert material is not None
        materials.append(material)
        label = {
            "question": "QUESTION",
            "target_answer": "TARGET ANSWER",
            "independent_answer": "INDEPENDENT ANSWER",
        }[role]
        texts.append(f"{label} (verbatim):\n{material.text()}")

    schema = (
        QUESTION_REVIEW_SCHEMA
        if spec.result_key == "question_validity"
        else ANSWER_REVIEW_SCHEMA
    )
    return _system_prompt(spec), "\n\n".join(texts), schema, materials