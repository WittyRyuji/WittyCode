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
import contextlib
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from desktop.core.provider.openai.errors import ChatGPTError
from desktop.core.fusion import recovery as fusion_recovery, verification_case
from desktop.core.fusion.backends import GUARDED
from desktop.core.harness.command_call import Outcome
from desktop.core.harness.store import SavedTurn
from desktop.core.session.state import SessionState
from desktop.core.transcript import Turn
from desktop.core.session.state import PLAN

log = logging.getLogger("desktop.chatgpt")


@dataclass
class _ResumeBatch:
    text: str
    pending: list[fusion_recovery.ResumeTarget]
    waiting: list[fusion_recovery.ResumeTarget] = field(default_factory=list)
    active: fusion_recovery.ResumeTarget | None = None


class FusionSessionState:
    """Own team-specific state on the live conversation."""

    def _check_fusion_switch(self) -> None:
        from desktop.core.fusion.registry import FusionError

        if (
            self._fusion_parent is not None
            or self.state is not SessionState.READY
            or self._turn is not None
        ):
            raise FusionError("The conversation must be idle before switching Fusion mode.")
        if self.saved.plan.get("status") == "pending":
            raise FusionError("Decide or revise the pending plan before switching Fusion mode.")

    def enable_fusion(
        self, policy: Any, *, reasoning: str | None = None, retained: Any = None
    ) -> None:
        from desktop.core.fusion.registry import FusionError, FusionRegistry, Policy
        from desktop.core.fusion.runtime import FusionRuntime, native_model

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
                    not isinstance(retained, dict)
                    or not isinstance(retained.get("owner"), str)
                    or type(retained.get("mainTokens", 0)) is not int
                ):
                    raise FusionError("The retained Fusion owner is invalid.")
                registry = FusionRegistry.from_json(self.project, retained.get("registry"))
                runtime = FusionRuntime(
                    self,
                    registry,
                    owner=retained["owner"],
                    main_tokens=retained.get("mainTokens", 0),
                )
            else:
                runtime = FusionRuntime(self, FusionRegistry(self.project, policy))
        if runtime.registry.policy != policy:
            raise FusionError("The retained Fusion configuration does not match this conversation.")
        configured = runtime.reasoning_for(policy.main)
        baseline = (
            retained.get("settings", runtime.settings_snapshot(policy))
            if retained is not None
            else None
        )
        if baseline is not None and not isinstance(baseline, dict):
            raise FusionError("The retained Fusion settings snapshot is invalid.")
        self._set_fusion_mode(
            runtime,
            None,
            native_model(policy.main),
            configured if configured is not None else reasoning,
            settings_snapshot=baseline,
        )

    def disable_fusion(self, model: str, reasoning: str) -> None:
        from desktop.core.fusion.registry import FusionError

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
        if self._acp is not None:
            await self._acp.close()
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
        if self._acp is not None and not self.model.startswith("devin:"):
            await self._acp.close()
        if self._paused_fusion is not None:
            await self._paused_fusion.close()
        if self._fusion is not None:
            retired = [
                view.controller._acp
                for view in self._fusion.agents.values()
                if view.record.status == "retired"
                and view.controller is not None
                and view.controller._acp is not None
                and view.controller._acp.client is not None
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
        from desktop.core.fusion.registry import FusionError

        if self._fusion is None:
            return Outcome("Fusion mode is not active; answer directly.", True)
        if kind == "simple":
            from desktop.core.fusion.work_order_tools import SIMPLE_GUIDE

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
        from desktop.core.fusion.work_order_tools import PLAN_GUIDE

        return PLAN_GUIDE + await self._frontiercode_reference()

    async def _frontiercode_reference(self) -> str:
        from desktop.core.fusion import cognition_benchmark, profiles
        from desktop.core.fusion.registry import FusionError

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

    async def _submit_work_plan(self, data: Mapping[str, Any]) -> Outcome:
        """Validate the turn's V3 work plan into the receipt that gates routing, delegation and writes."""
        receipt = self._declare_state()
        if not isinstance(receipt, dict) or receipt.get("failed"):
            return Outcome(
                "The turn's declaration failed, so it may not plan, route, delegate or change anything.",
                True,
            )
        if receipt.get("intent") != "plan" and not (
            receipt.get("intent") == "execute" and receipt.get("kind") == "complex"
        ):
            return Outcome("submit_work_plan follows a plan or complex-execute declaration.", True)
        if isinstance(receipt.get("workplan"), Mapping):
            return Outcome("This turn already has a fixed work plan; it cannot be replaced.", True)
        if self._fusion.unit_enabled or (
            set(data) == {"continue"} and self._fusion.unit_tools_available
        ):
            return await self._fusion.submit_units(data, receipt)
        return Outcome("Frozen execution is unavailable; no legacy plan was accepted.", True)

    @property
    def fusion_resume_waiting(self) -> bool:
        return (
            self._fusion_resume_question is not None
            or self._fusion_resume_focus is not None
            or self._fusion_resume_batch is not None
            and self.state is SessionState.READY
        )

    @staticmethod
    def _resume_options(targets: tuple[fusion_recovery.ResumeTarget, ...]) -> tuple[str, ...]:
        options = tuple(f"{n}. {target.label}" for n, target in enumerate(targets, 1))
        return (*options, "全部续作") if len(targets) > 1 else options

    def _focus_fusion_resume(self, target: fusion_recovery.ResumeTarget) -> None:
        focus = {"task": target.task, "plan": target.plan, "after": self.saved.turns[-1].start}
        before = self.saved.origin.get(fusion_recovery.RESUME_FOCUS)
        self.saved.origin[fusion_recovery.RESUME_FOCUS] = focus
        try:
            self._save_now(required=True)
        except ChatGPTError:
            if before is None:
                self.saved.origin.pop(fusion_recovery.RESUME_FOCUS, None)
            else:
                self.saved.origin[fusion_recovery.RESUME_FOCUS] = before
            raise
        self._fusion_resume_focus = target
        self._fusion_resume_question = None
        self.transcript.add_notice("Fusion：已找到原任务，仍在等待原工单的授权或可用条件。")
        self._changed()

    def _current_resume_target(
        self, target: fusion_recovery.ResumeTarget
    ) -> fusion_recovery.ResumeTarget | None:
        _, candidates = fusion_recovery.resume_targets(
            self.saved, self._fusion.registry.plans, selected_task=target.task
        )
        return next(
            (
                t
                for t in candidates
                if (t.task, t.kind, t.plan) == (target.task, target.kind, target.plan)
            ),
            None,
        )

    def _resume_notice(
        self, target: fusion_recovery.ResumeTarget, details: Sequence[str] = ()
    ) -> str:
        note = "Continue the original task from its checkpoint. Do not replay tools with unknown effects."
        if details:
            note += "\n" + "\n".join(details)
        if target.plan:
            plan = self._fusion.registry.plans[target.plan]
            return (
                note
                + "\nOriginal goal: "
                + plan["spec"]["goal"]
                + "\nUnit state:\n"
                + "\n".join(verification_case.result_lines(plan)[0])
            )
        return note + "\nOriginal task: " + target.label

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

    def _fusion_turn_receipt(self, turn: Turn, reason: str) -> str:
        rt = self._fusion
        record = self.saved.turns[-1] if self.saved.turns else None
        if rt is None or record is None or record.start != self._turn_start:
            return ""
        if not record.fusion_plan:
            if reason == "cancelled" and record.fusion_task:
                turn.fusion_outcome = record.fusion_outcome = "cancelled"
            verdict = (
                rt.acceptance_verdict()
                if reason in ("failed", "cancelled", "interrupted")
                else None
            )
            if verdict is not None and verdict.missing:
                turn.fusion_outcome = record.fusion_outcome = (
                    "cancelled" if reason == "cancelled" else "unverified"
                )
                return (
                    "Fusion：本轮工作未验证。尚缺："
                    + "、".join(verdict.missing)
                    + "。本轮中断，已保留已知结果；须核对现有证据，不能据此结案。"
                )
            return ""
        plan = rt.registry.plans.get(record.fusion_plan)
        if not plan or not plan["cases"]:
            return ""
        missing = [c for c in plan["cases"].values() if c["next"] != "done"]
        main = plan.get("mainRecovery", {})
        waiting = any(verification_case.awaiting_user(c) for c in (*missing, main))
        delayed = any(fusion_recovery.waiting(c) for c in (*missing, main))
        outcome = (
            "cancelled"
            if reason == "cancelled"
            else "waiting_user"
            if waiting
            else "unverified"
            if missing or delayed
            else "verified"
        )
        turn.fusion_outcome = record.fusion_outcome = outcome
        if outcome == "cancelled":
            try:
                rt.cancel_recovery(record.fusion_plan)
            except ChatGPTError:
                log.warning("Could not checkpoint the Fusion stop", exc_info=True)
        record.fusion_recovery = (
            outcome == "unverified"
            and not self.stop_hook_blocked
            and reason in ("step_limit", "incomplete")
            and not any(
                t.fusion_plan == record.fusion_plan and t.fusion_outcome == "unverified"
                for t in self.saved.turns[:-1]
            )
        )
        if outcome == "verified":
            lines, _ = verification_case.result_lines(plan)
            return "\n".join(("Fusion：本轮工作已验证。", *lines))
        cause = {
            "cancelled": "收到停止指令",
            "failed": "运行异常",
            "step_limit": "本轮步数已用尽",
            "incomplete": "模型未完成回答",
            "observer": "Observer 暂停",
            "done": "模型回合已结束，验收尚未通过",
        }.get(reason, "本轮未通过验收")
        action = (
            "已停止执行；尚未通过的验收不计为完成。"
            if outcome == "cancelled"
            else "请回答续作卡。已授权的其他工单不受此问题限制。"
            if waiting
            else "正在等待服务允许重试；到时从检查点继续，等待期间不发模型请求。"
            if delayed
            else "将从已保存的检查点继续原任务，不重复未知副作用。"
            if record.fusion_recovery
            else "保留检查点；需继续诊断未通过的检查，不能据此结案。"
        )
        lines, _ = verification_case.result_lines(plan)
        return "\n".join(("Fusion：本轮工作未验证。", *lines, f"本轮离开原因：{cause}。", action))

    def _schedule_fusion_recovery(self) -> None:
        if (
            self._fusion is not None
            and self.state is SessionState.READY
            and not self._close_requested
        ):
            asyncio.get_running_loop().call_soon(self._service_fusion_recovery)

    def _service_fusion_recovery(self) -> None:
        batch, rt = self._fusion_resume_batch, self._fusion
        if batch is None:
            self._resume_fusion_checkpoint()
            return
        if rt is None or self.state is not SessionState.READY or self._close_requested:
            return
        if self.mode == PLAN or self.stop_hook_blocked:
            self._fusion_resume_batch = None
            self.transcript.add_notice("Fusion：已停止启动其余续作，原任务仍保留。")
            self._changed()
            return
        if batch.active is not None:
            # Give the current task its existing automatic recovery opportunity before starting another one.
            self._resume_fusion_checkpoint()
            if self.state is not SessionState.READY or self._fusion_resume_focus is not None:
                return
            plan = rt.registry.plans.get(batch.active.plan)
            if (
                plan is not None
                and not plan.get("cancelled")
                and any(
                    verification_case.awaiting_user(owner) or fusion_recovery.waiting(owner)
                    for _, owner in rt._permission_owners(plan)
                )
            ):
                batch.waiting.append(batch.active)
            batch.active = None
        try:
            while batch.pending:
                target = self._current_resume_target(batch.pending.pop(0))
                if target is None:
                    continue  # no longer an eligible original task
                if target.plan and not rt.unit_tools_available:
                    self.transcript.add_notice(
                        f"Fusion：{target.label} 的冻结工单当前不可用，未改走旧式派工。"
                    )
                    continue
                if target.plan and not fusion_recovery.can_start_manual(
                    rt.registry.plans[target.plan]
                ):
                    batch.waiting.append(target)
                    continue
                if self.send_prompt(batch.text, resume_target=target):
                    batch.active = target
                    return
                break
            else:
                while batch.waiting:
                    target = self._current_resume_target(batch.waiting.pop(0))
                    if target is None or not rt.unit_tools_available:
                        continue
                    batch.active = target
                    self._focus_fusion_resume(target)
                    self._resume_fusion_checkpoint()
                    return
        except ChatGPTError:
            self.transcript.add_notice("Fusion：续作未能启动，已保留原任务。")
        self._fusion_resume_batch = None
        self._changed()

    def _resume_fusion_checkpoint(self) -> None:
        if (
            self.state is not SessionState.READY
            or self._close_requested
            or self.mode == PLAN
            or self._fusion is None
            or self._fusion_resume_question is not None
        ):
            return
        rt = self._fusion
        key, plan = rt.recovery_plan()
        last = self.saved.turns[-1] if self.saved.turns else None
        if (
            plan is None
            or last is None
            or (last.fusion_plan == key and last.fusion_outcome == "cancelled")
            or self.stop_hook_blocked
        ):
            return
        now = time.time()
        try:
            rt.wake_external(plan, now=now)
        except ChatGPTError:
            return
        owners = rt._permission_owners(plan)
        deadlines = [
            owner["externalWait"]["until"] for _, owner in owners if fusion_recovery.waiting(owner)
        ]
        if self._recovery_timer is not None:
            self._recovery_timer.cancel()
            self._recovery_timer = None
        if deadlines:
            self._recovery_timer = asyncio.get_running_loop().call_later(
                max(0, min(deadlines) - now), self._resume_fusion_checkpoint
            )
        main = plan.get("mainRecovery", {})
        if (
            fusion_recovery.waiting(main)
            or verification_case.awaiting_user(main)
            and not fusion_recovery.runnable(plan)
        ):
            return
        signals = [
            (name, case, case["resumeSignal"]) for name, case in owners if case.get("resumeSignal")
        ]
        ready = [
            (name, owner, owner["externalWait"])
            for name, owner in owners
            if (owner.get("externalWait") or {}).get("status") == "ready"
        ]
        runnable = fusion_recovery.runnable(plan)
        if not runnable and not any(name is None for name, _, _ in (*signals, *ready)):
            return
        focus_row = (
            self.saved.origin.get(fusion_recovery.RESUME_FOCUS)
            if self._fusion_resume_focus
            else None
        )
        armed = bool(focus_row and focus_row.get("armed"))
        if (
            not armed
            and not (last.fusion_plan == key and last.fusion_recovery)
            and not signals
            and not ready
        ):
            return
        details = []
        for name, case, signal in signals:
            if signal.get("requestKind") == "recoveryRequest":
                request = case["recoveryRequest"]
                result = (
                    "reported doing the requested operation; verify it before work"
                    if signal["approved"]
                    else "cannot provide this prerequisite; choose an authorized alternative"
                )
                details.append(
                    f"{name}: the user {result}. Prerequisite: {request['question']}. No new tool permission granted."
                )
            elif signal.get("requestKind") == "toolPermission":
                action = case["permissions"][signal["id"]]["display"]
                result = (
                    "approved once"
                    if signal["approved"]
                    else "declined; pursue a different authorized action"
                )
                details.append(
                    f"{name or 'Main'}: {action['tool_name']} was {result}. Approval is scoped to the exact original input."
                )
            else:
                result = (
                    "approved the specified budget increase"
                    if signal["approved"]
                    else "did not approve the increase; stay within authorization"
                )
                details.append(f"{name}: the user {result}.")
        details.extend(
            f"{name or 'Main'}: service retry delay elapsed; recheck authorization and budget before continuing."
            for name, _, _ in ready
        )
        original = next(
            (record for record in reversed(self.saved.turns) if record.fusion_plan == key), last
        )
        target = self._fusion_resume_focus or fusion_recovery.ResumeTarget(
            fusion_recovery.task_id(original), "complex", key
        )
        note = self._resume_notice(target, details)
        # Keep a restart marker on the previous turn until a newer turn exists. A process failure after this
        # checkpoint but before dispatch still recovers the task; no timer or user click must be repeated.
        prior = last.fusion_recovery
        if focus_row:
            self.saved.origin[fusion_recovery.RESUME_FOCUS] = {**focus_row, "armed": True}
        else:
            last.fusion_recovery = True
        for _, case, _ in signals:
            case.pop("resumeSignal")
        for _, owner, wait in ready:
            owner["externalWait"] = {**wait, "status": "released"}
        try:
            rt._checkpoint()
        except ChatGPTError:
            last.fusion_recovery = prior
            if focus_row:
                self.saved.origin[fusion_recovery.RESUME_FOCUS] = focus_row
            for _, case, signal in signals:
                case["resumeSignal"] = signal
            for _, owner, wait in ready:
                owner["externalWait"] = wait
            return
        if not self.send_prompt(note, recovery=True, resume_target=target):
            last.fusion_recovery = prior
            if focus_row:
                self.saved.origin[fusion_recovery.RESUME_FOCUS] = focus_row
            for _, case, signal in signals:
                case["resumeSignal"] = signal
            for _, owner, wait in ready:
                owner["externalWait"] = wait
            with contextlib.suppress(ChatGPTError):
                rt._checkpoint()

    def cancel_waiting_fusion(self) -> bool:
        if self._fusion is None or self.state is not SessionState.READY:
            return False
        if self._fusion_resume_question is not None:
            self._fusion_resume_question = None
            self._changed()
            return True
        batch = self._fusion_resume_batch
        self._fusion_resume_batch = None
        key, plan = self._fusion.recovery_plan()
        if plan is None or not any(
            verification_case.awaiting_user(owner) or fusion_recovery.waiting(owner)
            for _, owner in self._fusion._permission_owners(plan)
        ):
            if batch is not None:
                self._changed()
            return batch is not None
        if not self._fusion.cancel_recovery(key):
            return False
        record = self.saved.turns[-1]
        turn = self.transcript.turns[-1]
        message = "Fusion：已取消原任务；未完成的验收不计为通过。"
        if record.fusion_plan == key:
            record.fusion_outcome = turn.fusion_outcome = "cancelled"
            record.fusion_recovery = False
            record.note += "\n" + message
        self._fusion_resume_focus = None
        self.saved.origin.pop(fusion_recovery.RESUME_FOCUS, None)
        self.transcript.add_notice(message)
        self._save_now()
        self._changed()
        return True
