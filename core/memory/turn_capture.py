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

from core.memory.curator import Exchange
from core.session.turn import Turn, TurnStatus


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


class ExtractionChannels:
    """A provider without a quiet side channel must neither use a slot nor fall back to another account."""

    def __init__(self, channels: Mapping[str, Callable[[str, str], Awaitable[str | None]]]):
        self._channels = dict(channels)

    def supports(self, engine: str) -> bool:
        return engine in self._channels

    async def ask(self, engine: str, project: str, prompt: str) -> str | None:
        channel = self._channels.get(engine)
        return await channel(project, prompt) if channel is not None else None
