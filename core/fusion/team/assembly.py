# --------------------------------------------------------------------------
# Info      :   Construct one conversation's Fusion owners and close them.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Each owner keeps its own state; this module only wires them and shuts them down.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Construct one conversation's Fusion owners and close them.

A ``FusionTeam`` is created for a writable conversation (or restored for inspection) with its
registry. It wires the owners the design names: switches (``gates``), the expert directory
(``expert``), Drive I/O (``drive/drive_io``), project maps (``map``), task packets
(``task_assemble``), ratings (``harness/rating``), the token ledger (``task_budget``), the team
policy (``agent_team``), the required state checkpoint (``harness/checkpoint``), turn metrics and
topic declarations, and the Main's work-order operations. It holds no turn logic of its own.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections.abc import Callable
from functools import cached_property

from core.fusion.team.agent_team import TeamSettings
from core.fusion.drive.drive_io import TeamDrive
from core.fusion.drive.store import Drive, DriveError
from core.fusion.team.expert import Expert, ExpertDirectory
from core.fusion.team.expert_view import ExpertTranscript, ExpertView
from core.fusion.team.gates import TeamGates
from core.fusion.turn.main_orders import MainOrders
from core.fusion.context.map import ProjectMaps
from core.fusion.budget.metrics import TurnMetrics
from core.fusion.team.policy import FusionError
from core.fusion.team.registry import FusionRegistry
from core.fusion.routing.router import TurnDeclaration
from core.fusion.task.task_assemble import TaskAssembly
from core.fusion.task.task_budget import TeamBudget
from core.fusion.tool.contract import parse_ratings
from core.harness import asking
from core.harness.checkpoint import StateCheckpoint
from core.harness.command_call import Call
from core.harness.rating import RecordRatings
from core.prompt.interaction import answer_text

from core.fusion.team.host import TeamHost

_MAP_PROJECT = "写进项目目录（.witty_map.md）"


class FusionTeam:
    def __init__(
        self,
        parent: TeamHost,
        registry: FusionRegistry,
        *,
        transcript_factory: Callable[[], ExpertTranscript],
        owner: str | None = None,
        main_tokens: int | None = None,
    ) -> None:
        self.parent = parent
        self._transcript_factory = transcript_factory
        self.registry = registry
        self.owner = (
            owner
            if owner is not None
            else parent.saved.origin.get("fusionOwner", parent.session_id)
        )
        self.main_tokens = (
            main_tokens
            if main_tokens is not None
            else parent.saved.origin.get("fusionMainTokens", 0)
        )
        if (
            not isinstance(self.owner, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.owner)
            or type(self.main_tokens) is not int
            or not 0 <= self.main_tokens <= 2**63 - 1
        ):
            raise FusionError("The retained Fusion owner or usage checkpoint is invalid.")
        self.agents = {key: self.expert_view(expert) for key, expert in registry.agents.items()}
        self.closing = False
        self.gates = TeamGates(
            lambda: getattr(getattr(self.parent, "manager", None), "settings", None)
        )
        self.checkpoint = StateCheckpoint(self._capture, lambda: self.parent.checkpoints)
        self.drive_io = TeamDrive(
            lambda: self.drive,
            root=self._drive_root,
            project=lambda: self.parent.project,
            owner=self.owner,
            settings=lambda: self.parent.manager.settings,
            enabled=lambda: self.gates.on("drive"),
            notice=self._notice,
        )
        self.packet = TaskAssembly(
            self.owner,
            project=lambda: self.parent.project,
            candidates=lambda prefix: self.drive.candidates(
                shared=False,
                retention=self.drive_io.retention(),
                include_map=False,
                key_prefix=prefix,
            ),
            readable=lambda: self.drive_io.enabled,
            warn=self.drive_io.warn,
            registry=lambda: self.registry,
            saved=lambda: self.parent.saved,
        )
        self.ratings = RecordRatings(
            enabled=lambda: self.drive_io.writable and self.gates.on("inject"),
            parse=parse_ratings,
            store=lambda: self.drive,
            errors=(DriveError, OSError, sqlite3.Error),
            warn=self.drive_io.warn,
        )
        self.budget = TeamBudget(
            registry=lambda: self.registry,
            main_tokens=lambda: self.main_tokens,
            main_usage=lambda: self.parent.usage,
            agents=lambda: self.agents,
            checkpoint=self.checkpoint,
        )
        self.experts = ExpertDirectory(
            lambda: self.parent.manager, registry=lambda: self.registry, notice=self._notice
        )
        self.settings = TeamSettings(self)
        self.metrics = TurnMetrics(
            drive_enabled=lambda: self.drive_io.enabled,
            drive_stats=self.drive_io.stats,
            retain=self._retain_task,
        )
        self.declarations = TurnDeclaration()
        self.orders = MainOrders(self)

    def expert_view(self, record: Expert, controller: TeamHost | None = None) -> ExpertView:
        return ExpertView(record, self._transcript_factory(), controller)

    def watch_for(self, child: TeamHost):
        from core.fusion.budget.watch import ExpertWatch

        if not self.gates.on("observer"):
            return None
        expert = self.registry.agents.get(child.saved.origin.get("expert"))
        if expert is not None and expert.session_id == child.session_id:
            return ExpertWatch(self, expert)
        return None

    def allows_title(self, estimate: int) -> bool:
        if self.registry.policy.max_tokens and self.orders.driver.busy:
            return False
        try:
            self.budget.check(estimate)
        except FusionError:
            return False
        return True

    def mark_title_unmetered(self) -> None:
        self.registry.unmetered = self.registry.had_unknown = True
        if self in (self.parent.active_team, self.parent.paused_team):
            self.parent.saved.fusion.update(unmetered=True, hadUnknown=True)

    def _drive_root(self):
        return self.parent.manager.root.parent / "fusion-drive"

    def _notice(self, text: str) -> None:
        self.parent.transcript.add_notice(text)
        self.parent._changed()

    def _capture(self) -> None:
        self.parent.saved.fusion = self.registry.to_json()
        if self.parent.active_team is not self:
            self.parent.saved.fusion["enabled"] = False

    def _retain_task(self, record: dict) -> None:
        self.registry.record_task(record)
        self._capture()

    @cached_property
    def drive(self) -> Drive:
        return Drive(self._drive_root(), self.parent.project or None, self.owner)

    @cached_property
    def project_maps(self) -> ProjectMaps:
        async def choose_project(call: Call) -> bool:
            questions, _ = asking.parse(
                {
                    "questions": [
                        {
                            "header": "项目地图",
                            "question": "项目地图要写进项目目录，还是只保存在本机？",
                            "options": [_MAP_PROJECT, "只保存在本机"],
                        }
                    ]
                }
            )
            answers = await self.parent._ask_questions(call, questions)
            return bool(answers and answer_text(answers[0]) == _MAP_PROJECT)

        return ProjectMaps(
            self.parent.project,
            lambda: self.drive,
            available=self.maps_available,
            choose_project=choose_project,
            warn=self.drive_io.warn,
        )

    def maps_available(self) -> bool:
        return (
            self.parent.active_team is self
            and not self.parent._close_requested
            and self.drive_io.enabled
            and self.gates.on("map")
            and bool(self.parent.project)
        )

    async def close(self) -> None:
        self.closing = True
        try:
            await self.orders.driver.close()
            await asyncio.gather(
                *(
                    view.controller.close()
                    for view in self.agents.values()
                    if view.controller is not None
                ),
                return_exceptions=True,
            )
        finally:
            self.orders = MainOrders(self)
            self.closing = (
                False  # Pausing Fusion releases processes but may resume this same team later.
            )
