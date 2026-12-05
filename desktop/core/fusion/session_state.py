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
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from core.provider.openai.errors import ChatGPTError
from desktop.core.fusion import recovery as fusion_recovery
from core.fusion.backends import GUARDED
from core.fusion.continuity import RetainedTeam, snapshot as team_snapshot
from core.harness.command_call import Outcome
from core.session.record import SavedTurn
from core.session.state import SessionState
from core.session.turn import Turn
from core.session.state import PLAN

log = logging.getLogger("desktop.chatgpt")


@dataclass
class _ResumeBatch:
    text: str
    pending: list[fusion_recovery.ResumeTarget]


class FusionSessionState:
    """Own team-specific state on the live conversation."""

    def _check_fusion_switch(self) -> None:
        from core.fusion.policy import FusionError

        if (
            self._fusion_parent is not None
            or self.state is not SessionState.READY
            or self._turn is not None
            or self._fusion is not None
            and self._fusion.orders.driver.busy
        ):
            raise FusionError("The conversation must be idle before switching Fusion mode.")
        if self.saved.plan.get("status") == "pending":
            raise FusionError("Decide or revise the pending plan before switching Fusion mode.")

    def enable_fusion(
        self, policy: Any, *, reasoning: str | None = None, retained: RetainedTeam | None = None
    ) -> None:
        from core.fusion.policy import FusionError, Policy
        from core.fusion.registry import FusionRegistry
        from core.fusion.backends import native_model
        from desktop.core.fusion.runtime import FusionRuntime

        self._check_fusion_switch()
        if (
            not isinstance(policy, Policy)
            or self._fusion is not None
            or self.manager.model_info(native_model(policy.main)) is None
        ):
            raise FusionError("The Fusion main model must be available; no fallback was selected.")
        runtime = self._paused_fusion
        if runtime is None:
            if retained is not None:
                if (
                    not isinstance(retained, RetainedTeam)
                    or retained.registry.project != self.project
                ):
                    raise FusionError("The retained Fusion state does not belong to this project.")
                runtime = FusionRuntime(
                    self, retained.registry, owner=retained.owner, main_tokens=retained.main_tokens
                )
            else:
                runtime = FusionRuntime(self, FusionRegistry(self.project, policy))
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

    def disable_fusion(self, model: str, reasoning: str) -> None:
        from core.fusion.policy import FusionError

        self._check_fusion_switch()
        if (
            self._fusion is None
            or model.startswith(GUARDED)
            or self.manager.model_info(model) is None
        ):
            raise FusionError("Choose an available single-agent model before leaving Fusion.")
        self._set_fusion_mode(None, self._fusion, model, reasoning)

    async def retire_acp_context(self) -> None:
        """A successful handoff keeps the old native reference as evidence, not as the destination's context."""
        checkpoint = self.saved.origin.get("fusionAcp")
        if checkpoint is None:
            return
        archives = self.saved.origin.get("fusionAcpHistory", [])
        if not isinstance(checkpoint, dict) or not isinstance(archives, list):
            raise ChatGPTError("ACP 上下文检查点损坏，未切换模型。", code="fusion_acp_context")
        await self.native_seat.close()
        before = self.saved.origin
        self.saved.origin = {key: value for key, value in before.items() if key != "fusionAcp"}
        self.saved.origin["fusionAcpHistory"] = [*archives, {**checkpoint, "model": self.model}]
        try:
            self._save_now(required=True)
        except BaseException:
            self.saved.origin = before
            raise

    async def release_inactive_acp(self) -> None:
        """Keep durable contexts, not unused Devin processes, when switching back to the own loop."""
        if not self.model.startswith("devin:"):
            await self.native_seat.close()
        if self._paused_fusion is not None:
            await self._paused_fusion.close()
        if self._fusion is not None:
            retired = [
                view.controller.native_seat.acp
                for view in self._fusion.agents.values()
                if view.record.status == "retired"
                and view.controller is not None
                and view.controller.native_seat.acp is not None
                and view.controller.native_seat.acp.client is not None
            ]
            if retired:
                await asyncio.gather(*(acp.close() for acp in retired), return_exceptions=True)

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
            self._fusion,
            self._paused_fusion,
            self.requested_model,
            self.transcript.model,
            self.reasoning,
            self.saved.model,
            self.saved.reasoning,
            self.saved.fusion,
            self.saved.origin,
            self.saved.prompt,
        )
        runtime = active or paused
        self._fusion, self._paused_fusion = active, paused
        self.requested_model = self.transcript.model = model
        if reasoning is not None:
            self.reasoning = reasoning
        self.saved.fusion = runtime.registry.to_json()
        if active is None:
            self.saved.fusion["enabled"] = False
        self.saved.origin = {
            **self.saved.origin,
            "fusionOwner": runtime.owner,
            "fusionMainTokens": runtime.main_tokens,
        }
        if settings_snapshot is not None:
            self.saved.origin["fusionSettings"] = settings_snapshot
        elif "fusionSettings" not in self.saved.origin:
            self.saved.origin["fusionSettings"] = runtime.settings_snapshot(runtime.registry.policy)
            if not before[7]:  # A newly enabled session may have an explicit per-session policy.
                settings = self.manager.settings
                self.saved.origin["fusionSettings"] = {
                    "main": settings.fusion_main,
                    "workers": list(settings.fusion_workers),
                    "light": settings.fusion_light,
                    "reasoning": dict(settings.fusion_reasoning),
                    "preference": settings.fusion_preference,
                    "maxSeconds": settings.fusion_max_seconds,
                    "maxSecondsAdaptive": settings.fusion_max_seconds_adaptive,
                }
        self.saved.prompt = {}  # Mode instructions must also change when the underlying main model stays the same.
        try:
            self._save_now(required=True)
        except BaseException:
            (
                self._fusion,
                self._paused_fusion,
                self.requested_model,
                self.transcript.model,
                self.reasoning,
                self.saved.model,
                self.saved.reasoning,
                self.saved.fusion,
                self.saved.origin,
                self.saved.prompt,
            ) = before
            raise
        self.speed = None  # Entering or leaving Fusion does not inherit a paid speed choice.
        if active is None:
            self._fusion_resume_batch = None
        self.refresh_context()
        self._notify("settings")
        self._changed()

    def retained_team(self, ledger) -> dict | None:
        runtime = self._fusion or self._paused_fusion
        if runtime is None:
            return None
        return team_snapshot(
            runtime.registry,
            owner=runtime.owner,
            main_tokens=runtime.main_tokens + (self.usage.total if self.usage is not None else 0),
            settings=self.saved.origin.get(
                "fusionSettings", runtime.settings_snapshot(runtime.registry.policy)
            ),
            ledger=ledger,
        )

    @property
    def paused_team(self):
        return self._paused_fusion

    @property
    def active_team(self):
        """Only the active team may accept edits; a paused team is displayable but not editable."""
        return self._fusion

    @property
    def agents(self) -> dict[str, Any]:
        runtime = self._fusion or self._paused_fusion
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

    def _declare_state(self) -> dict[str, Any] | None:
        """The running turn's declaration receipt; a pending one has no ``intent`` yet and unlocks nothing."""
        receipt = getattr(self, "_declare_receipt", None)
        return receipt if isinstance(receipt, dict) and receipt.get("turn") is self._turn else None

    def _fusion_feedback_turn(self, turn: Turn | None) -> SavedTurn | None:
        if (
            self._fusion is None
            or self._fusion_identity is not None
            or turn is None
            or turn is not self._turn
            or not turn.running
            or not self.saved.turns
        ):
            return None
        record = self.saved.turns[-1]
        return record if record.start == self._turn_start and record.finished is None else None

    def _fusion_opening(self, turn: Turn | None, text: str) -> None:
        if text and (record := self._fusion_feedback_turn(turn)) is not None and not record.opening:
            assert turn is not None
            record.opening = text
            self.transcript.set_turn_opening(turn, text)
            self._save_soon()
            self._changed()

    def _fusion_expert_started(self, turn: Turn | None, label: str) -> None:
        if (
            record := self._fusion_feedback_turn(turn)
        ) is not None and label not in record.dispatches:
            assert turn is not None
            record.dispatches.append(label)
            self.transcript.add_turn_dispatch(turn, label)
            self._save_soon()
            self._changed()

    async def _declare_topic(
        self, kind: str, intent: str, topic: str, next_step: str = ""
    ) -> Outcome:
        """The main agent's one routing declaration per turn; a rename cannot reopen it this turn."""
        receipt = self._declare_state()
        if receipt is not None:
            task = receipt.get("task")
            if task is None:
                return receipt["outcome"]
            try:
                return await task  # A parallel declare shares the spend instead of re-running it.
            except Exception as error:
                return Outcome(f"Declare failed: {type(error).__name__}.", True)
        turn = self._turn
        task = asyncio.ensure_future(self._route_topic(kind, intent, topic))
        self._declare_receipt = {"turn": turn, "task": task}
        self._fusion_opening(turn, next_step)
        try:
            outcome = await task
        except Exception as error:
            outcome = Outcome(f"Declare failed: {type(error).__name__}.", True)
        self._declare_receipt = {
            "turn": turn,
            "kind": kind,
            "intent": intent,
            "failed": outcome.is_error,
            "outcome": outcome,
        }
        return self._record_fusion_declaration(self._declare_receipt)

    def _record_fusion_declaration(self, receipt: dict) -> Outcome:
        record = self.saved.turns[-1] if self.saved.turns else None
        if (
            receipt["intent"] == "execute"
            and not receipt["outcome"].is_error
            and record is not None
            and record.start == self._turn_start
            and record.finished is None
        ):
            record.fusion_task = record.fusion_task or uuid.uuid4().hex
            record.fusion_kind = receipt["kind"]
            try:
                self._save_now(required=True)
            except ChatGPTError:
                record.fusion_task = record.fusion_kind = ""
                receipt.update(
                    failed=True,
                    outcome=Outcome("Could not save the Fusion task before dispatch.", True),
                )
        return receipt["outcome"]

    async def _route_topic(self, kind: str, intent: str, topic: str) -> Outcome:
        from desktop.core.fusion import debate_bridge
        from desktop.core.fusion.debate import DebateError
        from core.fusion.policy import FusionError

        if self._fusion is None:
            return Outcome("Fusion mode is not active; answer directly.", True)
        if kind == "simple":
            from core.fusion.work_order_tools import SIMPLE_GUIDE

            text = "Declared simple: no debate."
            if intent == "execute":
                text += " " + SIMPLE_GUIDE
        else:
            try:
                result = await debate_bridge.discuss(self, topic)
            except (DebateError, FusionError) as error:
                # A failed declare stays failed: this turn cannot plan or delegate off it.
                return Outcome(
                    f"Declare failed: {error} Do not plan or delegate on this declaration.", True
                )
            text = debate_bridge.result_text(result)
        if intent == "plan" or kind == "complex" and intent == "execute":
            text += "\n\n" + await self._team_snapshot()
        return Outcome(text)

    async def _team_snapshot(self) -> str:
        """Local model profiles of the Fusion seats, read-only, for planning and work split."""
        from core.fusion.work_order_tools import PLAN_GUIDE

        return PLAN_GUIDE + await self._frontiercode_reference()

    async def _frontiercode_reference(self) -> str:
        from desktop.core.fusion import cognition_benchmark, profiles
        from core.fusion.policy import FusionError

        fusion = self._fusion
        policy = fusion.registry.policy
        seats = []
        for seat, role, models in (
            ("L1", "main", (policy.main,)),
            ("L2", "worker", policy.workers),
            ("L3", "light", policy.lights),
        ):
            for model in models:
                if cognition_benchmark.matches(model):
                    try:
                        seats.append((seat, model, fusion.reasoning_for(model, role)))
                    except FusionError:
                        continue  # No confirmed effort; never infer one from the native model ID.
        if not seats:
            return ""
        reference = await asyncio.to_thread(
            profiles.frontiercode_snapshot, self.manager.profile_root, seats
        )
        return "\n\n" + reference if reference else ""

    @property
    def fusion_resume_waiting(self) -> bool:
        return (
            self._fusion_resume_question is not None
            or self._fusion_resume_batch is not None
            and self.state is SessionState.READY
        )

    @staticmethod
    def _resume_options(targets: tuple[fusion_recovery.ResumeTarget, ...]) -> tuple[str, ...]:
        options = tuple(f"{n}. {target.label}" for n, target in enumerate(targets, 1))
        return (*options, "全部续作") if len(targets) > 1 else options

    def _current_resume_target(
        self, target: fusion_recovery.ResumeTarget
    ) -> fusion_recovery.ResumeTarget | None:
        _, candidates = fusion_recovery.resume_targets(self.saved, selected_task=target.task)
        return next(
            (t for t in candidates if (t.task, t.kind) == (target.task, target.kind)),
            None,
        )

    @staticmethod
    def _resume_notice(target: fusion_recovery.ResumeTarget) -> str:
        return (
            "Continue the original task from its checkpoint. Do not replay tools with unknown effects.\nOriginal task: "
            + target.label
        )

    def _fusion_sections(self, tools) -> dict[str, str]:
        if self._fusion is None:
            return {}
        extra = {"fusion": self._fusion.instructions()}
        if tools.topic_declarer is not None:
            from desktop.core.fusion import debate_bridge

            extra["debate"] = debate_bridge.DECLARE_TOPIC_GUIDANCE
        return extra

    def _include_project_rules(self) -> bool:
        return (
            self._fusion_parent is None
        )  # The frozen packet supplies the expert's project rules via P6.

    @property
    def fusion_title_attempted(self) -> bool:
        from desktop.core.fusion.title import ATTEMPT

        return ATTEMPT in self.saved.origin

    @property
    def fusion_title_running(self) -> bool:
        return self._fusion_title_task is not None and not self._fusion_title_task.done()

    def prepare_fusion_title(self, question: str, allowed: Callable[[], bool]) -> None:
        from desktop.core.fusion.title import source

        if self._live() is None or self.fusion_title_running:
            return
        try:
            if (account := source(self, self.running_model)) is not None:
                self._pending_fusion_title = (question, account, allowed)
        except Exception as error:
            log.info("Could not identify the Fusion title source: %s", type(error).__name__)

    def _check_fusion_title_source(self, *, native_account: str | None = None) -> None:
        """Do not name under the selection at send time if the main transport picked up another source."""
        candidate = self._pending_fusion_title
        if candidate is None:
            return
        from desktop.core.fusion.title import source

        model = self.running_model
        try:
            if source(self, model) == candidate[1] and (
                not model.startswith("devin:") or native_account == candidate[1][1]
            ):
                return
        except Exception as error:
            log.info("Could not verify the Fusion title source: %s", type(error).__name__)
        self._pending_fusion_title = None

    def _model_progress(self) -> None:
        # A native ACP prompt can already be streaming or waiting on a bridge tool before session/prompt returns.
        self._keep_first_prompt()
        self._start_parallel_fusion_title()

    def _start_parallel_fusion_title(self) -> None:
        candidate, fusion = self._pending_fusion_title, self._fusion
        if (
            candidate is None
            or fusion is None
            or fusion.registry.policy.max_tokens
            or not self.history_ready
            or self._close_requested
            or self._turn is None
            or self._turn.stopping
        ):
            return
        self._pending_fusion_title = None
        self._fusion_title_task = self._spawn(
            self._generate_fusion_title(candidate, self.running_model)
        )

    def _cancel_fusion_title(self) -> asyncio.Task[None] | None:
        task = self._fusion_title_task
        if task is not None and not task.done():
            if not task.cancelling():
                task.cancel()
            return task
        return None

    async def _generate_fusion_title(
        self, candidate: tuple[str, Any, Callable[[], bool]], model: str
    ) -> None:
        from desktop.core.fusion.title import generate

        try:
            question, account, allowed = candidate
            await generate(self, question, model, account, allowed)
        except Exception as error:
            log.info("Could not save a Fusion title: %s", type(error).__name__)

    def _record_fusion_cancellation(self, turn: Turn) -> None:
        record = self._fusion_feedback_turn(turn)
        if not self._close_requested and record is not None and record.fusion_task:
            turn.fusion_outcome = record.fusion_outcome = "cancelled"

    def _schedule_fusion_recovery(self) -> None:
        if (
            self._fusion_resume_batch is not None
            and self._fusion is not None
            and self.state is SessionState.READY
            and not self._close_requested
        ):
            asyncio.get_running_loop().call_soon(self._service_fusion_recovery)

    def _service_fusion_recovery(self) -> None:
        batch, rt = self._fusion_resume_batch, self._fusion
        if (
            batch is None
            or rt is None
            or self.state is not SessionState.READY
            or self._close_requested
        ):
            return
        if self.mode == PLAN or self.stop_hook_blocked:
            self._fusion_resume_batch = None
            self.transcript.add_notice("Fusion：已停止启动其余续作，原任务仍保留。")
            self._changed()
            return
        try:
            while batch.pending:
                target = self._current_resume_target(batch.pending.pop(0))
                if target is None:
                    continue  # no longer an eligible original task
                if self.send_prompt(batch.text, resume_target=target):
                    return
                break
        except ChatGPTError:
            self.transcript.add_notice("Fusion：续作未能启动，已保留原任务。")
        self._fusion_resume_batch = None
        self._changed()

    def cancel_waiting_fusion(self) -> bool:
        if self._fusion is None or self.state is not SessionState.READY:
            return False
        if self._fusion_resume_question is not None:
            self._fusion_resume_question = None
            self._changed()
            return True
        batch = self._fusion_resume_batch
        self._fusion_resume_batch = None
        if batch is not None:
            self._changed()
        return batch is not None
