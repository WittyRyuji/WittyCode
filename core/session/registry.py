# --------------------------------------------------------------------------
# Info      :   Own the identity and current execution binding of each open logical session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Publish a replacement only if the expected source still owns the session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import itertools
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Protocol, TypeVar


from core.session.state import SessionState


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

    def register(self, session: S) -> None:
        if session.cid in self._live or self.for_handle(session.controller) is not None:
            raise ValueError("Session or execution handle already registered")
        self._live[session.cid] = self._handles[id(session.controller)] = session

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
