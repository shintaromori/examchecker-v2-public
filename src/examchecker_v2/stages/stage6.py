from __future__ import annotations

import json
from collections import Counter

from examchecker_v2 import db

REQUIRED_STAGES = {"stage1", "stage3", "stage4", "stage5a"}
REQUIRED_INPUT_ROLES = {
    "stage1": {"question"},
    "stage2": {"question", "scope"},
    "stage3": {"question", "scope"},
    "stage4": {"question"},
    "stage5a": {"question", "target_answer"},
    "stage5b": {"question", "independent_answer"},
}

NEW_STAGE5_NAMES = ("5q", "5qa", "5qb", "5a", "5b")
STAGE3_SUBCALL_NAMES = {"stage3_scope", "stage3_d8"}


def _stage3_subcall_integrity_errors(
    path: str,
    parent_run: dict,
    runs: list[dict],
) -> list[str]:
    errors: list[str] = []
    for subcall_stage in ("stage3_scope", "stage3_d8"):
        matching = [
            run
            for run in runs
            if run["stage"] == subcall_stage
            and run["variant"] == parent_run["id"]
        ]
        if len(matching) != 1:
            errors.append(
                f"{parent_run['id']}: expected one {subcall_stage} subcall run, "
                f"found {len(matching)}"
            )
            continue
        subcall_run = matching[0]
        if (
            parent_run["status"] == "completed"
            and subcall_run["status"] != "completed"
        ):
            errors.append(
                f"{parent_run['id']}: completed Stage 3 has non-completed "
                f"{subcall_stage} subcall"
            )
        if (
            subcall_run["status"] == "completed"
            and db.llm_call_for_run(path, subcall_run["id"]) is None
        ):
            errors.append(
                f"{parent_run['id']}: {subcall_stage} completed without an LLM call"
            )
    return errors


def _build_new_report(
    path: str,
    exam_id: str,
    pipeline_run_id: str,
    mode: str,
    runs: list[dict],
) -> dict:
    latest: dict[str, dict] = {}
    for run in runs:
        if run["stage"] != "stage6" and run["stage"] not in STAGE3_SUBCALL_NAMES:
            latest[run["stage"]] = run
    stages = {
        stage: [run]
        for stage, run in sorted(latest.items())
        if stage != "stage6"
    }
    required = {"stage1", "stage3", "stage4", "5q", "5qa", "5a"}
    missing = sorted(
        stage
        for stage in required
        if latest.get(stage, {}).get("status") != "completed"
    )
    b_stage_statuses = [latest.get(stage, {}).get("status") for stage in ("5qb", "5b")]
    b_available = mode == "direct" or all(
        status == "completed" for status in b_stage_statuses
    )
    question_reviews = {
        stage: latest[stage]["output"]
        for stage in ("5q", "5qa", "5qb")
        if stage in latest and latest[stage]["status"] == "completed"
    }
    answer_reviews = {
        stage: latest[stage]["output"]
        for stage in ("5a", "5b")
        if stage in latest and latest[stage]["status"] == "completed"
    }
    integrity_errors = [
        f"{stage}: completed run has no output"
        for stage, run in latest.items()
        if stage in NEW_STAGE5_NAMES
        and run["status"] == "completed"
        and run["output"] is None
    ]
    for run in latest.values():
        if run["stage"] == "stage3":
            integrity_errors.extend(
                _stage3_subcall_integrity_errors(path, run, runs)
            )
    completion = "integrity_error" if integrity_errors else "complete" if not missing else "incomplete"
    execution_status = (
        "failed"
        if integrity_errors or missing
        else "success"
        if b_available
        else "partial"
    )
    return {
        "exam_id": exam_id,
        "pipeline_run_id": pipeline_run_id,
        "mode": mode,
        "completion": completion,
        "execution_status": execution_status,
        "execution_status_reasons": (
            []
            if b_available
            else ["B-dependent Stage 5 results are unavailable for this Pipeline Run."]
        ),
        "missing_required_stages": missing,
        "integrity_errors": integrity_errors,
        "question_reviews": question_reviews,
        "answer_reviews": answer_reviews,
        "stages": stages,
    }


