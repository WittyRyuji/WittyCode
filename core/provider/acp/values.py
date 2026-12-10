# --------------------------------------------------------------------------
# Info      :   Share primitive ACP decoding across adapters.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Bind to only the current native session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Safe primitive values shared across the ACP binding."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.prompt.interaction import OptionView

OUTPUT_KEEP_CHARS = 64 * 1024
METHOD_NOT_FOUND = -32601


def _text(value: Any) -> str:
    """Return only an actual string from the wire value."""

    return value if isinstance(value, str) else ""


CANCELLED = {"outcome": {"outcome": "cancelled"}}
SCOPED = ("allow_session", "allow_always", "allow_always_global")


def _rejects(option: Mapping[str, Any]) -> bool:
    return str(option.get("kind") or "").startswith("reject") or str(
        option.get("optionId") or ""
    ).startswith("reject")


def option_views(
    options: Any, *, label: Callable[[str, str], str] | None = None
) -> tuple[OptionView, ...]:
    """The buttons for a permission request's ``options``; every option the agent gave is there. The first one that says no
    is the page's ``cancel`` (the value the page and the transcript treat as a refusal); the others keep their ids."""
    shown = label if label is not None else lambda _id, name: name
    views = []
    refused = False
    for option in options or ():
        if not isinstance(option, Mapping) or not isinstance(option.get("optionId"), str):
            continue
        value = option["optionId"]
        name = str(option.get("name") or value)
        if _rejects(option):
            if not refused:
                refused = True
                views.append(OptionView("cancel", shown(value, name), name, "danger"))
                continue
            views.append(OptionView(value, shown(value, name), name, "danger"))
            continue
        views.append(
            OptionView(
                value,
                shown(value, name),
                name,
                "primary"
                if option.get("kind") == "allow_once" or value == "allow_once"
                else "normal",
            )
        )
    return tuple(views)


def selected(option_id: str) -> dict[str, Any]:
    return {"outcome": {"outcome": "selected", "optionId": option_id}}


def reject_option(options: Sequence[Any]) -> str | None:
    """The id that says no (the first option that is a rejection)."""
    for option in options or ():
        if (
            isinstance(option, Mapping)
            and _rejects(option)
            and isinstance(option.get("optionId"), str)
        ):
            return option["optionId"]
    return None


def outcome_for(value: str | None, options: Sequence[Any]) -> dict[str, Any]:
    """The answer to a permission request for what the page chose; no choice (``None``: the prompt expired) is a
    cancellation, and so is a refusal when Devin offered no option to refuse with."""
    if value is None:
        return CANCELLED
    if value == "cancel":
        rejected = reject_option(options)
        return selected(rejected) if rejected else CANCELLED
    return selected(value)
