# --------------------------------------------------------------------------
# Info      :   Own the identity and current execution binding of each open logical session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Publish a replacement only if the expected source still owns the session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import itertools
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from core.error.base import WittyError


from core.provider.sources import runtime_engine
from core.session.state import startup_failure, SessionLimitError, SessionState
from core.session.view.transcript import Transcript
from workspace.project import same_folder


class ResumeError(WittyError, RuntimeError):
    """The read-only binding was not promoted to an execution handle."""


def _same_saved_handle(source: Any, target: Any) -> bool:
    return (
        target is not source
        and target.state is SessionState.READY
        and target.session_id == source.session_id
        and runtime_engine(getattr(target, "engine", "")) == runtime_engine(source.engine)
        and bool(getattr(target, "project", None))
        and same_folder(target.project, source.project)
    )


class BoundSession(Protocol):
    cid: str
    controller: Any


S = TypeVar("S", bound=BoundSession)


@dataclass
class _Admission:
    requested: dict[str, str]
    check: Callable[[], None]
    handle: Any = None
    registered: bool = False


class SessionRegistry(Mapping[str, S]):
    """Event-loop owned. Tab order and saved-page projections are not execution identity."""

    def __init__(self) -> None:
        self._sequence = itertools.count(1)
        self._live: dict[str, S] = {}
        self._handles: dict[int, S] = {}
        self._setting_locks: dict[int, asyncio.Lock] = {}
        self._closing: dict[int, asyncio.Task] = {}
        self._restores: set[tuple[str, str]] = set()
        self._admission = asyncio.Lock()
        self._opening: dict[Transcript, _Admission] = {}

    def next_id(self) -> str:
        return f"c{next(self._sequence)}"

    def __iter__(self) -> Iterator[str]:
        return iter(self._live)

    def __len__(self) -> int:
        return len(self._live)

    def __getitem__(self, cid: str) -> S:
        return self._live[cid]

    def owns(self, session: S) -> bool:
        return self._live.get(session.cid) is session

    def for_handle(self, handle: object) -> S | None:
        return self._handles.get(id(handle))

    def available(self, handle: object) -> bool:
        return self.for_handle(handle) is None and id(handle) not in self._closing

    @asynccontextmanager
    async def opening(
        self,
        requested: Mapping[str, str],
        *,
        limit: int,
        evictable: Callable[[S], bool],
        evict: Callable[[S], Awaitable[None]],
        check: Callable[[], None] = lambda: None,
    ) -> AsyncIterator[Transcript]:
        """Reserve before a backend can yield; its transcript identifies the first event to register."""
        transcript = Transcript()
        async with self._admission:
            check()
            while len(self) + sum(not item.registered for item in self._opening.values()) >= limit:
                idle = (
                    s
                    for s in self.values()
                    if s.controller.state is SessionState.READY
                    and s.controller.transcript not in self._opening
                    and evictable(s)
                )
                victim = min(idle, key=lambda s: s.controller.used_at, default=None)
                if victim is None:
                    raise SessionLimitError(
                        "session.limit.open", params={"limit": limit}, sent="no"
                    )
                await evict(victim)
                check()
                if self.owns(victim):
                    raise SessionLimitError("session.limit.eviction", sent="no")
            self._opening[transcript] = _Admission(dict(requested), check)
        try:
            yield transcript
        finally:
            self._opening.pop(transcript, None)

    def admitted(self, transcript: Transcript) -> Any:
        """First handle that claimed this request, even if registration was refused or revoked."""
        opening = self._opening.get(transcript)
        return opening.handle if opening else None

    def unpublished(self, transcript: Transcript) -> Any:
        opening = self._opening.get(transcript)
        return opening.handle if opening and not opening.registered else None

    def register(self, session: S) -> dict[str, str] | None:
        if session.cid in self._live or not self.available(session.controller):
            raise ValueError("Session or execution handle already registered")
        transcript = getattr(session.controller, "transcript", None)
        opening = self._opening.get(transcript)
        if opening is not None:
            if opening.handle is not None:
                raise ValueError("This opening already has a claimed execution handle")
            opening.handle = session.controller
            opening.check()
            opening.registered = True
        self._live[session.cid] = self._handles[id(session.controller)] = session
        return opening.requested if opening else None

    def bind(
        self,
        session: S,
        source: object,
        target: object,
        *,
        prepare: Callable[[], None] | None = None,
    ) -> bool:
        if not self.owns(session) or session.controller is not source:
            return False
        if target is source:
            return True
        if not self.available(target):
            return False
        if prepare is not None:
            prepare()
        del self._handles[id(source)]
        self._setting_locks.pop(id(source), None)
        session.controller = target
        self._handles[id(target)] = session
        return True

    def release(self, session: S) -> bool:
        if not self.owns(session):
            return False
        del self._live[session.cid], self._handles[id(session.controller)]
        self._setting_locks.pop(id(session.controller), None)
        return True

    async def update_settings(
        self, session: S, handle: Any, changes: Mapping[str, str], *, current: Callable[[], bool]
    ) -> bool | None:
        """Serialize writes per binding. None means the receipt no longer belongs to this request."""
        if self.for_handle(handle) is not session:
            return None
        lock = self._setting_locks.setdefault(id(handle), asyncio.Lock())

        def owns_request() -> bool:
            return self._setting_locks.get(id(handle)) is lock and current()

        async with lock:
            if not owns_request():
                return None
            if handle.state not in (SessionState.READY, SessionState.RUNNING):
                return False
            try:
                ok = await handle.update_settings(**changes)
            except Exception:
                if owns_request():
                    raise
                return None
            return (
                ok
                if owns_request() and handle.state in (SessionState.READY, SessionState.RUNNING)
                else None
            )

    async def close(
        self,
        session: S,
        *,
        preparing: asyncio.Future | None,
        detached: Callable[[], None],
    ) -> bool:
        """Revoke the binding before yielding. A cancelled page request cannot abandon cleanup."""
        if not self.release(session):
            return False
        handle = session.controller
        if preparing is asyncio.current_task():
            preparing = None  # An eviction can be requested by the command doing the opening.
        if preparing is not None:
            preparing.cancel()

        async def finish() -> None:
            try:
                if preparing is not None:
                    await asyncio.gather(preparing, return_exceptions=True)
            finally:
                try:
                    await handle.close()
                finally:
                    del self._closing[id(handle)]

        cleanup = self._closing[id(handle)] = asyncio.create_task(finish())
        try:
            detached()
        finally:
            await asyncio.shield(cleanup)
        return True

    async def wait_connected(self, session: S, handle: Any, timeout: float) -> bool:
        """Wait only for the handle which received an opening-time request, never its replacement."""
        loop = asyncio.get_running_loop()
        until = loop.time() + timeout
        while self.for_handle(handle) is session:
            if handle.state in (SessionState.READY, SessionState.RUNNING):
                return True
            remaining = until - loop.time()
            if handle.state is not SessionState.OPENING or remaining <= 0:
                break
            await asyncio.sleep(min(0.05, remaining))
        return False

    async def resume(
        self,
        session: S,
        source: Any,
        open_saved: Callable[..., Awaitable[Any]],
        retire: Callable[[Any], None],
        *,
        current: Callable[[], bool] = lambda: True,
    ) -> Any:
        """Promote only a ready handle for this saved identity, never adopt a foreign session."""
        if self.for_handle(source) is not session or not current():
            raise ResumeError("session.resume.changed")
        with self.restore(source.engine, source.session_id) as reserved:
            if not reserved:
                raise ResumeError("session.resume.busy")
            target = await open_saved(
                source.project, source.session_id, title=source.title, modified=source.active_at
            )
            try:
                if (
                    current()
                    and _same_saved_handle(source, target)
                    and self.bind(session, source, target)
                ):
                    return target
                raise startup_failure(target, ResumeError, "session.resume.failed")
            finally:
                if self.available(target) and target is not source:
                    retire(target)
                    await target.close()

    @asynccontextmanager
    async def inspect_saved(
        self,
        session: S,
        source: Any,
        open_saved: Callable[..., Awaitable[Any]],
        retire: Callable[[Any], None],
    ) -> AsyncIterator[Transcript]:
        """Explicit native import borrows a transcript; it never promotes the browsing session."""
        if self.for_handle(source) is not session:
            raise ResumeError("session.resume.changed")
        with self.restore(source.engine, source.session_id) as reserved:
            if not reserved:
                raise ResumeError("session.resume.busy")
            target = await open_saved(
                source.project, source.session_id, title=source.title, modified=source.active_at
            )
            if not self.available(target):
                raise ResumeError("session.import.in_use")
            try:
                if self.for_handle(source) is not session or not _same_saved_handle(source, target):
                    raise startup_failure(target, ResumeError, "session.import.failed")
                yield target.transcript
            finally:
                if self.available(target):
                    retire(target)
                    await target.close()

    def restoring(self, engine: str, native_id: str | None) -> bool:
        return (runtime_engine(engine), native_id) in self._restores

    @contextmanager
    def restore(self, engine: str, native_id: str) -> Iterator[bool]:
        """Reserve a native open, including its unpublished events, until success or cleanup."""
        key = runtime_engine(engine), native_id
        if key in self._restores:
            yield False
            return
        self._restores.add(key)
        try:
            yield True
        finally:
            self._restores.remove(key)
