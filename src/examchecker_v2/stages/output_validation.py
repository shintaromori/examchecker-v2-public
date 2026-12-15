from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from typing import Any

RULES_VERSION = "v2.0.2-output-integrity-1"
ALLOWED_FORMAT_CONTROLS = {"\t", "\n", "\r"}
_JSON_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_HEX_DIGITS = set("0123456789abcdefABCDEF")
_MATH_FIELDS = {
    "stage2": {"/answer_text"},
}
_STAGE1_TO_5_MATH_FIELDS = {
    "stage3",
    "stage4",
    "stage5a",
    "stage5b",
    "5q",
    "5qa",
    "5qb",
    "5a",
    "5b",
}


@dataclass(frozen=True)
class RawEscape:
    decoded_offset: int
    raw_offset_chars: int
    raw_offset_bytes: int
    spelling: str
    character: str


@dataclass(frozen=True)
class RawString:
    value: str | None
    start: int
    escapes: tuple[RawEscape, ...]


@dataclass(frozen=True)
class OutputIssue:
    level: int | None
    status: str
    code: str
    message: str
    json_pointer: str | None = None
    raw_offset_chars: int | None = None
    raw_offset_bytes: int | None = None
    raw_escape: str | None = None
    decoded_offset: int | None = None
    codepoint: str | None = None
    candidate_command: str | None = None
    location_kind: str | None = None


@dataclass(frozen=True)
class StringValue:
    value: str
    json_pointer: str
    is_object_key: bool = False


def scan_raw_json_strings(text: str) -> list[RawString]:
    byte_offsets = _utf8_offsets(text)
    strings: list[RawString] = []
    index = 0
    while index < len(text):
        if text[index] != '"':
            index += 1
            continue
        start = index
        index += 1
        while index < len(text):
            char = text[index]
            if char == "\\":
                index += 2
                continue
            if char == '"':
                index += 1
                token = text[start:index]
                try:
                    value = json.loads(token)
                except json.JSONDecodeError:
                    value = None
                escapes = (
                    _scan_string_escapes(text, start, index - 1, byte_offsets)
                    if isinstance(value, str)
                    else ()
                )
                strings.append(RawString(value, start, escapes))
                break
            index += 1
        else:
            break
    return strings


def inspect_decoded_output(
    stage: str,
    raw_strings: list[RawString],
    value: Any,
) -> list[OutputIssue]:
    string_values = list(_iter_string_values(value))
    if len(raw_strings) != len(string_values) or any(
        raw.value != item.value
        for raw, item in zip(raw_strings, string_values, strict=False)
    ):
        return [
            OutputIssue(
                level=None,
                status="rejected",
                code="raw_json_string_mapping_failed",
                message=(
                    "Could not map raw JSON string tokens to decoded fields "
                    "without ambiguity."
                ),
            )
        ]

    issues: list[OutputIssue] = []
    for raw, item in zip(raw_strings, string_values, strict=True):
        escape_by_decoded_offset = {
            escape.decoded_offset: escape for escape in raw.escapes
        }
        for offset, char in enumerate(item.value):
            if unicodedata.category(char) != "Cc":
                continue
            if char in ALLOWED_FORMAT_CONTROLS:
                raw_escape = escape_by_decoded_offset.get(offset)
                if raw_escape is not None:
                    collision = _whitespace_collision(
                        stage, item, offset, raw_escape
                    )
                    if collision is not None:
                        issues.append(collision)
                continue

            raw_escape = escape_by_decoded_offset.get(offset)
            candidate = _control_character_candidate(char, item.value, offset)
            issues.append(
                OutputIssue(
                    level=1,
                    status="rejected",
                    code="forbidden_control_character",
                    message=(
                        f"Unexpected Unicode control character "
                        f"U+{ord(char):04X}."
                    ),
                    json_pointer=item.json_pointer,
                    raw_offset_chars=(
                        raw_escape.raw_offset_chars if raw_escape else None
                    ),
                    raw_offset_bytes=(
                        raw_escape.raw_offset_bytes if raw_escape else None
                    ),
                    raw_escape=raw_escape.spelling if raw_escape else None,
                    decoded_offset=offset,
                    codepoint=f"U+{ord(char):04X}",
                    candidate_command=candidate,
                    location_kind=(
                        "object_key" if item.is_object_key else "string_value"
                    ),
                )
            )

    return issues


