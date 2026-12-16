from __future__ import annotations

import errno
import json
import math
import socket
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.error import HTTPError

from examchecker_v2.config import AppConfig
from examchecker_v2 import db
from examchecker_v2.models import (
    AuditPersistenceError,
    BudgetError,
    LLMRequest,
    LLMResult,
    Material,
    ProviderError,
    ProviderResponseStorageError,
    StageInputError,
    StageOutputError,
)
from examchecker_v2.providers import LLMClient, create_client
from examchecker_v2.profiles import load_stage3_profile
from examchecker_v2.profiles.contracts import Stage3Profile
from examchecker_v2.stages import stage1, stage2, stage3, stage4, stage5, stage5a, stage5b
from examchecker_v2.stages.contracts import validate_output
from examchecker_v2.stages.output_instructions import build_system_prompt
from examchecker_v2.stages.output_validation import (
    RULES_VERSION,
    OutputIssue,
    inspect_decoded_output,
    raw_output_sha256,
    scan_raw_json_strings,
)
from examchecker_v2.stages.stage6 import build_report

StageBuilder = Callable[[str, str], tuple[str, str, dict, list]]
ClientFactory = Callable[[AppConfig, Any], LLMClient]

BUILDERS: dict[str, Callable] = {
    "stage1": stage1.build,
    "stage2": stage2.build,
    "stage3": stage3.build,
    "stage4": stage4.build,
    "stage5b": stage5b.build,
}


def _curriculum_condition_metadata(
    config: AppConfig,
    exam_id: str,
    *,
    require_stage3_inputs: bool,
) -> tuple[Stage3Profile | None, dict[str, Any] | None]:
    configured = (
        config.curriculum_profile is not None
        or config.curriculum_manifest_path is not None
    )
    if not configured and not require_stage3_inputs:
        return None, None

    profile = load_stage3_profile(
        config.curriculum_profile,
        config.curriculum_manifest_path,
    )
    if require_stage3_inputs:
        metadata = stage3.preflight(
            str(config.database_path),
            exam_id,
            profile,
        )
    else:
        try:
            scope = db.get_material(
                config.database_path, exam_id, "scope", required=False
            )
        except (KeyError, RuntimeError, ValueError) as exc:
            raise StageInputError(str(exc)) from exc
        metadata = profile.condition_metadata(
            scope.sha256 if scope is not None else None
        )
    return profile, {"curriculum": metadata}


def _validate_stage3_condition(
    config: AppConfig,
    pipeline_run_id: str,
    expected_metadata: dict[str, Any],
) -> None:
    try:
        run = db.pipeline_run(config.database_path, pipeline_run_id)
        condition = db.get_condition(config.database_path, run["condition_id"])
        spec = json.loads(condition["spec_json"])
    except (KeyError, json.JSONDecodeError) as exc:
        raise StageInputError(
            f"unable to validate Pipeline Run curriculum metadata: {exc}"
        ) from exc
    if not isinstance(spec, dict) or spec.get("curriculum") != expected_metadata:
        raise StageInputError(
            "Pipeline Run Condition does not match the configured D8, curriculum "
            "profile, and SCOPE; start a new Pipeline Run after registering inputs"
        )


MAX_PROVIDER_ATTEMPTS = 3
MAX_STAGE5_ALIGNMENT_ATTEMPTS = 3
MAX_OUTPUT_QUALITY_ATTEMPTS = 2
_RETRYABLE_NETWORK_ERRNOS = {
    errno.EAGAIN,
    errno.ECONNABORTED,
    errno.ECONNREFUSED,
    errno.ECONNRESET,
    errno.EHOSTUNREACH,
    errno.ENETUNREACH,
    errno.EPIPE,
    errno.ETIMEDOUT,
}


def _exception_causes(error: BaseException) -> list[BaseException]:
    pending = [error.__cause__, error.__context__]
    seen: set[int] = set()
    causes: list[BaseException] = []
    while pending:
        cause = pending.pop()
        if cause is None or id(cause) in seen:
            continue
        seen.add(id(cause))
        causes.append(cause)
        reason = getattr(cause, "reason", None)
        if isinstance(reason, BaseException):
            pending.append(reason)
        pending.extend((cause.__cause__, cause.__context__))
    return causes


def _is_retryable_provider_error(error: ProviderError) -> bool:
    for cause in _exception_causes(error):
        if isinstance(cause, HTTPError):
            if cause.code in {408, 429} or 500 <= cause.code < 600:
                return True
            continue
        if isinstance(cause, (TimeoutError, ConnectionError)):
            return True
        if isinstance(cause, socket.gaierror) and cause.errno == socket.EAI_AGAIN:
            return True
        if isinstance(cause, OSError) and cause.errno in _RETRYABLE_NETWORK_ERRNOS:
            return True
    return False


def _retry_after_seconds(error: ProviderError) -> float | None:
    for cause in _exception_causes(error):
        if not isinstance(cause, HTTPError) or cause.headers is None:
            continue
        value = cause.headers.get("Retry-After")
        if value is None:
            continue
        value = value.strip()
        try:
            delay = float(value)
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
            except (IndexError, OverflowError, TypeError, ValueError):
                return None
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
        if not math.isfinite(delay):
            return None
        return max(0.0, delay)
    return None


def _retry_delay_seconds(error: ProviderError, attempt: int) -> float:
    retry_after = _retry_after_seconds(error)
    if retry_after is not None:
        return retry_after
    return float(2 ** (attempt - 1))


def _stage5_alignment_error(
    stage: str,
    output: Any,
    expected_numbers: list[int],
) -> str | None:
    if stage not in {"stage5a", "stage5b", "5q", "5qa", "5qb", "5a", "5b"} or not isinstance(output, dict):
        return None
    subquestions = output.get("subquestions")
    if not isinstance(subquestions, list) or not all(
        isinstance(item, dict) for item in subquestions
    ):
        return None
    actual_numbers = [item.get("subquestion_number") for item in subquestions]
    if len(actual_numbers) == len(expected_numbers) and all(
        type(actual) is int and actual == expected
        for actual, expected in zip(actual_numbers, expected_numbers, strict=True)
    ):
        return None
    return (
        f"{stage} expected subquestion numbers {expected_numbers} exactly once; "
        f"received {actual_numbers}"
    )


