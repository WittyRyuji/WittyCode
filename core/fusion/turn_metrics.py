# --------------------------------------------------------------------------
# Info      :   Attribute Fusion observations to one active turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The binding supplies cumulative usage; this module never starts or persists work.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Turn-owned usage and planning receipts independent of the desktop and task registry."""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from core.fusion import metrics
from core.session.tokens import Tokens


@dataclass(slots=True)
class MeasuredUsage:
    before: Tokens | None
    started: float = field(default_factory=time.monotonic)
    seen: bool = False
    unknown: bool = False
    first_input: int | None = None
    calls: int = 0
    summary_calls: int = 0
    summary_unknown: bool = False

    def request(self, known: bool, first_input: int | None) -> None:
        self.calls += 1
        if not self.seen:
            self.first_input = first_input
        self.seen = True
        self.unknown |= not known

    def total(self, after: Tokens | None) -> int | None:
        if self.unknown or self.summary_unknown or after is None:
            return None
        delta = after if self.before is None else after.since(self.before)
        return delta.total if delta is not None else None

    def unit_meter(self, after: Tokens | None, started: bool) -> dict:
        calls = self.calls + self.summary_calls
        if not calls:
            # A sent turn without its terminal observation may have spent tokens. A preflight refusal did not.
            return {
                "calls": None if started else 0,
                "usage": None if started else Tokens().to_json(),
            }
        delta = (
            after
            if self.before is None
            else after.since(self.before)
            if after is not None
            else None
        )
        known = delta.to_json() if delta is not None else None
        if self.unknown or self.summary_unknown:
            return {"calls": calls, "usage": None, "knownUsage": known}
        return {"calls": calls, "usage": known}


@dataclass(slots=True)
class TaskMeasurement:
    owner: object
    session: str
    main: MeasuredUsage
    recorder: metrics.Recorder = field(default_factory=metrics.Recorder)
    experts: dict[str, MeasuredUsage] = field(default_factory=dict)
    drive_before: dict | None = None
    planning_reply: tuple[str, dict] | None = (
        None  # Only the last isolated tool-producing Main request.
    )


class TurnMetrics:
    def __init__(self) -> None:
        self.active: TaskMeasurement | None = None

    def begin(self, owner: object, session: str, baseline: Tokens | None) -> None:
        task = TaskMeasurement(owner, session, MeasuredUsage(baseline))
        task.recorder.begin(uuid.uuid4().hex)
        self.active = task

    def finish(self, owner: object, usage: Tokens | None) -> dict | None:
        task = self.active
        if task is None or task.owner is not owner:
            return None
        self.active = None
        task.recorder.main(task.main.total(usage), time.monotonic() - task.main.started)
        return task.recorder.finish()

    def exclude_side_usage(self, tokens: Tokens) -> None:
        if self.active is not None:
            main = self.active.main
            main.before = (main.before or Tokens()).plus(tokens)

    def route(self, destination: str) -> None:
        if self.active is not None:
            self.active.recorder.route(destination)

    def accept(self, ok: bool) -> None:
        if self.active is not None:
            self.active.recorder.accept(ok)

    def request(self, session: str, known: bool, first_input: int | None = None) -> None:
        task = self.active
        if task is not None:
            run = task.main if session == task.session else task.experts.get(session)
            if run is not None:
                run.request(known, first_input)

    def summary_request(self, session: str, known: bool) -> None:
        task = self.active
        if task is None:
            return
        run = task.main if session == task.session else task.experts.get(session)
        if run is not None:
            run.summary_calls += 1
            run.summary_unknown |= not known

    def compaction(self, session: str) -> None:
        task = self.active
        if task is not None and (session == task.session or session in task.experts):
            task.recorder.compaction()

    def planning_reply(self, calls: Sequence[str], mixed: bool, usage: Tokens | None) -> None:
        task = self.active
        if task is not None:
            task.planning_reply = None
            if len(calls) == 1 and calls[0] in ("submit_work_plan", "submit_plan"):
                task.planning_reply = (
                    calls[0],
                    {
                        "calls": 1,
                        "usage": usage.to_json() if usage is not None and not mixed else None,
                    },
                )

    def take_planning_reply(self, name: str) -> dict:
        task = self.active
        if task and task.planning_reply and task.planning_reply[0] == name:
            _, meter = task.planning_reply
            task.planning_reply = None
            return meter
        return {
            "calls": None,
            "usage": None,
        }  # Mixed tool batch or a native prompt without a per-response bill.