def raw_output_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utf8_offsets(text: str) -> list[int]:
    offsets = [0]
    for char in text:
        offsets.append(offsets[-1] + len(char.encode("utf-8")))
    return offsets


def _scan_string_escapes(
    text: str,
    string_start: int,
    string_end: int,
    byte_offsets: list[int],
) -> tuple[RawEscape, ...]:
    escapes: list[RawEscape] = []
    decoded_offset = 0
    index = string_start + 1
    while index < string_end:
        char = text[index]
        if char != "\\":
            decoded_offset += 1
            index += 1
            continue

        escape_start = index
        if index + 1 >= string_end:
            break
        escape_kind = text[index + 1]
        if escape_kind == "u":
            hex_value = text[index + 2 : index + 6]
            if (
                index + 6 > string_end
                or len(hex_value) != 4
                or any(digit not in _HEX_DIGITS for digit in hex_value)
            ):
                index += 2
                continue
            codepoint = int(hex_value, 16)
            index += 6
            if (
                0xD800 <= codepoint <= 0xDBFF
                and index + 6 <= string_end
                and text[index : index + 2] == "\\u"
                and len(text[index + 2 : index + 6]) == 4
                and all(digit in _HEX_DIGITS for digit in text[index + 2 : index + 6])
            ):
                low = int(text[index + 2 : index + 6], 16)
                if 0xDC00 <= low <= 0xDFFF:
                    codepoint = (
                        0x10000 + ((codepoint - 0xD800) << 10) + (low - 0xDC00)
                    )
                    index += 6
            decoded_char = chr(codepoint)
        else:
            decoded_char = _JSON_SIMPLE_ESCAPES.get(escape_kind)
            index += 2
            if decoded_char is None:
                continue

        if unicodedata.category(decoded_char) == "Cc":
            escapes.append(
                RawEscape(
                    decoded_offset=decoded_offset,
                    raw_offset_chars=escape_start,
                    raw_offset_bytes=byte_offsets[escape_start],
                    spelling=text[escape_start:index],
                    character=decoded_char,
                )
            )
        decoded_offset += 1
    return tuple(escapes)