def _wait_for_retry(delay_seconds: float) -> None:
    time.sleep(delay_seconds)


def normalize_stage(stage: str) -> str:
    aliases = {
        "1": "stage1",
        "2": "stage2",
        "3": "stage3",
        "4": "stage4",
        "5a": "stage5a",
        "5b": "stage5b",
        "5q": "5q",
        "5qa": "5qa",
        "5qb": "5qb",
        "6": "stage6",
    }
    normalized = aliases.get(stage.lower(), stage.lower())
    if normalized not in {*BUILDERS, "stage5a", "stage6", "5q", "5qa", "5qb"}:
        raise ValueError(f"unknown stage: {stage}")
    return normalized


def _cost_reservation(
    request_json: str, settings: Any, config: AppConfig
) -> float:
    if config.max_cloud_calls <= 0 or config.max_cloud_cost_usd <= 0:
        raise BudgetError("Cloud budget is disabled; set positive call and cost limits")
    if (
        settings.input_price_per_million is None
        or settings.output_price_per_million is None
    ):
        raise BudgetError("Cloud model input/output prices must be configured")
    input_token_upper_bound = _input_token_upper_bound(request_json)
    if input_token_upper_bound > settings.max_input_tokens:
        raise BudgetError(
            "conservative input token bound exceeds the configured model limit"
        )
    reserved = (
        input_token_upper_bound * settings.input_price_per_million
        + settings.max_output_tokens * settings.output_price_per_million
    ) / 1_000_000
    return reserved


def _input_token_upper_bound(
    request_json: str, *, stage: str | None = None
) -> int:
    request = json.loads(request_json)
    applied_settings = request.get("applied_settings")
    body = request.get("body")
    messages = body.get("messages") if isinstance(body, dict) else None
    if (
        stage == "stage3"
        and isinstance(applied_settings, dict)
        and applied_settings.get("provider") == "ollama"
        and applied_settings.get("model") == "qwen3.8:27b"
        and isinstance(messages, list)
        and messages
        and all(
            isinstance(message, dict)
            and isinstance(message.get("content"), str)
            for message in messages
        )
    ):
        prompt_bytes = sum(
            len(message["content"].encode("utf-8")) for message in messages
        )
        # Calibrated against stored Qwen Stage 3 input_tokens; the margin
        # covers chat-template tokens. Unknown request shapes stay byte-bounded.
        return (3 * prompt_bytes + 3) // 4 + 1024
    return len(request_json.encode("utf-8")) + 1024


def _actual_cost(
    result: LLMResult, settings: Any
) -> float | None:
    if settings.provider != "openai":
        return 0.0
    if result.input_tokens is None or result.output_tokens is None:
        return None
    if (
        settings.input_price_per_million is None
        or settings.output_price_per_million is None
    ):
        return None
    return (
        result.input_tokens * settings.input_price_per_million
        + result.output_tokens * settings.output_price_per_million
    ) / 1_000_000


def _output_attempt_limit(stage: str) -> int:
    if stage in {"stage5a", "stage5b", "5q", "5qa", "5qb", "5a", "5b"}:
        return MAX_STAGE5_ALIGNMENT_ATTEMPTS
    if stage in {"stage2", "stage3", "stage4"}:
        return MAX_OUTPUT_QUALITY_ATTEMPTS
    return 1


def _validation_event_rows(
    issues: list[OutputIssue],
    *,
    stage_run_id: str,
    llm_call_id: str,
    stage: str,
    variant: str | None,
    output_attempt: int,
    raw_hash: str,
    accepted: bool = False,
) -> list[dict[str, Any]]:
    recorded = list(issues)
    if not recorded and accepted:
        recorded.append(
            OutputIssue(
                level=None,
                status="accepted",
                code="output_accepted",
                message="Structured Output passed output validation.",
            )
        )
    if accepted and any(issue.status == "warning" for issue in recorded):
        recorded.append(
            OutputIssue(
                level=None,
                status="accepted",
                code="output_accepted_with_warning",
                message="Structured Output was accepted with Level 3 warning(s).",
            )
        )
    return [
        {
            "stage_run_id": stage_run_id,
            "llm_call_id": llm_call_id,
            "stage": stage,
            "variant": variant,
            "output_attempt": output_attempt,
            "raw_output_sha256": raw_hash,
            "rules_version": RULES_VERSION,
            "level": issue.level,
            "status": issue.status,
            "code": issue.code,
            "message": issue.message,
            "json_pointer": issue.json_pointer,
            "location_kind": issue.location_kind,
            "raw_offset_chars": issue.raw_offset_chars,
            "raw_offset_bytes": issue.raw_offset_bytes,
            "raw_escape": issue.raw_escape,
            "decoded_offset": issue.decoded_offset,
            "codepoint": issue.codepoint,
            "candidate_command": issue.candidate_command,
            "details": {},
        }
        for issue in recorded
    ]


def _validation_summary(issues: list[OutputIssue]) -> str:
    return "; ".join(
        f"{issue.code} at {issue.json_pointer or '<root>'}"
        + (
            f" offset {issue.decoded_offset}"
            if issue.decoded_offset is not None
            else ""
        )
        for issue in issues
    )


def _quality_rejections(issues: list[OutputIssue]) -> list[OutputIssue]:
    return [
        issue
        for issue in issues
        if issue.level in {1, 2} or issue.status == "rejected"
    ]


