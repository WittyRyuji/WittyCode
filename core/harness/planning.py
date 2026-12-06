# --------------------------------------------------------------------------
# Info      :   Share plan generation guidance and parsing without granting authority.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Callers supply the format and retain their own plan lifecycle.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Provider-independent plan generation and validation for both conversation types."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, TypeVar

_Plan = TypeVar("_Plan")
MAX_PLAN_CHARS = 100_000


def generation_prompt(format_hint: str) -> str:
    """Use the same planning goal regardless of which lifecycle will consume the plan."""

    return (
        "State the outcome, concrete changes, order, checks and unresolved matters. "
        "Base the plan on observations and label assumptions. Producing the plan does not "
        "authorize execution. " + format_hint
    )


def _unfenced(text: str) -> str:
    """A structured answer wrapped in one Markdown code fence (```json ... ```) is the object inside."""
    lines = text.splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return text


def parse_plan(
    value: object,
    *,
    validate: Callable[[Any], _Plan],
    structured: bool = False,
) -> _Plan:
    """Decode a bounded plan and apply the caller's format-specific rules."""

    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("A plan must not be empty.")
        if len(text) > MAX_PLAN_CHARS:
            raise ValueError(
                "The plan is too long; reduce it without omitting necessary decisions."
            )
        return validate(json.loads(_unfenced(text)) if structured else text)
    if structured and isinstance(value, dict):
        if len(json.dumps(value, ensure_ascii=False, allow_nan=False)) > MAX_PLAN_CHARS:
            raise ValueError(
                "The plan is too long; reduce it without omitting necessary decisions."
            )
        return validate(value)
    raise ValueError("A plan must be non-empty Markdown or, for structured plans, a JSON object.")
