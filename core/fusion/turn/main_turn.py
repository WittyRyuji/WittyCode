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

from core.fusion.task.job_store import JobStore, task_of
from core.fusion.task.task_budget import continuation_brake
from core.fusion.task.task_get_result import latest_result
from core.fusion.task.protocol import FusionProtocol
from core.fusion.task.session_driver import SessionDriver


log = logging.getLogger(__name__)


class MainTurnProtocol(FusionProtocol):
    def __init__(self, store: JobStore, driver: SessionDriver, owner: str, turn: str) -> None:
        self._receipts: deque[dict[str, Any]] = deque()
        self._waiting: set[tuple[str, int]] = set()
        self._dispatching: set[asyncio.Task[None]] = set()
        self._results = driver.pending_results
        self._stop_signal: asyncio.Future[None] | None = None
        self.flow = None
        self.refresh_card = None
        super().__init__(store, driver, owner=owner, user_turn=turn, notify=self._receive)

    def budget_reminder(self) -> str:
        if self.stopped:
            return ""
        lines = []
        with self.store.transaction() as db:
            paused = db.execute(
                """SELECT t.id FROM tasks t JOIN plans p ON p.id=t.plan
                   WHERE p.owner=? AND p.user_turn=? AND p.held=0 AND p.successor IS NULL
                   AND t.state='paused' ORDER BY t.id""",
                (self.owner, self.user_turn),
            ).fetchall()
            for (ident,) in paused:
                result = latest_result(db, ident, self.project)
                if result is None or not result.get("handoff"):
                    continue
                brake = continuation_brake(db, task_of(db, self.owner, ident), result, self.project)
                action = (
                    brake
                    or "Recompute with task_budget(task_id, 0, last_run_result), then resume(1, task_id)."
                )
                lines.append(f"{ident} run_turn={result['run_turn']} {result['reason']}: {action}")
        if not lines:
            return ""
        return (
            "Budget pauses remain. Read task_get_result for each before finishing:\n"
            + "\n".join(lines)
        )

    def completion_problem(self) -> str:
        return self.flow.completion_problem() if self.flow is not None else ""

    def stop(self) -> None:
        if self.stopped:
            return
        self.stopped = True
        if self.flow is not None:
            self.flow.stop()
        self._receipts.clear()
        for work in self._dispatching:
            if not work.cancelling():
                work.cancel()
        self.driver.stop_turn(self.user_turn)
        if self._stop_signal is not None:
            self._stop_signal.set_result(None)

    def _receive(self, value: dict[str, Any]) -> None:
        if not self.stopped:
            self._track(value)
        if self.refresh_card is not None and value["event"] in ("turn_started", "turn_ended"):
            self.refresh_card(value["task_id"])

    def _track(self, value: dict[str, Any]) -> None:
        if value["event"] == "turn_started":
            self._waiting.add((value["task_id"], value["run_turn"]))
        elif value["event"] == "turn_ended":
            self._waiting.discard((value["task_id"], value["run_turn"]))
            self._receipts.append(value)
            if (
                value.get("status") == "completed"
                and not value.get("reconciled")
                and getattr(self.driver, "checks", None)
            ):
                work = asyncio.ensure_future(self._checks(value["plan_id"], value["task_id"]))
                self._dispatching.add(work)
                work.add_done_callback(self._dispatching.discard)

    async def _checks(self, plan_id: str, task_id: str) -> None:
        """Start the checks of a completed task; one that cannot start is told to Main as a notice."""
        try:
            started = await self.driver.checks.start(self, task_id)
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
        while not self.stopped and not self._receipts:
            pending = self._dispatching or self._results(self._waiting)
            if not pending:
                return None
            if self._stop_signal is None:
                self._stop_signal = asyncio.get_running_loop().create_future()
            await asyncio.wait({*pending, self._stop_signal}, return_when=asyncio.FIRST_COMPLETED)
        return self._receipts.popleft() if not self.stopped else None
