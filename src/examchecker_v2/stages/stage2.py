from __future__ import annotations

import unicodedata

from examchecker_v2.db import get_material
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.stages.contracts import STAGE2_SCHEMA

SYSTEM = (
    "Independently solve the exam question using the question and the admissions "
    "scope supplied with it. Use only mathematical knowledge and methods permitted "
    "by that scope. Do not use the target answer, public answer examples, grading "
    "materials, or prior Stage outputs. If you cannot produce a valid solution using "
    "in-scope methods, do not force a solution using out-of-scope methods; set "
    "answer_present to false and answer_text to null. Return only JSON."
)


def build(path: str, exam_id: str) -> tuple[str, str, dict, list[Material]]:
    try:
        question = get_material(path, exam_id, "question")
        scope = get_material(path, exam_id, "scope")
        assert question is not None
        assert scope is not None
        question_text = question.text()
        scope_text = scope.text()
        if not scope_text.strip():
            raise ValueError("scope material must contain non-empty text")
        if any(
            unicodedata.category(char) == "Cc" and char not in "\t\r\n"
            for char in scope_text
        ):
            raise ValueError("scope material contains unsupported control characters")
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc
    return (
        SYSTEM,
        f"CONFIRMED SCOPE (verbatim):\n{scope_text}\n\n"
        f"QUESTION (verbatim):\n{question_text}",
        STAGE2_SCHEMA,
        [question, scope],
    )
