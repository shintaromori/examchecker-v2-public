from __future__ import annotations

import json

import pytest

from examchecker_v2.stages.output_validation import (
    inspect_decoded_output,
    raw_output_sha256,
    scan_raw_json_strings,
)


def _inspect(source: str, stage: str = "stage2"):
    value = json.loads(source)
    return inspect_decoded_output(stage, scan_raw_json_strings(source), value)


def test_correctly_escaped_latex_is_preserved_without_issues() -> None:
    source = (
        r'{"answer_text":"$\\frac{a}{b}+\\blacksquare+\\theta+\\neq0+\\right)+\\mathrm{R}$"}'
    )

    decoded = json.loads(source)
    assert decoded["answer_text"] == (
        r"$\frac{a}{b}+\blacksquare+\theta+\neq0+\right)+\mathrm{R}$"
    )
    assert _inspect(source) == []


@pytest.mark.parametrize(
    ("source", "expected_command", "expected_codepoint"),
    [
        (r'{"answer_text":"$\blacksquare$"}', r"\blacksquare", "U+0008"),
        (r'{"answer_text":"$\frac{1}{2}$"}', r"\frac", "U+000C"),
    ],
)
def test_detects_known_backspace_and_form_feed_latex_damage(
    source: str, expected_command: str, expected_codepoint: str
) -> None:
    issue = _inspect(source)[0]

    assert issue.level == 1
    assert issue.code == "forbidden_control_character"
    assert issue.candidate_command == expected_command
    assert issue.codepoint == expected_codepoint
    assert issue.json_pointer == "/answer_text"
    assert issue.raw_escape in {r"\b", r"\f"}
    assert issue.raw_offset_bytes == issue.raw_offset_chars


@pytest.mark.parametrize(
    ("source", "command"),
    [
        (r'{"answer_text":"$x\theta$"}', r"\theta"),
        (r'{"answer_text":"$a\times b$"}', r"\times"),
        (r'{"answer_text":"$\text{x}$"}', r"\text"),
        (r'{"answer_text":"$x\neq 0$"}', r"\neq"),
        (r'{"answer_text":"$\\left(x\right)$"}', r"\right"),
        (r'{"answer_text":"$x\u0009heta$"}', r"\theta"),
        (r'{"answer_text":"$x\u000aeq 0$"}', r"\neq"),
        (r'{"answer_text":"$\\left(x\u000dight)$"}', r"\right"),
    ],
)
def test_high_confidence_latex_whitespace_collisions_are_level_two(
    source: str, command: str
) -> None:
    issues = _inspect(source)

    assert len(issues) == 1
    assert issues[0].level == 2
    assert issues[0].status == "rejected"
    assert issues[0].candidate_command == command
    assert issues[0].json_pointer == "/answer_text"
    assert issues[0].raw_escape in {
        r"\t",
        r"\n",
        r"\r",
        r"\u0009",
        r"\u000a",
        r"\u000d",
    }


def test_low_confidence_collision_is_a_warning_only() -> None:
    source = r'{"answer_text":"$A\to B$"}'

    issues = _inspect(source)

    assert len(issues) == 1
    assert issues[0].level == 3
    assert issues[0].status == "warning"
    assert issues[0].candidate_command == r"\to"


def test_normal_newlines_and_tabs_are_not_rejected() -> None:
    source = r'{"answer_text":"First line\nSecond line\twith indent"}'

    assert _inspect(source) == []


@pytest.mark.parametrize(
    ("escape", "codepoint"),
    [
        (r"\u0000", "U+0000"),
        (r"\u001b", "U+001B"),
        (r"\u007f", "U+007F"),
    ],
)
def test_detects_nul_escape_esc_and_del(
    escape: str, codepoint: str
) -> None:
    source = f'{{"answer_text":"prefix {escape} suffix"}}'

    issue = _inspect(source)[0]

    assert issue.level == 1
    assert issue.codepoint == codepoint
    assert issue.raw_escape == escape


def test_records_pointer_and_utf8_byte_offset() -> None:
    source = r'{"answer_text":"日本語\u0000"}'

    issue = _inspect(source)[0]

    assert issue.json_pointer == "/answer_text"
    assert issue.raw_escape == r"\u0000"
    assert issue.raw_offset_bytes > issue.raw_offset_chars
    assert issue.decoded_offset == len("日本語")


def test_invalid_json_escape_is_left_to_the_standard_parser() -> None:
    source = r'{"answer_text":"$\underbrace{x}$"}'

    with pytest.raises(json.JSONDecodeError):
        json.loads(source)
    assert raw_output_sha256(source)


def test_unescaped_mathrm_uses_standard_json_syntax_rejection() -> None:
    with pytest.raises(json.JSONDecodeError):
        json.loads(r'{"answer_text":"$\mathrm{R}$"}')
