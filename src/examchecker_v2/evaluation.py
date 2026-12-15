from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from examchecker_v2 import db
from examchecker_v2.config import GPT6_LUNA_REASONING_LEVELS, OPENAI_REASONING_LEVELS
from examchecker_v2.models import (
    AppConfig,
    BudgetError,
    ProviderError,
    StageInputError,
    StageOutputError,
)
from examchecker_v2.pipeline import (
    ClientFactory,
    create_client,
    run_stage,
    start_pipeline_run,
)

FIXED_DATASET_ROOT = Path(__file__).resolve().parents[2] / "data" / "fixed"

CURRICULUM_REFERENCE = """\
参照資料: 文部科学省「高等学校学習指導要領解説 数学編 理数編」。
公式の科目・主な単元:
数学I: 数と式、図形と計量、二次関数、データの分析。
数学II: いろいろな式、図形と方程式、指数関数・対数関数、三角関数、微分・積分の考え。
数学III: 極限、微分法、積分法。
数学A: 図形の性質、場合の数と確率、数学と人間の活動。
数学B: 数列、統計的な推測、数学と社会生活。
数学C: ベクトル、平面上の曲線と複素数平面、数学的な表現の工夫。
"""

OLLAMA_SAMPLE_MODELS = {
    "qwen3.8:27b",
    "qwen3:30b",
    "qwen3-vl:30b-a3b-instruct",
    "qwen3-vl:8b",
}
STAGE_ERRORS = (
    BudgetError,
    ProviderError,
    StageInputError,
    StageOutputError,
    KeyError,
    ValueError,
    RuntimeError,
)


@dataclass(frozen=True)
class EvaluationCase:
    code: str
    exam: str
    problem: int


CASES = tuple(
    EvaluationCase(
        code=f"R7Z-{problem:02d}",
        exam="R7Z",
        problem=problem,
    )
    for problem in range(1, 10)
) + tuple(
    EvaluationCase(
        code=f"R7K-{problem:02d}",
        exam="R7K",
        problem=problem,
    )
    for problem in range(1, 4)
) + tuple(
    EvaluationCase(
        code=f"R8Z-{problem:02d}",
        exam="R8Z",
        problem=problem,
    )
    for problem in range(1, 10)
) + tuple(
    EvaluationCase(
        code=f"R8K-{problem:02d}",
        exam="R8K",
        problem=problem,
    )
    for problem in range(1, 4)
)

CASES_BY_CODE = {case.code: case for case in CASES}


