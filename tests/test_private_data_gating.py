from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import require_private_data_files


def test_private_data_gate_skips_only_when_a_required_file_is_missing(
    tmp_path: Path,
) -> None:
    required_file = tmp_path / "fixture.json"

    with pytest.raises(pytest.skip.Exception, match="fixture.json"):
        require_private_data_files(tmp_path, "fixture.json")

    required_file.write_text("{}", encoding="utf-8")
    assert require_private_data_files(tmp_path, "fixture.json") is None
