# --------------------------------------------------------------------------
# Info      :   Switch the team on and off for the live conversation and own its policy.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Keep routing, recovery, title policy and roles outside Harness.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Own team-specific state on the live conversation."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any

from core.provider.sources import GUARDED, native_model
from core.fusion.team.expert import Expert
from core.fusion.team.policy import FusionError, Policy
from core.fusion.team.reasoning import configured_effort
from core.fusion.team.registry import FusionRegistry
from core.fusion.routing.affinity import affinity_json
from core.fusion.routing.router import expert_context
from core.fusion.team.team_edits import TeamEdits
from core.fusion.errors import WittyFusionRestoreError
from core.harness.title import TITLE_ATTEMPT, TITLE_ATTEMPTED, TITLE_PENDING
from core.fusion.recovery.manual import ManualResume
from core.fusion.team.title_job import TitleJob
from core.fusion.team.continuity import RetainedTeam, snapshot as team_snapshot
from core.run_state import SessionState

if TYPE_CHECKING:
    from core.fusion.team.runtime import EditableTeam


class AgentTeam:
    """Switch the team on and off for the live conversation; experts and their prompts follow it."""

    def __init__(self, host, create):
        self._host, self._create = host, create
        self.active = self.paused = None
        self.resume = ManualResume()
        self.title = TitleJob()

    async def restore(self, saved):
        host = self._host
        registry = FusionRegistry.from_json(host.project, saved.fusion)
        enabled = saved.fusion.get("enabled", True)
        if not isinstance(enabled, bool) or host.fusion_parent is not None:
            raise WittyFusionRestoreError("fusion.restore.mode")
        if enabled and native_model(registry.policy.main) != host.model:
            raise WittyFusionRestoreError("fusion.restore.main_model")
        if saved.origin.get(TITLE_ATTEMPT) == TITLE_PENDING:
            saved.origin[TITLE_ATTEMPT] = TITLE_ATTEMPTED
        try:
            runtime = self._create(host, registry)
        except FusionError as error:
            raise WittyFusionRestoreError("fusion.restore.owner") from error
        self.active, self.paused = (runtime, None) if enabled else (None, runtime)
        runtime.orders.refresh_cards()
        if registry.plans:
            from core.fusion.recovery.checkpoint_evidence import reconcile

            def commit(case, updates, agent):
                case.update(updates)
                if agent is not None:
                    agent.status = "done"

            for key in tuple(registry.plans):
                await reconcile(
                    lambda key=key: (key, registry.plans.get(key)),
                    project=host.project,
                    store=host.outputs,
                    drive=runtime.drive_io,
                    expert_for=registry.agents.get,
                    commit=commit,
                )
        runtime.checkpoint()

    def _check_fusion_switch(self) -> None:
        if (
            self._host.fusion_parent is not None
            or self._host.state is not SessionState.READY
            or self._host.current_turn is not None
            or self.active is not None
            and self.active.orders.driver.busy
        ):
            raise FusionError("The conversation must be idle before switching Fusion mode.")
        if self._host.saved.plan.get("status") == "pending":
            raise FusionError("Decide or revise the pending plan before switching Fusion mode.")

    def enable(
        self, policy: Any, *, reasoning: str | None = None, retained: RetainedTeam | None = None
    ) -> None:
        self._check_fusion_switch()
        if (
            not isinstance(policy, Policy)
            or self.active is not None
            or self._host.manager.model_info(native_model(policy.main)) is None
        ):
            raise FusionError("The Fusion main model must be available; no fallback was selected.")
        runtime = self.paused
        if runtime is None:
            if retained is not None:
                if (
                    not isinstance(retained, RetainedTeam)
                    or retained.registry.project != self._host.project
                ):
                    raise FusionError("The retained Fusion state does not belong to this project.")
                runtime = self._create(
                    self._host,
                    retained.registry,
                    owner=retained.owner,
                    main_tokens=retained.main_tokens,
                )
            else:
                runtime = self._create(self._host, FusionRegistry(self._host.project, policy))
        if runtime.registry.policy != policy:
            raise FusionError("The retained Fusion configuration does not match this conversation.")
        configured = runtime.experts.reasoning_for(policy.main)
        baseline = None
        if retained is not None:
            baseline = (
                retained.settings if retained.settings is not None else policy_snapshot(policy)
            )
        self._set_fusion_mode(
            runtime,
            None,
            native_model(policy.main),
            configured if configured is not None else reasoning,
            settings_snapshot=baseline,
        )

    def disable(self, model: str, reasoning: str) -> None:
        self._check_fusion_switch()
        if (
            self.active is None
            or model.startswith(GUARDED)
            or self._host.manager.model_info(model) is None
        ):
            raise FusionError("Choose an available single-agent model before leaving Fusion.")
        self._set_fusion_mode(None, self.active, model, reasoning)

    async def release_inactive_acp(self) -> None:
        """Keep durable contexts, not unused Devin processes, when switching back to the own loop."""
        if not self._host.model.startswith("devin:"):
            await self._host.native_seat.close()
        if self.paused is not None:
            await self.paused.close()
        if self.active is not None:
            retired = [
                view.controller.native_seat.acp
                for view in self.active.agents.values()
                if view.record.status == "retired"
                and view.controller is not None
                and view.controller.native_seat.acp is not None
                and view.controller.native_seat.acp.client is not None
            ]
            if retired:
                await asyncio.gather(*(acp.close() for acp in retired), return_exceptions=True)

    def apply_prepared(
        self, runtime, model, reasoning, *, settings_snapshot, activate_paused=False
    ):
        if (self.paused if activate_paused else self.active) is not runtime:
            raise FusionError("The prepared configuration belongs to a different team binding.")
        self._check_fusion_switch()
        self._set_fusion_mode(runtime, None, model, reasoning, settings_snapshot=settings_snapshot)

    def _set_fusion_mode(
        self,
        active: Any,
        paused: Any,
        model: str,
        reasoning: str | None,
        *,
        settings_snapshot: Any = None,
    ) -> None:
        before = (
            self.active,
            self.paused,
            self._host.requested_model,
            self._host.transcript.model,
            self._host.reasoning,
            self._host.saved.model,
            self._host.saved.reasoning,
            self._host.saved.fusion,
            self._host.saved.origin,
            self._host.saved.prompt,
        )
        runtime = active or paused
        self.active, self.paused = active, paused
        self._host.requested_model = self._host.transcript.model = model
        if reasoning is not None:
            self._host.reasoning = reasoning
        self._host.saved.fusion = runtime.registry.to_json()
        if active is None:
            self._host.saved.fusion["enabled"] = False
        self._host.saved.origin = {
            **self._host.saved.origin,
            "fusionOwner": runtime.owner,
            "fusionMainTokens": runtime.main_tokens,
        }
        if settings_snapshot is not None:
            self._host.saved.origin["fusionSettings"] = settings_snapshot
        elif "fusionSettings" not in self._host.saved.origin:
            self._host.saved.origin["fusionSettings"] = policy_snapshot(runtime.registry.policy)
            if not before[7]:  # A newly enabled session may have an explicit per-session policy.
                settings = self._host.manager.settings
                self._host.saved.origin["fusionSettings"] = {
                    "main": settings.fusion_main,
                    "workers": list(settings.fusion_workers),
                    "light": settings.fusion_light,
                    "reasoning": dict(settings.fusion_reasoning),
                    "affinities": affinity_json(settings.fusion_affinities),
                    "preference": settings.fusion_preference,
                    "maxSeconds": settings.fusion_max_seconds,
                    "maxSecondsAdaptive": settings.fusion_max_seconds_adaptive,
                }
        self._host.saved.prompt = {}  # Mode instructions must also change when the underlying main model stays the same.
        try:
            self._host.checkpoints.now(required=True)
        except BaseException:
            (
                self.active,
                self.paused,
                self._host.requested_model,
                self._host.transcript.model,
                self._host.reasoning,
                self._host.saved.model,
                self._host.saved.reasoning,
                self._host.saved.fusion,
                self._host.saved.origin,
                self._host.saved.prompt,
            ) = before
            raise
        self._host.speed = None  # Entering or leaving Fusion does not inherit a paid speed choice.
        if active is None:
            self.resume.clear()
        self._host.refresh_context()
        self._host.notify("settings")
        self._host.changed()

    def snapshot(self, ledger) -> dict | None:
        runtime = self.active or self.paused
        if runtime is None:
            return None
        return team_snapshot(
            runtime.registry,
            owner=runtime.owner,
            main_tokens=runtime.main_tokens
            + (self._host.usage.total if self._host.usage is not None else 0),
            settings=self._host.saved.origin.get(
                "fusionSettings", policy_snapshot(runtime.registry.policy)
            ),
            ledger=ledger,
        )

    @property
    def agents(self) -> dict[str, Any]:
        runtime = self.active or self.paused
        return runtime.agents if runtime is not None else {}

    def agent_prompts(self) -> list[Any]:
        return [
            prompt
            for view in self.agents.values()
            if view.controller is not None
            for prompt in view.controller.transcript.pending_prompts()
        ]

    def answer_agent_permission(self, agent_id: str, prompt_id: str, value: str) -> bool:
        view = self.agents.get(agent_id)
        return bool(
            view and view.controller and view.controller.answer_permission(prompt_id, value)
        )

    def answer_agent_question(self, agent_id: str, prompt_id: str, answers: Any) -> bool:
        view = self.agents.get(agent_id)
        return bool(
            view and view.controller and view.controller.answer_question(prompt_id, answers)
        )


