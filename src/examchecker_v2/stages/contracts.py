from __future__ import annotations

from typing import Any

from examchecker_v2.models import StageOutputError

STAGE1_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"question_count": {"type": "integer"}},
    "required": ["question_count"],
    "additionalProperties": False,
}

STAGE2_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer_present": {"type": "boolean"},
        "answer_text": {"type": ["string", "null"]},
    },
    "required": ["answer_present", "answer_text"],
    "additionalProperties": False,
}

STAGE3_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "issue", "uncertain"]},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "role": {
                        "type": "string",
                        "enum": ["question", "target_answer", "independent_answer"],
                    },
                    "text": {"type": "string"},
                },
                "required": ["role", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdict", "findings"],
    "additionalProperties": False,
}

FINDINGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "issue", "uncertain"]},
        "findings": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "findings"],
    "additionalProperties": False,
}

QUESTION_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "subquestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subquestion_number": {"type": "integer"},
                    "question_validity": {
                        "type": "object",
                        "properties": {
                            "judgment": {
                                "type": "string",
                                "enum": ["valid", "invalid", "uncertain"],
                            },
                            "mathematical_reason": {"type": "string"},
                        },
                        "required": ["judgment", "mathematical_reason"],
                        "additionalProperties": False,
                    },
                },
                "required": ["subquestion_number", "question_validity"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["subquestions"],
    "additionalProperties": False,
}

ANSWER_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "subquestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subquestion_number": {"type": "integer"},
                    "answer_correctness": {
                        "type": "object",
                        "properties": {
                            "judgment": {
                                "type": "string",
                                "enum": ["correct", "incorrect", "uncertain"],
                            },
                            "mathematical_reason": {"type": "string"},
                        },
                        "required": ["judgment", "mathematical_reason"],
                        "additionalProperties": False,
                    },
                },
                "required": ["subquestion_number", "answer_correctness"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["subquestions"],
    "additionalProperties": False,
}

STAGE5A_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "subquestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subquestion_number": {"type": "integer"},
                    "question_validity": {
                        "type": "object",
                        "properties": {
                            "judgment": {
                                "type": "string",
                                "enum": ["valid", "invalid", "uncertain"],
                            },
                            "mathematical_reason": {"type": "string"},
                        },
                        "required": ["judgment", "mathematical_reason"],
                        "additionalProperties": False,
                    },
                    "target_answer_correctness": {
                        "type": "object",
                        "properties": {
                            "judgment": {
                                "type": "string",
                                "enum": ["correct", "incorrect", "uncertain"],
                            },
                            "mathematical_reason": {"type": "string"},
                        },
                        "required": ["judgment", "mathematical_reason"],
                        "additionalProperties": False,
                    },
                },
                "required": [
                    "subquestion_number",
                    "question_validity",
                    "target_answer_correctness",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["subquestions"],
    "additionalProperties": False,
}

STAGE5B_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "subquestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subquestion_number": {"type": "integer"},
                    "judgment": {
                        "type": "string",
                        "enum": ["correct", "incorrect", "uncertain"],
                    },
                    "mathematical_reason": {"type": "string"},
                },
                "required": [
                    "subquestion_number",
                    "judgment",
                    "mathematical_reason",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["subquestions"],
    "additionalProperties": False,
}


