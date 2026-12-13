# --------------------------------------------------------------------------
# Info      :   Persist and archive a Session in write order.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Do not run providers or tools from a persistence path.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Persist and archive a Session in write order."""

from __future__ import annotations

import asyncio
import logging
import contextlib
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from core.session.archive.mirror import ArchiveMirror
from core.harness.errors import WittyHarnessError
from core.session.record.store import FIRST_PROMPT
from core.session.checkpoint.repair import paired
from core.session.record.saved import SavedSession

log = logging.getLogger(__name__)

SAVE_DELAY_SECONDS = 2.0
_CHECKPOINT_WRITERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="witty-checkpoint")


@dataclass(slots=True)
class _Checkpoint:
    writing: Future[None]
    archive: Callable[[], None] | None
    error: OSError | None = None
    settled: bool = False


@dataclass(frozen=True, slots=True)
class WriteState:
    record: SavedSession
    active_turn: bool
    visible_turns: bool
    closing: bool
    closed: bool


class CheckpointWriter:
    """One physical id, lock and ordered write lane. Only the owner thread publishes a durable snapshot."""

    def __init__(
        self,
        store,
        sid: str,
        *,
        view: Callable[[], WriteState],
        snapshot: Callable[[], SavedSession],
        archive: ArchiveMirror,
        notice,
        spawn,
    ):
        self._store, self._sid, self._view, self._snapshot = store, sid, view, snapshot
        self._archive, self._notice, self._spawn = archive, notice, spawn
        self._lock = self._timer = None
        self._checkpoint: _Checkpoint | None = None
        self.written = self.failed = False

    @property
    def writing(self) -> bool:
        return self._checkpoint is not None

    def flush(self):
        if self._checkpoint is not None:
            self._finish_checkpoint(self._checkpoint)

    def claim(self) -> None:
        try:
            self._lock = self._store.claim(self._sid)
        except OSError as error:
            raise WittyHarnessError("harness.session.locked", sent="no") from error

    def release(self) -> None:
        if self._lock is not None:
            self._store.release(self._lock)
            self._lock = None

    def schedule(self) -> None:
        if self._timer is not None or not self._view().record.turns or self._view().closing:
            return

        def launch() -> None:
            self._timer = None
            if not self._view().closing:
                self._spawn(self.durable())

        with contextlib.suppress(RuntimeError):
            self._timer = asyncio.get_running_loop().call_later(SAVE_DELAY_SECONDS, launch)

    def _prepare_save(self, *, title_only: bool = False) -> bool | None:
        view = self._view()
        if title_only and not self.written:
            return False  # The side request must never create the conversation.
        if not title_only and self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self.written and FIRST_PROMPT not in view.record.origin:
            acp = view.record.origin.get("fusionAcp")
            if view.active_turn and isinstance(acp, dict) and acp.get("promptAttempted") is True:
                # The ACP bridge sets this only at its durable dispatch boundary.
                view.record.origin[FIRST_PROMPT] = True
            elif not (
                any(t.finished is not None for t in view.record.turns)
                or view.record.goal
                and not view.visible_turns
            ):
                return True  # settings, Fusion configuration and local turn setup are not archives
        if not title_only:
            self._archive.begin()
        return None

    def _save_error(self, error: OSError, *, title_only: bool = False) -> None:
        if title_only:
            log.warning("could not checkpoint the optional title", exc_info=error)
            return
        if not self.written:
            self._view().record.origin.pop(FIRST_PROMPT, None)
        log.warning("could not save the conversation", exc_info=error)
        if not self.failed:
            self.failed = True
            self._notice(
                WittyHarnessError("harness.checkpoint.write_failed", detail={"errno": error.errno})
            )

    def _finish_checkpoint(self, pending: _Checkpoint) -> None:
        if pending.settled:
            return
        try:
            pending.writing.result()
        except OSError as error:
            pending.error = error
            self._save_error(error)
        else:
            self.written = True
            self.failed = False
            if pending.archive is not None:
                pending.archive()
        finally:
            pending.settled = True
            if self._checkpoint is pending:
                self._checkpoint = None

    async def _wait_checkpoint(self, pending: _Checkpoint) -> None:
        waiting = asyncio.wrap_future(pending.writing)
        cancelled = None
        while True:
            try:
                await asyncio.shield(waiting)
                break
            except asyncio.CancelledError as error:
                # Even repeated stop/close requests must not let a rollback overtake this write.
                if waiting.cancelled():
                    raise
                cancelled = error
            except OSError:
                break  # publish the failure exactly once on the event loop below
        self._finish_checkpoint(pending)
        if cancelled is not None:
            raise cancelled

    async def replacement(self) -> None:
        """An unpublished replacement must finish its disk write even if the switch is cancelled."""
        await self._write(replacement=True, required=True)

    async def durable(self, *, required: bool = False) -> bool:
        return await self._write(replacement=False, required=required)

    async def _write(self, *, replacement: bool, required: bool) -> bool:
        while self._checkpoint is not None:
            await self._wait_checkpoint(self._checkpoint)
        if self._view().closed:
            if replacement:
                raise WittyHarnessError("harness.checkpoint.closed")
            return False
        if not replacement:
            decision = self._prepare_save()
            if decision is not None:
                return decision
        snapshot = deepcopy(self._snapshot())
        archive = None if replacement else self._archive.capture(snapshot)
        pending = self._checkpoint = _Checkpoint(
            _CHECKPOINT_WRITERS.submit(lambda: self._store.save(paired(snapshot))), archive
        )
        await self._wait_checkpoint(pending)
        if pending.error is not None and required:
            raise WittyHarnessError(
                "harness.checkpoint.write_failed", detail={"errno": pending.error.errno}
            ) from pending.error
        return pending.error is None

    def now(
        self, *, required: bool = False, title_only: bool = False, already_synced: bool = False
    ) -> bool:
        """For synchronous state transactions only; never let a pending older write overwrite this one."""
        if self._checkpoint is not None:
            self._finish_checkpoint(self._checkpoint)
        decision = self._prepare_save(title_only=title_only)
        if decision is not None:
            return decision
        try:
            self._store.save(paired(self._snapshot()))
        except OSError as error:
            self._save_error(error, title_only=title_only)
            if required and not title_only:
                raise WittyHarnessError(
                    "harness.checkpoint.write_failed", detail={"errno": error.errno}
                ) from error
            return False
        self.written = True
        self.failed = False
        if not title_only and not already_synced:
            self._archive.sync()
        return True
