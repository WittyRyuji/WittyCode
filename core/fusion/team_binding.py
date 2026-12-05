# --------------------------------------------------------------------------
# Info      :   Own team-specific state on the live conversation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Keep routing, recovery, title policy and roles outside Harness.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Own team-specific state on the live conversation."""

from __future__ import annotations

import asyncio
from typing import Any
from core.fusion.recovery import restore_registry
from core.fusion.manual_resume import ManualResume
from core.fusion.title_job import TitleJob
from core.fusion.backends import GUARDED
from core.fusion.continuity import RetainedTeam, snapshot as team_snapshot
from core.session.state import SessionState


class TeamBinding:
    """Own team-specific state on the live conversation."""

    def __init__(self, host, create):
        self._host, self._create = host, create
        self.active = self.paused = None
        self.resume = ManualResume()
        self.title = TitleJob()

    def restore(self, saved):
        host = self._host
        registry, enabled = restore_registry(
            saved, host.project, host.model, expert=host._fusion_parent is not None
        )
        runtime = self._create(host, registry)
        self.active, self.paused = (runtime, None) if enabled else (None, runtime)
        runtime._checkpoint()

    def _check_fusion_switch(self) -> None:
        from core.fusion.policy import FusionError

        if (
            self._host._fusion_parent is not None
            or self._host.state is not SessionState.READY
            or self._host._turn is not None
            or self.active is not None
            and self.active.orders.driver.busy
        ):
            raise FusionError("The conversation must be idle before switching Fusion mode.")
        if self._host.saved.plan.get("status") == "pending":
            raise FusionError("Decide or revise the pending plan before switching Fusion mode.")

    def enable(
        self, policy: Any, *, reasoning: str | None = None, retained: RetainedTeam | None = None
    ) -> None:
        from core.fusion.policy import FusionError, Policy
        from core.fusion.registry import FusionRegistry
        from core.fusion.backends import native_model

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
        configured = runtime.reasoning_for(policy.main)
        baseline = None
        if retained is not None:
            baseline = (
                retained.settings
                if retained.settings is not None
                else runtime.settings_snapshot(policy)
            )
        self._set_fusion_mode(
            runtime,
            None,
            native_model(policy.main),
            configured if configured is not None else reasoning,
            settings_snapshot=baseline,
        )

    def disable(self, model: str, reasoning: str) -> None:
        from core.fusion.policy import FusionError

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
        from core.fusion.policy import FusionError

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
            self._host.saved.origin["fusionSettings"] = runtime.settings_snapshot(
                runtime.registry.policy
            )
            if not before[7]:  # A newly enabled session may have an explicit per-session policy.
                settings = self._host.manager.settings
                self._host.saved.origin["fusionSettings"] = {
                    "main": settings.fusion_main,
                    "workers": list(settings.fusion_workers),
                    "light": settings.fusion_light,
                    "reasoning": dict(settings.fusion_reasoning),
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
        self._host._notify("settings")
        self._host._changed()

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
                "fusionSettings", runtime.settings_snapshot(runtime.registry.policy)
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