def build_report(
    path: str,
    exam_id: str,
    mode: str = "standard",
    pipeline_run_id: str | None = None,
) -> dict:
    if mode not in {"standard", "direct"}:
        raise ValueError(f"unsupported pipeline mode: {mode}")

    runs = db.stage_runs(path, exam_id, pipeline_run_id)
    if pipeline_run_id is not None and any(
        run["stage"] in NEW_STAGE5_NAMES for run in runs
    ):
        return _build_new_report(path, exam_id, pipeline_run_id, mode, runs)
    external_runs = [
        run for run in runs if run["stage"] not in STAGE3_SUBCALL_NAMES
    ]
    roles_by_material = db.material_roles(path, exam_id)
    current_material_ids = db.latest_material_ids(path, exam_id)
    current_question_id = current_material_ids.get("question")
    current_independent_answer_id: str | None = None
    independent_answer_error: str | None = None
    if current_question_id is not None:
        try:
            current_independent_answer_id = db.get_current_independent_answer(
                path, exam_id, current_question_id
            ).id
        except KeyError:
            pass
        except (RuntimeError, ValueError) as exc:
            independent_answer_error = str(exc)
    latest: dict[str, dict] = {}
    for run in external_runs:
        key = f"{run['stage']}:{run['variant']}" if run["variant"] else run["stage"]
        latest[key] = run
    latest_run_ids = {run["id"] for run in latest.values()}
    by_stage = {
        stage: [run for run in latest.values() if run["stage"] == stage]
        for stage in (
            "stage1",
            "stage2",
            "stage3",
            "stage4",
            "stage5a",
            "stage5b",
        )
    }
    missing = [
        stage
        for stage in REQUIRED_STAGES
        if not any(run["status"] == "completed" for run in by_stage[stage])
    ]
    stage1_run = next(
        (
            run
            for run in reversed(external_runs)
            if run["stage"] == "stage1"
            and run["status"] == "completed"
            and isinstance(run["output"], dict)
        ),
        None,
    )
    question_count = (
        stage1_run["output"].get("question_count")
        if (
            stage1_run
            and stage1_run["id"] in latest_run_ids
            and stage1_run["input_material_ids"] == [current_question_id]
            and isinstance(stage1_run["output"], dict)
        )
        else None
    )
    integrity_errors: list[str] = []
    historical_integrity_warnings: list[str] = []
    if independent_answer_error is not None:
        integrity_errors.append(
            f"current independent_answer provenance is invalid: "
            f"{independent_answer_error}"
        )
    for run in external_runs:
        if run["status"] != "completed" or run["stage"] == "stage6":
            continue
        if run["output"] is None:
            integrity_errors.append(f"{run['id']}: completed run has no output")
        if (
            run["stage"] in {"stage5a", "stage5b"}
            and isinstance(run["output"], dict)
            and type(question_count) is int
            and len(run["output"].get("subquestions", [])) != question_count
        ):
            message = (
                f"{run['id']}: subquestion result count does not match question_count"
            )
            if run["id"] in latest_run_ids:
                integrity_errors.append(message)
            else:
                historical_integrity_warnings.append(message)
        input_roles = {
            roles_by_material[material_id]
            for material_id in run["input_material_ids"]
            if material_id in roles_by_material
        }
        unknown_material_ids = [
            material_id
            for material_id in run["input_material_ids"]
            if material_id not in roles_by_material
        ]
        if unknown_material_ids:
            integrity_errors.append(
                f"{run['id']}: input materials are missing from the exam"
            )
        required_roles = REQUIRED_INPUT_ROLES.get(run["stage"], set())
        missing_roles = sorted(required_roles - input_roles)
        if missing_roles:
            integrity_errors.append(
                f"{run['id']}: missing input roles: {', '.join(missing_roles)}"
            )
        forbidden_roles: set[str] = set()
        if run["stage"] == "stage2":
            forbidden_roles.update(
                {
                    "target_answer",
                    "public_answer",
                    "grading",
                    "independent_answer",
                    "curriculum",
                }
            )
        if run["stage"] == "stage5b":
            forbidden_roles.update(
                {"target_answer", "public_answer", "grading", "scope", "curriculum"}
            )
        if run["stage"] in {"stage3", "stage4", "stage5a"}:
            forbidden_roles.add("public_answer")
        if run["stage"] == "stage5a" and run["variant"] == "M0":
            forbidden_roles.add("independent_answer")
        if run["stage"] == "stage5a" and run["variant"] == "M1":
            if "independent_answer" not in input_roles:
                integrity_errors.append(
                    f"{run['id']}: M1 is missing independent_answer"
                )
        leaked_roles = sorted(input_roles & forbidden_roles)
        if leaked_roles:
            integrity_errors.append(
                f"{run['id']}: forbidden input roles: {', '.join(leaked_roles)}"
            )
        if run["id"] in latest_run_ids and run["stage"] == "stage3":
            integrity_errors.extend(
                _stage3_subcall_integrity_errors(path, run, runs)
            )
        elif run["id"] in latest_run_ids and run["stage"] in {
            "stage1",
            "stage2",
            "stage4",
            "stage5a",
            "stage5b",
        } and db.llm_call_for_run(path, run["id"]) is None:
            integrity_errors.append(f"{run['id']}: completed run has no LLM call")

    current_run_ids: set[str] = set()
    for run in latest.values():
        if run["status"] != "completed" or run["stage"] == "stage6":
            continue
        expected_inputs = _expected_current_inputs(
            run, current_material_ids, current_independent_answer_id
        )
        input_ids = run["input_material_ids"]
        matches_current_inputs = (
            expected_inputs is not None
            and len(input_ids) == len(expected_inputs)
            and set(input_ids) == set(expected_inputs)
        )
        run["current_inputs_match"] = matches_current_inputs
        if matches_current_inputs:
            current_run_ids.add(run["id"])
        else:
            integrity_errors.append(
                f"{run['id']}: completed {run['stage']} run does not match "
                "the current material generation"
            )

    m0 = latest.get("stage5a:M0")
    m1 = latest.get("stage5a:M1")
    if (
        m0 is None
        or m0["status"] != "completed"
        or m0["id"] not in current_run_ids
    ) and "stage5a" not in missing:
        missing.append("stage5a")
    m0_m1_conditions_match: bool | None = None
    if (
        m0 is not None
        and m1 is not None
        and m0["status"] == "completed"
        and m1["status"] == "completed"
        and m0["id"] in current_run_ids
        and m1["id"] in current_run_ids
    ):
        m0_call = db.llm_call_for_run(path, m0["id"])
        m1_call = db.llm_call_for_run(path, m1["id"])
        m0_m1_conditions_match = bool(
            m0_call
            and m1_call
            and _comparison_signature(m0_call) == _comparison_signature(m1_call)
            and _same_target_inputs(m0, m1, roles_by_material)
        )
        if not m0_m1_conditions_match:
            integrity_errors.append(
                "Stage 5A M0/M1 provider, model, reasoning, format, or token "
                "conditions do not match"
            )

    stage5_outputs = {
        "M0": (
            m0["output"]
            if m0 and m0["id"] in current_run_ids
            else None
        ),
        "M1": (
            m1["output"]
            if m1 and m1["id"] in current_run_ids
            else None
        ),
        "B": (
            latest["stage5b"]["output"]
            if "stage5b" in latest
            and latest["stage5b"]["id"] in current_run_ids
            else None
        ),
    }
    question_validity_summary = {
        label: _stage5a_judgment_counts(output, "question_validity")
        for label, output in (("M0", stage5_outputs["M0"]), ("M1", stage5_outputs["M1"]))
    }
    target_answer_correctness_summary = {
        label: _stage5a_judgment_counts(output, "target_answer_correctness")
        for label, output in (("M0", stage5_outputs["M0"]), ("M1", stage5_outputs["M1"]))
    }
    independent_answer_summary = _stage5b_judgment_counts(stage5_outputs["B"])
    subquestion_results = _subquestion_results(question_count, stage5_outputs)
    m0_m1_comparison = _compare_stage5a_judgments(
        stage5_outputs["M0"], stage5_outputs["M1"], m0_m1_conditions_match
    )

    completion = (
        "integrity_error"
        if integrity_errors
        else "incomplete"
        if missing
        else "complete"
    )
    execution_status, execution_status_reasons = _execution_status(
        mode, latest, current_run_ids, current_independent_answer_id
    )
    return {
        "exam_id": exam_id,
        "pipeline_run_id": pipeline_run_id,
        "completion": completion,
        "execution_status": execution_status,
        "execution_status_reasons": execution_status_reasons,
        "missing_required_stages": sorted(missing),
        "integrity_errors": integrity_errors,
        "historical_integrity_warnings": historical_integrity_warnings,
        "m0_m1_conditions_match": m0_m1_conditions_match,
        "question_count": question_count,
        "question_validity_summary": question_validity_summary,
        "target_answer_correctness_summary": target_answer_correctness_summary,
        "independent_answer_summary": independent_answer_summary,
        "subquestion_results": subquestion_results,
        "m0_m1_comparison": m0_m1_comparison,
        "stages": by_stage,
    }


