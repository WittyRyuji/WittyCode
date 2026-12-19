# --------------------------------------------------------------------------
# Info      :   Admit, open and close session bindings without depending on a desktop window.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Reserve only for a current request; a failed opening must never close another session's handle.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from core.session.binding.engines import SessionLaunch
from core.session.binding.registry import ResumeError
from core.session.state import startup_failure, SessionState, eviction_message
from workspace.project import same_folder


@dataclass(frozen=True)
class StartRequest:
    launch: SessionLaunch
    settings: Mapping[str, str]
    check: Callable[[], None]
    configure: Callable[[Any], None] | None = None


class SessionLifetime:
    def __init__(self, sessions, engines, *, limit, evictable, evicted, detached, closing):
        self._sessions, self._engines = sessions, engines
        self._limit, self._evictable, self._evicted, self._detached = (
            limit,
            evictable,
            evicted,
            detached,
        )
        self._closing = closing

    def reserve(self, requested, *, check=lambda: None):
        def current():
            if self._closing():
                raise ResumeError("session.open.closing")
            check()

        return self._sessions.opening(
            requested,
            limit=self._limit(),
            evictable=self._evictable,
            evict=self._evict,
            check=current,
        )

    async def _evict(self, session):
        source = session.controller
        reopenable = session.in_history or any(
            turn.user_block is not None for turn in source.transcript.turns
        )
        source.eviction_notice = eviction_message(source.title, reopenable=reopenable)
        self._evicted(source.eviction_notice)
        await self.close(session)

    async def close(self, session):
        return await self._sessions.close(
            session, preparing=session.preparation.task, detached=lambda: self._detached(session)
        )

    async def start(self, project: str, request: StartRequest, *, admission=lambda: None):
        launch = request.launch

        def current():
            admission()
            request.check()

        self._engines.require(launch.engine)
        async with self.reserve(request.settings, check=current) as transcript:
            target = None
            try:
                target = await self._engines.open_new(launch, project, transcript)
                if target.state is SessionState.CLOSED:
                    raise startup_failure(target, ResumeError, "session.open.start")
                if self._sessions.admitted(transcript) is not target:
                    raise ResumeError("session.open.foreign")
                session = self._sessions.for_handle(target)
                if (
                    session is None
                    or not same_folder(session.project, project)
                    or session.engine != launch.engine
                ):
                    raise ResumeError("session.open.registration")
                if (
                    target.state is SessionState.READY
                    and getattr(target, "model", None) != launch.model
                ):
                    raise ResumeError("session.open.model")
                current()
                if request.configure is not None:
                    request.configure(target)
            except BaseException:
                admitted = self._sessions.admitted(transcript)
                owned = self._sessions.for_handle(admitted)
                if owned is not None:
                    await self.close(owned)
                elif (
                    (candidate := self._sessions.unpublished(transcript)) is not None
                    and self._sessions.available(candidate)
                    and candidate.state is not SessionState.CLOSED
                ):
                    await candidate.close()
                if (
                    target is not None
                    and target is not admitted
                    and getattr(target, "transcript", None) is transcript
                    and self._sessions.available(target)
                    and target.state is not SessionState.CLOSED
                ):
                    await target.close()
                raise
            return session
