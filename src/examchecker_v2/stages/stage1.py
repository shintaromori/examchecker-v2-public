from __future__ import annotations

from examchecker_v2.db import get_material
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.stages.contracts import STAGE1_SCHEMA

SYSTEM = """Count the number of explicitly separated subquestions in the exam problem.

Rules:
1. Identify subquestions by their structural labels, regardless of notation: (1), (2), (3); (i), (ii), (iii); (ア), (イ), (ウ); or equivalent labels.
2. Count each subquestion at the same structural level exactly once.
3. If a subquestion contains multiple instructions or mathematical tasks, count it as ONE subquestion.
4. Do not count intermediate calculations, equations, or individual mathematical tasks as separate subquestions.
5. If the problem contains no explicit subquestion divisions, determine the count from its intended question structure.
6. Do not invent additional subquestions.

Return only {"question_count": integer}."""


def build(path: str, exam_id: str) -> tuple[str, str, dict, list[Material]]:
    try:
        question = get_material(path, exam_id, "question")
        assert question is not None
        question_text = question.text()
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc
    return (
        SYSTEM,
        f"QUESTION (verbatim):\n{question_text}",
        STAGE1_SCHEMA,
        [question],
    )