def _execution_status(
    mode: str,
    latest: dict[str, dict],
    current_run_ids: set[str],
    current_independent_answer_id: str | None,
) -> tuple[str, list[str]]:
    core_stages = (
        ("Stage 1", "stage1"),
        ("Stage 3", "stage3"),
        ("Stage 4", "stage4"),
        ("Stage 5A M0", "stage5a:M0"),
    )
    core_reasons = [
        reason
        for label, key in core_stages
        if (reason := _stage_execution_problem(label, latest.get(key), current_run_ids))
        is not None
    ]
    if core_reasons:
        return "failed", core_reasons

    core_success = (
        "Stage 1, Stage 3, Stage 4, and Stage 5A M0 completed for current inputs."
    )
    if mode == "direct":
        return "success", [
            core_success,
            "Stage 2, Stage 5A M1, and Stage 5B are not required in direct mode.",
        ]

    stage2 = latest.get("stage2")
    if stage2 is None:
        return "partial", [
            core_success,
            "Stage 2 was not run in standard mode.",
            "No current independent answer B is available; Stage 5A M1 and Stage 5B "
            "are not applicable.",
            *_b_dependent_stage_problems(latest, current_run_ids),
        ]
    stage2_problem = _stage_execution_problem(
        "Stage 2", stage2, current_run_ids
    )
    if stage2_problem is not None:
        reasons = [core_success, stage2_problem]
        if current_independent_answer_id is None:
            reasons.append(
                "No current independent answer B is available; Stage 5A M1 and "
                "Stage 5B are not applicable."
            )
            reasons.extend(_b_dependent_stage_problems(latest, current_run_ids))
        return "partial", reasons

    stage2_output = stage2.get("output")
    if not isinstance(stage2_output, dict):
        return "partial", [
            core_success,
            "Stage 2 completed without a JSON object output.",
        ]
    if stage2_output.get("answer_present") is not True:
        return "partial", [
            core_success,
            "Stage 2 completed but reported answer_present=false; no independent "
            "answer B was generated, so Stage 5A M1 and Stage 5B are not applicable.",
            *_b_dependent_stage_problems(latest, current_run_ids),
        ]
    if current_independent_answer_id is None:
        return "partial", [
            core_success,
            "Stage 2 reported answer_present=true, but no current independent "
            "answer B material is available.",
            *_b_dependent_stage_problems(latest, current_run_ids),
        ]

    additional_problems = _b_dependent_stage_problems(latest, current_run_ids)
    if additional_problems:
        return "partial", [
            core_success,
            "Stage 2 generated a current independent answer B.",
            *additional_problems,
        ]
    return "success", [
        "Stage 1, Stage 2, Stage 3, Stage 4, Stage 5A M0, Stage 5A M1, and "
        "Stage 5B completed for current inputs.",
        "Stage 2 generated a current independent answer B.",
    ]


