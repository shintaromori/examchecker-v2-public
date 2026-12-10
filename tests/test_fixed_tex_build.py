from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import require_private_data_files

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPOSITORY_ROOT / "scripts" / "build_fixed_pdfs.py"
MANIFEST_PATH = REPOSITORY_ROOT / "data" / "fixed" / "manifest.json"

pytestmark = pytest.mark.skipif(
    shutil.which("latexmk") is None
    or shutil.which("lualatex") is None
    or shutil.which("pdftotext") is None,
    reason="LuaLaTeX, latexmk, and pdftotext are required for PDF build tests",
)


def _write_canonical_problem(
    dataset_root: Path,
    exam: str,
    number: int,
    question_body: str,
    answer_body: str,
    *,
    packages: str = r"\usepackage{amsmath,amssymb}",
) -> tuple[Path, Path]:
    problem_root = dataset_root / exam / f"{exam}-{number:02d}"
    problem_root.mkdir(parents=True, exist_ok=True)
    paths = (problem_root / "question.tex", problem_root / "target_answer.tex")
    for path, body in zip(paths, (question_body, answer_body), strict=True):
        path.write_text(
            "\\documentclass[a4paper,12pt]{ltjsarticle}\n"
            f"{packages}\n"
            "\\begin{document}\n"
            f"{body}\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
    return paths


def _write_manifest(
    path: Path, cases: list[tuple[str, int]]
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "problems": [
                    {"id": f"{exam}-{number:02d}", "exam": exam}
                    for exam, number in cases
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _run_builder(
    dataset_root: Path,
    build_root: Path,
    manifest_path: Path,
    *selection: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            *selection,
            "--dataset-root",
            str(dataset_root),
            "--build-root",
            str(build_root),
            "--manifest",
            str(manifest_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )


def _pdf_text(path: Path) -> str:
    result = subprocess.run(
        ["pdftotext", str(path), "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return result.stdout


def test_repository_manifest_has_only_canonical_provenance() -> None:
    require_private_data_files(REPOSITORY_ROOT, "data/fixed/manifest.json")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    problems = manifest["problems"]
    required_inputs = [
        f"data/fixed/{problem['exam']}/{problem['id']}/{filename}"
        for problem in problems
        for filename in ("question.tex", "target_answer.tex")
    ]
    require_private_data_files(REPOSITORY_ROOT, *required_inputs)
    expected_ids = {
        f"R7Z-{n:02d}" for n in range(1, 10)
    } | {f"R7K-{n:02d}" for n in range(1, 4)} | {
        f"R8Z-{n:02d}" for n in range(1, 10)
    } | {f"R8K-{n:02d}" for n in range(1, 4)}

    assert manifest["schema_version"] == 2
    assert len(problems) == 24
    assert {problem["id"] for problem in problems} == expected_ids
    assert "source_roots" not in manifest
    assert manifest["review_status"]["mathematical_correctness"] == "unverified"
    assert manifest["review_status"]["curriculum_scope"] == "confirmed"
    for problem in problems:
        assert not {"source_files", "source_format", "sections"} & problem.keys()
        assert problem["math_review_status"] == "unverified"
        assert problem["scope_status"] == "confirmed"
        problem_root = MANIFEST_PATH.parent / problem["exam"] / problem["id"]
        assert (problem_root / "question.tex").is_file()
        assert (problem_root / "target_answer.tex").is_file()
    assert len(list(MANIFEST_PATH.parent.rglob("*.tex"))) == 48


def test_individual_build_uses_canonical_files_and_separates_pdfs(
    tmp_path: Path,
) -> None:
    dataset_root = tmp_path / "fixed"
    build_root = tmp_path / "build"
    canonical_question, canonical_answer = _write_canonical_problem(
        dataset_root,
        "R7Z",
        1,
        "QuestionTokenR7Z01 Solve $0\\leqq x\\leqq1$.",
        "AnswerTokenR7Z01 The solution is $x\\leqq1$.",
    )
    manifest_path = _write_manifest(
        tmp_path / "manifest.json", [("R7Z", 1)]
    )

    result = _run_builder(
        dataset_root, build_root, manifest_path, "--problem-id", "R7Z-01"
    )

    assert result.returncode == 0, result.stderr + result.stdout
    question_pdf = build_root / "R7Z" / "R7Z-01" / "question.pdf"
    answer_pdf = build_root / "R7Z" / "R7Z-01" / "target_answer.pdf"
    assert question_pdf.is_file() and answer_pdf.is_file()
    assert "QuestionTokenR7Z01" in _pdf_text(question_pdf)
    assert "AnswerTokenR7Z01" not in _pdf_text(question_pdf)
    assert "AnswerTokenR7Z01" in _pdf_text(answer_pdf)
    assert "QuestionTokenR7Z01" not in _pdf_text(answer_pdf)
    assert canonical_question.is_file() and canonical_answer.is_file()
    assert not list(build_root.rglob("*.tex"))


def test_r7_batch_build_creates_24_pdfs_without_build_tex(tmp_path: Path) -> None:
    dataset_root = tmp_path / "fixed"
    build_root = tmp_path / "build"
    cases = [("R7Z", number) for number in range(1, 10)] + [
        ("R7K", number) for number in range(1, 4)
    ]
    for exam, number in cases:
        _write_canonical_problem(
            dataset_root,
            exam,
            number,
            f"QuestionToken{exam}{number:02d} Solve $0\\leqq x\\leqq1$.",
            f"AnswerToken{exam}{number:02d} The solution is $x\\leqq1$.",
        )
    manifest_path = _write_manifest(tmp_path / "manifest.json", cases)

    result = _run_builder(dataset_root, build_root, manifest_path, "--all")

    assert result.returncode == 0, result.stderr + result.stdout
    assert len(list(build_root.rglob("*.pdf"))) == 24
    assert not list(build_root.rglob("*.tex"))
    assert "Built 24/24 PDFs; 0 build failure(s)." in result.stdout


def test_missing_canonical_input_stops_batch_before_output(tmp_path: Path) -> None:
    dataset_root = tmp_path / "fixed"
    build_root = tmp_path / "build"
    cases = [("R7Z", 1), ("R7Z", 2)]
    for exam, number in cases:
        _write_canonical_problem(
            dataset_root,
            exam,
            number,
            f"QuestionToken{exam}{number:02d}",
            f"AnswerToken{exam}{number:02d}",
        )
    manifest_path = _write_manifest(tmp_path / "manifest.json", cases)
    (dataset_root / "R7Z" / "R7Z-02" / "target_answer.tex").unlink()

    result = _run_builder(dataset_root, build_root, manifest_path, "--all")

    assert result.returncode == 2
    assert "R7Z-02 target_answer: canonical TeX not found" in result.stderr
    assert not list(build_root.rglob("*.pdf"))


def test_compile_failure_reports_problem_id_and_cause(tmp_path: Path) -> None:
    dataset_root = tmp_path / "fixed"
    build_root = tmp_path / "build"
    _write_canonical_problem(
        dataset_root,
        "R7Z",
        1,
        "\\section*{Broken} $0\\leqq x\\leqq1$ \\undefinedcommand",
        "AnswerTokenR7Z01",
    )
    manifest_path = _write_manifest(
        tmp_path / "manifest.json", [("R7Z", 1)]
    )

    result = _run_builder(
        dataset_root, build_root, manifest_path, "--problem-id", "R7Z-01"
    )

    assert result.returncode == 1
    assert "R7Z-01 question" in result.stderr
    assert "latexmk exited with status" in result.stderr
    assert (build_root / "R7Z" / "R7Z-01" / "target_answer.pdf").is_file()
    assert not list(build_root.rglob("*.tex"))


def test_r8_build_uses_separate_canonical_files(tmp_path: Path) -> None:
    dataset_root = tmp_path / "fixed"
    build_root = tmp_path / "build"
    _write_canonical_problem(
        dataset_root,
        "R8Z",
        1,
        "R8QuestionTokenR8Z01 $0\\leqq x\\leqq1$. "
        "\\begin{tikzpicture}\\draw (0,0) -- (1,1);\\end{tikzpicture}",
        "R8AnswerTokenR8Z01 $x\\leqq1$.",
        packages=r"\usepackage{amsmath,amssymb,tikz}",
    )
    manifest_path = _write_manifest(
        tmp_path / "manifest.json", [("R8Z", 1)]
    )

    result = _run_builder(
        dataset_root, build_root, manifest_path, "--problem-id", "R8Z-01"
    )

    assert result.returncode == 0, result.stderr + result.stdout
    output = build_root / "R8Z" / "R8Z-01"
    assert "R8QuestionTokenR8Z01" in _pdf_text(output / "question.pdf")
    assert "R8AnswerTokenR8Z01" not in _pdf_text(output / "question.pdf")
    assert "R8AnswerTokenR8Z01" in _pdf_text(output / "target_answer.pdf")
    assert "R8QuestionTokenR8Z01" not in _pdf_text(output / "target_answer.pdf")
    assert not list(build_root.rglob("*.tex"))


def test_r8_batch_build_creates_24_pdfs_without_build_tex(tmp_path: Path) -> None:
    dataset_root = tmp_path / "fixed"
    build_root = tmp_path / "build"
    cases = [("R8Z", number) for number in range(1, 10)] + [
        ("R8K", number) for number in range(1, 4)
    ]
    for exam, number in cases:
        _write_canonical_problem(
            dataset_root,
            exam,
            number,
            f"R8QuestionToken{exam}{number:02d}",
            f"R8AnswerToken{exam}{number:02d}",
        )
    manifest_path = _write_manifest(tmp_path / "manifest.json", cases)

    result = _run_builder(
        dataset_root, build_root, manifest_path, "--all-r8"
    )

    assert result.returncode == 0, result.stderr + result.stdout
    assert len(list(build_root.rglob("*.pdf"))) == 24
    assert not list(build_root.rglob("*.tex"))
    assert "Built 24/24 PDFs; 0 build failure(s)." in result.stdout