def _scope(case: EvaluationCase) -> str:
    manifest_path = FIXED_DATASET_ROOT / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"unable to load fixed dataset manifest: {manifest_path}"
        ) from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"invalid fixed dataset manifest: {manifest_path}")

    review_status = manifest.get("review_status")
    if (
        not isinstance(review_status, dict)
        or review_status.get("curriculum_scope") != "confirmed"
    ):
        raise ValueError("fixed dataset curriculum scope is not confirmed")

    problems = manifest.get("problems")
    if not isinstance(problems, list):
        raise ValueError(f"manifest problems must be a list: {manifest_path}")
    matches = [
        item
        for item in problems
        if isinstance(item, dict) and item.get("id") == case.code
    ]
    if len(matches) != 1:
        raise ValueError(
            f"expected one manifest entry for {case.code}, found {len(matches)}"
        )
    problem = matches[0]
    if problem.get("scope_status") != "confirmed":
        raise ValueError(f"curriculum scope is not confirmed for {case.code}")
    scope_group_id = problem.get("scope_group")
    if not isinstance(scope_group_id, str):
        raise ValueError(f"missing scope group for {case.code}")

    scope_groups = manifest.get("scope_groups")
    if not isinstance(scope_groups, dict):
        raise ValueError(f"manifest scope_groups must be an object: {manifest_path}")
    scope_group = scope_groups.get(scope_group_id)
    if not isinstance(scope_group, dict):
        raise ValueError(
            f"unknown scope group {scope_group_id!r} for {case.code}"
        )
    label = scope_group.get("label")
    if not isinstance(label, str):
        raise ValueError(f"missing label for scope group {scope_group_id!r}")

    included = scope_group.get("included_subject_areas")
    if not isinstance(included, dict) or not included:
        raise ValueError(
            f"missing included subject areas for scope group {scope_group_id!r}"
        )
    included_lines = []
    for subject, raw_areas in included.items():
        if not isinstance(subject, str) or not subject:
            raise ValueError(
                f"invalid subject in scope group {scope_group_id!r}"
            )
        areas = _scope_string_list(
            raw_areas, f"included_subject_areas.{subject}"
        )
        if not areas:
            raise ValueError(
                f"empty included areas for {subject} in scope group "
                f"{scope_group_id!r}"
            )
        included_lines.append(f"{subject}：{'、'.join(areas)}")

    excluded_subjects = _scope_string_list(
        scope_group.get("excluded_subjects"),
        f"scope_groups.{scope_group_id}.excluded_subjects",
    )
    raw_excluded_areas = scope_group.get("excluded_subject_areas")
    if not isinstance(raw_excluded_areas, dict):
        raise ValueError(
            f"excluded_subject_areas must be an object for scope group "
            f"{scope_group_id!r}"
        )
    excluded_area_lines = []
    for subject, raw_areas in raw_excluded_areas.items():
        if not isinstance(subject, str) or not subject:
            raise ValueError(
                f"invalid excluded subject in scope group {scope_group_id!r}"
            )
        areas = _scope_string_list(
            raw_areas, f"excluded_subject_areas.{subject}"
        )
        if not areas:
            raise ValueError(
                f"empty excluded areas for {subject} in scope group "
                f"{scope_group_id!r}"
            )
        excluded_area_lines.extend(
            f"{subject}「{area}」" for area in areas
        )

    clarifications = _scope_string_list(
        scope_group.get("clarifications"),
        f"scope_groups.{scope_group_id}.clarifications",
    )
    sources = _scope_string_list(
        manifest.get("scope_sources"), "scope_sources"
    )
    if not sources:
        raise ValueError("manifest scope_sources must not be empty")

    lines = [
        f"弘前大学一般選抜、範囲グループ{scope_group_id}（{label}）。",
        "出題範囲（科目・分野）:",
        *included_lines,
    ]
    if excluded_subjects:
        lines.append(f"対象外科目: {'、'.join(excluded_subjects)}")
    if excluded_area_lines:
        lines.append(f"対象外分野: {'、'.join(excluded_area_lines)}")
    if clarifications:
        lines.append(f"補足: {' '.join(clarifications)}")
    lines.append(f"根拠資料: {'、'.join(sources)}")
    return "\n".join(lines)


def _scope_string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not all(
        isinstance(item, str) for item in value
    ):
        raise ValueError(f"{label} must be a list of strings")
    return value


def configure_experiment(
    config: AppConfig,
    *,
    mode: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    reasoning: str | None = None,
    max_cloud_calls: int | None = None,
    max_cloud_cost_usd: float | None = None,
    input_price_per_million: float | None = None,
    output_price_per_million: float | None = None,
) -> AppConfig:
    if mode is not None and mode not in {"standard", "direct"}:
        raise ValueError("pipeline mode must be standard or direct")
    if provider is not None and provider not in {"ollama", "openai"}:
        raise ValueError("provider must be ollama or openai")
    if (input_price_per_million is None) != (output_price_per_million is None):
        raise ValueError("input and output prices must be specified together")
    if model is not None and not model.strip():
        raise ValueError("model must be non-empty")
    if reasoning is not None and not reasoning.strip():
        raise ValueError("reasoning must be non-empty or omitted")
    if max_cloud_calls is not None and max_cloud_calls < 0:
        raise ValueError("max-cloud-calls must be non-negative")
    if max_cloud_cost_usd is not None and (
        not math.isfinite(max_cloud_cost_usd) or max_cloud_cost_usd < 0
    ):
        raise ValueError("max-cloud-cost-usd must be finite and non-negative")
    for label, price in (
        ("input-price-per-million", input_price_per_million),
        ("output-price-per-million", output_price_per_million),
    ):
        if price is not None and (not math.isfinite(price) or price < 0):
            raise ValueError(f"{label} must be finite and non-negative")

    configured_providers = {settings.provider for settings in config.stages.values()}
    if model is not None and provider is None and len(configured_providers) > 1:
        raise ValueError(
            "a global --model override cannot be applied to mixed Provider "
            "settings; configure models per Stage or also specify --provider"
        )
    provider_changed = provider is not None and any(
        settings.provider != provider for settings in config.stages.values()
    )
    if provider_changed and model is None:
        raise ValueError(
            "a model must be specified when overriding the configured provider"
        )

    stages = {
        name: replace(
            settings,
            provider=provider or settings.provider,
            model=model or settings.model,
            reasoning=reasoning if reasoning is not None else settings.reasoning,
            input_price_per_million=(
                input_price_per_million
                if input_price_per_million is not None
                else settings.input_price_per_million
            ),
            output_price_per_million=(
                output_price_per_million
                if output_price_per_million is not None
                else settings.output_price_per_million
            ),
        )
        for name, settings in config.stages.items()
    }
    return replace(
        config,
        pipeline_mode=mode or config.pipeline_mode,
        max_cloud_calls=(
            max_cloud_calls if max_cloud_calls is not None else config.max_cloud_calls
        ),
        max_cloud_cost_usd=(
            max_cloud_cost_usd
            if max_cloud_cost_usd is not None
            else config.max_cloud_cost_usd
        ),
        stages=stages,
    )


