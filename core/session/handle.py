# --------------------------------------------------------------------------
# Info      :   What every engine's conversation handle shares with the application.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Neutral: no model loop, provider, Fusion or desktop import, so native adapters reuse it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""What every engine's conversation handle shares with the application.

The own loop's ``HarnessSession`` and the native ``AcpSession`` are both a ``SessionHandle``:
listeners, background work, the open/busy/evicted questions, the title the sidebar shows, and the
steps of opening, closing and reconnecting. Those steps are the engine's ``lifecycle`` owner
(``core/session/service.py`` for the own loop, ``core/provider/acp/connection.py`` for ACP); the states
they move through are ``core/session/lifecycle.py``. An engine's class keeps only its own fields
and what its protocol needs.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from core.session.state import SessionState
from core.session.turn.record import Turn

log = logging.getLogger(__name__)


class SessionHandle:
    """Shared behaviour over the fields the engine's dataclass declares: ``state``, ``transcript``,
    ``saved_title``, ``eviction_notice``, ``_listeners``, ``_background`` and ``lifecycle``."""

    # ------------------------------------------------------------------ listeners

    def add_listener(self, callback: Callable[[Any, str], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[Any, str], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _tell_listeners(self, kind: str) -> None:
        for callback in list(self._listeners):
            try:
                callback(self, kind)
            except Exception:
                log.exception("session listener failed")

    def notify(self, kind: str) -> None:
        self._tell_listeners(kind)
        self.manager.notify_session(self, kind)

    def changed(self) -> None:
        self.notify("changed")

    # ------------------------------------------------------------------ background work

    def spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background_done)
        return task

    def _background_done(self, task: asyncio.Task[Any]) -> None:
        self._background.discard(task)

    # ------------------------------------------------------------------ what the application asks

    @property
    def current_turn(self) -> Turn | None:
        """The turn that owns execution, including while stop or settlement is in progress."""
        return self._turn

    @property
    def busy(self) -> bool:
        return self.state is SessionState.RUNNING

    @property
    def evicted(self) -> bool:
        return bool(self.eviction_notice)

    @property
    def is_open(self) -> bool:
        return self.state in (SessionState.OPENING, SessionState.READY, SessionState.RUNNING)

    @property
    def title(self) -> str:
        return self.content_title or self.manager.present("sidebar.new")

    @property
    def content_title(self) -> str:
        """The name available to an archive or index, without the sidebar placeholder."""
        return self.transcript.title or self._stored_title() or self.saved_title or ""

    def _stored_title(self) -> str:
        """The name a saved conversation keeps (none by default)."""
        return ""

    async def retract_input(self, input_id: str) -> bool:
        """A native owner overrides this when it can cancel a pending SDK input."""
        return False

    # ------------------------------------------------------------------ opening, closing, reconnecting

    async def open_new(self) -> None:
        await self.lifecycle.open_new()

    async def open_saved(self, **options: Any) -> None:
        await self.lifecycle.open_saved(**options)

    async def close(self) -> None:
        await self.lifecycle.close()

    async def reconnect(self) -> None:
        await self.lifecycle.reconnect()
