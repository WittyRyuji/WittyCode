# --------------------------------------------------------------------------
# Info      :   Present an expert record and its already attached controller.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Listing experts and reading their display state must not create sessions.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from core.provider.sources import native_model
from core.fusion.team.expert import Expert
from core.session.view.transcript import Transcript

if TYPE_CHECKING:
    from core.session.conversation import HarnessSession


@dataclass(slots=True)
class ExpertView:
    record: Expert
    controller: HarnessSession | None = None
    empty: Transcript = field(default_factory=Transcript)

    @property
    def session_id(self) -> str:
        return self.record.id

    @property
    def name(self) -> str:
        return self.record.label + ("（已转交）" if self.record.status == "retired" else "")

    @property
    def role(self) -> str:
        return "轻量专家" if self.record.role == "light" else "工作专家"

    @property
    def agent_model(self) -> str:
        return native_model(self.record.model)

    @property
    def agent_effort(self) -> str:
        return self.controller.reasoning if self.controller is not None else ""

    @property
    def task(self) -> str:
        return self.record.task

    @property
    def status(self) -> str:
        if self.controller is not None and self.controller.transcript.pending_prompts():
            return "waiting"
        return {
            "idle": "pending",
            "running": "working",
            "done": "done",
            "failed": "failed",
            "interrupted": "stopped",
            "retired": "stopped",
        }[self.record.status]

    @property
    def started_at_s(self) -> float:
        return self.record.started_at

    @property
    def finished_at_s(self) -> float | None:
        return self.record.finished_at

    @property
    def transcript(self) -> Transcript:
        return self.controller.transcript if self.controller is not None else self.empty
