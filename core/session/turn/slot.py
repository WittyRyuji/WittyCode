# --------------------------------------------------------------------------
# Info      :   Own the single live execution, its captured selection and its settlement signal.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Release by turn identity; keep a settled handle and record available for result lookup.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from core.harness.attempt import RunHandle
from core.harness.result import ExecutionFacts, TurnEnd
from core.session.turn.attempt import AttemptRecord
from core.session.turn.record import Turn
from core.harness.checkpoint import TurnDispatch


@dataclass(slots=True)
class ExecutionSlot:
    record: AttemptRecord
    turn: Turn | None = None
    task: RunHandle | asyncio.Task | None = None
    done: asyncio.Event | None = None
    model: str = ""
    reasoning: str = ""
    mode: str = ""
    dispatch: TurnDispatch | None = None
    end: TurnEnd | None = None
    blocked: bool = False
    retry_reason: str = ""
    compacting: bool = False

    def begin(self, turn, saved, *, model, reasoning, mode):
        if self.turn is not None:
            raise RuntimeError("An execution still owns this session")
        self.turn, self.model, self.reasoning, self.mode = turn, model, reasoning, mode
        self.record, self.done = AttemptRecord(saved), asyncio.Event()
        self.dispatch = self.end = self.task = None
        self.blocked, self.retry_reason = False, ""
        self.compacting = False  # A /compact turn: closing waits for it instead of cancelling it.

    def release(self, turn):
        if self.turn is not turn:
            return None
        signal = self.done
        self.turn = self.done = self.dispatch = None
        self.model = self.reasoning = self.mode = ""
        return signal

    @property
    def execution(self):
        return self.task if isinstance(self.task, RunHandle) else None

    def provisional_input(self) -> bool:
        return (
            self.dispatch is not None
            and not self.dispatch.retained
            and self.record.current
            and len(self.record.saved.items) == self.record.start + 1
        )

    def committed(self, *, write_failed):
        return (
            self.record.current
            and self.record.entry.status == "done"
            and not self.blocked
            and not write_failed
        )

    def facts(self, handle, *, write_failed):
        if self.execution is not handle or not handle.done():
            raise ValueError("Execution has not settled in this session")
        return ExecutionFacts(
            self.committed(write_failed=write_failed),
            self.end,
            handle.step_ceiling,
            self.retry_reason,
        )
