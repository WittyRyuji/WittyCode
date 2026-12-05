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
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from core.session.archive_binding import ArchiveBinding
from core.provider.openai.errors import ChatGPTError
from core.session.store import FIRST_PROMPT
from core.session.checkpoint_repair import paired
from core.session.goal import GoalCheckpoint
from core.session.record import SavedSession
from core.session.state import SessionState
from core.session.archive_binding import ARCHIVE_ORIGIN
from core.session.state import PLAN

log = logging.getLogger("desktop.chatgpt")

SAVE_DELAY_SECONDS = 2.0
_CHECKPOINT_WRITERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="witty-checkpoint")


@dataclass(slots=True)
class _Checkpoint:
    writing: Future[None]
    archive: Callable[[], None] | None
    error: OSError | None = None
    settled: bool = False


class SessionCheckpoints:
    """Persist and archive a Session in write order."""

    def goal_checkpoint(self, retained: Callable[[], bool]) -> GoalCheckpoint:
        return GoalCheckpoint(self.saved, lambda: not retained() or self._save_now())

    def _claim_session(self) -> None:
        try:
            self._session_lock = self.manager.sessions.claim(self.session_id)
        except OSError as error:
            raise ChatGPTError(str(error), code="session_in_use") from error

    def _release_session(self) -> None:
        if self._session_lock is not None:
            self.manager.sessions.release(self._session_lock)
            self._session_lock = None

    def _record_turn(self, status: str, error: str = "", note: str = "") -> None:
        if (
            self.saved.turns
            and self.saved.turns[-1].start == self._turn_start
            and self.saved.turns[-1].finished is None
        ):
            record = self.saved.turns[-1]
            record.finished, record.status, record.error, record.note = (
                time.time(),
                status,
                error,
                note,
            )

    def _snapshot(self, *, pair: bool = True) -> SavedSession:
        saved = self.saved
        saved.project = str(self.project)
        saved.title = self.title if self.title != "新会话" else saved.title
        saved.model, saved.reasoning, saved.autonomy = self.model, self.reasoning, self.autonomy
        saved.mode = PLAN if self.mode == PLAN else ""
        saved.modified_at = self.active_at
        saved.recalled = sorted(self.recalled)
        # (a call still waiting or running has no output yet; the file must be a history the next request could send
        # even if the real output never gets written. The turns and the compaction follow their items.)
        return paired(saved) if pair else saved

    def _save_soon(self) -> None:
        if self._save_handle is not None or not self.saved.turns or self._close_requested:
            return

        def launch() -> None:
            self._save_handle = None
            if not self._close_requested:
                self._spawn(self._save_durable())

        with contextlib.suppress(RuntimeError):
            self._save_handle = asyncio.get_running_loop().call_later(SAVE_DELAY_SECONDS, launch)

    def _prepare_save(self, *, title_only: bool = False) -> bool | None:
        if title_only and not self._checkpoint_written:
            return False  # The side request must never create the conversation.
        if not title_only and self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None
        if not self._checkpoint_written and FIRST_PROMPT not in self.saved.origin:
            acp = self.saved.origin.get("fusionAcp")
            if (
                self._turn is not None
                and isinstance(acp, dict)
                and acp.get("promptAttempted") is True
            ):
                # The ACP bridge sets this only at its durable dispatch boundary.
                self.saved.origin[FIRST_PROMPT] = True
            elif not (
                any(t.finished is not None for t in self.saved.turns)
                or self.saved.goal
                and not self.transcript.turns
            ):
                return True  # settings, Fusion configuration and local turn setup are not archives
        if not title_only and self._archive_pending and not self._archive_broken:
            self._archive_begin()
        return None

    def _save_error(self, error: OSError, *, title_only: bool = False) -> str:
        if title_only:
            log.warning("could not checkpoint the optional title", exc_info=error)
            return ""
        if not self._checkpoint_written:
            self.saved.origin.pop(FIRST_PROMPT, None)
        log.warning("could not save the conversation", exc_info=error)
        message = "会话保存失败，请检查存储空间和权限；未保存的内容在退出后可能丢失，后续请求和写操作已暂停。"
        if not self._save_failed:
            self._save_failed = True
            self.transcript.add_notice(message)
            self._changed()
        return message

    def _finish_checkpoint(self, pending: _Checkpoint) -> None:
        if pending.settled:
            return
        try:
            pending.writing.result()
        except OSError as error:
            pending.error = error
            self._save_error(error)
        else:
            self._checkpoint_written = True
            self._save_failed = False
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

    async def checkpoint_replacement(self) -> None:
        """Persist an unpublished replacement; this starts no turn and is not a first-message checkpoint."""
        await asyncio.to_thread(self.manager.sessions.save, self._snapshot())
        self._checkpoint_written = True

    async def _save_durable(self, *, required: bool = False) -> bool:
        """Freeze state on the owner thread; await full encoding, index and atomic fsync in an ordered worker."""
        while self._checkpoint is not None:
            await self._wait_checkpoint(self._checkpoint)
        if self.state is SessionState.CLOSED:
            return False
        decision = self._prepare_save()
        if decision is not None:
            return decision
        snapshot = deepcopy(self._snapshot(pair=False))
        segment = (
            None
            if self._archive_binding is None
            or (self._turn and self._unsent_prompt == self._turn.id)
            else self._archive_segment()
        )
        archive = (
            (lambda: self._archive_sync(snapshot=snapshot, segment=segment))
            if segment is not None
            else None
        )
        store = self.manager.sessions
        pending = self._checkpoint = _Checkpoint(
            _CHECKPOINT_WRITERS.submit(lambda: store.save(paired(snapshot))), archive
        )
        await self._wait_checkpoint(pending)
        if pending.error is not None and required:
            # The notice precedes this error, which must still stop the caller's side effect or next request.
            raise ChatGPTError(
                "会话保存失败，后续请求和写操作已暂停。", code="checkpoint"
            ) from pending.error
        return pending.error is None

    def _save_now(
        self, *, required: bool = False, title_only: bool = False, already_synced: bool = False
    ) -> bool:
        """For synchronous state transactions only; never let a pending older write overwrite this one."""
        if self._checkpoint is not None:
            self._finish_checkpoint(self._checkpoint)
        decision = self._prepare_save(title_only=title_only)
        if decision is not None:
            return decision
        try:
            self.manager.sessions.save(self._snapshot())
        except OSError as error:
            message = self._save_error(error, title_only=title_only)
            if required and not title_only:
                raise ChatGPTError(message, code="checkpoint") from error
            return False
        self._checkpoint_written = True
        self._save_failed = False
        if not title_only and not already_synced:
            self._archive_sync()
        return True

    def _archive_adopt(self, binding: ArchiveBinding) -> None:
        """Bind the session archive and move this session's tool-output store into it — one store per logical
        session (``<sid>/output``), for both a freshly created archive and a restored one."""
        self._archive_binding = binding
        self._outputs = binding.archive.outputs
        if self._context is not None:
            self._context.outputs = self._outputs

    def _archive_fail(self) -> None:
        """Mark the archive broken and say so once: the conversation keeps saving, but ``_compact`` refuses to
        run unarchived rather than silently degrading its evidence."""
        first = not self._archive_broken
        self._archive_broken = True
        log.warning("the session archive of %s failed", self.session_id, exc_info=True)
        if first:
            self.transcript.add_notice(
                "会话归档写入失败：原文证据未继续归档，压缩已被阻止；请检查存储设置与磁盘空间。"
            )
            self._changed()

    def _archive_begin(self) -> None:
        """A conversation opened by ``open_new`` opens its session archive at its first durable checkpoint;
        the sid joins ``saved.origin`` in the same write, so a reopen restores exactly this archive. A failed
        create retries at the next checkpoint and blocks compaction meanwhile — never archives-disabled-then-compact."""
        try:
            self._archive_adopt(ArchiveBinding.create(self.manager, self.session_id))
        except Exception:
            self._archive_fail()
            return
        self._archive_pending = False
        self._archive_broken = False
        self.saved.origin[ARCHIVE_ORIGIN] = self._archive_binding.archive.sid

    def _archive_segment(self) -> tuple[str, str, str] | None:
        """``(backend, connection, native id)`` the current stretch of the log is archived under, by the actual
        conversation backend — ``gpt`` on the ChatGPT plan, ``wittyharness`` on API providers (the harness is the
        conversation), ``fusion`` on Fusion routing. The ACP stretch's native id comes only from the real
        handshake (``native_seat.acp.session`` / the persisted ``saved.origin['fusionAcp']['session']``) — before one
        exists nothing may be written, so ``None`` means "not yet archivable". A Fusion session on a local
        driver is still ``fusion`` (its ``_fusion`` state, not a model prefix) and uses our session id. Local
        backends sharing that id and driver get separate connection keys, so a switch creates a new archive
        instance and a switch back resumes the old one."""
        model = self.running_model or self.model or ""
        if model.startswith("devin:"):
            acp = getattr(self.native_seat.acp, "session", "")
            origin = self.saved.origin.get("fusionAcp")
            saved_native = origin.get("session") if isinstance(origin, dict) else ""
            native = acp or (saved_native if isinstance(saved_native, str) else "")
            return ("fusion", "devin", native) if native else None
        if model.startswith("factory:"):
            return (
                "fusion",
                "factory",
                self.session_id,
            )  # The guarded session is host-owned, never resumed by CLI id.
        driver = "api" if model.startswith("api:") else "gpt"
        backend = (
            "fusion"
            if self.active_team is not None
            else ("wittyharness" if driver == "api" else "gpt")
        )
        binding = self._archive_binding
        connection = binding.local_connection(backend, driver) if binding is not None else driver
        return backend, connection, self.session_id

    def _archive_before_handoff(self) -> None:
        """Fusion ACP knows its real native session id and is about to write retained handoff text: bind
        the archive now so those writes land in the session-scoped store. An archive failure stops the
        handoff; a session that never had an archive stays unarchived (no migration)."""
        if self._archive_binding is None:
            if self._archive_pending and not self._archive_broken:
                self._archive_begin()
            if self._archive_binding is None:
                if self._archive_pending or self._archive_broken:
                    raise ChatGPTError(
                        "会话归档不可用，未进行交接；原始历史完整保留。请检查归档目录或存储设置后重试。",
                        code="archive",
                    )
                return
        self._archive_sync()
        if self._archive_broken:
            raise ChatGPTError(
                "会话归档写入失败，未进行交接；原始历史完整保留。请检查归档目录或存储设置后重试。",
                code="archive",
            )

    def _archive_sync(
        self, *, snapshot: SavedSession | None = None, segment: tuple[str, str, str] | None = None
    ) -> None:
        """Append what was durable in this checkpoint, never live state that grew while the worker wrote."""
        binding = self._archive_binding
        if binding is None or (
            snapshot is None and self._turn and self._unsent_prompt == self._turn.id
        ):
            return  # Do not append an unsent, still reversible user item to an immutable archive.
        try:
            if segment is None:
                segment = self._archive_segment()
            if segment is None:
                return  # the ACP stretch has no real native id yet; nothing is written until the handshake
            backend, connection, native = segment
            binding.ensure_instance(backend, native, connection)
            durable = snapshot if snapshot is not None else self.saved
            binding.sync(durable.items, durable.turns)
        except Exception:
            self._archive_fail()
        else:
            self._archive_broken = False
