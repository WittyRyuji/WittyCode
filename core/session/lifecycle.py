# --------------------------------------------------------------------------
# Info      :   Session states every engine shares: close once, give up, lose and regain the connection.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Neutral: no model loop, provider, Fusion or desktop import, so native adapters reuse it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Session states every engine shares: close once, give up, lose and regain the connection.

``HandleLifecycle`` moves one execution handle between ``OPENING``, ``READY``, ``DEAD`` and
``CLOSED`` and tells its listeners. What an engine has to release (a process, a native session,
an archive lock) stays with the engine and is passed in as steps; this owner only orders them,
records the error the user sees and never resends a message. The own loop's session service and
the native ACP adapter both use it, so neither depends on the other.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from core.error.base import WittyError, message_key
from core.session.state import SessionState

Step = Callable[[], None]


def _nothing() -> None:
    return None


class HandleLifecycle:
    def __init__(self, host: Any, *, present: Callable[..., str] = message_key) -> None:
        self.host = host
        self.present = present
        self._close_task: asyncio.Future[None] | None = None

    async def close(self, run: Callable[[], Awaitable[None]], *, first: Step = _nothing) -> None:
        """Close once: later callers wait for the same close; ``first`` runs before it is scheduled."""
        if self._close_task is None:
            self.host.close_requested = True
            first()
            self._close_task = asyncio.ensure_future(run())
        await asyncio.shield(self._close_task)

    def closed(
        self, *, before: Step = _nothing, release: Step = _nothing, after: Step = _nothing
    ) -> None:
        """The handle is gone. ``before`` runs while it is still open, ``release`` once it is
        ``CLOSED`` but before listeners hear of it, ``after`` once they have."""
        host = self.host
        before()
        host.state = SessionState.CLOSED
        release()
        host.notify("state")
        after()

    def abandoned(
        self,
        message: str,
        *,
        before: Step = _nothing,
        release: Step = _nothing,
        after: Step = _nothing,
    ) -> None:
        """Opening failed before there was anything to close."""
        if message:
            self.host.last_error = message
        self.closed(before=before, release=release, after=after)

    def give_up(self, message: str, *, failure: WittyError | None = None) -> None:
        """A reconnect that failed or was cancelled: still ``DEAD``, with a way back."""
        host = self.host
        host.state = SessionState.DEAD
        host.last_error = message
        host.transcript.add_error(message, recoverable=True, failure=failure)
        host.notify("state")
        host.changed()

    def lost(
        self,
        error_text: str,
        turn: Any,
        *,
        end_turn: Callable[[Any], None],
        failure: WittyError | None = None,
    ) -> None:
        """The connection is gone: fail the turn it was running (or note it) and offer reconnecting."""
        host = self.host
        host.state = SessionState.DEAD
        host.last_error = error_text
        message = self.present("session.lost", failure=error_text)
        if turn is not None and host.transcript.active_turn is turn:
            host.transcript.fail_turn(message, recoverable=True, failure=failure)
        else:
            host.transcript.add_error(message, recoverable=True, failure=failure)
        if turn is not None:
            end_turn(turn)
        host.notify("state")
        host.changed()

    async def reconnect(
        self,
        restore: Callable[[], Awaitable[None]] | None = None,
        *,
        describe: Callable[[BaseException], str] = str,
    ) -> None:
        """``DEAD`` back to ``READY``. Without ``restore`` there is no process to start again."""
        host = self.host
        if host.state is not SessionState.DEAD or host.close_requested:
            return
        if restore is None:
            host.state = SessionState.READY
            host.notify("state")
            host.changed()
            return
        host.transcript.resolve_recoverable_errors()
        host.transcript.add_notice(self.present("session.reconnecting"))
        host.state = SessionState.OPENING
        host.notify("state")
        host.changed()
        try:
            await restore()
        except asyncio.CancelledError:
            if not host.close_requested:
                self.give_up(self.present("session.reconnect_cancelled"))
            raise
        except Exception as error:
            if not host.close_requested:
                self.give_up(
                    self.present("session.reconnect_failed", failure=describe(error)),
                    failure=error if isinstance(error, WittyError) else None,
                )
            return
        if host.close_requested:
            return
        host.state = SessionState.READY
        host.transcript.add_notice(self.present("session.reconnected"))
        host.notify("state")
        host.changed()
