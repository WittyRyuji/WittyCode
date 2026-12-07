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
import logging
from collections import deque
from typing import Any

from core.fusion.check_dispatch import dispatch_checks
from core.fusion.job_store import JobStore
from core.fusion.protocol import FusionProtocol
from core.fusion.session_driver import SessionDriver


log = logging.getLogger(__name__)


class MainTurnProtocol(FusionProtocol):
    def __init__(self, store: JobStore, driver: SessionDriver, owner: str, turn: str) -> None:
        self._receipts: deque[dict[str, Any]] = deque()
        self._waiting: set[tuple[str, int]] = set()
        self._dispatching: set[asyncio.Task[None]] = set()
        self._results = driver.pending_results
        super().__init__(store, driver, owner=owner, user_turn=turn, notify=self._receive)

    def _receive(self, value: dict[str, Any]) -> None:
        if value["event"] == "turn_started":
            self._waiting.add((value["task_id"], value["run_turn"]))
        elif value["event"] == "turn_ended":
            self._waiting.discard((value["task_id"], value["run_turn"]))
            self._receipts.append(value)
            if value.get("status") == "completed":
                work = asyncio.ensure_future(self._checks(value["plan_id"], value["task_id"]))
                self._dispatching.add(work)
                work.add_done_callback(self._dispatching.discard)

    async def _checks(self, plan_id: str, task_id: str) -> None:
        """Start the checks of a completed task; one that cannot start is told to Main as a notice."""
        try:
            started = await dispatch_checks(self, task_id)
        except Exception:  # (a stop is a CancelledError and passes)
            log.warning("the checks of work order %s could not start", task_id, exc_info=True)
            return
        for check, receipt in started:
            if receipt != 0:
                reason = receipt[1] if isinstance(receipt, list) and len(receipt) > 1 else ""
                self._receipts.append(
                    {
                        "event": "check_not_started",
                        "plan_id": plan_id,
                        "task_id": check,
                        "reason": reason,
                    }
                )

    async def next_notice(self) -> dict[str, Any] | None:
        """Wait for a committed result, not for a Drive copy or a lost native handle."""
        while not self._receipts:
            if self._dispatching:
                # (a completed task's checks are starting: they are what the turn waits for next)
                await asyncio.wait(set(self._dispatching))
                continue
            results = self._results(self._waiting)
            if not results:
                return None
            await asyncio.wait(results, return_when=asyncio.FIRST_COMPLETED)
        return self._receipts.popleft()
