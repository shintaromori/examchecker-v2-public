from __future__ import annotations

from typing import Any, Literal

from examchecker_v2.db import get_current_independent_answer, get_material
from examchecker_v2.models import Material, StageInputError
from examchecker_v2.profiles.contracts import Stage3Profile

Stage3CallRole = Literal["scope", "d8"]
STAGE3_CALL_ROLES: tuple[Stage3CallRole, ...] = ("scope", "d8")

STAGE3_SCOPE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "role": {
                        "type": "string",
                        "enum": ["question", "target_answer"],
                    },
                    "text": {"type": "string"},
                },
                "required": ["role", "text"],
                "additionalProperties": False,
            },
        },
        "verdict": {
            "type": "string",
            "enum": ["pass", "issue", "uncertain"],
        },
    },
    "required": ["findings", "verdict"],
    "additionalProperties": False,
}


def _materials(
    path: str,
    exam_id: str,
    profile: Stage3Profile,
) -> tuple[Material, Material, Material | None, Material | None]:
    try:
        question = get_material(path, exam_id, "question")
        scope = get_material(path, exam_id, "scope")
        assert question is not None and scope is not None
        target = get_material(path, exam_id, "target_answer", required=False)
        curriculum = get_material(path, exam_id, "curriculum", required=False)
        question.text()
        scope.text()
        if target is not None:
            target.text()
        if curriculum is not None:
            curriculum.text()
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc

    profile.condition_metadata(scope.sha256, require_registered_scope=True)
    if (
        curriculum is not None
        and curriculum.sha256 != profile.reference_file_sha256
    ):
        raise StageInputError(
            "registered curriculum material does not match the D8 reference file hash"
        )
    return question, scope, target, curriculum


def preflight(
    path: str,
    exam_id: str,
    profile: Stage3Profile,
) -> dict[str, Any]:
    _, scope, _, _ = _materials(path, exam_id, profile)
    return profile.condition_metadata(
        scope.sha256,
        require_registered_scope=True,
    )


def input_materials(
    path: str,
    exam_id: str,
    profile: Stage3Profile,
    pipeline_mode: str,
    pipeline_run_id: str,
) -> list[Material]:
    question, scope, target, curriculum = _materials(path, exam_id, profile)
    independent = None
    if pipeline_mode == "standard":
        try:
            independent = get_current_independent_answer(
                path,
                exam_id,
                question.id,
                pipeline_run_id,
            )
            independent.text()
        except KeyError:
            pass
        except (RuntimeError, ValueError) as exc:
            raise StageInputError(str(exc)) from exc
    return [
        material
        for material in (question, scope, target, independent, curriculum)
        if material is not None
    ]


def build(
    path: str,
    exam_id: str,
    profile: Stage3Profile,
    pipeline_mode: str,
    pipeline_run_id: str,
    call_role: Stage3CallRole,
) -> tuple[str, str, dict, list[Material]]:
    question, scope, target, curriculum = _materials(path, exam_id, profile)
    try:
        question_text = question.text()
        target_text = target.text() if target else "[not supplied]"
        if call_role == "scope":
            scope_text = scope.text()
            materials = [question, scope]
            if target is not None:
                materials.append(target)
            system = (
                "Review Q and supplied official answer A against the explicitly "
                "confirmed SCOPE. Assess Q and A separately; use SCOPE as the "
                "authority and do not infer exclusion from omission alone. Do not "
                "judge mathematical correctness. The verdict applies to Q only. "
                "For a Q scope issue, identify its required out-of-scope knowledge "
                "and the specific SCOPE boundary in a question finding. If A uses "
                "out-of-scope knowledge, add a target_answer finding even when Q "
                "is solvable within SCOPE; do not set Q's verdict to issue solely "
                "for A's method. Use uncertain only when Q's scope cannot be "
                "resolved. Return findings before verdict."
            )
            user = (
                f"CONFIRMED SCOPE (verbatim):\n{scope_text}"
                f"\n\nQUESTION Q (verbatim):\n{question_text}"
                f"\n\nTARGET ANSWER A (verbatim):\n{target_text}"
            )
            schema = STAGE3_SCOPE_SCHEMA
        elif call_role == "d8":
            independent = None
            if pipeline_mode == "standard":
                try:
                    independent = get_current_independent_answer(
                        path,
                        exam_id,
                        question.id,
                        pipeline_run_id,
                    )
                except KeyError:
                    pass
            independent_text = (
                independent.text() if independent is not None else "[not supplied]"
            )
            materials = [question]
            materials.extend(
                item
                for item in (target, independent, curriculum)
                if item is not None
            )
            system = profile.classification_instructions
            user = (
                f"D8 REFERENCE ID: {profile.reference_id}"
                f"\nD8 REFERENCE SHA-256: {profile.reference_sha256}"
                f"\nCURRICULUM REFERENCE (verbatim):\n{profile.reference_text}"
                f"\n\nQUESTION Q (context only, verbatim):\n{question_text}"
                f"\n\nTARGET ANSWER A (verbatim):\n{target_text}"
                f"\n\nINDEPENDENT ANSWER B (verbatim):\n{independent_text}"
            )
            schema = profile.classification_schema(
                {material.role for material in materials}
            )
        else:
            raise ValueError(f"unsupported Stage 3 call role: {call_role}")
    except (KeyError, RuntimeError, ValueError) as exc:
        raise StageInputError(str(exc)) from exc

    return (
        system,
        user,
        schema,
        materials,
    )
