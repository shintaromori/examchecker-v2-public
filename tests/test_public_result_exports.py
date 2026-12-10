from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_public_result_exports_match_saved_metrics() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_public_results.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "4800 normal Stage 5A rows" in result.stdout
    assert "960 Mutation M0/M1 transition rows" in result.stdout