def _stage2_dependency_error(
    config: AppConfig,
    exam_id: str,
    stage: str,
    variant: str | None,
    pipeline_run_id: str | None = None,
) -> str | None:
    requires_answer = stage in {"stage5b", "5qb", "5b"} or (
        stage == "stage5a" and variant == "M1"
    )
    if stage != "stage3" and not requires_answer:
        return None
    if config.pipeline_mode == "direct":
        return None

    stage2_runs = [
        item
        for item in db.stage_runs(config.database_path, exam_id, pipeline_run_id)
        if item["stage"] == "stage2"
    ]
    latest = stage2_runs[-1] if stage2_runs else None
    if latest is None:
        if requires_answer:
            return f"Stage 2 must complete with an independent answer before {stage}"
        return None
    if latest["status"] != "completed":
        if stage == "stage3":
            rejected_quality_event = any(
                event["level"] in {1, 2} and event["status"] == "rejected"
                for event in db.output_validation_events(
                    config.database_path, latest["id"]
                )
            )
            if not rejected_quality_event:
                return None
        return (
            f"latest Stage 2 run is {latest['status']}; {stage} cannot consume "
            "an unvalidated independent answer"
        )

    output = latest["output"]
    answer_present = isinstance(output, dict) and output.get("answer_present") is True
    if not answer_present:
        if requires_answer:
            return f"latest Stage 2 run did not produce an independent answer for {stage}"
        return None

    question = db.get_material(config.database_path, exam_id, "question")
    assert question is not None
    try:
        db.get_current_independent_answer(
            config.database_path, exam_id, question.id, pipeline_run_id
        )
    except KeyError:
        return (
            f"latest Stage 2 run has no validated independent answer for {stage}"
        )
    return None


def start_pipeline_run(
    config: AppConfig,
    exam_id: str,
    repetition: int | None = None,
    selected_stages: list[str] | None = None,
) -> str:
    """Create an immutable execution condition and one Pipeline Run."""
    db.initialize(config.database_path, config.pipeline_mode)
    selected = selected_stages or []
    _, condition_metadata = _curriculum_condition_metadata(
        config,
        exam_id,
        require_stage3_inputs="stage3" in selected,
    )
    stage_settings = {
        name: asdict(settings) for name, settings in sorted(config.stages.items())
    }
    material_ids = db.latest_material_ids(config.database_path, exam_id)
    # Generated independent answers belong to each Pipeline Run, not its condition.
    material_ids.pop("independent_answer", None)
    spec = {
        "materials": material_ids,
        "mode": config.pipeline_mode,
        "stages": selected,
        "stage_settings": stage_settings,
    }
    if condition_metadata is not None:
        spec.update(condition_metadata)
    condition_id = db.create_condition(config.database_path, exam_id, spec)
    return db.create_pipeline_run(
        config.database_path, condition_id, repetition=repetition
    )


def run_pipeline(
    config: AppConfig,
    exam_id: str,
    repetition: int | None = None,
    client_factory: ClientFactory = create_client,
) -> dict[str, Any]:
    """Run a versioned Pipeline Run and retain partial B-dependent states."""
    selected_stages = ["stage1", "stage3", "stage4", "5Q", "5QA", "5A", "stage6"]
    if config.pipeline_mode == "standard":
        selected_stages.insert(1, "stage2")
        selected_stages[-1:-1] = ["5QB", "5B"]
    pipeline_run_id = start_pipeline_run(
        config, exam_id, repetition=repetition, selected_stages=selected_stages
    )
    outputs: dict[str, Any] = {}
    stages = [stage for stage in selected_stages if stage != "stage6"]
    try:
        for stage in stages:
            try:
                result = run_stage(
                    config,
                    exam_id,
                    stage,
                    client_factory=client_factory,
                    pipeline_run_id=pipeline_run_id,
                )
            except (
                BudgetError,
                KeyError,
                ProviderError,
                StageInputError,
                StageOutputError,
            ):
                continue
            outputs[stage] = result["output"]
        report_result = run_stage(
            config,
            exam_id,
            "stage6",
            client_factory=client_factory,
            pipeline_run_id=pipeline_run_id,
        )
        outputs["stage6"] = report_result["output"]
        db.finish_pipeline_run(config.database_path, pipeline_run_id, "completed")
    except Exception as exc:
        db.finish_pipeline_run(
            config.database_path, pipeline_run_id, "failed", error=str(exc)
        )
        raise
    return {
        "exam_id": exam_id,
        "pipeline_run_id": pipeline_run_id,
        "outputs": outputs,
        "report": outputs.get("stage6"),
    }


