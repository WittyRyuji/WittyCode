# --------------------------------------------------------------------------
# Info      :   Keep one logical session's execution state across native binding changes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A draft becomes retained only on a storage receipt or evidence of a native user turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from core.provider.sources import OWN_ENGINE, runtime_engine
from core.session.record.history import prepend
from core.session.goal.goal import GoalRun
from core.session.binding.identity import row_id
from core.session.input.messages import MessageQueue
from core.session.turn.preparation import Preparation
from core.session.state import SessionState
from core.session.binding.switch_intent import SwitchIntent
from core.session.title import FirstTitle
from core.session.turn.record import TurnStatus
from core.session.meter.token_count import UsageLedger


@dataclass(eq=False)
class LiveSession:
    cid: str
    controller: Any
    project: str
    selection: SwitchIntent
    history: dict[str, Any] | None = None
    in_history: bool = False
    switching: bool = False
    created_at: float = field(default_factory=time.time)
    preparation: Preparation = field(default_factory=Preparation)
    queue: MessageQueue = field(init=False)
    goals: GoalRun = field(default_factory=GoalRun)
    ledger: UsageLedger = field(default_factory=UsageLedger)
    first_title: FirstTitle = field(default_factory=FirstTitle)

    def __post_init__(self) -> None:
        self.queue = MessageQueue(self.cid)

    @property
    def engine(self) -> str:
        return runtime_engine(getattr(self.controller, "engine", OWN_ENGINE))

    @property
    def row(self) -> str:
        native = getattr(self.controller, "session_id", None)
        return row_id(self.engine, native) if native else ""

    def evictable(self) -> bool:
        return not (
            self.switching
            or self.preparation.task is not None
            or self.queue
            or self.queue.claiming
            or self.goals.active is not None
            or getattr(self.controller, "fusion_resume_waiting", False)
        )

    def retain(self) -> bool:
        if self.in_history or self.switching:
            return False
        self.in_history = True
        return True

    def first_dispatch(self) -> Literal["retained", "unsent"] | None:
        if self.in_history or self.switching:
            return None
        turns = self.controller.transcript.turns
        turn = turns[-1] if turns else None
        ready = getattr(self.controller, "history_ready", None)
        if ready is None and turn is not None and turn.user_block is not None:
            ready = turn.status is TurnStatus.DONE or any(
                b.kind in ("text", "thinking", "tool") for b in turn.blocks
            )
        if ready:
            return "retained"
        if turn is not None and turn.status in (TurnStatus.FAILED, TurnStatus.INTERRUPTED):
            self.queue.unsent.add(turn)
            return "unsent"
        return None

    def restore_prefix(self) -> None:
        source = self.controller
        if (
            not self.history
            or self.switching
            or source.state not in (SessionState.READY, SessionState.RUNNING)
            or not getattr(source, "history_loaded", True)
        ):
            return
        prefix = self.history["turns"]
        if prefix and prefix[0] not in source.transcript.turns:
            if not source.transcript.turns:
                source.handoff = self.history.get("handoff")
            prepend(source.transcript, prefix, self.row)
