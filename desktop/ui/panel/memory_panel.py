# --------------------------------------------------------------------------
# Info      :   Deliver shared memory commands and change notifications to a desktop page.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Own the page subscription and deferred run writes, not the notes or their revisions.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

from core.memory.review import migrate_proposals
from core.memory.store import MemoryRejected
from desktop.ui.panel.memory_view import MemoryBridge, explain
from desktop.ui.service.platform import AppError

log = logging.getLogger(__name__)
MEMORY_POLL_SECONDS = 1.0


class MemoryPanel:
    def __init__(
        self,
        view: MemoryBridge | None,
        notify: Callable[[dict], None],
        spawn: Callable[[Awaitable], Any],
    ):
        self.view = view
        self._notify = notify
        self._spawn = spawn
        self._version: tuple[int, int] | None = None
        self._poll: asyncio.TimerHandle | None = None
        self._write: asyncio.TimerHandle | None = None
        self._closed = False
        self.commands = {
            "memory." + name: partial(self._call, name)
            for name in ("list", "changes", "create", "update", "forget", "restore", "undo")
        }
        self.commands.update(
            {
                "memory.review": partial(self._call, "review_batch"),
                "memory.reviewApply": self.review_apply,
                "memory.markSeen": self.mark_seen,
            }
        )

    def require_view(self) -> MemoryBridge:
        if self.view is None:
            raise AppError("这个版本没有共享记忆。")
        return self.view

    async def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(getattr(self.require_view(), method), params)
        except MemoryRejected as rejected:
            raise AppError(explain(rejected)) from None

    async def review_apply(self, params: dict[str, Any]) -> dict[str, Any]:
        done = await self._call("review_apply", params)
        self._send({key: done[key] for key in ("latest", "unseen", "seen", "pending")})
        return done

    async def mark_seen(self, params: dict[str, Any]) -> dict[str, Any]:
        seq = params.get("seq")
        state = await asyncio.to_thread(
            self.require_view().mark_seen, seq if type(seq) is int else None
        )
        self._send(state)
        return state

    def _send(self, state: dict) -> None:
        if not self._closed:
            self._notify(state)

    def _initial(self) -> tuple[tuple[int, int], dict]:
        view = self.require_view()
        try:
            migrate_proposals(view.proposals, view.store, view.review, view.learner)
        except Exception:
            log.warning(
                "the suggestions from before could not be moved to the review", exc_info=True
            )
        # A change between these reads will be noticed at the next poll, never silently swallowed.
        return view.store.version(), view.state()

    async def initialize(self) -> dict | None:
        if self.view is None or self._closed:
            return None
        version, state = await asyncio.to_thread(self._initial)
        if not self._closed and self._poll is None:
            self._version = version
            self._schedule_poll()
        return state

    def _schedule_poll(self) -> None:
        self._poll = asyncio.get_running_loop().call_later(MEMORY_POLL_SECONDS, self._watch)

    def _watch(self) -> None:
        self._poll = None
        if self._closed:
            return
        try:
            version = self.require_view().store.version()
            if self._version != version:
                self.changed()
            self._version = version
        finally:
            self._schedule_poll()

    def changed(self) -> None:
        if not self._closed and self.view is not None:
            self._spawn(self._announce())

    async def _announce(self) -> None:
        self._send(await asyncio.to_thread(self.require_view().state))

    def note_run(self, run: str, engine: str, native: str, title: str, project: str) -> None:
        if self._closed or self.view is None or not run:
            return
        if (
            self.view.run_index.note_run(run, engine, native, title, project)
            and self._write is None
        ):
            with contextlib.suppress(RuntimeError):
                self._write = asyncio.get_running_loop().call_later(1.0, self._write_runs)

    def _write_runs(self) -> None:
        self._write = None
        if not self._closed:
            self._spawn(asyncio.to_thread(self.require_view().run_index.flush_runs))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for timer in (self._poll, self._write):
            if timer is not None:
                timer.cancel()
        self._poll = self._write = None
        if self.view is not None:
            self.view.run_index.flush_runs()
