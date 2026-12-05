# --------------------------------------------------------------------------
# Info      :   Bind Main's work-order tools and receipts to one user turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep execution ownership on the driver, not on the tool manifest.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A Fusion runtime owns its driver; each Main turn gets a separate notification inbox."""

from __future__ import annotations

import asyncio
from collections import deque
from functools import partial
from typing import TYPE_CHECKING, Any

from core.fusion.job_store import JobStore
from core.fusion.protocol import FusionProtocol
from desktop.core.fusion.session_driver import SessionDriver
from desktop.core.fusion.work_policy import RuntimeWorkPolicy, prepare_order

if TYPE_CHECKING:
    from core.harness.turn_operations import TurnOperations
    from desktop.core.fusion.runtime import FusionRuntime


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
            results = self._results({task for task, _ in self._waiting})
            if not results:
                return None
            await asyncio.wait(results, return_when=asyncio.FIRST_COMPLETED)
        return self._receipts.popleft()


class MainOrders:
    def __init__(self, runtime: FusionRuntime) -> None:
        self.driver = SessionDriver(
            RuntimeWorkPolicy(runtime), prepare=partial(prepare_order, runtime)
        )
        self._main = runtime.parent
        self._bound: MainTurnProtocol | None = None
        self._operations: TurnOperations | None = None

    def tools_for(self, turn: str) -> TurnOperations:
        from desktop.core.fusion.turn_tools import bind_main

        protocol = self.for_turn(turn)
        if self._operations is None or turn == "idle":
            self._operations = bind_main(self._main, protocol)
        return self._operations

    def for_turn(self, turn: str) -> MainTurnProtocol:
        if self._bound is None or self._bound.user_turn != turn:
            self._operations = None
            root = self._main.manager.sessions.outputs(self._main.session_id).root.parent
            root.mkdir(parents=True, exist_ok=True)
            self._bound = MainTurnProtocol(
                JobStore(root / "work_orders.sqlite"), self.driver, self._main.session_id, turn
            )
        return self._bound
