# --------------------------------------------------------------------------
# Info      :   Decode bounded source files and preserve their encoding in read and edit operations.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Decode bounded source files and preserve their encoding in read and edit operations."""

from __future__ import annotations

import codecs
from dataclasses import dataclass

from core.tool.registry import (
    ToolError,
)

MAX_READ_BYTES = 5 * 1024 * 1024


GREP_TEXT_CHARS = 500
BINARY_PROBE = 8192


@dataclass(frozen=True)
class _Decoded:
    text: str
    codec: str
    bom: bytes
    lossy: bool
    ambiguous: bool = False


def _is_binary(data: bytes) -> bool:
    if data.startswith(codecs.BOM_UTF32_LE):
        return True
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return False
    return b"\0" in data


def _decode(data: bytes, encoding: str | None = None) -> _Decoded:
    bom, codec = b"", "utf-8"
    for candidate, name in (
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if data.startswith(candidate):
            bom, codec = candidate, name
            data = data[len(candidate) :]
            break
    if encoding and not bom:
        try:
            return _Decoded(data.decode(encoding), encoding, b"", False)
        except (UnicodeDecodeError, LookupError) as error:
            raise ToolError(
                "tool.format",
                f"The file is not valid {encoding}; choose the correct read_file encoding before editing.",
            ) from error
    try:
        return _Decoded(data.decode(codec), codec, bom, False)
    except UnicodeDecodeError:
        if not bom:
            try:
                return _Decoded(data.decode("gb18030"), "gb18030", b"", False, True)
            except UnicodeDecodeError:
                pass
        return _Decoded(data.decode(codec, "replace"), codec, bom, True)


def _split_lines(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _cut(line: str, limit: int) -> str:
    return (
        line
        if len(line) <= limit
        else f"{line[:limit]} … [line truncated: {len(line) - limit} more characters]"
    )


def _cut_text(line: str) -> str:
    return (
        line
        if len(line) <= GREP_TEXT_CHARS
        else f"{line[:GREP_TEXT_CHARS]} … [{len(line) - GREP_TEXT_CHARS} more characters]"
    )