def run_stage(
    config: AppConfig,
    exam_id: str,
    stage: str,
    variant: str | None = None,
    client_factory: ClientFactory = create_client,
    pipeline_run_id: str | None = None,
    *,
    _stage3_subcall_role: stage3.Stage3CallRole | None = None,
    _stage3_parent_run_id: str | None = None,
) -> dict[str, Any]:
    stage_name = (
        stage.lower()
        if stage in {"5A", "5B"}
        else normalize_stage(stage)
    )
    if _stage3_subcall_role not in {None, "scope", "d8"}:
        raise ValueError(f"unsupported Stage 3 subcall role: {_stage3_subcall_role}")
    if _stage3_subcall_role is not None and stage_name != "stage3":
        raise ValueError("Stage 3 subcall roles are only valid for stage3")
    if (_stage3_subcall_role is None) != (_stage3_parent_run_id is None):
        raise ValueError("Stage 3 subcalls require a role and parent Stage Run ID")
    db.initialize(config.database_path, config.pipeline_mode)
    if stage_name == "stage6":
        stage3_profile, condition_metadata = None, None
    else:
        stage3_profile, condition_metadata = _curriculum_condition_metadata(
            config,
            exam_id,
            require_stage3_inputs=stage_name == "stage3",
        )
    if pipeline_run_id is None:
        pipeline_run_id = db.ensure_legacy_pipeline_run(
            config.database_path,
            exam_id,
            config.pipeline_mode,
            condition_metadata=condition_metadata,
        )
    if stage_name == "stage3":
        if stage3_profile is None or condition_metadata is None:
            raise StageInputError("Stage 3 requires a configured curriculum profile")
        _validate_stage3_condition(
            config,
            pipeline_run_id,
            condition_metadata["curriculum"],
        )
    if config.pipeline_mode == "direct" and (
        stage_name in {"stage2", "stage5b", "5qb", "5b"}
        or (stage_name == "stage5a" and variant == "M1")
    ):
        raise StageInputError(f"{stage_name} is unavailable in direct mode")
    if stage_name == "stage3" and _stage3_subcall_role is None:
        if variant is not None:
            run_id = db.create_stage_run(
                config.database_path,
                exam_id,
                stage_name,
                None,
                [],
                pipeline_run_id,
            )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error="stage3 does not accept a variant",
                duration_ms=0,
            )
            raise StageInputError("stage3 does not accept a variant")
        if stage3_profile is None:
            raise StageInputError("Stage 3 requires a configured curriculum profile")
        return _run_stage3_split(
            config,
            exam_id,
            stage3_profile,
            pipeline_run_id,
            client_factory,
        )
    if stage_name == "stage6":
        if variant is not None:
            raise StageInputError("stage6 does not accept a variant")
        run_id = db.create_stage_run(
            config.database_path, exam_id, stage_name, None, [], pipeline_run_id
        )
        report = build_report(
            str(config.database_path),
            exam_id,
            mode=config.pipeline_mode,
            pipeline_run_id=pipeline_run_id,
        )
        report["mode"] = config.pipeline_mode
        db.finish_stage_run(
            config.database_path, run_id, "completed", output=report
        )
        return {"stage_run_id": run_id, "output": report}

    actual_variant = _stage3_parent_run_id
    if actual_variant is None and stage_name == "stage5a":
        actual_variant = variant or "M0"
    record_stage_name = (
        f"stage3_{_stage3_subcall_role}"
        if _stage3_subcall_role is not None
        else stage_name
    )
    run_id = db.create_stage_run(
        config.database_path,
        exam_id,
        record_stage_name,
        actual_variant,
        [],
        pipeline_run_id,
    )
    started = time.perf_counter()
    dependency_error = _stage2_dependency_error(
        config, exam_id, stage_name, actual_variant, pipeline_run_id
    )
    if dependency_error is not None:
        db.finish_stage_run(
            config.database_path,
            run_id,
            "blocked",
            error=dependency_error,
            duration_ms=0,
        )
        raise StageInputError(dependency_error)
    if stage_name in {"5q", "5qa", "5qb", "5a", "5b"}:
        stage_settings_name = stage_name
        if stage_name not in config.stages:
            stage_settings_name = "stage5b" if stage_name == "5b" else "stage5a"
        try:
            system, user, schema, materials = stage5.build(
                str(config.database_path), exam_id, stage_name, pipeline_run_id
            )
        except StageInputError as exc:
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=str(exc),
                duration_ms=0,
            )
            raise
    elif stage_name == "stage5a":
        builder = stage5a.build
        stage_settings_name = "stage5a"
        try:
            system, user, schema, materials = builder(
                str(config.database_path),
                exam_id,
                actual_variant,
                pipeline_run_id,
            )
        except StageInputError as exc:
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=str(exc),
                duration_ms=0,
            )
            raise
    else:
        if variant is not None:
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=f"{stage_name} does not accept a variant",
                duration_ms=0,
            )
            raise StageInputError(f"{stage_name} does not accept a variant")
        stage_settings_name = stage_name
        try:
            if stage_name == "stage3":
                if stage3_profile is None:
                    raise StageInputError(
                        "Stage 3 requires a configured curriculum profile"
                    )
                system, user, schema, materials = stage3.build(
                    str(config.database_path),
                    exam_id,
                    stage3_profile,
                    config.pipeline_mode,
                    pipeline_run_id,
                    call_role=_stage3_subcall_role or "scope",
                )
            elif stage_name == "stage5b":
                system, user, schema, materials = BUILDERS[stage_name](
                    str(config.database_path), exam_id, pipeline_run_id
                )
            else:
                system, user, schema, materials = BUILDERS[stage_name](
                    str(config.database_path), exam_id
                )
        except StageInputError as exc:
            if stage_name == "stage2":
                available_material_ids = db.latest_material_ids(
                    config.database_path, exam_id
                )
                db.set_stage_inputs(
                    config.database_path,
                    run_id,
                    [
                        available_material_ids[role]
                        for role in ("question", "scope")
                        if role in available_material_ids
                    ],
                )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=str(exc),
                duration_ms=0,
            )
            raise
    db.set_stage_inputs(
        config.database_path, run_id, [material.id for material in materials]
    )
    try:
        db.link_stage_run_warnings(
            config.database_path,
            run_id,
            [material.id for material in materials],
        )
    except AuditPersistenceError as exc:
        error = "failed to persist validation-warning input links"
        db.finish_stage_run(
            config.database_path,
            run_id,
            "failed",
            error=error,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )
        raise StageOutputError(error) from exc
    expected_question_count: int | None = None
    if stage_name in {"stage5a", "stage5b", "5q", "5qa", "5qb", "5a", "5b"}:
        question = materials[0]
        stage1_runs = [
            item
            for item in db.stage_runs(
                config.database_path, exam_id, pipeline_run_id
            )
            if item["stage"] == "stage1"
        ]
        latest_stage1 = stage1_runs[-1] if stage1_runs else None
        try:
            if (
                latest_stage1 is None
                or latest_stage1["status"] != "completed"
                or latest_stage1["input_material_ids"] != [question.id]
            ):
                raise StageInputError(
                    "Stage 1 must be completed for the current question before "
                    f"{stage_name}"
                )
            stage1_output = latest_stage1["output"]
            count = (
                stage1_output.get("question_count")
                if isinstance(stage1_output, dict)
                else None
            )
            if type(count) is not int:
                raise StageInputError(
                    "Stage 1 result for the current question has no valid question_count"
                )
            expected_question_count = count
            if stage_name in {
                "stage5a",
                "stage5b",
                "5q",
                "5qa",
                "5qb",
                "5a",
                "5b",
            }:
                system += (
                    f"\nThe completed Stage 1 result counted {count} subquestions. "
                    f"Return exactly {count} subquestion judgments, numbered 1 through {count}."
                )
        except StageInputError as exc:
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=str(exc),
                duration_ms=0,
            )
            raise
    system = build_system_prompt(stage_name, system)
    settings = config.stages[stage_settings_name]
    request = LLMRequest(
        stage=stage_name,
        model=settings.model,
        system=system,
        user=user,
        schema=schema,
        structured_output=settings.structured_output,
        reasoning=settings.reasoning,
        max_input_tokens=settings.max_input_tokens,
        max_output_tokens=settings.max_output_tokens,
        temperature=settings.temperature,
    )
    try:
        client = client_factory(config, settings)
    except ValueError as exc:
        db.finish_stage_run(
            config.database_path,
            run_id,
            "blocked",
            error=str(exc),
            duration_ms=0,
        )
        raise

    if settings.provider == "openai":
        try:
            exam = db.get_exam(config.database_path, exam_id)
            if not exam["cloud_allowed"]:
                raise BudgetError(
                    "Cloud use is not explicitly permitted for this exam"
                )
        except (BudgetError, KeyError) as exc:
            db.finish_stage_run(
                config.database_path,
                run_id,
                "blocked",
                error=str(exc),
                duration_ms=0,
            )
            raise
    try:
        client.validate_credentials()
    except ValueError as exc:
        db.finish_stage_run(
            config.database_path,
            run_id,
            "blocked",
            error=str(exc),
            duration_ms=0,
        )
        raise

    expected_subquestion_numbers = (
        list(range(1, expected_question_count + 1))
        if expected_question_count is not None
        else []
    )
    max_output_attempts = _output_attempt_limit(stage_name)
    previous_alignment_error: str | None = None
    previous_quality_error: str | None = None

    for output_attempt in range(1, max_output_attempts + 1):
        current_request = request
        retry_instructions: list[str] = []
        if previous_alignment_error is not None:
            retry_instructions.append(
                "Previous Stage 5 output failed subquestion alignment. "
                + f"Expected subquestion numbers: {expected_subquestion_numbers}. "
                + f"Previous mismatch: {previous_alignment_error}. "
                + "Regenerate the complete output with each expected number "
                "appearing exactly once."
            )
        if previous_quality_error is not None:
            if stage_name == "stage3":
                if _stage3_subcall_role == "d8":
                    retry_instructions.append(
                        "The previous Stage 3 D8 classification JSON failed its "
                        "profile output contract: "
                        f"{previous_quality_error}. Correct the classification "
                        "fields only: use an object for each supplied answer, null "
                        "only for an answer that was not supplied, set abstain "
                        "true exactly when subject_unit_labels is empty, and set "
                        "it false when labels are present. Do not return a SCOPE "
                        "verdict or findings."
                    )
                elif _stage3_subcall_role == "scope":
                    retry_instructions.append(
                        "The previous Stage 3 SCOPE JSON failed its output "
                        f"contract: {previous_quality_error}. Correct only the "
                        "question/target-answer findings and question verdict. "
                        "The verdict describes Q only; an out-of-scope method in A "
                        "must remain a target_answer finding and must not change "
                        "Q's verdict. Do not add mathematical-correctness findings."
                    )
                else:
                    retry_instructions.append(
                        "The previous Stage 3 JSON failed its profile output "
                        f"contract: {previous_quality_error}. Correct the "
                        "structured fields for all supplied answers while "
                        "preserving the scope assessment."
                    )
            else:
                retry_instructions.append(
                    "Previous structured output failed an output-integrity check: "
                    f"{previous_quality_error}. Regenerate the complete JSON output "
                    "from the same inputs. Do not copy the previous output or change "
                    "a mathematical conclusion to repair its formatting."
                )
        if retry_instructions:
            current_request = replace(
                request,
                system=(
                    request.system
                    + "\n\n"
                    + "\n\n".join(retry_instructions)
                ),
            )
        request_json = client.request_json(current_request)
        try:
            if (
                _input_token_upper_bound(request_json, stage=stage)
                > settings.max_input_tokens
            ):
                raise BudgetError(
                    "conservative input token bound exceeds the configured model limit"
                )
            reserved_cost = (
                _cost_reservation(request_json, settings, config)
                if settings.provider == "openai"
                else None
            )
        except BudgetError as exc:
            db.finish_stage_run(
                config.database_path,
                run_id,
                "blocked",
                error=str(exc),
                duration_ms=0,
            )
            raise

        result: LLMResult | None = None
        for provider_attempt in range(1, MAX_PROVIDER_ATTEMPTS + 1):
            try:
                call_id = db.reserve_llm_call(
                    config.database_path,
                    run_id,
                    settings.provider,
                    settings.model,
                    settings.reasoning,
                    request_json,
                    reserved_cost,
                    config.max_cloud_calls,
                    config.max_cloud_cost_usd,
                )
            except RuntimeError as exc:
                db.finish_stage_run(
                    config.database_path,
                    run_id,
                    "blocked",
                    error=str(exc),
                    duration_ms=round((time.perf_counter() - started) * 1000),
                )
                raise BudgetError(str(exc)) from exc

            attempt_started = time.perf_counter()

            def save_response_body(
                body: bytes, status: int | None, received_at: str
            ) -> None:
                db.save_provider_response_body(
                    config.database_path,
                    call_id,
                    output_attempt,
                    provider_attempt,
                    settings.provider,
                    status,
                    received_at,
                    body,
                )

            attempt_request = replace(
                current_request,
                response_body_sink=save_response_body,
            )
            try:
                result = client.complete(attempt_request, request_json)
            except ProviderResponseStorageError as exc:
                attempt_duration_ms = round(
                    (time.perf_counter() - attempt_started) * 1000
                )
                storage_failure_status = (
                    "usage_unknown" if settings.provider == "openai" else "failed"
                )
                db.finish_llm_call(
                    config.database_path,
                    call_id,
                    storage_failure_status,
                    None,
                    None,
                    None,
                    None,
                    attempt_duration_ms,
                    f"raw provider response storage failed: {exc}",
                )
                message = "raw provider response could not be stored; output rejected"
                db.finish_stage_run(
                    config.database_path,
                    run_id,
                    "failed",
                    error=message,
                    duration_ms=round((time.perf_counter() - started) * 1000),
                )
                raise StageOutputError(message) from exc
            except ProviderError as exc:
                attempt_duration_ms = round(
                    (time.perf_counter() - attempt_started) * 1000
                )
                if exc.response_body is not None:
                    try:
                        if exc.response_received_at is None:
                            raise ProviderResponseStorageError(
                                "provider error included raw body without receive time"
                            )
                        db.save_provider_response_body(
                            config.database_path,
                            call_id,
                            output_attempt,
                            provider_attempt,
                            settings.provider,
                            exc.http_status,
                            exc.response_received_at,
                            exc.response_body,
                        )
                    except ProviderResponseStorageError as storage_exc:
                        storage_failure_status = (
                            "usage_unknown"
                            if settings.provider == "openai"
                            else "failed"
                        )
                        db.finish_llm_call(
                            config.database_path,
                            call_id,
                            storage_failure_status,
                            exc.response_json,
                            None,
                            None,
                            None,
                            attempt_duration_ms,
                            f"raw provider response storage failed: {storage_exc}",
                        )
                        message = (
                            "raw provider response could not be stored; "
                            "output rejected"
                        )
                        db.finish_stage_run(
                            config.database_path,
                            run_id,
                            "failed",
                            error=message,
                            duration_ms=round(
                                (time.perf_counter() - started) * 1000
                            ),
                        )
                        raise StageOutputError(message) from storage_exc
                retrying = (
                    provider_attempt < MAX_PROVIDER_ATTEMPTS
                    and _is_retryable_provider_error(exc)
                )
                retry_delay = (
                    _retry_delay_seconds(exc, provider_attempt) if retrying else None
                )
                call_error = str(exc)
                if retry_delay is not None:
                    call_error += f"; retry scheduled after {retry_delay:g}s"
                db.finish_llm_call(
                    config.database_path,
                    call_id,
                    "failed",
                    exc.response_json,
                    None,
                    None,
                    None,
                    attempt_duration_ms,
                    call_error,
                )
                if retry_delay is not None:
                    _wait_for_retry(retry_delay)
                    continue

                duration_ms = round((time.perf_counter() - started) * 1000)
                db.finish_stage_run(
                    config.database_path,
                    run_id,
                    "failed",
                    error=str(exc),
                    duration_ms=duration_ms,
                )
                raise
            break

        if result is None:
            raise RuntimeError("LLM retry loop exited without a result")

        if result.response_body is None or result.response_received_at is None:
            missing_body_error = ProviderResponseStorageError(
                "provider did not return the received raw response body metadata"
            )
            storage_failure_status = (
                "usage_unknown" if settings.provider == "openai" else "failed"
            )
            db.finish_llm_call(
                config.database_path,
                call_id,
                storage_failure_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                None,
                result.duration_ms,
                str(missing_body_error),
            )
            message = "raw provider response is unavailable; output rejected"
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=message,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(message) from missing_body_error
        try:
            db.save_provider_response_body(
                config.database_path,
                call_id,
                output_attempt,
                provider_attempt,
                settings.provider,
                result.http_status,
                result.response_received_at,
                result.response_body,
            )
        except ProviderResponseStorageError as exc:
            actual_cost = _actual_cost(result, settings)
            storage_failure_status = (
                "failed"
                if actual_cost is not None or settings.provider != "openai"
                else "usage_unknown"
            )
            db.finish_llm_call(
                config.database_path,
                call_id,
                storage_failure_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                actual_cost,
                result.duration_ms,
                f"raw provider response storage failed: {exc}",
            )
            message = "raw provider response could not be stored; output rejected"
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=message,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(message) from exc

        actual_cost = _actual_cost(result, settings)
        call_status = (
            "usage_unknown"
            if settings.provider == "openai" and actual_cost is None
            else "completed"
        )
        raw_hash = raw_output_sha256(result.text)

        def persist_validation_events(
            issues: list[OutputIssue], accepted: bool = False
        ) -> None:
            records = _validation_event_rows(
                issues,
                stage_run_id=run_id,
                llm_call_id=call_id,
                stage=record_stage_name,
                variant=actual_variant,
                output_attempt=output_attempt,
                raw_hash=raw_hash,
                accepted=accepted,
            )
            try:
                db.add_output_validation_events(config.database_path, records)
            except AuditPersistenceError as exc:
                failure_status = (
                    "failed"
                    if actual_cost is not None or settings.provider != "openai"
                    else "usage_unknown"
                )
                db.finish_llm_call(
                    config.database_path,
                    call_id,
                    failure_status,
                    result.response_json,
                    result.input_tokens,
                    result.output_tokens,
                    actual_cost,
                    result.duration_ms,
                    f"output validation audit persistence failed: {exc}",
                )
                message = (
                    "output validation could not be audited; Stage output rejected"
                )
                db.finish_stage_run(
                    config.database_path,
                    run_id,
                    "failed",
                    error=message,
                    duration_ms=round((time.perf_counter() - started) * 1000),
                )
                raise StageOutputError(message) from exc

        if result.finish_reason in {"length", "max_output_tokens"}:
            message = (
                f"{settings.provider} reached its output token limit before completing "
                "the response"
            )
            persist_validation_events(
                [
                    OutputIssue(
                        level=None,
                        status="rejected",
                        code="output_token_limit",
                        message=message,
                    )
                ]
            )
            db.finish_llm_call(
                config.database_path,
                call_id,
                call_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                actual_cost,
                result.duration_ms,
                message,
            )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=message,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(message)

        raw_strings = scan_raw_json_strings(result.text)
        try:
            raw_output = json.loads(result.text)
        except json.JSONDecodeError as exc:
            parse_issue = OutputIssue(
                level=None,
                status="rejected",
                code="invalid_structured_output_json",
                message=f"{stage_name} returned invalid JSON output: {exc}",
                raw_offset_chars=exc.pos,
                raw_offset_bytes=len(result.text[: exc.pos].encode("utf-8")),
            )
            persist_validation_events([parse_issue])
            db.finish_llm_call(
                config.database_path,
                call_id,
                call_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                actual_cost,
                result.duration_ms,
                str(exc),
            )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=str(exc),
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(
                f"{stage_name} returned invalid JSON output: {exc}"
            ) from exc

        output_issues = inspect_decoded_output(
            stage_name, raw_strings, raw_output
        )
        unmapped_issue = next(
            (
                issue
                for issue in output_issues
                if issue.code == "raw_json_string_mapping_failed"
            ),
            None,
        )
        if unmapped_issue is not None:
            persist_validation_events([unmapped_issue])
            db.finish_llm_call(
                config.database_path,
                call_id,
                call_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                actual_cost,
                result.duration_ms,
                unmapped_issue.message,
            )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=unmapped_issue.message,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(unmapped_issue.message)

        quality_rejections = _quality_rejections(output_issues)
        if quality_rejections:
            persist_validation_events(output_issues)
            rejection_summary = _validation_summary(quality_rejections)
            rejected_call_status = (
                "failed" if actual_cost is not None else call_status
            )
            db.finish_llm_call(
                config.database_path,
                call_id,
                rejected_call_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                actual_cost,
                result.duration_ms,
                rejection_summary,
            )
            previous_quality_error = rejection_summary
            if output_attempt < max_output_attempts:
                continue
            message = (
                f"{rejection_summary}; failed after {output_attempt} output attempts"
            )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=message,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(message)

        alignment_error = _stage5_alignment_error(
            stage_name,
            raw_output,
            expected_subquestion_numbers,
        )
        if alignment_error is not None:
            alignment_issue = OutputIssue(
                level=None,
                status="rejected",
                code="subquestion_alignment",
                message=alignment_error,
            )
            persist_validation_events([*output_issues, alignment_issue])
            db.finish_llm_call(
                config.database_path,
                call_id,
                "failed" if actual_cost is not None else call_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                actual_cost,
                result.duration_ms,
                alignment_error,
            )
            previous_alignment_error = alignment_error
            if output_attempt < max_output_attempts:
                continue
            message = (
                f"{alignment_error}; failed after {output_attempt} output attempts"
            )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=message,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(message)

        try:
            available_answer_roles = {material.role for material in materials}
            if stage_name == "stage3" and _stage3_subcall_role == "d8":
                if (
                    not isinstance(raw_output, dict)
                    or set(raw_output) != {"curriculum_classification"}
                ):
                    raise StageOutputError(
                        "stage3 D8 call must return only curriculum_classification"
                    )
                if stage3_profile is None:
                    raise StageOutputError(
                        "Stage 3 D8 output cannot be validated without its profile"
                    )
                stage3_profile.validate_output(
                    raw_output,
                    available_answer_roles,
                )
                output = raw_output
            else:
                output = validate_output(
                    stage_name,
                    raw_output,
                    expected_question_count=expected_question_count,
                    additional_stage3_fields=(
                        stage3_profile.additional_output_fields
                        if stage_name == "stage3"
                        and _stage3_subcall_role is None
                        and stage3_profile is not None
                        else frozenset()
                    ),
                )
                if stage_name == "stage3" and _stage3_subcall_role == "scope":
                    if any(
                        finding["role"] == "independent_answer"
                        for finding in output["findings"]
                    ):
                        raise StageOutputError(
                            "stage3 SCOPE call cannot return an independent_answer finding"
                        )
                elif stage_name == "stage3" and _stage3_subcall_role is None:
                    if stage3_profile is None:
                        raise StageOutputError(
                            "Stage 3 output cannot be validated without its profile"
                        )
                    stage3_profile.validate_output(
                        output,
                        available_answer_roles,
                    )
        except StageOutputError as exc:
            contract_issue = OutputIssue(
                level=None,
                status="rejected",
                code="schema_contract",
                message=str(exc),
            )
            persist_validation_events([*output_issues, contract_issue])
            rejected_call_status = (
                "failed"
                if stage_name == "stage3" and actual_cost is not None
                else call_status
            )
            db.finish_llm_call(
                config.database_path,
                call_id,
                rejected_call_status,
                result.response_json,
                result.input_tokens,
                result.output_tokens,
                actual_cost,
                result.duration_ms,
                str(exc),
            )
            if stage_name == "stage3" and output_attempt < max_output_attempts:
                previous_quality_error = str(exc)
                continue
            error_message = str(exc)
            if stage_name == "stage3":
                error_message = (
                    f"{error_message}; failed after {output_attempt} output attempts"
                )
            db.finish_stage_run(
                config.database_path,
                run_id,
                "failed",
                error=error_message,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            raise StageOutputError(
                f"{stage_name} returned invalid JSON output: {error_message}"
            ) from exc

        persist_validation_events(output_issues, accepted=True)
        db.finish_llm_call(
            config.database_path,
            call_id,
            call_status,
            result.response_json,
            result.input_tokens,
            result.output_tokens,
            actual_cost,
            result.duration_ms,
        )
        db.finish_stage_run(
            config.database_path,
            run_id,
            "completed",
            output=output,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )
        if stage_name == "stage2" and output["answer_present"]:
            db.add_material(
                config.database_path,
                exam_id,
                "independent_answer",
                f"independent_answer_{run_id}.txt",
                "text/plain; charset=utf-8",
                output["answer_text"].encode("utf-8"),
                source_stage_run_id=run_id,
            )
        return {"stage_run_id": run_id, "output": output}

    raise RuntimeError("Stage output retry loop exited without a result")


def _run_stage3_split(
    config: AppConfig,
    exam_id: str,
    profile: Stage3Profile,
    pipeline_run_id: str,
    client_factory: ClientFactory,
) -> dict[str, Any]:
    parent_run_id = db.create_stage_run(
        config.database_path,
        exam_id,
        "stage3",
        None,
        [],
        pipeline_run_id,
    )
    started = time.perf_counter()
    parent_finalized = False
    partial_output: dict[str, Any] = {}
    try:
        subcall_roles = stage3.STAGE3_CALL_ROLES
        try:
            parent_materials = stage3.input_materials(
                str(config.database_path),
                exam_id,
                profile,
                config.pipeline_mode,
                pipeline_run_id,
            )
            db.set_stage_inputs(
                config.database_path,
                parent_run_id,
                [material.id for material in parent_materials],
            )
            db.link_stage_run_warnings(
                config.database_path,
                parent_run_id,
                [material.id for material in parent_materials],
            )
        except (AuditPersistenceError, StageInputError, StageOutputError) as exc:
            db.finish_stage_run(
                config.database_path,
                parent_run_id,
                "failed",
                error=str(exc),
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            parent_finalized = True
            raise

        subcall_outputs: dict[str, dict[str, Any]] = {}
        subcall_errors: dict[str, Exception] = {}
        for role in subcall_roles:
            try:
                result = run_stage(
                    config,
                    exam_id,
                    "stage3",
                    client_factory=client_factory,
                    pipeline_run_id=pipeline_run_id,
                    _stage3_subcall_role=role,
                    _stage3_parent_run_id=parent_run_id,
                )
            except (
                AuditPersistenceError,
                BudgetError,
                ProviderError,
                StageInputError,
                StageOutputError,
                ValueError,
            ) as exc:
                subcall_errors[role] = exc
            else:
                subcall_outputs[role] = result["output"]

        scope_output = subcall_outputs.get("scope")
        if scope_output is not None:
            partial_output["findings"] = scope_output["findings"]
            partial_output["verdict"] = scope_output["verdict"]
        d8_output = subcall_outputs.get("d8")
        if d8_output is not None:
            partial_output["curriculum_classification"] = d8_output[
                "curriculum_classification"
            ]

        if subcall_errors:
            error = "; ".join(
                f"{role} call failed: {exc}"
                for role, exc in subcall_errors.items()
            )
            db.finish_stage_run(
                config.database_path,
                parent_run_id,
                "failed",
                output=partial_output or None,
                error=error,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            parent_finalized = True
            raise next(iter(subcall_errors.values()))

        try:
            output = validate_output(
                "stage3",
                partial_output,
                additional_stage3_fields=profile.additional_output_fields,
            )
            profile.validate_output(
                output,
                {material.role for material in parent_materials},
            )
        except StageOutputError as exc:
            db.finish_stage_run(
                config.database_path,
                parent_run_id,
                "failed",
                output=partial_output or None,
                error=str(exc),
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
            parent_finalized = True
            raise

        db.finish_stage_run(
            config.database_path,
            parent_run_id,
            "completed",
            output=output,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )
        parent_finalized = True
        return {"stage_run_id": parent_run_id, "output": output}
    finally:
        if not parent_finalized:
            db.finish_stage_run(
                config.database_path,
                parent_run_id,
                "failed",
                output=partial_output or None,
                error="Stage 3 split-call orchestration ended before completion",
                duration_ms=round((time.perf_counter() - started) * 1000),
            )


def compare_m0_m1(
    config: AppConfig,
    exam_id: str,
    client_factory: ClientFactory = create_client,
) -> dict[str, Any]:
    if config.pipeline_mode == "direct":
        raise StageInputError("compare-m0-m1 is unavailable in direct mode")
    existing_run_ids = {
        run["id"] for run in db.stage_runs(config.database_path, exam_id)
    }
    baseline: dict[str, Any] | None = None
    with_context: dict[str, Any] | None = None
    try:
        baseline = run_stage(config, exam_id, "stage5a", "M0", client_factory)
        with_context = run_stage(config, exam_id, "stage5a", "M1", client_factory)
        return {"M0": baseline["output"], "M1": with_context["output"]}
    finally:
        new_runs = [
            run
            for run in db.stage_runs(config.database_path, exam_id)
            if run["id"] not in existing_run_ids and run["stage"] == "stage5a"
        ]
        m0_run_id = (
            baseline["stage_run_id"]
            if baseline is not None
            else next(
                (run["id"] for run in reversed(new_runs) if run["variant"] == "M0"),
                None,
            )
        )
        m1_run_id = (
            with_context["stage_run_id"]
            if with_context is not None
            else next(
                (run["id"] for run in reversed(new_runs) if run["variant"] == "M1"),
                None,
            )
        )
        run_by_id = {run["id"]: run for run in new_runs}
        completed_pair = (
            m0_run_id is not None
            and m1_run_id is not None
            and run_by_id[m0_run_id]["status"] == "completed"
            and run_by_id[m1_run_id]["status"] == "completed"
        )
        warning_event_ids: set[str] = set()
        for comparison_run_id in (m0_run_id, m1_run_id):
            if comparison_run_id is not None:
                warning_event_ids.update(
                    db.stage_run_warning_event_ids(
                        config.database_path, comparison_run_id
                    )
                )
        pair_status = (
            "eligible_with_warning"
            if completed_pair and warning_event_ids
            else "eligible"
            if completed_pair
            else "incomplete"
        )
        if m0_run_id is not None or m1_run_id is not None:
            db.add_m0_m1_comparison_event(
                config.database_path,
                exam_id,
                m0_run_id,
                m1_run_id,
                pair_status,
                sorted(warning_event_ids),
            )
