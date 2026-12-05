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

from functools import partial
from typing import TYPE_CHECKING

from core.fusion.job_store import JobStore
from core.fusion.main_turn import MainTurnProtocol
from core.fusion.session_driver import SessionDriver
from core.fusion.work_policy import RuntimeWorkPolicy
from desktop.core.fusion.prepare_order import prepare_order

if TYPE_CHECKING:
    from core.harness.turn_operations import TurnOperations
    from desktop.core.fusion.runtime import FusionRuntime


class MainOrders:
    def __init__(self, runtime: FusionRuntime) -> None:
        self.driver = SessionDriver(
            RuntimeWorkPolicy(
                lambda: runtime.registry.policy,
                lambda *args, **kwargs: runtime.parent.manager.stream(*args, **kwargs),
            ),
            prepare=partial(prepare_order, runtime),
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
