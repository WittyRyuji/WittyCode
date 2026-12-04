# --------------------------------------------------------------------------
# Info      :   The model's explicit, complete plan, submitted for the user's decision.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The model's explicit, complete plan, submitted for the user's decision."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from desktop.core.harness.planning import generation_prompt, parse_plan

NAME = "submit_plan"
DECLARATION: dict[str, Any] = {
    "name": NAME,
    "description": (
        "In Plan mode only, present the complete plan to the user for approval after research and clarification. "
        + generation_prompt("Present the plan in Markdown. ")
        + "The turn stops and the user chooses whether to execute or request revisions. "
        "Do not call it to ask a question."
    ),
    "parameters": {
        "type": "object",
        "properties": {"plan": {"type": "string", "description": "The complete plan in Markdown."}},
        "required": ["plan"],
    },
}


def parse(args: Mapping[str, Any]) -> tuple[str, str]:
    text = args.get("plan")
    if not isinstance(text, str) or not text.strip():
        return "", "Provide the complete plan as a non-empty `plan` string."
    try:
        return parse_plan(text, validate=str), ""
    except ValueError as error:
        return "", str(error)