def _used_stages(mode: str) -> tuple[str, ...]:
    if mode == "direct":
        return ("stage1", "stage3", "stage4", "stage5a")
    if mode == "standard":
        return ("stage1", "stage2", "stage3", "stage4", "stage5a", "stage5b")
    raise ValueError(f"unsupported pipeline mode: {mode}")


def validate_experiment_config(
    config: AppConfig,
    *,
    problem_codes: list[str],
    cloud_permission_note: str | None,
) -> tuple[str, float]:
    if not problem_codes:
        raise ValueError("select at least one problem")
    if len(set(problem_codes)) != len(problem_codes):
        raise ValueError("problem selection contains duplicates")
    unknown = sorted(set(problem_codes) - CASES_BY_CODE.keys())
    if unknown:
        raise ValueError(f"unknown problem codes: {', '.join(unknown)}")
    problem_count = len(problem_codes)

    used = _used_stages(config.pipeline_mode)
    providers = {config.stages[name].provider for name in used}
    if not providers or not providers <= {"ollama", "openai"}:
        raise ValueError(f"unsupported Provider selection: {sorted(providers)}")

    ollama_stages = [
        name for name in used if config.stages[name].provider == "ollama"
    ]
    openai_stages = [
        name for name in used if config.stages[name].provider == "openai"
    ]
    if not openai_stages:
        if config.max_cloud_calls or config.max_cloud_cost_usd:
            raise ValueError("Cloud budgets must be zero for an Ollama-only run")
        if cloud_permission_note:
            raise ValueError("Cloud permission notes are only valid for OpenAI runs")
        for name in ollama_stages:
            settings = config.stages[name]
            if settings.model == "gpt-6-luna":
                raise ValueError("gpt-6-luna is an OpenAI model, not an Ollama model")
            if settings.reasoning not in (None, "on", "off"):
                raise ValueError("Ollama reasoning must be on, off, or null")
        return providers, 0.0

    if not cloud_permission_note or not cloud_permission_note.strip():
        raise ValueError("OpenAI runs require a Cloud permission note")
    nominal_call_counts = (
        {"stage1": 1, "stage3": 1, "stage4": 1, "stage5a": 1}
        if config.pipeline_mode == "direct"
        else {
            "stage1": 1,
            "stage2": 1,
            "stage3": 1,
            "stage4": 1,
            "stage5a": 2,
            "stage5b": 1,
        }
    )
    minimum_cloud_calls = sum(
        nominal_call_counts[name] for name in openai_stages
    ) * problem_count
    if config.max_cloud_calls < minimum_cloud_calls:
        raise ValueError(
            "Cloud call limit must cover every active OpenAI Stage "
            f"({minimum_cloud_calls} nominal calls for {config.pipeline_mode})"
        )
    if config.max_cloud_cost_usd <= 0:
        raise ValueError("OpenAI runs require a positive Cloud cost limit")

    nominal_reserved_cost = 0.0
    for name in used:
        settings = config.stages[name]
        if settings.provider == "ollama":
            if settings.model == "gpt-6-luna":
                raise ValueError("gpt-6-luna is an OpenAI model, not an Ollama model")
            if settings.reasoning not in (None, "on", "off"):
                raise ValueError("Ollama reasoning must be on, off, or null")
            continue

        if settings.model in OLLAMA_SAMPLE_MODELS:
            raise ValueError(
                f"{settings.model} is a local Ollama model, not an OpenAI model"
            )
        supported_reasoning = (
            GPT6_LUNA_REASONING_LEVELS
            if settings.model == "gpt-6-luna"
            else OPENAI_REASONING_LEVELS
        )
        if (
            settings.reasoning is not None
            and settings.reasoning not in supported_reasoning
        ):
            raise ValueError(
                f"reasoning={settings.reasoning!r} is unsupported for "
                f"{settings.model}"
            )
        if settings.structured_output not in {"json_schema", "json"}:
            raise ValueError(
                f"OpenAI Stage {name} requires json_schema or json structured output"
            )
        if settings.temperature is not None and settings.model != "gpt-6-luna":
            raise ValueError(
                f"OpenAI Stage {name} cannot apply temperature for {settings.model}"
            )
        if (
            settings.input_price_per_million is None
            or settings.input_price_per_million <= 0
            or settings.output_price_per_million is None
            or settings.output_price_per_million <= 0
        ):
            raise ValueError(
                f"positive OpenAI input/output prices are required for Stage {name}"
            )
        if settings.model == "gpt-6-luna" and (
            settings.max_input_tokens > 922_000
            or settings.max_output_tokens > 128_000
        ):
            raise ValueError(f"token limits exceed gpt-6-luna model limits for {name}")
        nominal_reserved_cost += (
            settings.max_input_tokens * settings.input_price_per_million
            + settings.max_output_tokens * settings.output_price_per_million
        ) / 1_000_000 * nominal_call_counts[name] * problem_count

    if config.max_cloud_cost_usd < nominal_reserved_cost:
        raise ValueError(
            "Cloud cost limit is below the conservative nominal reservation "
            f"(${nominal_reserved_cost:.6f})"
        )
    return providers, nominal_reserved_cost


