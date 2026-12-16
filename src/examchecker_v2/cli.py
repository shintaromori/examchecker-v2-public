from __future__ import annotations

import argparse
import json
import mimetypes
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from examchecker_v2 import db
from examchecker_v2.config import load_config
from examchecker_v2.evaluation import CASES, configure_experiment, run_r7_evaluation
from examchecker_v2.pipeline import (
    ClientFactory,
    compare_m0_m1,
    create_client,
    run_pipeline,
    run_stage,
)
from examchecker_v2.stages.stage6 import render_markdown


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="examchecker-v2")
    parser.add_argument("--config", default="config.toml")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("init-db", help="initialize the SQLite database")

    create_exam = commands.add_parser("exam-create", help="register an exam")
    create_exam.add_argument("--title", required=True)
    create_exam.add_argument(
        "--allow-cloud",
        action="store_true",
        help="explicitly permit this exam to be sent to a Cloud provider",
    )
    create_exam.add_argument("--permission-note")

    permit = commands.add_parser(
        "exam-allow-cloud", help="record explicit Cloud permission for an exam"
    )
    permit.add_argument("--exam-id", required=True)
    permit.add_argument("--reason", required=True)

    revoke = commands.add_parser(
        "exam-deny-cloud", help="revoke recorded Cloud permission"
    )
    revoke.add_argument("--exam-id", required=True)

    add_material = commands.add_parser("material-add", help="preserve source bytes")
    add_material.add_argument("--exam-id", required=True)
    add_material.add_argument(
        "--role", required=True, choices=sorted(db.IMPORTABLE_MATERIAL_ROLES)
    )
    add_material.add_argument("--file", required=True, type=Path)
    add_material.add_argument("--media-type")

    run = commands.add_parser("run", help="run one independent Stage")
    run.add_argument("--exam-id", required=True)
    run.add_argument(
        "--stage",
        required=True,
        choices=(
            "1", "2", "3", "4", "5a", "5b",
            "5Q", "5QA", "5QB", "5A", "5B", "6",
        ),
    )
    run.add_argument("--variant", choices=("M0", "M1"))
    run.add_argument("--pipeline-run-id")

    pipeline = commands.add_parser(
        "run-pipeline", help="run one versioned Pipeline Run"
    )
    pipeline.add_argument("--exam-id", required=True)
    pipeline.add_argument("--repetition", type=int)

    compare = commands.add_parser(
        "compare-m0-m1", help="run Stage 5A baseline and with-answer-context"
    )
    compare.add_argument("--exam-id", required=True)

    evaluate = commands.add_parser(
        "evaluate-r7",
        help="evaluate selected R7/R8 problems using the configured pipeline",
    )
    evaluate.add_argument("--database", required=True, type=Path)
    evaluate.add_argument(
        "--problems",
        nargs="+",
        required=True,
        choices=tuple(case.code for case in CASES),
    )
    evaluate.add_argument("--mode", choices=("standard", "direct"))
    evaluate.add_argument("--provider", choices=("ollama", "openai"))
    evaluate.add_argument("--model")
    evaluate.add_argument("--reasoning")
    evaluate.add_argument("--max-cloud-calls", type=int)
    evaluate.add_argument("--max-cloud-cost-usd", type=float)
    evaluate.add_argument("--input-price-per-million", type=float)
    evaluate.add_argument("--output-price-per-million", type=float)
    evaluate.add_argument("--cloud-permission-note")

    report = commands.add_parser(
        "report", help="show the latest saved Stage 6 report"
    )
    report.add_argument("--exam-id", required=True)
    report.add_argument("--pipeline-run-id")
    return parser


def _config_path(args: argparse.Namespace) -> Path:
    return Path(args.config).expanduser()


def run_command(
    args: argparse.Namespace,
    client_factory: ClientFactory = create_client,
) -> int:
    config = load_config(_config_path(args))
    if args.command == "evaluate-r7":
        config = configure_experiment(
            config,
            mode=args.mode,
            provider=args.provider,
            model=args.model,
            reasoning=args.reasoning,
            max_cloud_calls=args.max_cloud_calls,
            max_cloud_cost_usd=args.max_cloud_cost_usd,
            input_price_per_million=args.input_price_per_million,
            output_price_per_million=args.output_price_per_million,
        )
        database_path = args.database.expanduser()
        if not database_path.is_absolute():
            database_path = Path.cwd() / database_path
        config = replace(config, database_path=database_path.resolve())
        result = run_r7_evaluation(
            config,
            config.database_path,
            args.problems,
            cloud_permission_note=args.cloud_permission_note,
            client_factory=client_factory,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return (
            0
            if all(
                item["execution_status"] == "success"
                for item in result["results"]
            )
            else 1
        )

    if args.command != "report":
        db.initialize(config.database_path, config.pipeline_mode)
    if args.command == "init-db":
        print(config.database_path)
    elif args.command == "exam-create":
        exam_id = db.create_exam(
            config.database_path,
            args.title,
            args.allow_cloud,
            args.permission_note,
        )
        print(exam_id)
    elif args.command == "exam-allow-cloud":
        db.allow_cloud(config.database_path, args.exam_id, args.reason)
        print(f"Cloud permission recorded for {args.exam_id}")
    elif args.command == "exam-deny-cloud":
        db.deny_cloud(config.database_path, args.exam_id)
        print(f"Cloud permission revoked for {args.exam_id}")
    elif args.command == "material-add":
        content = args.file.read_bytes()
        media_type = args.media_type or mimetypes.guess_type(args.file.name)[0]
        if media_type is None:
            media_type = "application/octet-stream"
        material_id = db.add_material(
            config.database_path,
            args.exam_id,
            args.role,
            args.file.name,
            media_type,
            content,
        )
        print(material_id)
    elif args.command == "run":
        result = run_stage(
            config,
            args.exam_id,
            args.stage,
            variant=args.variant,
            client_factory=client_factory,
            pipeline_run_id=args.pipeline_run_id,
        )
        if args.stage == "6":
            print(render_markdown(result["output"]))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "run-pipeline":
        result = run_pipeline(
            config,
            args.exam_id,
            repetition=args.repetition,
            client_factory=client_factory,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "compare-m0-m1":
        result = compare_m0_m1(
            config, args.exam_id, client_factory=client_factory
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "report":
        if not config.database_path.is_file():
            raise RuntimeError(f"database does not exist: {config.database_path}")
        db.validate_mode(config.database_path, config.pipeline_mode)
        report = db.latest_completed_stage_output(
            config.database_path,
            args.exam_id,
            "stage6",
            pipeline_run_id=args.pipeline_run_id,
        )
        if report is None:
            raise RuntimeError(f"no completed Stage 6 report for {args.exam_id}")
        print(render_markdown(report))
    else:
        raise ValueError(f"unknown command: {args.command}")
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        raise SystemExit(run_command(args))
    except (ValueError, KeyError, RuntimeError, OSError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    main()
