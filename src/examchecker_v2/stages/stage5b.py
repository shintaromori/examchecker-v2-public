from __future__ import annotations

from examchecker_v2.db import get_current_independent_answer, get_material
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.stages.contracts import STAGE5B_SCHEMA

SYSTEM = (
    "Independently assess the complete AI-generated answer against the complete "
    "problem statement. Do not use or infer any target answer or Stage 5A result. "
    "A correct final answer may be judged correct when the question only asks for an "
    "answer; do not require a proof unless the question requires one. "
    "Return exactly one result for every explicit subquestion, numbered sequentially "
    "from 1. Use judgment 'correct' only when the answer and reasoning are mathematically "
    "valid, 'incorrect' when there is a specific mathematical error, and 'uncertain' "
    "when correctness or sufficiency cannot be established. Give a concise mathematical "
    "reason in Japanese for every judgment. Do not return an overall verdict."
)


def build(
    path: str,
    exam_id: str,
    pipeline_run_id: str | None = None,
) -> tuple[str, str, dict, list[Material]]:
    try:
        question = get_material(path, exam_id, "question")
        assert question is not None
        independent = get_current_independent_answer(
            path, exam_id, question.id, pipeline_run_id
        )
        question_text = question.text()
        answer_text = independent.text()
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc
    return (
        SYSTEM,
        f"QUESTION (verbatim):\n{question_text}\n\n"
        f"AI INDEPENDENT ANSWER (verbatim):\n{answer_text}",
        STAGE5B_SCHEMA,
        [question, independent],
    )
