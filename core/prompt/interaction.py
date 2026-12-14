# --------------------------------------------------------------------------
# Info      :   Display models for permission and AskUser requests: labels, commands, diffs.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Display models for permission and AskUser requests: labels, commands, diffs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from core.error.base import ui_text
from core.tool.diffs import FileDiff


@dataclass(frozen=True, slots=True)
class OptionView:
    value: str
    label: str
    original: str
    tone: str  # "primary" | "danger" | "normal"


APPROVAL_OPTIONS: tuple[OptionView, ...] = (
    OptionView("proceed_once", "approval.option.proceed_once", "accept", "primary"),
    OptionView("proceed_always", "approval.option.allow_session", "acceptForSession", "normal"),
    OptionView("cancel", "approval.option.cancel", "decline", "danger"),
)
"""The approval buttons of the engines that answer once / for the session / no (the own loop's)."""


@dataclass(frozen=True, slots=True)
class ActionView:
    kind: str
    tool_use_id: str
    tool_name: str
    title: str
    path: str | None = None
    command: str | None = None
    impact: str | None = None
    reason: str | None = None
    diffs: tuple[FileDiff, ...] = ()
    markdown: str | None = None


class ChoiceKey(str):
    """A built-in option with a stable answer value, never a supplier's literal choice."""

    def __new__(cls, key: str, *, value: str = "", **values: object):
        option = super().__new__(cls, value or key)
        option.key, option.values = key, values
        return option


@dataclass(frozen=True, slots=True)
class QuestionView:
    index: int
    topic: str
    question: str
    options: tuple[str, ...]
    multi_select: bool

    def display_answer(self, answer: str) -> str:
        for option in self.options:
            if isinstance(option, ChoiceKey) and option == answer:
                return ui_text(option.key, **option.values)
        return answer


class PromptStatus(str, Enum):
    PENDING = "pending"
    ANSWERED = "answered"
    RESOLVED = "resolved"
    """Settled by the engine (the call ended) without an answer from us."""
    EXPIRED = "expired"
    """The turn ended, was interrupted, or the session closed while the prompt was open."""


@dataclass(eq=False)
class PermissionPrompt:
    id: str
    tool_use_ids: tuple[str, ...]
    actions: tuple[ActionView, ...]
    options: tuple[OptionView, ...]
    status: PromptStatus = PromptStatus.PENDING
    selected: str | None = None
    version: int = 0
    kind: ClassVar[str] = "permission"


@dataclass(eq=False)
class QuestionPrompt:
    id: str
    tool_call_id: str
    questions: tuple[QuestionView, ...]
    status: PromptStatus = PromptStatus.PENDING
    answers: tuple[str, ...] | None = None
    version: int = 0
    who: str = ""
    """The actual asker, captured when asked rather than inferred from a later model selection."""
    options_only: bool = False
    source: str = ""
    kind: ClassVar[str] = "question"


def answer_text(answer: str | Sequence[str]) -> str:
    return answer if isinstance(answer, str) else ", ".join(answer)
