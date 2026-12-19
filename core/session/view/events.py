# --------------------------------------------------------------------------
# Info      :   Fold execution events into the current session before notifying a consumer.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Unpublished restores and candidate bindings must not register a second conversation or contribute usage.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import partial
from typing import Literal

from core.provider.sources import OWN_ENGINE
from core.session.binding.live import LiveSession
from core.session.state import SessionState


@dataclass(frozen=True)
class SessionChange:
    session: LiveSession
    kind: str
    opened: bool = False
    selected: bool = False
    first: Literal["retained", "unsent"] | None = None
    detached: bool = False


class SessionEvents:
    def __init__(self, sessions, *, adopt, candidates, model_id, follow):
        self._sessions, self._adopt = sessions, adopt
        self._candidates = candidates
        self._model_id, self._follow = model_id, follow

    def account(self, session) -> None:
        # An explicit handoff checkpoint includes the old model's final summary before rebinding.
        if self._sessions.owns(session):
            session.ledger.observe(session.controller, partial(self._model_id, session.engine))

    def receive(self, source, kind: str) -> SessionChange | None:
        if self._candidates.retired(source):
            return None
        sessions = self._sessions
        session = sessions.for_handle(source)
        opened = session is None
        if opened and (
            not sessions.available(source)
            or sessions.restoring(
                getattr(source, "engine", OWN_ENGINE), getattr(source, "session_id", None)
            )
            or self._candidates.capture(source)
        ):
            return None
        if kind == "evicted":
            return SessionChange(session, kind) if session is not None else None
        if session is None:
            if source.state is SessionState.CLOSED:
                return None
            session = self._adopt(source)
        selected = opened and sessions.admitted(source.transcript) is source
        if not session.switching:
            self.account(session)
        if source.state is SessionState.CLOSED:
            if session.switching or not sessions.release(session):
                return None
            self._candidates.forget(source)
            return SessionChange(session, kind, detached=True)
        first = session.first_dispatch()
        if first == "retained":
            session.retain()
        session.restore_prefix()
        if source.state is SessionState.RUNNING:
            session.queue.ran = True
        elif session.queue or session.queue.ran:
            asyncio.get_running_loop().call_soon(self._follow, session, source)
        return SessionChange(session, kind, opened=opened, selected=selected, first=first)