def _b_dependent_stage_problems(
    latest: dict[str, dict], current_run_ids: set[str]
) -> list[str]:
    return [
        reason
        for label, key in (
            ("Stage 5A M1", "stage5a:M1"),
            ("Stage 5B", "stage5b"),
        )
        if (
            reason := _stage_execution_problem(
                label, latest.get(key), current_run_ids
            )
        )
        is not None
    ]


def _stage_execution_problem(
    label: str, run: dict | None, current_run_ids: set[str]
) -> str | None:
    if run is None:
        return f"{label} was not run."
    if run["status"] != "completed":
        detail = run["error"] or "no error was recorded"
        return f"{label} did not complete (status={run['status']}): {detail}"
    if run["id"] not in current_run_ids:
        return f"{label} completed, but its inputs do not match current materials."
    if not isinstance(run["output"], dict):
        return f"{label} completed without a JSON object output."
    return None


def _expected_current_inputs(
    run: dict,
    current_material_ids: dict[str, str],
    current_independent_answer_id: str | None,
) -> list[str] | None:
    stage = run["stage"]
    if stage in {"stage1", "stage4"}:
        roles = ["question"]
    elif stage == "stage2":
        roles = ["question", "scope"]
    elif stage == "stage3":
        roles = ["question", "scope"]
        roles.extend(
            role
            for role in ("target_answer", "independent_answer", "curriculum")
            if (
                current_independent_answer_id is not None
                if role == "independent_answer"
                else role in current_material_ids
            )
        )
    elif stage == "stage5a":
        roles = ["question", "target_answer"]
        if run["variant"] == "M1":
            roles.append("independent_answer")
    elif stage == "stage5b":
        roles = ["question", "independent_answer"]
    else:
        return []

    expected: list[str] = []
    for role in roles:
        material_id = (
            current_independent_answer_id
            if role == "independent_answer"
            else current_material_ids.get(role)
        )
        if material_id is None:
            return None
        expected.append(material_id)
    return expected


