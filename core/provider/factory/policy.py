# --------------------------------------------------------------------------
# Info      :   Factory permission levels in ACP v1 terms.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Spec is an interaction mode, not a replacement permission level.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from typing import Any

from core.provider.sources import SOURCE_BY_ID

MODE_OF_LEVEL = {
    "off": "normal",
    "low": "auto-low",
    "medium": "auto-medium",
    "high": "auto-high",
}
LEVEL_OF_MODE = {mode: level for level, mode in MODE_OF_LEVEL.items()}
DEFAULT_LEVEL = SOURCE_BY_ID["factory"].default_permission


def levels() -> tuple[str, ...]:
    return SOURCE_BY_ID["factory"].permissions


def normalize_level(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text in MODE_OF_LEVEL else LEVEL_OF_MODE.get(text)


def to_native(level: Any) -> str:
    return MODE_OF_LEVEL[normalize_level(level) or DEFAULT_LEVEL]


def level_of(mode: Any) -> str | None:
    return LEVEL_OF_MODE.get(mode) if isinstance(mode, str) else None


_OPTIONS = frozenset(
    (
        "proceed_once",
        "proceed_always",
        "proceed_always_file",
        "proceed_always_tools",
        "proceed_always_server",
        "proceed_auto_run",
        "proceed_auto_run_low",
        "proceed_auto_run_medium",
        "proceed_auto_run_high",
        "proceed_new_session",
        "proceed_new_session_low",
        "proceed_new_session_medium",
        "proceed_new_session_high",
        "proceed_edit",
        "cancel",
    )
)


def option_label(option_id: str, name: str, *, present) -> str:
    return present(f"approval.option.{option_id}") if option_id in _OPTIONS else name
