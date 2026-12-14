# --------------------------------------------------------------------------
# Info      :   What every engine's session controller shares with the application: its state, the…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-12
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""What every engine's session controller shares with the application: its state, the labels the page shows for it, the
answer to a steer, the four settings of an open session, a saved session read without opening it, and the session limit."""

from __future__ import annotations

from dataclasses import dataclass

from core.error.base import ui_text, WittyError

from core.run_state import PLAN, SessionState, SteerOutcome

from core.session.view.transcript import Transcript
from core.session.meter.token_count import Tokens


__all__ = [
    "PLAN",
    "SessionState",
    "SessionLimitError",
    "eviction_message",
    "SteerOutcome",
    "LiveSettings",
    "Peek",
]


def startup_failure(handle: object, failure: type[WittyError], reason: str) -> WittyError:
    error = getattr(handle, "startup_error", None)
    if isinstance(error, WittyError):
        return failure(
            error.reason,
            params=error.params,
            detail=error.detail,
            sent=error.sent,
            backend=error.backend,
        )
    return failure(reason)


class SessionLimitError(WittyError, RuntimeError):
    """Raised when the configured number of open sessions is already reached."""


def eviction_message(title: str, *, reopenable: bool = True) -> str:
    """What the user is told when an idle session is closed to make room for another one."""
    return ui_text("session.evicted_reopen" if reopenable else "session.evicted", title=title)


@dataclass(frozen=True, slots=True)
class LiveSettings:
    """The four settings of an open session, in the engine's own values."""

    model: str
    reasoning: str
    autonomy: str
    mode: str


@dataclass(slots=True)
class Peek:
    """A saved session read without opening it (no process of its own kept): what the cache keeps of it."""

    transcript: Transcript
    title: str | None = None
    settings: LiveSettings | None = None
    usage: Tokens | None = None
    context_used: int | None = None
    window: int | None = None
