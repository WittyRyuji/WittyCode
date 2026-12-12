# --------------------------------------------------------------------------
# Info      :   Tool categories, one-line input descriptions and the Chinese summary formats.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Tool categories, one-line input descriptions and the Chinese summary formats.

Everything here is pure string formatting so it can be unit-tested and shared
by the live reducer, the history loader and the HTML renderer.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping


from core.tool.description import Category


CATEGORY_LABELS: dict[Category, str] = {
    Category.READ: "读取",
    Category.EDIT: "编辑",
    Category.COMMAND: "命令",
    Category.PLAN: "计划",
    Category.ASK: "提问",
    Category.MEMORY: "记忆",
    Category.OTHER: "其他",
}
CATEGORY_ORDER: tuple[Category, ...] = tuple(Category)


def count_categories(categories: Iterable[Category]) -> dict[Category, int]:
    return dict(Counter(categories))


def counts_text(counts: Mapping[Category, int]) -> str:
    """``读取 3 · 编辑 2 · 命令 3`` in fixed category order, zero counts omitted."""
    return " · ".join(
        f"{CATEGORY_LABELS[category]} {counts[category]}"
        for category in CATEGORY_ORDER
        if counts.get(category)
    )


def steps_text(steps: int, counts: Mapping[Category, int]) -> str:
    """``8 步 · 读取 3 · 编辑 2 · 命令 3``."""
    detail = counts_text(counts)
    return f"{steps} 步 · {detail}" if detail else f"{steps} 步"


def format_duration(seconds: float | None) -> str:
    """``5.4 秒`` / ``25 秒`` / ``2 分 05 秒`` / ``1 小时 02 分``."""
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return "—"
    if seconds < 9.95:
        return f"{seconds:.1f} 秒"
    total = int(round(seconds))
    if total < 60:
        return f"{total} 秒"
    if total < 3600:
        minutes, secs = divmod(total, 60)
        return f"{minutes} 分 {secs:02d} 秒"
    hours, rest = divmod(total, 3600)
    return f"{hours} 小时 {rest // 60:02d} 分"


def turn_summary_text(seconds: float | None, steps: int) -> str:
    """``用时 2 分 05 秒 · 12 步`` (the step part is left out when there were no tool calls)."""
    text = f"用时 {format_duration(seconds)}"
    return f"{text} · {steps} 步" if steps else text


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


WORKING_STATE_LABELS: dict[str, str] = {
    "idle": "空闲",
    "thinking": "正在思考…",
    "streaming_assistant_message": "正在生成回复…",
    "waiting_for_tool_confirmation": "等待你的确认",
    "executing_tool": "正在执行工具…",
    "compacting_conversation": "正在压缩上下文…",
}


def working_label(state: str | None, *, stopping: bool = False) -> str:
    """Chinese label for an engine's working state."""
    if stopping:
        return "正在停止…"
    return WORKING_STATE_LABELS.get(state or "", "处理中…")
