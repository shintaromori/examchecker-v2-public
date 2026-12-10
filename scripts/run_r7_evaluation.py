from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from examchecker_v2.cli import main as cli_main
from examchecker_v2.config import load_config
from examchecker_v2.evaluation import CASES


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the standard local R7/R8 evaluation through the official CLI."
    )
    parser.add_argument("--config", type=Path, default=Path("config.example.toml"))
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--problems", nargs="*", choices=[case.code for case in CASES])
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    project_root = Path(__file__).resolve().parents[1]

    database_path = args.database.expanduser()
    if not database_path.is_absolute():
        database_path = project_root / database_path
    database_path = database_path.resolve()
    if database_path.exists():
        parser.error(f"database already exists; choose a fresh path: {database_path}")

    config_path = args.config.expanduser()
    if not config_path.is_absolute():
        config_path = project_root / config_path
    config = load_config(config_path)
    if config.pipeline_mode != "standard":
        parser.error("this R7 evaluation runner only supports standard mode")
    if any(settings.provider != "ollama" for settings in config.stages.values()):
        parser.error(
            "this R7 evaluation runner is local-only; configure Ollama for every stage"
        )

    selected = set(args.problems or (case.code for case in CASES))
    problem_codes = [case.code for case in CASES if case.code in selected]
    cli_main(
        [
            "--config",
            str(config_path.resolve()),
            "evaluate-r7",
            "--database",
            str(database_path),
            "--problems",
            *problem_codes,
            "--mode",
            "standard",
        ]
    )


if __name__ == "__main__":
    main()
