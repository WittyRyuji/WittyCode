# --------------------------------------------------------------------------
# Info      :   Retain the session-start context until the first prompt is consumed.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Run external hooks through the supplied connection registry; never bind or start a model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from core.prompt.context_envelope import wrap


class HookRunner(Protocol):
    async def hooks(self, event: str, project: Path, payload: dict) -> str: ...


@dataclass
class SessionHooks:
    _started: bool = False
    _context: str = ""

    async def prompt(
        self, runner: HookRunner | None, project: Path, session: str, text: str, *, resumed: bool
    ) -> str:
        if runner is None:
            return ""
        if not self._started:
            self._context = await runner.hooks(
                "SessionStart",
                project,
                {"session_id": session, "source": "resume" if resumed else "startup"},
            )
            self._started = True
        extra = await runner.hooks(
            "UserPromptSubmit", project, {"session_id": session, "prompt": text}
        )
        return wrap(self._context, extra)

    def consumed(self) -> None:
        self._context = ""

    async def end(self, runner: HookRunner | None, project: Path, session: str) -> None:
        if runner is not None and self._started:
            self._started = False
            await runner.hooks("SessionEnd", project, {"session_id": session, "reason": "other"})