def _iter_string_values(value: Any, pointer: str = ""):
    if isinstance(value, str):
        yield StringValue(value, pointer)
    elif isinstance(value, dict):
        for key, child in value.items():
            yield StringValue(key, pointer, is_object_key=True)
            yield from _iter_string_values(child, _pointer_child(pointer, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _iter_string_values(child, _pointer_child(pointer, index))


def _pointer_child(pointer: str, token: str | int) -> str:
    escaped = str(token).replace("~", "~0").replace("/", "~1")
    return f"{pointer}/{escaped}"


def _is_math_field(stage: str, pointer: str) -> bool:
    if stage in _MATH_FIELDS:
        return pointer in _MATH_FIELDS[stage]
    if stage == "stage3":
        return pointer.startswith("/findings/") and pointer.endswith("/text")
    if stage == "stage4":
        return pointer.startswith("/findings/")
    if stage in {"stage5a", "stage5b", "5q", "5qa", "5qb", "5a", "5b"}:
        return pointer.endswith("/mathematical_reason")
    return False


def _math_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    index = 0
    while index < len(text):
        if text.startswith(r"\(", index):
            close = r"\)"
            start = index + 2
            end = text.find(close, start)
            if end >= 0:
                ranges.append((start, end))
                index = end + len(close)
                continue
        if text.startswith(r"\[", index):
            close = r"\]"
            start = index + 2
            end = text.find(close, start)
            if end >= 0:
                ranges.append((start, end))
                index = end + len(close)
                continue
        if text.startswith("$$", index):
            start = index + 2
            end = text.find("$$", start)
            if end >= 0:
                ranges.append((start, end))
                index = end + 2
                continue
        if text[index] == "$" and not _is_escaped(text, index):
            start = index + 1
            end = _find_unescaped_dollar(text, start)
            if end >= 0:
                ranges.append((start, end))
                index = end + 1
                continue
        index += 1
    return ranges


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _find_unescaped_dollar(text: str, start: int) -> int:
    cursor = start
    while cursor < len(text):
        if text[cursor] == "$" and not _is_escaped(text, cursor):
            return cursor
        cursor += 1
    return -1


def _is_in_math_range(ranges: list[tuple[int, int]], offset: int) -> bool:
    return any(start <= offset < end for start, end in ranges)


def _whitespace_collision(
    stage: str,
    string_value: StringValue,
    offset: int,
    raw_escape: RawEscape,
) -> OutputIssue | None:
    if not _is_math_field(stage, string_value.json_pointer):
        return None

    text = string_value.value
    tail = text[offset + 1 :]
    ranges = _math_ranges(text)
    in_math = _is_in_math_range(ranges, offset)
    candidate: str | None = None
    high_confidence = False
    char = raw_escape.character

    if char == "\t":
        if tail.startswith("heta") and _not_ascii_letter(tail, len("heta")):
            candidate = r"\theta"
            high_confidence = in_math
        elif tail.startswith("imes") and _not_ascii_letter(tail, len("imes")):
            candidate = r"\times"
            high_confidence = in_math
        elif tail.startswith("ext{"):
            candidate = r"\text"
            high_confidence = in_math
        elif tail.startswith("o") and _not_ascii_letter(tail, 1):
            candidate = r"\to"
    elif char == "\n" and tail.startswith("eq"):
        candidate = r"\neq"
        high_confidence = in_math and _neq_operand_boundary(tail, len("eq"))
    elif char == "\r":
        if tail.startswith("ight") and tail[len("ight") : len("ight") + 1] in {
            ")",
            "]",
            "}",
            "|",
            ".",
        }:
            candidate = r"\right"
            high_confidence = in_math

    if candidate is None:
        return None

    level = 2 if high_confidence else 3
    return OutputIssue(
        level=level,
        status="rejected" if level == 2 else "warning",
        code=(
            "high_confidence_latex_escape_collision"
            if level == 2
            else "possible_latex_escape_collision"
        ),
        message=(
            f"{raw_escape.spelling!r} may collide with {candidate}."
            if level == 2
            else f"{raw_escape.spelling!r} may be ordinary whitespace or part of {candidate}."
        ),
        json_pointer=string_value.json_pointer,
        raw_offset_chars=raw_escape.raw_offset_chars,
        raw_offset_bytes=raw_escape.raw_offset_bytes,
        raw_escape=raw_escape.spelling,
        decoded_offset=offset,
        codepoint=f"U+{ord(raw_escape.character):04X}",
        candidate_command=candidate,
        location_kind="string_value",
    )


def _not_ascii_letter(text: str, offset: int) -> bool:
    return offset >= len(text) or not (
        text[offset].isascii() and text[offset].isalpha()
    )


def _neq_operand_boundary(tail: str, offset: int) -> bool:
    if offset >= len(tail):
        return True
    char = tail[offset]
    if char in "0123456789{($\\,+-=<>|.":
        return True
    if char.isspace():
        cursor = offset
        while cursor < len(tail) and tail[cursor].isspace():
            cursor += 1
        return cursor < len(tail) and (
            tail[cursor].isascii() and tail[cursor].isalnum()
            or tail[cursor] in "{(\\"
        )
    return False


def _control_character_candidate(char: str, text: str, offset: int) -> str | None:
    tail = text[offset + 1 :]
    if char == "\b":
        if tail.startswith("lacksquare"):
            return r"\blacksquare"
        if tail.startswith("igl"):
            return r"\bigl"
        if tail.startswith("igr"):
            return r"\bigr"
    if char == "\f" and tail.startswith("rac"):
        return r"\frac"
    if char == "\x05" and tail.startswith("rightarrow"):
        return r"\rightarrow"
    return None
