from __future__ import annotations

from examchecker_v2.db import get_material
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.stages.contracts import STAGE3_SCHEMA

SYSTEM = (
    "Review the full question and any supplied answers against the explicitly "
    "confirmed curriculum scope. Assess the question, target answer, and independent "
    "answer separately. Use only the supplied curriculum reference and scope as "
    "context; do not treat an omitted reference entry alone as proof of out-of-scope "
    "content. Return concise findings as JSON. Do not judge mathematical correctness."
)


def build(path: str, exam_id: str) -> tuple[str, str, dict, list[Material]]:
    try:
        question = get_material(path, exam_id, "question")
        scope = get_material(path, exam_id, "scope")
        assert question is not None and scope is not None
        target = get_material(path, exam_id, "target_answer", required=False)
        independent = get_material(
            path, exam_id, "independent_answer", required=False
        )
        question_text = question.text()
        scope_text = scope.text()
        target_text = target.text() if target else "[not supplied]"
        independent_text = independent.text() if independent else "[not supplied]"
        curriculum = get_material(path, exam_id, "curriculum", required=False)
        curriculum_text = curriculum.text() if curriculum else "[not supplied]"
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc

    materials = [question, scope]
    materials.extend(item for item in (target, independent, curriculum) if item)
    user = (
        f"CONFIRMED SCOPE:\n{scope_text}\n\nCURRICULUM REFERENCE:\n{curriculum_text}"
        f"\n\nQUESTION (verbatim):\n{question_text}"
        f"\n\nTARGET ANSWER (verbatim):\n{target_text}"
        f"\n\nINDEPENDENT ANSWER (verbatim):\n{independent_text}"
    )
    return SYSTEM, user, STAGE3_SCHEMA, materials