def _subquestions(output: dict | None) -> dict[int, dict]:
    if not isinstance(output, dict):
        return {}
    items = output.get("subquestions")
    if not isinstance(items, list):
        return {}
    return {
        item["subquestion_number"]: item
        for item in items
        if isinstance(item, dict) and type(item.get("subquestion_number")) is int
    }


def _judgment_counts(
    items: list[dict] | None,
    nested_field: str | None,
    allowed_values: tuple[str, ...],
) -> dict[str, int] | None:
    if items is None:
        return None
    judgments = []
    for item in items:
        judgment_value = item.get(nested_field) if nested_field else item
        if isinstance(judgment_value, dict):
            judgments.append(judgment_value.get("judgment"))
    counts = Counter(judgments)
    return {judgment: counts[judgment] for judgment in allowed_values}


def _stage5a_judgment_counts(
    output: dict | None, field: str
) -> dict[str, int] | None:
    if not isinstance(output, dict) or not isinstance(
        output.get("subquestions"), list
    ):
        return None
    if field == "question_validity":
        judgments = ("valid", "invalid", "uncertain")
    elif field == "target_answer_correctness":
        judgments = ("correct", "incorrect", "uncertain")
    else:
        raise ValueError(f"unknown Stage 5A judgment field: {field}")
    return _judgment_counts(output["subquestions"], field, judgments)


def _stage5b_judgment_counts(output: dict | None) -> dict[str, int] | None:
    if not isinstance(output, dict) or not isinstance(
        output.get("subquestions"), list
    ):
        return None
    return _judgment_counts(
        output["subquestions"],
        None,
        ("correct", "incorrect", "uncertain"),
    )


def _subquestion_results(
    question_count: object, outputs: dict[str, dict | None]
) -> list[dict]:
    if type(question_count) is not int:
        return []
    indexed = {label: _subquestions(output) for label, output in outputs.items()}
    return [
        {
            "subquestion_number": number,
            "question_validity": {
                "M0": indexed["M0"].get(number, {}).get("question_validity"),
                "M1": indexed["M1"].get(number, {}).get("question_validity"),
            },
            "target_answer_correctness": {
                "M0": indexed["M0"].get(number, {}).get("target_answer_correctness"),
                "M1": indexed["M1"].get(number, {}).get("target_answer_correctness"),
            },
            "independent_answer_correctness": indexed["B"].get(number),
        }
        for number in range(1, question_count + 1)
    ]


