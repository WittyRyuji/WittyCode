# --------------------------------------------------------------------------
# Info      :   Play and select desktop notification audio through the platform.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Model execution and the settings file do not own the player.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Audio effects are scoped to the desktop lifetime."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from desktop.ui.media import sounds
from desktop.ui.service.errors import AppError
from desktop.ui.service.platform import Platform


class DesktopAudio:
    def __init__(
        self,
        platform: Platform,
        *,
        enabled: Callable[[], bool],
        selection: Callable[[str], str],
        notice: Callable[[str], None],
        offline: bool,
    ) -> None:
        self._platform = platform
        self._enabled = enabled
        self._selection = selection
        self._notice = notice
        self._offline = offline
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def path(self, kind: str) -> str:
        return sounds.sound_path(kind, self._selection(kind))

    @staticmethod
    def kind(value: Any) -> str:
        if not isinstance(value, str) or value not in sounds.KINDS:
            raise AppError("media.sound.kind")
        return value

    def stop(self) -> None:
        self._platform.stop_sound()

    async def pick(self, kind: str) -> str | None:
        return await self._platform.pick_sound(self.path(kind))

    async def preview(self, params: dict) -> dict:
        kind = self.kind(params.get("kind"))
        if not self._enabled() or self.closed:
            return {"ok": False}
        try:
            path = await asyncio.to_thread(sounds.validate_path, self.path(kind))
            if not self._enabled() or self.closed:
                return {"ok": False}
            self._platform.play_sound(path)
        except (sounds.SoundProblem, OSError) as error:
            raise AppError("media.sound.play") from error
        return {"ok": True}

    def notify(self, kind: str) -> None:
        if self._offline or self.closed or not self._enabled():
            return
        try:
            self._platform.play_sound(sounds.validate_path(self.path(kind)))
        except (sounds.SoundProblem, OSError):
            self._notice(str(AppError("media.sound.play")))
