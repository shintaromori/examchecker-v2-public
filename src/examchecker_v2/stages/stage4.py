from __future__ import annotations

from examchecker_v2.db import get_material
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.stages.contracts import FINDINGS_SCHEMA

SYSTEM = (
    "Review the complete exam question for wording, mathematical notation, "
    "definitions, missing conditions, and ambiguity. Report only issues that are "
    "grounded in the supplied text. Return concise findings as JSON."
)


def build(path: str, exam_id: str) -> tuple[str, str, dict, list[Material]]:
    try:
        question = get_material(path, exam_id, "question")
        assert question is not None
        text = question.text()
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc
    return SYSTEM, f"QUESTION (verbatim):\n{text}", FINDINGS_SCHEMA, [question]
