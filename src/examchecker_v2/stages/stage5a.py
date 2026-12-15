from __future__ import annotations

from examchecker_v2.db import get_current_independent_answer, get_material
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.stages.contracts import STAGE5A_SCHEMA

SYSTEM = (
    "For every explicit subquestion, return two independent mathematical judgments. "
    "First, question_validity must assess only Q itself: whether its conditions and "
    "requested objects are consistent, sufficient, and mathematically meaningful, "
    "including existence and uniqueness where relevant. Do not use A or B as evidence "
    "for this judgment. Second, target_answer_correctness must assess A against Q. "
    "If Q is invalid, do not mark A correct merely because it follows an inconsistent "
    "premise; use uncertain when A cannot be meaningfully judged, and explain why. "
    "In M1, B is only optional comparison context: do not assume B is correct and do "
    "not let B affect question_validity. A correct final answer may be correct when "
    "the question asks only for an answer; require proof only when Q requires it. "
    "Return one result per subquestion, numbered sequentially from 1. Give a separate, "
    "concise Japanese mathematical reason for each judgment. Do not return an overall verdict."
)


def build(
    path: str,
    exam_id: str,
    variant: str | None,
    pipeline_run_id: str | None = None,
) -> tuple[str, str, dict, list[Material]]:
    selected_variant = variant or "M0"
    if selected_variant not in {"M0", "M1"}:
        raise StageInputError("Stage 5A variant must be M0 or M1")
    try:
        question = get_material(path, exam_id, "question")
        target = get_material(path, exam_id, "target_answer")
        assert question is not None and target is not None
        independent = (
            get_current_independent_answer(
                path, exam_id, question.id, pipeline_run_id
            )
            if selected_variant == "M1"
            else None
        )
        question_text = question.text()
        target_text = target.text()
        independent_text = independent.text() if independent else None
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc
    materials = [question, target]
    user = (
        f"QUESTION (verbatim):\n{question_text}\n\n"
        f"TARGET ANSWER (verbatim):\n{target_text}"
    )
    if independent is not None:
        materials.append(independent)
        user += f"\n\nINDEPENDENT ANSWER (verbatim, comparison context only):\n{independent_text}"
    return SYSTEM, user, STAGE5A_SCHEMA, materials
