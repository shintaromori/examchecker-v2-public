from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPOSITORY_ROOT / "data" / "fixed" / "manifest.json"
DEFAULT_BUILD_ROOT = REPOSITORY_ROOT / "build" / "fixed"

DOCUMENT_CLASS = re.compile(
    r"\\documentclass(?:\[(?P<options>[^\]]*)\])?\s*\{[^{}]+\}"
)
BEGIN_DOCUMENT = re.compile(r"\\begin\s*\{document\}")
END_DOCUMENT = re.compile(r"\\end\s*\{document\}")
R7_PROBLEM_IDS = tuple(
    f"R7Z-{number:02d}" for number in range(1, 10)
) + tuple(f"R7K-{number:02d}" for number in range(1, 4))
R8_PROBLEM_IDS = tuple(
    f"R8Z-{number:02d}" for number in range(1, 10)
) + tuple(f"R8K-{number:02d}" for number in range(1, 4))
ALL_PROBLEM_IDS = R7_PROBLEM_IDS + R8_PROBLEM_IDS


@dataclass(frozen=True)
class FixedProblem:
    code: str
    exam: str


class BuildError(RuntimeError):
    pass


def _load_manifest(
    path: Path,
) -> tuple[FixedProblem, ...]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BuildError(f"cannot read fixed dataset manifest {path}: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 2:
        raise BuildError(f"{path}: unsupported fixed-dataset manifest")

    raw_problems = manifest.get("problems")
    if not isinstance(raw_problems, list):
        raise BuildError(f"{path}: problems are required")

    problems: list[FixedProblem] = []
    seen: set[str] = set()
    for item in raw_problems:
        if not isinstance(item, dict):
            raise BuildError(f"{path}: problem records must be objects")
        code = item.get("id")
        exam = item.get("exam")
        if (
            not isinstance(code, str)
            or code not in ALL_PROBLEM_IDS
            or code in seen
            or not isinstance(exam, str)
            or exam != code.split("-", maxsplit=1)[0]
        ):
            raise BuildError(f"{path}: invalid or duplicate problem record")
        seen.add(code)

        problems.append(FixedProblem(code=code, exam=exam))
    if path.resolve() == MANIFEST_PATH.resolve() and {
        problem.code for problem in problems
    } != set(ALL_PROBLEM_IDS):
        raise BuildError(f"{path}: canonical manifest must contain all 24 problem IDs")
    return tuple(problems)


def _read_canonical_sources(
    problem: FixedProblem, dataset_root: Path
) -> dict[str, Path]:
    sources: dict[str, Path] = {}
    for role in ("question", "target_answer"):
        path = dataset_root / problem.exam / problem.code / f"{role}.tex"
        if not path.is_file():
            raise BuildError(f"{problem.code} {role}: canonical TeX not found: {path}")
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8-sig", errors="strict")
        except (OSError, UnicodeError) as exc:
            raise BuildError(
                f"{problem.code} {role}: cannot read canonical UTF-8 TeX: {exc}"
            ) from exc

        document_class = DOCUMENT_CLASS.search(text)
        begin = BEGIN_DOCUMENT.search(text)
        end = END_DOCUMENT.search(text)
        if (
            document_class is None
            or begin is None
            or end is None
            or not document_class.start() < begin.start() < end.start()
        ):
            raise BuildError(
                f"{problem.code} {role}: canonical TeX must be a complete "
                r"document with \documentclass, \begin{document}, "
                r"and \end{document}"
            )
        sources[role] = path
    return sources


def _diagnostic_text(result: subprocess.CompletedProcess[str]) -> str:
    combined = "\n".join(part for part in (result.stdout, result.stderr) if part)
    lines = combined.splitlines()
    return "\n".join(lines[-30:]) or "compiler returned no diagnostic output"


def _compile_generated_tex(
    *,
    problem: FixedProblem,
    role: str,
    source_path: Path,
    source_tex: Path,
    output_pdf: Path,
    latexmk: str,
) -> Path:
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(
            prefix=".tex-build-", dir=output_pdf.parent
        ) as temporary_directory:
            temporary_root = Path(temporary_directory)
            command = [
                latexmk,
                "-lualatex",
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-file-line-error",
                f"-outdir={temporary_root}",
                str(source_tex),
            ]
            result = subprocess.run(
                command,
                cwd=source_path.parent,
                check=False,
                capture_output=True,
                text=True,
                timeout=180,
            )
            compiled_pdf = temporary_root / f"{source_tex.stem}.pdf"
            if result.returncode != 0:
                raise BuildError(
                    f"{problem.code} {role}: latexmk exited with "
                    f"status {result.returncode}.\n{_diagnostic_text(result)}"
                )
            if not compiled_pdf.is_file():
                raise BuildError(
                    f"{problem.code} {role}: latexmk succeeded but "
                    f"did not create {compiled_pdf.name}"
                )
            compiled_pdf.replace(output_pdf)
    except subprocess.TimeoutExpired as exc:
        raise BuildError(
            f"{problem.code} {role}: latexmk timed out after 180 seconds"
        ) from exc
    except OSError as exc:
        raise BuildError(f"{problem.code} {role}: build I/O error: {exc}") from exc
    return output_pdf


def build_problem(
    problem: FixedProblem,
    *,
    canonical_sources: dict[str, Path],
    build_root: Path,
    latexmk: str,
) -> tuple[list[Path], list[str]]:
    output_directory = build_root / problem.exam / problem.code
    successes: list[Path] = []
    failures: list[str] = []
    for role in ("question", "target_answer"):
        try:
            source_path = canonical_sources[role]
            generated_pdf = output_directory / f"{role}.pdf"
            result = _compile_generated_tex(
                problem=problem,
                role=role,
                source_path=source_path,
                source_tex=source_path,
                output_pdf=generated_pdf,
                latexmk=latexmk,
            )
        except BuildError as exc:
            failures.append(str(exc))
            print(f"ERROR {exc}", file=sys.stderr)
        except OSError as exc:
            message = f"{problem.code} {role}: output I/O error: {exc}"
            failures.append(message)
            print(f"ERROR {message}", file=sys.stderr)
        else:
            successes.append(result)
            print(f"OK {problem.code} {role}: {result}")
    return successes, failures


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build PDFs from the canonical shared fixed R7/R8 TeX dataset."
    )
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument(
        "--problem-id",
        choices=ALL_PROBLEM_IDS,
        help="build one problem and its target answer",
    )
    selection.add_argument("--all", action="store_true", help="build all R7 problems")
    selection.add_argument(
        "--all-r8", action="store_true", help="build all R8 problems"
    )
    selection.add_argument(
        "--all-fixed", action="store_true", help="build all 24 fixed problems"
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=MANIFEST_PATH,
        help="fixed dataset metadata manifest",
    )
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=MANIFEST_PATH.parent,
        help="directory containing the canonical R7/R8 TeX inputs",
    )
    parser.add_argument(
        "--build-root",
        type=Path,
        default=DEFAULT_BUILD_ROOT,
        help="local PDF output root (default: %(default)s)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        problems = _load_manifest(args.manifest.expanduser().resolve())
    except BuildError as exc:
        parser.exit(2, f"ERROR: {exc}\n")
    except (OSError, UnicodeError) as exc:
        parser.exit(2, f"ERROR: cannot read fixed dataset manifest: {exc}\n")

    if args.problem_id is not None:
        selected = tuple(problem for problem in problems if problem.code == args.problem_id)
    elif args.all:
        selected = tuple(problem for problem in problems if problem.exam in {"R7Z", "R7K"})
    elif args.all_r8:
        selected = tuple(problem for problem in problems if problem.exam in {"R8Z", "R8K"})
    else:
        selected = problems
    if not selected:
        parser.error("selection has no entries in the fixed dataset manifest")

    latexmk = shutil.which("latexmk")
    if latexmk is None or shutil.which("lualatex") is None:
        parser.exit(2, "ERROR: both latexmk and lualatex must be available on PATH.\n")

    dataset_root = args.dataset_root.expanduser().resolve()
    build_root = args.build_root.expanduser().resolve()
    try:
        canonical_sources = {
            problem.code: _read_canonical_sources(problem, dataset_root)
            for problem in selected
        }
    except BuildError as exc:
        parser.exit(2, f"ERROR: {exc}\n")

    success_count = 0
    failures: list[str] = []
    for problem in selected:
        successes, problem_failures = build_problem(
            problem,
            canonical_sources=canonical_sources[problem.code],
            build_root=build_root,
            latexmk=latexmk,
        )
        success_count += len(successes)
        failures.extend(problem_failures)

    requested_count = len(selected) * 2
    print(
        f"Built {success_count}/{requested_count} PDFs; "
        f"{len(failures)} build failure(s)."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