def validate_output(
    stage: str,
    value: Any,
    expected_question_count: int | None = None,
    *,
    additional_stage3_fields: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StageOutputError(f"{stage} output must be a JSON object")

    if stage == "stage1":
        if set(value) != {"question_count"}:
            raise StageOutputError("stage1 output must contain only question_count")
        count = value["question_count"]
        if type(count) is not int or count < 0:
            raise StageOutputError("question_count must be a non-negative integer")
    elif stage == "stage2":
        if set(value) != {"answer_present", "answer_text"}:
            raise StageOutputError(
                "stage2 output must contain only answer_present and answer_text"
            )
        present, answer = value["answer_present"], value["answer_text"]
        if type(present) is not bool:
            raise StageOutputError("answer_present must be a boolean")
        if present and (not isinstance(answer, str) or not answer.strip()):
            raise StageOutputError("a present answer must have non-empty answer_text")
        if not present and answer is not None:
            raise StageOutputError("answer_text must be null when answer_present is false")
    elif stage == "stage3":
        expected_fields = {
            "verdict",
            "findings",
            *additional_stage3_fields,
        }
        if set(value) != expected_fields:
            raise StageOutputError("stage3 output has unexpected or missing fields")
        if not isinstance(value["verdict"], str) or value["verdict"] not in {
            "pass",
            "issue",
            "uncertain",
        }:
            raise StageOutputError("stage3 verdict is invalid")
        findings = value["findings"]
        if not isinstance(findings, list):
            raise StageOutputError("stage3 findings must be an array")
        for finding in findings:
            if (
                not isinstance(finding, dict)
                or set(finding) != {"role", "text"}
                or not isinstance(finding["role"], str)
                or finding["role"]
                not in {"question", "target_answer", "independent_answer"}
                or not isinstance(finding["text"], str)
            ):
                raise StageOutputError("stage3 finding has an invalid shape")
    elif stage == "stage4":
        if set(value) != {"verdict", "findings"}:
            raise StageOutputError(f"{stage} output has unexpected or missing fields")
        if not isinstance(value["verdict"], str) or value["verdict"] not in {
            "pass",
            "issue",
            "uncertain",
        }:
            raise StageOutputError(f"{stage} verdict is invalid")
        if not isinstance(value["findings"], list) or not all(
            isinstance(item, str) for item in value["findings"]
        ):
            raise StageOutputError(f"{stage} findings must be an array of strings")
    elif stage in {"5q", "5qa", "5qb"}:
        _validate_single_review_output(
            value,
            stage,
            "question_validity",
            {"valid", "invalid", "uncertain"},
            expected_question_count,
        )
    elif stage in {"5a", "5b"}:
        _validate_single_review_output(
            value,
            stage,
            "answer_correctness",
            {"correct", "incorrect", "uncertain"},
            expected_question_count,
        )
    elif stage == "stage5a":
        if set(value) != {"subquestions"} or not isinstance(
            value["subquestions"], list
        ):
            raise StageOutputError(
                "stage5a output must contain only a subquestions array"
            )
        numbers: list[int] = []
        for item in value["subquestions"]:
            if not isinstance(item, dict) or set(item) != {
                "subquestion_number",
                "question_validity",
                "target_answer_correctness",
            }:
                raise StageOutputError("stage5a subquestion has an invalid shape")
            number = item["subquestion_number"]
            if type(number) is not int or number < 1:
                raise StageOutputError(
                    "stage5a subquestion_number must be a positive integer"
                )
            _validate_judgment(
                item["question_validity"],
                "question validity",
                {"valid", "invalid", "uncertain"},
            )
            _validate_judgment(
                item["target_answer_correctness"],
                "target-answer correctness",
                {"correct", "incorrect", "uncertain"},
            )
            numbers.append(number)
        if numbers != list(range(1, len(numbers) + 1)):
            raise StageOutputError(
                "stage5a subquestion numbers must be unique and sequential from 1"
            )
        if (
            expected_question_count is not None
            and len(numbers) != expected_question_count
        ):
            raise StageOutputError(
                f"stage5a returned {len(numbers)} subquestion results but "
                f"question_count is {expected_question_count}"
            )
    elif stage == "stage5b":
        if set(value) != {"subquestions"} or not isinstance(
            value["subquestions"], list
        ):
            raise StageOutputError(
                "stage5b output must contain only a subquestions array"
            )
        numbers: list[int] = []
        for item in value["subquestions"]:
            if not isinstance(item, dict) or set(item) != {
                "subquestion_number",
                "judgment",
                "mathematical_reason",
            }:
                raise StageOutputError("stage5b subquestion has an invalid shape")
            number = item["subquestion_number"]
            if type(number) is not int or number < 1:
                raise StageOutputError(
                    "stage5b subquestion_number must be a positive integer"
                )
            if not isinstance(item["judgment"], str) or item["judgment"] not in {
                "correct",
                "incorrect",
                "uncertain",
            }:
                raise StageOutputError("stage5b judgment is invalid")
            reason = item["mathematical_reason"]
            if not isinstance(reason, str) or not reason.strip():
                raise StageOutputError(
                    "stage5b mathematical_reason must be non-empty"
                )
            numbers.append(number)
        if numbers != list(range(1, len(numbers) + 1)):
            raise StageOutputError(
                "stage5b subquestion numbers must be unique and sequential from 1"
            )
        if (
            expected_question_count is not None
            and len(numbers) != expected_question_count
        ):
            raise StageOutputError(
                f"stage5b returned {len(numbers)} subquestion results but "
                f"question_count is {expected_question_count}"
            )
    else:
        raise StageOutputError(f"unknown LLM stage: {stage}")
    return value


def _validate_single_review_output(
    value: dict[str, Any],
    stage: str,
    result_key: str,
    judgments: set[str],
    expected_question_count: int | None,
) -> None:
    if set(value) != {"subquestions"} or not isinstance(value["subquestions"], list):
        raise StageOutputError(f"{stage} output must contain only a subquestions array")
    numbers: list[int] = []
    for item in value["subquestions"]:
        if not isinstance(item, dict) or set(item) != {
            "subquestion_number",
            result_key,
        }:
            raise StageOutputError(f"{stage} subquestion has an invalid shape")
        number = item["subquestion_number"]
        if type(number) is not int or number < 1:
            raise StageOutputError(
                f"{stage} subquestion_number must be a positive integer"
            )
        _validate_judgment(item[result_key], result_key, judgments)
        numbers.append(number)
    if numbers != list(range(1, len(numbers) + 1)):
        raise StageOutputError(
            f"{stage} subquestion numbers must be unique and sequential from 1"
        )
    if expected_question_count is not None and len(numbers) != expected_question_count:
        raise StageOutputError(
            f"{stage} returned {len(numbers)} subquestion results but "
            f"question_count is {expected_question_count}"
        )


def _validate_judgment(
    value: Any, label: str, allowed_values: set[str]
) -> None:
    if not isinstance(value, dict) or set(value) != {
        "judgment",
        "mathematical_reason",
    }:
        raise StageOutputError(f"{label} must contain judgment and mathematical_reason")
    if not isinstance(value["judgment"], str) or value["judgment"] not in allowed_values:
        raise StageOutputError(f"{label} judgment is invalid")
    reason = value["mathematical_reason"]
    if not isinstance(reason, str) or not reason.strip():
        raise StageOutputError(f"{label} mathematical_reason must be non-empty")
