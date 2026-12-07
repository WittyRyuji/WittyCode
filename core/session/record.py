# --------------------------------------------------------------------------
# Info      :   Represent the durable session, per-turn state and sidebar row without opening a provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class SavedTurn:
    start: int
    """Index in ``items`` of the turn's first item (its user message)."""
    at: float
    finished: float | None = None
    status: str = "done"
    """``running`` (saved before the turn ended: in a file only when the application did not live to end it) | ``done`` |
    ``limit`` (stopped at the loop's step limit) | ``incomplete`` (the answer was cut short) | ``interrupted`` |
    ``failed``. Any other value reads as ``done``."""
    error: str = ""
    model: str = ""
    note: str = ""
    """What the page said about how the turn ended (``limit``, ``incomplete``, a turn ``recover`` found cut off)."""
    opening: str = ""
    dispatches: list[str] = field(default_factory=list)
    """Fusion display only: opening line and the labels of experts actually sent work this turn."""
    fusion_plan: str = ""
    fusion_outcome: str = ""
    fusion_recovery: bool = False
    fusion_resumed: bool = False
    fusion_task: str = ""
    fusion_kind: str = ""
    fusion_resume_source: str = ""


@dataclass(slots=True)
class SavedSession:
    id: str
    project: str
    title: str = ""
    model: str = ""
    reasoning: str = ""
    autonomy: str = ""
    mode: str = ""
    """``spec`` (Plan) or empty (Auto): the mode the conversation was last in."""
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)
    items: list[dict[str, Any]] = field(default_factory=list)
    turns: list[SavedTurn] = field(default_factory=list)
    tools: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Per ``call_id``: ``{"status": "done" | "error" | "cancelled", "diffs": [...]}``."""
    usage: dict[str, Any] = field(default_factory=dict)
    """Tokens of the whole conversation: ``input``, ``output``, optional ``cacheWrite``, ``cacheRead``."""
    prompt: dict[str, Any] = field(default_factory=dict)
    """The original instructions and their latest rendered state; updates are appended to ``items``."""
    goal: dict[str, Any] = field(default_factory=dict)
    """An unfinished goal checkpoint; reopening never auto-executes it (explicit /goal resume)."""
    plan: dict[str, Any] = field(default_factory=dict)
    """A submitted plan and its approval state; reopening never executes it automatically."""
    fusion: dict[str, Any] = field(default_factory=dict)
    """The session's fixed Fusion policy, expert ownership, and execution checkpoints."""
    requests: list[dict[str, Any]] = field(default_factory=list)
    """The most recent content-free request diagnostics (``harness.diagnostics``)."""
    context_used: int = 0
    recalled: list[str] = field(default_factory=list)
    usage_models: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Known cumulative usage per configured model; absent in older files (do not infer it from the latest model)."""
    origin: dict[str, Any] = field(default_factory=dict)
    """Where a conversation imported from another app came from: ``{"app", "native", "at"}`` (``core/importer``); empty
    for one made here. Written to the file only when set, so files without it read as before."""
    compaction: dict[str, Any] = field(default_factory=dict)
    """The summary the model reads in place of the start of ``items`` (``harness.compact``): ``{"upto", "summary", "at",
    "before", "after", "model", "mechanical"}``, ``upto`` being the index in ``items`` where the unsummarised part begins.
    Empty: the model reads all of ``items``. ``items`` itself is never shortened, the page is rebuilt from all of it."""
    masked: int = 0
    """The index in ``items`` before which retained tool results are sent as their records (``harness.mask``)."""

    @property
    def messages(self) -> int:
        return len(self.turns)


@dataclass(frozen=True, slots=True)
class SavedRow:
    id: str
    project: str
    title: str
    modified_at: float
    messages: int
    model: str = ""
    """The model the conversation was last on (empty in an index written before it was kept)."""
    created_at: float = 0.0
    fusion: bool = False


CANDIDATE = "wc_candidate"
"""Private flag on an unpublished candidate message: kept for the model, never shown as the answer."""
