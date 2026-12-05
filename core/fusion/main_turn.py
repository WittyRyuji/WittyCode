# --------------------------------------------------------------------------
# Info      :   Bind Main's work-order tools and receipts to one user turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep execution ownership on the driver, not on the tool manifest.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Deliver committed notifications to the Main turn that subscribed to the work order."""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

from core.fusion.job_store import JobStore
from core.fusion.protocol import FusionProtocol
from core.fusion.session_driver import SessionDriver


class MainTurnProtocol(FusionProtocol):
    def __init__(self, store: JobStore, driver: SessionDriver, owner: str, turn: str) -> None:
        self._receipts: deque[dict[str, Any]] = deque()
        self._waiting: set[tuple[str, int]] = set()
        self._results = driver.pending_results
        super().__init__(store, driver, owner=owner, user_turn=turn, notify=self._receive)

    def _receive(self, value: dict[str, Any]) -> None:
        if value["event"] == "turn_started":
            self._waiting.add((value["task_id"], value["run_turn"]))
        elif value["event"] == "turn_ended":
            self._waiting.discard((value["task_id"], value["run_turn"]))
            self._receipts.append(value)

    async def next_notice(self) -> dict[str, Any] | None:
        """Wait for a committed result, not for a Drive copy or a lost native handle."""
        while not self._receipts:
            results = self._results(self._waiting)
            if not results:
                return None
            await asyncio.wait(results, return_when=asyncio.FIRST_COMPLETED)
        return self._receipts.popleft()