def _compare_stage5a_judgments(
    m0_output: dict | None,
    m1_output: dict | None,
    conditions_match: bool | None,
) -> dict | None:
    if conditions_match is not True:
        return None
    m0, m1 = _subquestions(m0_output), _subquestions(m1_output)
    numbers = sorted(set(m0) & set(m1))

    def compare(field: str) -> dict:
        changed = [
            number
            for number in numbers
            if m0[number][field]["judgment"] != m1[number][field]["judgment"]
        ]
        return {
            "same_judgment": len(numbers) - len(changed),
            "changed_judgment": len(changed),
            "changed_numbers": changed,
        }

    return {
        "compared_subquestions": len(numbers),
        "question_validity": compare("question_validity"),
        "target_answer_correctness": compare("target_answer_correctness"),
    }


def _comparison_signature(call: dict) -> str:
    request = json.loads(call["request_json"])
    body = request.get("body", {})
    if call["provider"] == "openai":
        settings = {
            key: body.get(key)
            for key in ("model", "instructions", "reasoning", "max_output_tokens", "text")
        }
    else:
        messages = body.get("messages", [])
        system_prompt = next(
            (
                message.get("content")
                for message in messages
                if isinstance(message, dict) and message.get("role") == "system"
            ),
            None,
        )
        settings = {
            key: body.get(key)
            for key in ("model", "think", "format", "options")
        }
        settings["system_prompt"] = system_prompt
    request_settings = {
        "method": request.get("method"),
        "url": request.get("url"),
        "headers": request.get("headers"),
        "client_limits": request.get("client_limits"),
    }
    return json.dumps(
        {
            "provider": call["provider"],
            "model": call["model"],
            "reasoning": call["reasoning_json"],
            "request": request_settings,
            "settings": settings,
        },
        sort_keys=True,
    )


def _same_target_inputs(m0: dict, m1: dict, roles_by_material: dict[str, str]) -> bool:
    def role_materials(run: dict) -> dict[str, str]:
        return {
            roles_by_material[material_id]: material_id
            for material_id in run["input_material_ids"]
            if material_id in roles_by_material
            and roles_by_material[material_id] in {"question", "target_answer"}
        }

    m0_roles = role_materials(m0)
    m1_roles = role_materials(m1)
    return (
        m0_roles == m1_roles
        and "question" in m0_roles
        and "target_answer" in m0_roles
        and "independent_answer" not in m0_roles
        and "independent_answer" in {
            roles_by_material[material_id]
            for material_id in m1["input_material_ids"]
            if material_id in roles_by_material
        }
    )


