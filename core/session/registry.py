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
from typing import Any, Protocol, TypeVar


from core.session.state import SessionLimitError, SessionState
from core.session.transcript import Transcript
from workspace.project import same_folder


class ResumeError(RuntimeError):
    """The read-only binding was not promoted to an execution handle."""


class BoundSession(Protocol):
    cid: str
    controller: Any


S = TypeVar("S", bound=BoundSession)


class SessionRegistry(Mapping[str, S]):
    """Event-loop owned. Tab order and saved-page projections are not execution identity."""

    def __init__(self) -> None:
        self._sequence = itertools.count(1)
        self._live: dict[str, S] = {}
        self._handles: dict[int, S] = {}
        self._restores: set[tuple[str, str]] = set()
        self._admission = asyncio.Lock()
        self._opening: dict[Transcript, dict[str, str] | None] = {}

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

    @asynccontextmanager
    async def opening(
        self,
        requested: Mapping[str, str],
        *,
        limit: int,
        evictable: Callable[[S], bool],
        evict: Callable[[S], Awaitable[None]],
    ) -> AsyncIterator[Transcript]:
        """Reserve before a backend can yield; its transcript identifies the first event to register."""
        transcript = Transcript()
        async with self._admission:
            while (
                len(self) + sum(request is not None for request in self._opening.values()) >= limit
            ):
                idle = (
                    s
                    for s in self.values()
                    if s.controller.state is SessionState.READY
                    and s.controller.transcript not in self._opening
                    and evictable(s)
                )
                victim = min(idle, key=lambda s: s.controller.used_at, default=None)
                if victim is None:
                    raise SessionLimitError(f"最多同时打开 {limit} 个会话；请先停止或关闭一个。")
                await evict(victim)
                if self.owns(victim):
                    raise SessionLimitError("空闲会话没有关闭，未占用新的会话名额。")
            self._opening[transcript] = dict(requested)
        try:
            yield transcript
        finally:
            self._opening.pop(transcript, None)

    def register(self, session: S) -> dict[str, str] | None:
        if session.cid in self._live or self.for_handle(session.controller) is not None:
            raise ValueError("Session or execution handle already registered")
        transcript = getattr(session.controller, "transcript", None)
        if transcript in self._opening and self._opening[transcript] is None:
            raise ValueError("This opening already has a registered session")
        self._live[session.cid] = self._handles[id(session.controller)] = session
        if (request := self._opening.get(transcript)) is not None:
            # Already counted as live; protect it until open returns.
            self._opening[transcript] = None
            return request
        return None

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
        if self.for_handle(target) is not None:
            return False
        if prepare is not None:
            prepare()
        del self._handles[id(source)]
        session.controller = target
        self._handles[id(target)] = session
        return True

    def release(self, session: S) -> bool:
        if not self.owns(session):
            return False
        del self._live[session.cid], self._handles[id(session.controller)]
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
    ) -> Any:
        """Promote only a ready handle for this saved identity, never adopt a foreign session."""
        if not self.owns(session) or session.controller is not source:
            raise ResumeError("这个会话已经关闭或更换。")
        with self.restore(source.engine, source.session_id) as reserved:
            if not reserved:
                raise ResumeError("会话正在恢复，请稍后再试。")
            target = await open_saved(
                source.project, source.session_id, title=source.title, modified=source.active_at
            )
            if (
                target is not source
                and target.state is SessionState.READY
                and target.session_id == source.session_id
                and getattr(target, "engine", None) == source.engine
                and getattr(target, "project", None)
                and same_folder(target.project, source.project)
                and self.bind(session, source, target)
            ):
                return target
            if self.for_handle(target) is None:
                retire(target)
                await target.close()
            raise ResumeError(getattr(target, "last_error", None) or "会话未恢复，消息没有发出。")

    def restoring(self, engine: str, native_id: str | None) -> bool:
        return (engine, native_id) in self._restores

    @contextmanager
    def restore(self, engine: str, native_id: str) -> Iterator[bool]:
        """Reserve a native open, including its unpublished events, until success or cleanup."""
        key = engine, native_id
        if key in self._restores:
            yield False
            return
        self._restores.add(key)
        try:
            yield True
        finally:
            self._restores.remove(key)
