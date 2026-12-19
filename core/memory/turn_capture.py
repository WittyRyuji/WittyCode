# --------------------------------------------------------------------------
# Info      :   Offer a completed turn once, and route memory extraction only to its own provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One cursor per logical conversation, independent of renderer refresh or native session id."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from weakref import WeakKeyDictionary

from core.provider.sources import OWN_ENGINE, runtime_engine
from core.memory.curator import Exchange
from core.provider.api import is_api_model
from core.session.turn.record import Turn, TurnStatus


class TurnCapture:
    def __init__(self) -> None:
        self._seen: set[str] = set()

    def observe(
        self,
        turn: Turn,
        *,
        permitted: bool,
        engine: str,
        project: str,
        title: str,
        row: str,
        key: str,
    ) -> Exchange | None:
        if turn.status is not TurnStatus.DONE or turn.id in self._seen:
            return None
        self._seen.add(turn.id)
        if not permitted:
            return None
        return Exchange(
            engine=engine,
            project=project,
            conversation=title or "",
            row=row,
            user=turn.user_block.text if turn.user_block is not None else "",
            assistant="\n\n".join(
                block.text for block in turn.blocks if block.kind == "text" and block.text
            ),
            key=key,
        )


class SessionCuration:
    """One observation cursor per logical session; no model slot or window is required."""

    def __init__(self, *, schedule):
        self.curator = None
        self._schedule = schedule
        self._cursors = WeakKeyDictionary()

    def completed(self, session):
        source = session.controller
        if self.curator is None or getattr(source, "active_team", None) is not None:
            return  # Never spend a side request outside a Fusion budget.
        turns = source.transcript.turns
        if not turns:
            return
        cursor = self._cursors.get(session)
        if cursor is None:
            cursor = self._cursors[session] = TurnCapture()
        exchange = cursor.observe(
            turns[-1],
            permitted=not (
                session.engine == OWN_ENGINE and is_api_model(str(getattr(source, "model", "")))
            ),
            engine=session.engine,
            project=session.project,
            title=source.title,
            row=session.row,
            key=session.cid,
        )
        if exchange is not None and self.curator.worth_asking(exchange):
            self._schedule(self.curator.consider(exchange))


class ExtractionChannels:
    """A provider without a quiet side channel must neither use a slot nor fall back to another account."""

    def __init__(self, channels: Mapping[str, Callable[[str, str], Awaitable[str | None]]]):
        self._channels = {runtime_engine(name): ask for name, ask in channels.items()}

    def supports(self, engine: str) -> bool:
        return runtime_engine(engine) in self._channels

    async def ask(self, engine: str, project: str, prompt: str) -> str | None:
        channel = self._channels.get(runtime_engine(engine))
        return await channel(project, prompt) if channel is not None else None
