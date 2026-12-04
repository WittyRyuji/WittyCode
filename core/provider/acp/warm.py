# --------------------------------------------------------------------------
# Info      :   Park and wake one native ACP connection without losing the session identity.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The owner supplies liveness checks and a shared-process release callback.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Serialize session close, wake and settings changes; never dispatch a prompt here."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from core.provider.acp.errors import DevinError

ACP_WARM_SECONDS = 300.0
CLOSE_SECONDS = 5.0
log = logging.getLogger(__name__)


async def close_native(client: Any, sid: str) -> None:
    with contextlib.suppress(DevinError):
        await client.request("session/close", {"sessionId": sid}, timeout=CLOSE_SECONDS)


class WarmConnection:
    def __init__(
        self,
        *,
        quiet: Callable[[], bool],
        session_id: Callable[[], str | None],
        schedule: Callable[[Coroutine[Any, Any, None]], object],
        detach: Callable[[], None],
        release: Callable[[], Awaitable[None]],
    ) -> None:
        self.client: Any = None
        self.parked = False
        self.gate = asyncio.Lock()
        self._timer: asyncio.TimerHandle | None = None
        self._quiet = quiet
        self._session_id = session_id
        self._schedule = schedule
        self._detach = detach
        self._release = release

    def _idle(self) -> bool:
        return not self.parked and self.client is not None and self._quiet()

    def cancel_idle(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def arm_idle(self) -> None:
        if self._timer is None and self._idle():
            self._timer = asyncio.get_running_loop().call_later(ACP_WARM_SECONDS, self._due)

    def _due(self) -> None:
        self._timer = None
        if self._idle():
            self._schedule(self.park())

    async def park(self) -> None:
        async with self.gate:
            if not self._idle():
                return
            client, sid = self.client, self._session_id()
            self.parked = True  # A send racing the close must wait before trying to reload.
            try:
                if client.running and sid:
                    await client.request("session/close", {"sessionId": sid}, timeout=CLOSE_SECONDS)
            except DevinError:
                if client.running:
                    log.warning("Devin did not confirm idle session close; keeping its connection")
                    self.parked = False
                    self.arm_idle()
                    return
            self.client = None
            self._detach()
        await self._release()

    async def wake(self, restore: Callable[[], Awaitable[None]]) -> None:
        if self.parked:
            async with self.gate:
                if self.parked:
                    await restore()
                    self.parked = False