def policy_snapshot(policy: Policy) -> dict[str, Any]:
    return {
        key: value
        for key, value in policy.to_json().items()
        if key not in ("maxCalls", "maxTokens")
    }


class TeamSettings:
    """The team's policy: the global preset, a prepared change and its application to the session."""

    def __init__(self, team: EditableTeam) -> None:
        self._team = team

    def _idle(self) -> bool:
        team = self._team
        return (
            team.parent.state is SessionState.READY
            and not team.orders.driver.busy
            and not team.closing
        )

    def global_preset(self) -> dict[str, Any]:
        from core.fusion.team.preferences import fusion_light_pool

        settings = self._team.parent.manager.settings
        lights = fusion_light_pool(settings)
        return {
            "main": settings.fusion_main,
            "workers": list(settings.fusion_workers),
            "light": lights[0] if lights else "",
            "lights": lights,
            "maxSeconds": settings.fusion_max_seconds,
            "maxSecondsAdaptive": settings.fusion_max_seconds_adaptive,
            "preference": settings.fusion_preference,
            "reasoning": dict(settings.fusion_reasoning),
            "affinities": affinity_json(settings.fusion_affinities),
        }

    def pending(self) -> Policy | None:
        team = self._team
        current = team.registry.policy
        desired = self.global_preset()
        # An unconfigured global preset must not invalidate a restored, self-contained session.
        if not all(desired[key] for key in ("main", "workers", "light")):
            return None
        previous = team.parent.saved.origin.get("fusionSettings", policy_snapshot(current))
        defaults = {"maxSecondsAdaptive": False, "affinities": {}}
        delta = {
            key: value
            for key, value in desired.items()
            if value != previous.get(key, defaults.get(key))
        }
        return Policy.from_json({**current.to_json(), **delta}) if delta else None

    def prepare(self, policy: Policy) -> FusionRegistry:
        if not self._idle():
            raise FusionError(
                "Wait for the current turn and experts before applying Fusion settings."
            )
        manager = self._team.parent.manager
        for model, role in [
            (policy.main, "main"),
            *((model, "worker") for model in policy.workers),
            *((model, "light") for model in policy.lights),
        ]:
            info = manager.model_info(native_model(model))
            if info is None:
                raise FusionError(
                    "A configured Fusion model is unavailable; no fallback was selected."
                )
            configured_effort(policy.reasoning, model, info.efforts, role=role)
        return self.prepare_policy(policy, preset_snapshot=self.global_preset())

    def prepare_policy(
        self, policy: Policy, *, preset_snapshot: dict[str, Any] | None = None
    ) -> FusionRegistry:
        # A live policy change is not a restore: keep the frozen allocations and capture any preset separately.
        registry = self._team.registry
        prepared = replace(
            registry,
            policy=policy,
            agents={key: replace(record) for key, record in registry.agents.items()},
            allocations={key: dict(record) for key, record in registry.allocations.items()},
            task_metrics=list(registry.task_metrics),
            preset_snapshot=preset_snapshot,
        )
        for expert in prepared.agents.values():
            if expert.status != "retired" and not prepared.authorized(
                expert.model,
                expert.role,
                expert.seat,
                expert.identity,
                expert.workstream,
                expert.plan,
                expert.stage,
            ):
                # The next delegation selects the current seat/role model and carries over this expert's context.
                expert.replaced_status, expert.status = expert.status, "retired"
        return prepared

    def apply(
        self, prepared: FusionRegistry, reasoning: str | None, *, activate_paused=False
    ) -> None:
        team = self._team
        if not self._idle():
            raise FusionError(
                "Wait for the current turn and experts before applying Fusion settings."
            )
        before = team.registry, team.agents
        current = team.registry
        # The source-model summary may report usage after preparation. Never roll that evidence back.
        prepared.calls, prepared.tokens = current.calls, current.tokens
        prepared.misroutes = current.misroutes
        team.registry = prepared
        team.agents = {
            key: team.expert_view(
                record, team.agents[key].controller if key in team.agents else None
            )
            for key, record in prepared.agents.items()
        }
        try:
            team.parent.team.apply_prepared(
                team,
                native_model(prepared.policy.main),
                reasoning,
                settings_snapshot=prepared.preset_snapshot,
                activate_paused=activate_paused,
            )
        except BaseException:
            team.registry, team.agents = before
            raise

    def edits(self, current: Callable[[], bool]) -> TeamEdits:
        team = self._team
        registry = team.registry

        def added(expert: Expert) -> None:
            team.agents[expert.id] = team.expert_view(expert)

        return TeamEdits(
            registry,
            current=lambda: current()
            and team.registry is registry
            and not team.closing
            and team.parent.state is SessionState.READY
            and team.parent.active_team is team,
            available=lambda model: team.parent.manager.model_info(native_model(model)) is not None,
            load_archive=partial(expert_context, team),
            checkpoint=team.checkpoint,
            changed=team.parent.changed,
            added=added,
        )
