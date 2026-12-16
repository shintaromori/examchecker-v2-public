from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from examchecker_v2.models import LLMRequest, LLMResult


def require_private_data_files(repository_root: Path, *relative_paths: str) -> None:
    missing = [
        path
        for path in relative_paths
        if not (repository_root / path).is_file()
    ]
    if missing:
        pytest.skip(
            "Required non-public test data is absent: " + ", ".join(missing)
        )


class FakeClient:
    def __init__(
        self,
        outputs: list[dict | str] | None = None,
        finish_reason: str | None = None,
        stage3_outputs: dict[str, list[dict | str]] | None = None,
    ) -> None:
        self.outputs = outputs or []
        self.stage3_outputs = {
            role: list(role_outputs)
            for role, role_outputs in (stage3_outputs or {}).items()
        }
        self.finish_reason = finish_reason
        self.requests: list[str] = []
        self.llm_requests: list[LLMRequest] = []
        self.response_bodies: list[bytes] = []
        self.completed = 0

    def validate_credentials(self) -> None:
        return None

    def request_json(self, request: LLMRequest) -> str:
        value = {
            "method": "POST",
            "url": "http://127.0.0.1:11434/api/chat",
            "headers": {"Content-Type": "application/json"},
            "client_limits": {
                "max_input_tokens": request.max_input_tokens,
                "max_output_tokens": request.max_output_tokens,
            },
            "body": {
                "model": request.model,
                "stage": request.stage,
                "system": request.system,
                "input": request.user,
                "schema": request.schema,
                "reasoning": request.reasoning,
                "options": {
                    "num_ctx": request.max_input_tokens + request.max_output_tokens
                },
                "max_output_tokens": request.max_output_tokens,
            },
        }
        return json.dumps(value, ensure_ascii=False)

    def complete(self, request: LLMRequest, request_json: str) -> LLMResult:
        self.requests.append(request_json)
        self.llm_requests.append(request)
        if request.stage == "stage3":
            role = (
                "scope"
                if set(request.schema.get("properties", {}))
                == {"findings", "verdict"}
                else "d8"
            )
            role_outputs = self.stage3_outputs.get(role)
            if role_outputs:
                output = role_outputs.pop(0)
            elif self.outputs:
                output = self.outputs.pop(0)
            elif role == "scope":
                output = {"findings": [], "verdict": "pass"}
            else:
                classification = {
                    "subject_unit_labels": [],
                    "abstain": True,
                    "rationale": "test fixture abstention",
                }

                def answer_supplied(section: str) -> bool:
                    marker = f"\n\n{section}\n"
                    if marker not in request.user:
                        return False
                    answer = request.user.split(marker, 1)[1].split("\n\n", 1)[0]
                    return answer.strip() != "[not supplied]"

                output = {
                    "curriculum_classification": {
                        "target_answer_A": (
                            dict(classification)
                            if answer_supplied("TARGET ANSWER A (verbatim):")
                            else None
                        ),
                        "independent_answer_B": (
                            dict(classification)
                            if answer_supplied("INDEPENDENT ANSWER B (verbatim):")
                            else None
                        ),
                    }
                }
        elif self.outputs:
            output = self.outputs.pop(0)
        elif request.stage == "stage1":
            output = {"question_count": 2}
        elif request.stage == "stage2":
            output = {"answer_present": True, "answer_text": "独立答案"}
        elif request.stage == "stage5a":
            output = {
                "subquestions": [
                    {
                        "subquestion_number": 1,
                        "question_validity": {
                            "judgment": "valid",
                            "mathematical_reason": "条件に矛盾はない。",
                        },
                        "target_answer_correctness": {
                            "judgment": "correct",
                            "mathematical_reason": "式変形が正しい。",
                        },
                    },
                    {
                        "subquestion_number": 2,
                        "question_validity": {
                            "judgment": "uncertain",
                            "mathematical_reason": "条件の解釈が一意に定まらない。",
                        },
                        "target_answer_correctness": {
                            "judgment": "uncertain",
                            "mathematical_reason": "結論を確認できる根拠が不足している。",
                        },
                    },
                ]
            }
        elif request.stage == "stage5b":
            output = {
                "subquestions": [
                    {
                        "subquestion_number": 1,
                        "judgment": "correct",
                        "mathematical_reason": "解法が正しい。",
                    },
                    {
                        "subquestion_number": 2,
                        "judgment": "uncertain",
                        "mathematical_reason": "根拠を確認できない。",
                    },
                ]
            }
        else:
            output = {"verdict": "pass", "findings": []}
        self.completed += 1
        structured_output = (
            output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
        )
        response_json = json.dumps(
            {
                "output_text": structured_output,
                "usage": {"input_tokens": 12, "output_tokens": 7},
            },
            ensure_ascii=False,
        )
        response_body = response_json.encode("utf-8")
        http_status = 200
        received_at = datetime.now(UTC).isoformat()
        self.response_bodies.append(response_body)
        if request.response_body_sink is not None:
            request.response_body_sink(response_body, http_status, received_at)
        return LLMResult(
            text=structured_output,
            request_json=request_json,
            response_json=response_json,
            input_tokens=12,
            output_tokens=7,
            duration_ms=25,
            finish_reason=self.finish_reason,
            response_body=response_body,
            http_status=http_status,
            response_received_at=received_at,
        )