def render_markdown(report: dict) -> str:
    if "question_reviews" in report:
        return _render_new_markdown(report)
    lines = [
        f"# EXAMCHECKER report: {report['exam_id']}",
        "",
        f"Mode: **{report.get('mode', 'standard')}**",
        "",
        f"Completion: **{report['completion']}**",
        "",
    ]
    if "execution_status" in report:
        lines.extend(
            [
                f"Execution status: **{report['execution_status']}**",
                "",
                "Execution status rationale:",
                *[
                    f"- {reason}"
                    for reason in report.get("execution_status_reasons", [])
                ],
                "",
            ]
        )
    if report["missing_required_stages"]:
        lines.extend(
            [
                "Missing required stages: "
                + ", ".join(report["missing_required_stages"]),
                "",
            ]
        )
    if report["m0_m1_conditions_match"] is not None:
        lines.extend(
            [
                f"Stage 5A M0/M1 conditions match: "
                f"**{report['m0_m1_conditions_match']}**",
                "",
            ]
        )
    for error in report["integrity_errors"]:
        lines.extend([f"Integrity error: {error}", ""])
    for warning in report["historical_integrity_warnings"]:
        lines.extend([f"Superseded-run warning: {warning}", ""])
    lines.extend(["## Mathematical judgment summaries", ""])
    for label, summary in (
        ("Question validity M0", report["question_validity_summary"]["M0"]),
        ("Question validity M1", report["question_validity_summary"]["M1"]),
        (
            "Target answer correctness M0",
            report["target_answer_correctness_summary"]["M0"],
        ),
        (
            "Target answer correctness M1",
            report["target_answer_correctness_summary"]["M1"],
        ),
        ("Independent answer B", report["independent_answer_summary"]),
    ):
        lines.append(
            f"- {label}: "
            + (
                ", ".join(f"{key}={value}" for key, value in summary.items())
                if summary is not None
                else "not run"
            )
        )
    lines.append("")
    if report["question_count"] is not None:
        lines.extend(
            [
                "## Per-subquestion mathematical judgments",
                "",
                "| # | Q validity M0 | Q validity M1 | A correctness M0 | A correctness M1 | B correctness |",
                "|---:|---|---|---|---|---|",
            ]
        )
        for item in report["subquestion_results"]:
            cells = [
                str(item["subquestion_number"]),
                _format_judgment(item["question_validity"]["M0"]),
                _format_judgment(item["question_validity"]["M1"]),
                _format_judgment(item["target_answer_correctness"]["M0"]),
                _format_judgment(item["target_answer_correctness"]["M1"]),
                _format_judgment(item["independent_answer_correctness"]),
            ]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    if report["m0_m1_comparison"] is not None:
        lines.extend(
            [
                "M0/M1 question-validity label changes: "
                f"{report['m0_m1_comparison']['question_validity']['changed_judgment']} / "
                f"{report['m0_m1_comparison']['compared_subquestions']}; "
                "target-answer correctness label changes: "
                f"{report['m0_m1_comparison']['target_answer_correctness']['changed_judgment']} / "
                f"{report['m0_m1_comparison']['compared_subquestions']}. "
                "Descriptive only, not an accuracy score.",
                "",
            ]
        )
    for stage, runs in report["stages"].items():
        if not runs:
            lines.extend([f"## {stage}", "", "Not run.", ""])
            continue
        for run in runs:
            label = f"{stage} {run['variant']}" if run["variant"] else stage
            lines.extend([f"## {label}", "", f"Status: **{run['status']}**", ""])
            if run.get("current_inputs_match") is False:
                lines.extend(["Input generation: **stale**", ""])
            if run["output"] is not None:
                lines.extend(
                    [
                        "```json",
                        json_dumps(run["output"]),
                        "```",
                        "",
                    ]
                )
            if run["error"]:
                lines.extend([f"Error: {run['error']}", ""])
    return "\n".join(lines).rstrip() + "\n"


def _render_new_markdown(report: dict) -> str:
    lines = [
        f"# EXAMCHECKER report: {report['exam_id']}",
        "",
        f"Pipeline Run: **{report.get('pipeline_run_id', 'unknown')}**",
        "",
        f"Mode: **{report.get('mode', 'standard')}**",
        "",
        f"Completion: **{report['completion']}**",
        "",
        f"Execution status: **{report['execution_status']}**",
        "",
    ]
    if report["missing_required_stages"]:
        lines.extend(
            [
                "Missing required stages: "
                + ", ".join(report["missing_required_stages"]),
                "",
            ]
        )
    lines.extend(["## Stage 5 reviews", ""])
    for label, reviews in (
        ("Question validity", report["question_reviews"]),
        ("Answer correctness", report["answer_reviews"]),
    ):
        lines.extend([f"### {label}", ""])
        for stage, output in reviews.items():
            lines.extend([f"#### {stage}", "", "```json", json_dumps(output), "```", ""])
    for stage, runs in report["stages"].items():
        for run in runs:
            lines.extend(
                [
                    f"### {stage} status",
                    "",
                    f"Status: **{run['status']}**",
                    "",
                ]
            )
            if run.get("error"):
                lines.extend([f"Error: {run['error']}", ""])
    return "\n".join(lines).rstrip() + "\n"


def _format_judgment(item: dict | None) -> str:
    if item is None:
        return "not run"
    reason = item["mathematical_reason"].replace("|", "\\|").replace("\n", " ")
    return f"{item['judgment']}: {reason}"


def json_dumps(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2)
