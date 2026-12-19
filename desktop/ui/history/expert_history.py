# --------------------------------------------------------------------------
# Info      :   Project one expert's live transcript or saved pages into its inspector.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Pass a page reader or existing turns; inspecting has no execution or recovery port.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

from core.harness.binding import InstanceBinding
from desktop.ui.page.turn_window import DiskView, view_window


class ExpertHistory:
    def __init__(self) -> None:
        self.agent: str | None = None
        self.window = view_window()
        self.disk: DiskView | None = None
        self._binding: InstanceBinding | None = None
        self._reading: object | None = None

    def select(self, agent: str | None) -> None:
        self.agent = agent
        self.disk = self._binding = self._reading = None
        self.window.reset()

    async def read(
        self, binding: InstanceBinding, reader: Callable | None, current: Callable[[], bool]
    ) -> dict:
        ticket = self._reading = object()
        try:
            page = await asyncio.to_thread(reader, binding.session_id) if reader else None
            if self._reading is not ticket or not current():
                return {"ok": False}
            if page is None:
                return {"ok": False, "needsPreparation": True}
            self.disk, self._binding = DiskView(page, reader), binding
            return {"ok": True}
        finally:
            if self._reading is ticket:
                self._reading = None

    def sync(
        self, binding: InstanceBinding | None, turns: Sequence | None, render: Callable
    ) -> dict | None:
        if self.agent is None or self._reading is not None:
            return None
        if self.disk is not None:
            if self._binding == binding:
                return self.disk.sync(self.window)
            self.select(self.agent)
        return self.window.sync(turns, render) if turns is not None else None

    async def older(
        self,
        agent: str,
        generation: int,
        before: str,
        turns: Sequence | None,
        render: Callable,
        binding: Callable[[], InstanceBinding | None],
    ) -> dict[str, Any] | None:
        if agent != self.agent or self._reading is not None:
            return None
        disk = self.disk
        if disk is None:
            return (
                self.window.older(turns, render, generation=generation, before=before)
                if turns is not None
                else None
            )

        def current():
            return self.disk is disk and self.agent == agent and binding() == self._binding

        return await disk.older(self.window, generation, before, current) if current() else None