def _source_paths(case: EvaluationCase) -> tuple[Path, Path]:
    canonical_dir = FIXED_DATASET_ROOT / case.exam / case.code
    return (
        canonical_dir / "question.tex",
        canonical_dir / "target_answer.tex",
    )


def _seed_case(
    database_path: Path,
    case: EvaluationCase,
    cloud_permission_note: str | None = None,
) -> str:
    question, target_answer = _source_paths(case)
    for required in (question, target_answer):
        if not required.is_file():
            raise FileNotFoundError(required)

    cloud_allowed = cloud_permission_note is not None
    exam_id = db.create_exam(
        database_path,
        case.code,
        cloud_allowed=cloud_allowed,
        cloud_permission_note=cloud_permission_note,
    )
    source_question = question.read_bytes()
    question_digest = hashlib.sha256(source_question).hexdigest()
    db.add_material(
        database_path,
        exam_id,
        "question",
        question.name,
        "text/x-tex",
        source_question,
    )
    imported_question = db.get_material(database_path, exam_id, "question")
    if imported_question is None or imported_question.sha256 != question_digest:
        raise RuntimeError(f"question copy hash mismatch for {case.code}: {question}")
    source_answer = target_answer.read_bytes()
    source_digest = hashlib.sha256(source_answer).hexdigest()
    db.add_material(
        database_path,
        exam_id,
        "target_answer",
        "target_answer.tex",
        "text/x-tex",
        source_answer,
    )
    imported_answer = db.get_material(database_path, exam_id, "target_answer")
    if imported_answer is None:
        raise RuntimeError(f"target answer import is missing for {case.code}")
    if imported_answer.sha256 != source_digest:
        raise RuntimeError(
            f"target answer copy hash mismatch for {case.code}: "
            f"{target_answer.name} -> {imported_answer.filename}"
        )
    db.add_material(
        database_path,
        exam_id,
        "scope",
        f"{case.code}_scope.txt",
        "text/plain; charset=utf-8",
        _scope(case).encode("utf-8"),
    )
    db.add_material(
        database_path,
        exam_id,
        "curriculum",
        "high_school_mathematics_curriculum.txt",
        "text/plain; charset=utf-8",
        CURRICULUM_REFERENCE.encode("utf-8"),
    )
    return exam_id


def _run_stage_safely(
    config: AppConfig,
    exam_id: str,
    stage: str,
    variant: str | None,
    client_factory: ClientFactory,
    pipeline_run_id: str | None = None,
) -> dict[str, Any] | None:
    try:
        return run_stage(
            config,
            exam_id,
            stage,
            variant=variant,
            client_factory=client_factory,
            pipeline_run_id=pipeline_run_id,
        )
    except STAGE_ERRORS as exc:
        print(
            f"{exam_id} {stage} {variant or ''} "
            f"FAILED {type(exc).__name__}: {exc}".strip(),
            flush=True,
        )
        return None


