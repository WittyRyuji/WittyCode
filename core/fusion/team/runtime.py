# --------------------------------------------------------------------------
# Info      :   Capabilities used by team settings and order dispatch.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep the composition root out of its own consumers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from typing import Protocol

from core.fusion.task.session_driver import SessionDriver
from core.fusion.task.task_budget import TeamBudget
from core.fusion.team.expert import Expert, ExpertDirectory
from core.fusion.team.expert_view import ExpertView
from core.fusion.team.gates import TeamGates
from core.fusion.team.host import TeamHost
from core.fusion.team.registry import FusionRegistry
from core.harness.checkpoint import StateCheckpoint


class OrderQueue(Protocol):
    driver: SessionDriver


class WorkTeam(Protocol):
    parent: TeamHost
    experts: ExpertDirectory
    budget: TeamBudget
    gates: TeamGates
    registry: FusionRegistry
    agents: dict[str, ExpertView]
    checkpoint: StateCheckpoint

    def expert_view(self, record: Expert, controller: TeamHost | None = None) -> ExpertView: ...


class EditableTeam(WorkTeam, Protocol):
    closing: bool

    @property
    def orders(self) -> OrderQueue: ...
