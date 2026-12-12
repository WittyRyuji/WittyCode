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

from core.fusion.budget.metrics import TurnMetrics
from core.fusion.drive.drive_io import TeamDrive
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
    drive_io: TeamDrive

    def expert_view(self, record: Expert, controller: TeamHost | None = None) -> ExpertView: ...


class WatchOrders(Protocol):
    def offer(self, model: str, role: str) -> dict | None: ...
    def record_request(self, request, finished, seconds, failed) -> None: ...


class WatchedTeam(WorkTeam, Protocol):
    metrics: TurnMetrics

    @property
    def orders(self) -> WatchOrders: ...


class EditableTeam(WorkTeam, Protocol):
    closing: bool

    @property
    def orders(self) -> OrderQueue: ...
