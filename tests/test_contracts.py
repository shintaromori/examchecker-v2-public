from __future__ import annotations

import pytest

from examchecker_v2.models import StageOutputError
from examchecker_v2.stages.contracts import validate_output


@pytest.mark.parametrize(
    ("stage", "value"),
    [
        ("stage1", {"question_count": True}),
        ("stage1", {"question_count": -1}),
        ("stage1", {"question_count": 1, "extra": 0}),
        ("stage2", {"answer_present": True, "answer_text": None}),
        ("stage2", {"answer_present": False, "answer_text": "x"}),
        ("stage3", {"verdict": [], "findings": []}),
        ("stage3", {"verdict": "issue", "findings": [{"role": [], "text": "x"}]}),
        ("stage4", {"verdict": "pass", "findings": [], "other": 1}),
        (
            "stage5a",
            {
                "subquestions": [
                    {
                        "subquestion_number": 1,
                        "question_validity": {
                            "judgment": "maybe",
                            "mathematical_reason": "理由",
                        },
                        "target_answer_correctness": {
                            "judgment": "correct",
                            "mathematical_reason": "理由",
                        },
                    }
                ]
            },
        ),
        (
            "stage5b",
            {
                "subquestions": [
                    {
                        "subquestion_number": 2,
                        "judgment": "correct",
                        "mathematical_reason": "理由",
                    }
                ]
            },
        ),
        (
            "stage5a",
            {
                "subquestions": [
                    {
                        "subquestion_number": 1,
                        "question_validity": {
                            "judgment": "valid",
                            "mathematical_reason": "条件に矛盾はない。",
                        },
                        "target_answer_correctness": {
                            "judgment": "correct",
                            "mathematical_reason": "",
                        },
                    }
                ]
            },
        ),
    ],
)
def test_invalid_stage_output_is_rejected(stage: str, value: dict) -> None:
    with pytest.raises(StageOutputError):
        validate_output(stage, value)


def test_minimal_stage_outputs_are_accepted() -> None:
    assert validate_output("stage1", {"question_count": 2})
    assert validate_output(
        "stage2", {"answer_present": False, "answer_text": None}
    )
    assert validate_output(
        "stage5a",
        {
            "subquestions": [
                {
                    "subquestion_number": 1,
                    "question_validity": {
                        "judgment": "invalid",
                        "mathematical_reason": "条件が同時に成立しない。",
                    },
                    "target_answer_correctness": {
                        "judgment": "uncertain",
                        "mathematical_reason": "問題が成立せず答案の正誤を判定できない。",
                    },
                }
            ]
        },
    )
    assert validate_output(
        "stage5b",
        {
            "subquestions": [
                {
                    "subquestion_number": 1,
                    "judgment": "correct",
                    "mathematical_reason": "計算が正しい。",
                }
            ]
        },
    )