def evaluate_case(
    config: AppConfig,
    case: EvaluationCase,
    client_factory: ClientFactory = create_client,
    cloud_permission_note: str | None = None,
) -> dict[str, Any]:
    exam_id = _seed_case(config.database_path, case, cloud_permission_note)
    pipeline_run_id = start_pipeline_run(
        config,
        exam_id,
        selected_stages=["stage1", "stage2", "stage3", "stage4", "stage5a", "stage5b", "stage6"],
    )

    def run(stage: str, variant: str | None = None) -> dict[str, Any] | None:
        result = _run_stage_safely(
            config,
            exam_id,
            stage,
            variant,
            client_factory,
            pipeline_run_id,
        )
        if result is None:
            return None
        return result["output"]

    run("stage1")
    independent: dict[str, Any] | None = None
    if config.pipeline_mode == "standard":
        independent = run("stage2")
    run("stage3")
    run("stage4")
    run("stage5a", "M0")
    if (
        config.pipeline_mode == "standard"
        and independent
        and independent.get("answer_present") is True
    ):
        run("stage5a", "M1")
        run("stage5b")
    stage6 = run("stage6")
    db.finish_pipeline_run(
        config.database_path,
        pipeline_run_id,
        "completed" if stage6 is not None else "failed",
        error=None if stage6 is not None else "pipeline stage execution failed",
    )
    stage_runs = db.stage_runs(config.database_path, exam_id, pipeline_run_id)
    stage_statuses = [
        {
            "stage": item["stage"],
            "variant": item["variant"],
            "status": item["status"],
            "duration_ms": item["duration_ms"],
            "error": item["error"],
        }
        for item in stage_runs
    ]
    return {
        "problem": case.code,
        "exam_id": exam_id,
        "pipeline_run_id": pipeline_run_id,
        "stage_statuses": stage_statuses,
        "completion": stage6.get("completion") if stage6 else None,
        "execution_status": stage6.get("execution_status") if stage6 else None,
        "execution_status_reasons": (
            stage6.get("execution_status_reasons", []) if stage6 else []
        ),
    }


def run_r7_evaluation(
    config: AppConfig,
    database_path: str | Path,
    problem_codes: list[str],
    cloud_permission_note: str | None = None,
    client_factory: ClientFactory = create_client,
) -> dict[str, Any]:
    database_path = Path(database_path).expanduser().resolve()
    if database_path.exists():
        raise FileExistsError(
            f"experiment database already exists; choose a fresh path: {database_path}"
        )

    providers, nominal_reserved_cost = validate_experiment_config(
        config,
        problem_codes=problem_codes,
        cloud_permission_note=cloud_permission_note,
    )
    cases = [CASES_BY_CODE[code] for code in problem_codes]
    for case in cases:
        question, answer = _source_paths(case)
        if not question.is_file():
            raise FileNotFoundError(question)
        if not answer.is_file():
            raise FileNotFoundError(answer)

    experiment_config = replace(config, database_path=database_path)
    openai_stages = [
        name
        for name in _used_stages(config.pipeline_mode)
        if config.stages[name].provider == "openai"
    ]
    if openai_stages:
        client_factory(
            experiment_config, experiment_config.stages[openai_stages[0]]
        ).validate_credentials()

    db.initialize(database_path, experiment_config.pipeline_mode)
    results = [
        evaluate_case(
            experiment_config,
            case,
            client_factory,
            cloud_permission_note if openai_stages else None,
        )
        for case in cases
    ]
    provider_label = next(iter(providers)) if len(providers) == 1 else "mixed"
    return {
        "database": str(database_path),
        "mode": experiment_config.pipeline_mode,
        "provider": provider_label,
        "providers": sorted(providers),
        "model": model_summary(experiment_config),
        "cloud_budget": {
            "max_calls": experiment_config.max_cloud_calls,
            "max_cost_usd": experiment_config.max_cloud_cost_usd,
            "nominal_reserved_cost_usd": nominal_reserved_cost,
        },
        "results": results,
    }


def model_summary(config: AppConfig) -> list[dict[str, Any]]:
    stages = _used_stages(config.pipeline_mode)
    return [
        {
            "stage": name,
            "provider": config.stages[name].provider,
            "model": config.stages[name].model,
            "reasoning": config.stages[name].reasoning,
            "configured_temperature": config.stages[name].temperature,
            "temperature_applied": (
                None
                if config.stages[name].provider == "openai"
                else config.stages[name].temperature
            ),
            "temperature_adjustment": (
                "omitted_unsupported_by_model"
                if config.stages[name].provider == "openai"
                and config.stages[name].model == "gpt-6-luna"
                and config.stages[name].temperature is not None
                else None
            ),
            "structured_output": config.stages[name].structured_output,
            "input_price_per_million": (
                config.stages[name].input_price_per_million
            ),
            "output_price_per_million": (
                config.stages[name].output_price_per_million
            ),
        }
        for name in stages
    ]
