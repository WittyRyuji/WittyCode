# --------------------------------------------------------------------------
# Info      :   Own the execution engine directory and its session opening lifetime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Resolve one registered engine per request. Never substitute another backend.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from core.error.base import WittyError

from core.provider.sources import runtime_engine
from core.session.binding.registry import ResumeError
from core.session.state import SessionState

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SessionLaunch:
    engine: str
    model: str
    reasoning: str
    autonomy: str
    mode: str | None
    speed: tuple[str, str] | str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "engine", runtime_engine(self.engine))


class EngineUnavailable(WittyError, ValueError):
    pass


class SessionEngines:
    def __init__(self, engines: Mapping[str, Any]) -> None:
        self._engines = {
            runtime_engine(name): engine for name, engine in engines.items() if engine is not None
        }
        self._stopped = False
        self._listener: Callable[[Any, str], None] | None = None
        self._opening: set[asyncio.Future[None]] = set()
        self._closing: asyncio.Future | None = None

    def get(self, name: str) -> Any:
        return self._engines.get(runtime_engine(name))

    def require(self, name: str) -> Any:
        engine = self.get(name)
        if engine is None or self._stopped:
            raise EngineUnavailable(
                "session.engine.unavailable", backend=runtime_engine(name), sent="no"
            )
        return engine

    def listen(self, listener: Callable[[Any, str], None]) -> None:
        if self._stopped or self._listener is not None:
            raise RuntimeError("Session engine events already connected or closed")
        self._listener = listener
        for engine in self._engines.values():
            engine.add_listener(self._event)

    def _event(self, controller: Any, kind: str) -> None:
        if self._listener is not None:
            self._listener(controller, kind)

    async def _admit(self, name: str, opening: Awaitable[Any]) -> Any:
        done = asyncio.get_running_loop().create_future()
        self._opening.add(done)
        try:
            controller = await opening
            if self._stopped:
                if controller.state is not SessionState.CLOSED:
                    await controller.close()
                raise EngineUnavailable(
                    "session.engine.unavailable", backend=runtime_engine(name), sent="no"
                )
            return controller
        finally:
            self._opening.remove(done)
            done.set_result(None)

    async def open_new(self, launch: SessionLaunch, project: str, transcript, handoff=None) -> Any:
        engine = self.require(launch.engine)
        options = {}
        if launch.mode is not None:
            options["mode"] = launch.mode
        if launch.speed is not None:
            options["speed"] = launch.speed
        opening = engine.open_new(
            project,
            model=launch.model,
            reasoning=launch.reasoning,
            autonomy=launch.autonomy,
            transcript=transcript,
            handoff=handoff,
            **options,
        )
        return await self._admit(launch.engine, opening)

    async def open_saved(self, name: str, project, native, *, title, modified) -> Any:
        opening = self.require(name).open_saved(project, native, title=title, modified=modified)
        return await self._admit(name, opening)

    async def open_for_import(self, name: str, project, native, *, title, modified) -> Any:
        """A temporary reader must not borrow a controller already in use by the native engine."""
        engine = self.require(name)
        if any(controller.session_id == native for controller in engine.controllers):
            raise ResumeError("session.import.in_use")
        return await self.open_saved(name, project, native, title=title, modified=modified)

    def stop(self) -> None:
        if self._stopped:
            return
        connected = self._listener is not None
        self._stopped, self._listener = True, None
        for engine in self._engines.values():
            try:
                if connected and (remove := getattr(engine, "remove_listener", None)):
                    remove(self._event)
            except Exception:
                log.exception("%s could not disconnect events", type(engine).__name__)
            try:
                if stop := getattr(engine, "stop_starting", None):
                    stop()
            except Exception:
                log.exception("%s could not stop opening sessions", type(engine).__name__)

    async def close(self) -> None:
        self.stop()

        async def close_one(engine: Any) -> None:
            try:
                async with asyncio.timeout(30):
                    await engine.close_all()
            except Exception:
                log.exception("%s did not cleanly shut down", type(engine).__name__)

        async def drain_openings() -> None:
            if self._opening:
                _, pending = await asyncio.wait(tuple(self._opening), timeout=30)
                if pending:
                    log.warning("%d session opens did not finish during shutdown", len(pending))

        if self._closing is None:
            self._closing = asyncio.gather(
                drain_openings(), *(close_one(engine) for engine in self._engines.values())
            )
        await asyncio.shield(self._closing)
