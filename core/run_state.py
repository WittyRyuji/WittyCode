# --------------------------------------------------------------------------
# Info      :   Lifecycle values shared by independent model and native session handles.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Importing these values must not initialize a provider, session or execution engine.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

PLAN = "spec"


class SessionState(str, Enum):
    OPENING = "opening"
    READY = "ready"
    RUNNING = "running"
    DEAD = "dead"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class SteerOutcome:
    """What became of a message given to a running turn."""

    ok: bool
    over: bool = False
    """The turn was already over: the message was not given to anything (it can go as a message of its own)."""
    reason: str = ""
    params: dict[str, int] = field(default_factory=dict)
