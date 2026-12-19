# --------------------------------------------------------------------------
# Info      :   Localized tool descriptions, working states and turn summaries.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Localized tool descriptions, working states and turn summaries.

Render both live and archived tool inputs in the current interface language.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping


from typing import Any

from core.tool.description import (
    Category,
    clip,
    display_path,
    first_line,
    memory_tool,
    parse_todos,
    patch_files,
    questionnaire_questions,
    tool_category,
)
from desktop.localization.messages import message


CATEGORY_ORDER: tuple[Category, ...] = tuple(Category)


def count_categories(categories: Iterable[Category]) -> dict[Category, int]:
    return dict(Counter(categories))


def counts_text(counts: Mapping[Category, int]) -> str:
    """``读取 3 · 编辑 2 · 命令 3`` in fixed category order, zero counts omitted."""
    return " · ".join(
        f"{message('activity.' + category.value)} {counts[category]}"
        for category in CATEGORY_ORDER
        if counts.get(category)
    )


def steps_text(steps: int, counts: Mapping[Category, int]) -> str:
    """``8 步 · 读取 3 · 编辑 2 · 命令 3``."""
    detail = counts_text(counts)
    label = message("activity.step" if steps == 1 else "activity.steps", count=steps)
    return f"{label} · {detail}" if detail else label


def format_duration(seconds: float | None) -> str:
    """``5.4 秒`` / ``25 秒`` / ``2 分 05 秒`` / ``1 小时 02 分``."""
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return "—"
    if seconds < 9.95:
        return message("activity.seconds", seconds=f"{seconds:.1f}")
    total = int(round(seconds))
    if total < 60:
        return message("activity.seconds", seconds=total)
    if total < 3600:
        minutes, secs = divmod(total, 60)
        return message("activity.minutes", minutes=minutes, seconds=f"{secs:02d}")
    hours, rest = divmod(total, 3600)
    return message("activity.hours", hours=hours, minutes=f"{rest // 60:02d}")


def turn_summary_text(seconds: float | None, steps: int) -> str:
    """``用时 2 分 05 秒 · 12 步`` (the step part is left out when there were no tool calls)."""
    text = message("activity.elapsed", duration=format_duration(seconds))
    return f"{text} · {steps_text(steps, {})}" if steps else text


def _scaled(number: float, limit: float, suffix: str) -> tuple[str, float]:
    scaled = number / limit
    text = f"{scaled:.1f}" if abs(scaled) < 100 else f"{scaled:.0f}"
    return text.removesuffix(".0") + suffix, abs(float(text))


def format_count(value: float | None) -> str:
    """Compact token count: ``932``, ``17.6k``, ``91k``, ``1.2M``."""
    if value is None or not math.isfinite(value):
        return "—"
    number = float(value)
    if abs(number) < 1e3:
        return str(int(round(number)))
    if abs(number) < 1e6:
        text, magnitude = _scaled(number, 1e3, "k")
        if magnitude < 1000:
            return text
    return _scaled(number, 1e6, "M")[0]  # also catches 999.96k, which rounds up to 1000k


def format_credits(value: float | None) -> str:
    """Whole credits, except that small amounts keep one decimal (a cheap turn costs a few credits)."""
    if value is None or not math.isfinite(value):
        return "—"
    if abs(value) < 100 and value != int(value):
        return f"{value:.1f}".rstrip("0").rstrip(".")
    return format_count(value)


WORKING_STATE_KEYS: dict[str, str] = {
    "idle": "working.idle",
    "thinking": "activity.thinking_now",
    "streaming_assistant_message": "working.streaming_assistant_message",
    "waiting_for_tool_confirmation": "working.waiting_for_tool_confirmation",
    "executing_tool": "working.executing_tool",
    "compacting_conversation": "working.compacting_conversation",
}


def working_label(state: str | None, *, stopping: bool = False) -> str:
    """The current language label for an engine's working state."""
    if stopping:
        return message("working.stopping")
    return message(WORKING_STATE_KEYS.get(state or "", "working.busy"))


def _string(data: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _patch_text(data: Mapping[str, Any]) -> str:
    for value in data.values():
        if isinstance(value, str) and ("*** Begin Patch" in value or "\n@@" in value):
            return value
    return ""


def describe_input(name: str, data: Mapping[str, Any]) -> str:
    """One-line, human-oriented description of a tool call's input (empty while it streams)."""
    if not data:
        return ""
    category = tool_category(name)
    memory = memory_tool(name)
    if memory == "memory_write":
        return message("activity.memory_title", title=clip(_string(data, "title"), 80))
    if memory == "memory_search":
        return message(
            "activity.memory_query",
            query=clip(_string(data, "query"), 80) or message("activity.recent_memory"),
        )
    if memory:
        return message("activity." + memory, id=_string(data, "id"))
    if name == "Read":
        text = display_path(_string(data, "file_path", "path"))
        offset, limit = data.get("offset"), data.get("limit")
        if isinstance(offset, int) and isinstance(limit, int):
            text = message("activity.lines", path=text, start=offset, end=offset + limit)
        elif isinstance(offset, int):
            text = message("activity.from_line", path=text, start=offset)
        return text
    if name == "LS":
        return display_path(_string(data, "directory_path", "path")) or "."
    if name == "Glob":
        patterns = data.get("patterns")
        if isinstance(patterns, (list, tuple)):
            text = ", ".join(str(item) for item in patterns)
        else:
            text = str(patterns or "")
        folder = _string(data, "folder")
        return clip(f"{text} · {display_path(folder, 40)}" if folder else text, 120)
    if name == "Grep":
        pattern = _string(data, "pattern")
        where = _string(data, "path", "glob_pattern")
        text = f"“{clip(pattern, 60)}”"
        return f"{text} · {display_path(where, 48)}" if where else text
    if name == "Execute" or category is Category.COMMAND:
        return first_line(_string(data, "command"), 140) or _string(data, "summary")
    if category is Category.PLAN:
        todos = parse_todos(data.get("todos"))
        if not todos:
            return ""
        done = sum(1 for entry in todos if entry.status == "completed")
        active = next((entry.text for entry in todos if entry.status == "in_progress"), "")
        text = message("activity.completion", done=done, total=len(todos))
        return f"{text} · {clip(active, 60)}" if active else text
    if name == "AskUser":
        questions = questionnaire_questions(_string(data, "questionnaire"))
        if not questions:
            return ""
        more = message("activity.questions", count=len(questions)) if len(questions) > 1 else ""
        return clip(questions[0], 100) + more
    if name == "ApplyPatch":
        files = patch_files(_patch_text(data))
        if files:
            path = display_path(files[0])
            return (
                message("activity.patch_files", first=path, count=len(files))
                if len(files) > 1
                else path
            )
    if category is Category.EDIT:
        return display_path(_string(data, "file_path", "path"))
    if name == "Task":
        return clip(_string(data, "description", "subagent_type", "prompt"), 120)
    if name == "FetchUrl":
        return clip(_string(data, "url"), 120)
    if name == "WebSearch":
        return clip(_string(data, "query"), 120)
    if name == "Skill":
        return _string(data, "skill")
    if name == "ExitSpecMode":
        return clip(_string(data, "title"), 120)
    for value in data.values():
        if isinstance(value, str) and value.strip():
            return first_line(value, 100)
    return ""
