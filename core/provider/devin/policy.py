# --------------------------------------------------------------------------
# Info      :   The page's Devin permission levels, and the approval buttons, in ACP terms.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The page's Devin permission levels, and the approval buttons, in ACP terms.

A Devin session has a *mode* (``session/set_mode``; also the ``mode`` config option) and that is its permission level:

========  ===============  ==========================================================================
level     ACP mode         what Devin says it is
========  ===============  ==========================================================================
ask       ``ask``          Answer questions without code changes
plan      ``plan``         Plan changes before implementing
code      ``accept-edits`` Write and edit code (the CLI's default; it asks before running commands)
smart     ``smart``        Auto-approve actions the model judges safe
full      ``bypass``       Auto-approve all tool calls (unless the organization's policy requires approval)
========  ===============  ==========================================================================

Approvals arrive as ``session/request_permission`` with the options Devin offers for that tool call (``allow_once``,
``allow_session``, ``allow_always``, ``switch_bypass``, ``reject_once``; the names are English and say what the choice
covers, e.g. "Yes, allow edits in D:\\x (this session)"). The page shows every option Devin gave, with localized wording for the
ids known, and answers with the id chosen; a prompt that expires unanswered (the turn was stopped, the session closed,
the process gone) is answered ``cancelled``.
"""

from __future__ import annotations

from typing import Any

from core.provider.acp.values import SCOPED
from core.provider.sources import SOURCE_BY_ID

MODE_OF_LEVEL: dict[str, str] = {
    "ask": "ask",
    "plan": "plan",
    "code": "accept-edits",
    "smart": "smart",
    "full": "bypass",
}
LEVEL_OF_MODE: dict[str, str] = {mode: level for level, mode in MODE_OF_LEVEL.items()}
DEFAULT_LEVEL = SOURCE_BY_ID["devin"].default_permission

_OPTION_KEYS = {
    "allow_once": "approval.option.proceed_once",
    "allow_session": "approval.option.allow_session",
    "allow_always": "approval.option.allow_always",
    "allow_always_global": "approval.option.allow_always_global",
    "switch_bypass": "approval.option.switch_bypass",
    "reject_once": "approval.option.cancel",
    "reject_always": "approval.option.reject_always",
}


def normalize_level(value: Any) -> str | None:
    """A permission level from the page's or Devin's spelling; ``None`` for anything else."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text in MODE_OF_LEVEL:
        return text
    return LEVEL_OF_MODE.get(text)


def to_native(level: Any) -> str:
    return MODE_OF_LEVEL[normalize_level(level) or DEFAULT_LEVEL]


def level_of(mode: Any) -> str | None:
    return LEVEL_OF_MODE.get(mode) if isinstance(mode, str) else None


def option_label(option_id: str, name: str, *, present) -> str:
    """Retain the native description of the exact command or folder being authorized."""
    if option_id not in _OPTION_KEYS:
        return name
    label = present(_OPTION_KEYS[option_id])
    if option_id in SCOPED and name.strip():
        detail = name.strip()
        if detail.lower().startswith("yes, "):
            detail = detail[5:]
        return present("approval.scope", label=label, detail=detail)
    return label


def levels() -> tuple[str, ...]:
    return SOURCE_BY_ID["devin"].permissions
