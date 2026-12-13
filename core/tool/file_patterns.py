# --------------------------------------------------------------------------
# Info      :   Expand bounded brace lists and match globs without unbounded backtracking.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Expand bounded brace lists and match globs without unbounded backtracking."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from core.tool.file_access import IS_WINDOWS
from core.tool.registry import (
    ToolError,
)

MAX_BRACE_STEPS = 2000
MAX_PATTERN_CHARS = 1000


def expand_braces(pattern: str) -> list[str]:
    """``*.{ts,tsx}`` -> ``['*.ts', '*.tsx']``; nested groups work, an unbalanced brace is left alone.

    A pattern that is too long or that would take more than ``MAX_BRACE_STEPS`` expansions comes back unexpanded, and
    its braces are then matched as ordinary characters (so it matches nothing). ``{a,b}`` written 40 times stands for
    2**40 names, which no caller may try to build: this runs inside a permission decision as well.
    """
    if len(pattern) > MAX_PATTERN_CHARS:
        return [pattern]
    budget = [MAX_BRACE_STEPS]
    expanded = _expand_braces(pattern, budget)
    return expanded if expanded is not None else [pattern]


def _expand_braces(pattern: str, budget: list[int]) -> list[str] | None:
    """One brace group expanded, then the rest; None once ``budget`` (shared by the whole expansion) runs out."""
    budget[0] -= 1
    if budget[0] < 0:
        return None
    start = pattern.find("{")
    if start < 0:
        return [pattern]
    depth, parts, cursor = 0, [], start + 1
    for index in range(start, len(pattern)):
        char = pattern[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                parts.append(pattern[cursor:index])
                head, tail = pattern[:start], pattern[index + 1 :]
                out: list[str] = []
                for part in parts:
                    more = _expand_braces(head + part + tail, budget)
                    if more is None:
                        return None
                    out.extend(more)
                return out
        elif char == "," and depth == 1:
            parts.append(pattern[cursor:index])
            cursor = index + 1
    return [pattern]


def has_magic(segment: str) -> bool:
    return any(char in segment for char in "*?[")


def _segment_matcher(segment: str):
    return re.compile(fnmatch.translate(segment), re.IGNORECASE if IS_WINDOWS else 0).match


def _normalise_pattern(pattern: str) -> list[str]:
    text = pattern.strip().replace("\\", "/")
    if not text:
        raise ToolError("tool.arguments", "A glob pattern is empty.")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise ToolError(
            "tool.arguments",
            f"Glob pattern {pattern!r} is absolute. Patterns are relative to `folder`; pass the folder separately.",
        )
    segments = [part for part in text.split("/") if part and part != "."]
    if not segments:
        raise ToolError(
            "tool.arguments",
            f"Glob pattern {pattern!r} selects nothing; name what to match, e.g. '*' or '**/*.py'.",
        )
    return segments


_RUN = "run"
"""A step that stands for any number of items: ``*`` inside a segment, ``**`` across segments."""


def _reachable(steps: list[tuple[str, Any]], indexes: Iterable[int]) -> set[int]:
    """The steps reachable without consuming anything, because a run may stand for nothing."""
    out: set[int] = set()
    stack = list(indexes)
    while stack:
        index = stack.pop()
        if index in out:
            continue
        out.add(index)
        if index < len(steps) and steps[index][0] == _RUN:
            stack.append(index + 1)
    return out


def _walk_steps(
    steps: list[tuple[str, Any]], items: Sequence[Any], fits: Callable[[tuple[str, Any], Any], bool]
) -> bool:
    """Does the state machine ``steps`` match ``items`` from end to end?

    One pass over the items, keeping every step that is still possible. That is what keeps a glob linear: the machine
    never goes back to try another division of the text between two runs.
    """
    live = _reachable(steps, (0,))
    for item in items:
        moved: set[int] = set()
        for index in live:
            if index >= len(steps):
                continue
            step = steps[index]
            if step[0] == _RUN:
                moved.add(index)
            elif fits(step, item):
                moved.add(index + 1)
        if not moved:
            return False
        live = _reachable(steps, moved)
    return len(steps) in live


def _char_ranges(body: str) -> tuple[bool, tuple[tuple[str, str], ...]]:
    """A ``[...]`` class as (negated, ranges); ``a-z`` is a range, anything else stands for itself."""
    negated = body.startswith(("!", "^"))
    if negated:
        body = body[1:]
    ranges: list[tuple[str, str]] = []
    index = 0
    while index < len(body):
        if index + 2 < len(body) and body[index + 1] == "-":
            ranges.append((body[index], body[index + 2]))
            index += 3
        else:
            ranges.append((body[index], body[index]))
            index += 1
    return negated, tuple(ranges)


def _segment_steps(segment: str) -> list[tuple[str, Any]]:
    """One step per ``*`` run, ``?``, ``[...]`` or literal character of one path segment."""
    steps: list[tuple[str, Any]] = []
    index = 0
    while index < len(segment):
        char = segment[index]
        if char == "*":
            while index < len(segment) and segment[index] == "*":
                index += (
                    1  # a run of stars is one step: there is nothing to divide the text between
                )
            steps.append((_RUN, None))
            continue
        if char == "?":
            steps.append(("any", None))
        elif char == "[":
            end = segment.find("]", index + 2)
            if end < 0:
                steps.append(("char", char))
            else:
                steps.append(("class", _char_ranges(segment[index + 1 : end])))
                index = end
        else:
            steps.append(("char", char))
        index += 1
    return steps


def _fits_char(step: tuple[str, Any], char: str) -> bool:
    kind, payload = step
    if kind == "char":
        return payload == char
    if kind == "any":
        return True
    negated, ranges = payload
    return any(low <= char <= high for low, high in ranges) != negated


def _fits_segment(step: tuple[str, Any], part: str) -> bool:
    return _walk_steps(step[1], part, _fits_char)


def _quick_match(pattern: str) -> Callable[[str], bool] | None:
    """A string comparison for the shapes nearly every glob has (``name``, ``*.py``, ``build*``, ``test_*.py``), or None
    when the pattern needs the state machine. A ``*`` never stands for a ``/``, hence the test on the whole text."""
    if "/" in pattern or "[" in pattern or "?" in pattern:
        return None
    head, star, tail = pattern.partition("*")
    if not star:
        return lambda text: text == pattern
    if "*" in tail:
        return None
    least = len(head) + len(tail)
    return (
        lambda text: len(text) >= least
        and text.startswith(head)
        and text.endswith(tail)
        and "/" not in text
    )


def _glob_matcher(pattern: str) -> Callable[[str], bool]:
    """ripgrep-style ``--glob``: ``**`` crosses folders, ``*`` and ``?`` stay inside one path segment, ``[...]`` is a
    character class; case is ignored on Windows.

    Matching cannot backtrack, while the equivalent regular expression could: ``re`` needs 0.7 s for ``("a*" * 12) +
    "b"`` against a 28 character name, and holds the GIL while it tries, which stalls the window from any thread.
    """
    folded = pattern.lower() if IS_WINDOWS else pattern
    last_segment = False
    if folded.startswith("**/") and "/" not in folded[3:] and "**" not in folded[3:]:
        folded, last_segment = (
            folded[3:],
            True,
        )  # ``**/x`` is ``x`` matched against the last segment
    quick = _quick_match(folded)
    parts = folded.split("/")
    steps = [(_RUN, None) if part == "**" else ("segment", _segment_steps(part)) for part in parts]
    if len(parts) > 1 and parts[-1] == "**":
        steps.insert(
            -1, ("segment", [(_RUN, None)])
        )  # ``src/**`` is what is inside src, not src itself

    def matches(text: str) -> bool:
        if IS_WINDOWS:
            text = text.lower()
        if last_segment:
            text = text.rsplit("/", 1)[-1]
        if quick is not None:
            return quick(text)
        return _walk_steps(steps, text.split("/"), _fits_segment)

    return matches


def _file_filter(glob_pattern: str | None):
    if not glob_pattern:
        return None
    rules = []
    for item in expand_braces(glob_pattern.strip().replace("\\", "/")):
        item = item.removeprefix("./").removeprefix("/")
        rules.append((_glob_matcher(item), "/" in item))

    def accepts(rel: str) -> bool:
        base = rel.rsplit("/", 1)[-1]
        return any(matches(rel if anchored else base) for matches, anchored in rules)

    return accepts
