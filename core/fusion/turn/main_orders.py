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

import logging
from functools import cached_property, partial
from typing import TYPE_CHECKING

from core.fusion.team import gates
from core.fusion.task import order_checkpoint
from core.fusion.reference import profiles
from core.provider.sources import GROK_PREFIX, native_model
from core.fusion.check.checks import Checks
from core.fusion.task.job_store import DomainError, JobStore
from core.fusion.task.task_get_result import order_card
from core.fusion.turn.main_turn import MainTurnProtocol
from core.fusion.errors import WittyFusionError
from core.fusion.task.prepare_order import prepare_order
from core.fusion.task.session_driver import SessionDriver
from core.fusion.budget.step import Side
from core.fusion.task.work_policy import RuntimeWorkPolicy

if TYPE_CHECKING:
    from core.harness.turn_operations import TurnOperations
    from core.fusion.team.runtime import WorkTeam


class MainOrders:
    def __init__(self, runtime: WorkTeam) -> None:
        parent = runtime.parent

        def eligible(model: str, role: str) -> bool:
            if parent.manager.model_info(native_model(model)) is None:
                return False
            try:
                runtime.experts.reasoning_for(model, role)
            except WittyFusionError:
                return False
            return True

        def offer(model: str, role: str) -> dict | None:
            if not eligible(model, role):
                return None
            manager = parent.manager
            candidate = {"id": model, **(profiles.load(manager.profile_root, model) or {})}
            if model.startswith(GROK_PREFIX):
                candidate["actual_model"] = model.removeprefix(GROK_PREFIX)
            elif model.startswith("api:"):
                spec = manager.api.spec(model) if manager.api is not None else None
                if spec is None:
                    return None
                candidate["actual_model"] = spec.native
            return candidate

        def record_request(request, finished, seconds, failed) -> None:
            if finished is not None and finished.usage is not None:
                parent.add_usage(
                    finished.usage,
                    measures_context=False,
                    counts_speed=False,
                    model=request["model"],
                )
            parent.checkpoints.schedule()

        def step_settings() -> tuple[Side, Side, int]:
            settings = parent.manager.settings
            return (
                Side(settings.fusion_steps_min_adaptive, settings.fusion_steps_min),
                Side(settings.fusion_steps_max_adaptive, settings.fusion_steps_max),
                settings.max_steps,
            )

        policy = RuntimeWorkPolicy(
            lambda: runtime.registry.policy,
            lambda request: parent.manager.stream(request),
            offers=offer,
            eligible=eligible,
            enabled=lambda feature: gates.enabled(parent.manager.settings, feature),
            step_settings=step_settings,
            checkpoint=partial(order_checkpoint.valid, runtime),
            record_request=record_request,
        )
        self.eligible = eligible
        self.offer = offer
        self.record_request = record_request
        self.candidates = lambda: profiles.candidates(
            parent.manager.profile_root, runtime.registry.policy
        )
        self._runtime = runtime
        from core.fusion.recovery.lost_order import recover

        self.driver = SessionDriver(
            policy,
            prepare=partial(prepare_order, runtime),
            recover=lambda ticket, binding: recover(runtime, self.store, ticket, binding),
            place=policy.place,
            checks=Checks(lambda: runtime.registry.policy, offer),
        )
        self._main = runtime.parent
        self._bound: MainTurnProtocol | None = None
        self._operations: TurnOperations | None = None

    def stop_turn(self, turn: str) -> None:
        if self._bound is not None and self._bound.user_turn == turn:
            self._bound.stop()

    def tools_for(self, turn: str) -> TurnOperations:
        from core.fusion.turn.tools import bind_main

        protocol = self.for_turn(turn)
        if self._operations is None or turn == "idle":
            self._operations = bind_main(self._main, protocol)
        return self._operations

    @cached_property
    def _path(self):
        return (
            self._main.manager.sessions.outputs(self._main.session_id).root.parent
            / "work_orders.sqlite"
        )

    @cached_property
    def store(self) -> JobStore:
        return JobStore(self._path)

    def refresh_cards(self, task_id: str | None = None) -> None:
        """Refresh at receipt boundaries, not on every streaming UI render."""
        views = [
            view
            for view in self._runtime.agents.values()
            if view.record.stage == "work_order"
            and (task_id is None or view.record.workstream == task_id)
        ]
        if not views or not self._path.is_file():
            return
        try:
            with self.store.transaction() as db:
                for view in views:
                    record = view.record
                    view.work_order = order_card(
                        db, self._main.session_id, record.workstream, record.id, record.session_id
                    )
        except DomainError:
            logging.getLogger(__name__).warning("Could not refresh work-order usage", exc_info=True)
            return
        if task_id is not None:
            self._main.changed()

    def identity_versions(self) -> dict[str, int]:
        return {
            entry.stable_id: entry.version
            for entry in self._main.manager.professors.open().snapshot().entries
            if entry.enabled
        }

    def for_turn(self, turn: str) -> MainTurnProtocol:
        if self._bound is None or self._bound.user_turn != turn:
            self._operations = None
            self._bound = MainTurnProtocol(self.store, self.driver, self._main.session_id, turn)
            self._bound.refresh_card = self.refresh_cards
            self._bound.project = self._main.project
            self._bound.user_quote_turn = self._main.transcript.user_quote_turn
            self._bound.identity_versions = self.identity_versions
            if self._runtime.gates.on("v3"):
                self._bound.plan_candidates = self.candidates
                self._bound.plan_quality = lambda: self._runtime.registry.policy.preference
        return self._bound
