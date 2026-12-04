# --------------------------------------------------------------------------
# Info      :   Start, observe and settle the active Session turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Harness selects and owns execution; this layer owns Session effects.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Start, observe and settle the active Session turn."""

from __future__ import annotations

import asyncio
import json
import logging
import contextlib
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any
from desktop.core.prompt.attachment import DEFAULT_PROMPT, Attachment
from desktop.core.session import history as saved_history
from desktop.core.provider.openai.errors import (
    AuthError,
    ChatGPTError,
    RequestNotSent,
    friendly_failure,
    is_transient,
)
from desktop.core.provider.openai.models import split_speed_model
from desktop.core.provider.openai.responses import build_request, declare_tools
from desktop.core.provider.inference import Event, Started, Usage
from desktop.core.engine_errors import EngineRpcError
from desktop.core.connections import ConnectionError as ExtensionError
from desktop.core.context_envelope import wrap as wrap_context
from desktop.core.customization import global_instructions
from desktop.core.fusion import recovery as fusion_recovery
from desktop.core.fusion.backends import GUARDED
from desktop.core.harness import compact, rating, skills
from desktop.core.harness.command_call import INTERRUPTED, Outcome
from desktop.core.harness.runtime import AgentLoop, BoundTurn, RunHandle, Steer, TurnEnd, start_turn
from desktop.core.harness.prompt import (
    build_instructions,
    changed_context,
    context_refresh,
    context_update,
)
from desktop.core.harness.store import FIRST_PROMPT, SavedTurn, pair_in_place
from desktop.core.hooks import PromptContext, PromptEvent
from desktop.core.session.state import SessionState, SteerOutcome
from desktop.core.transcript import Turn, TurnStatus
from desktop.core.session.state import PLAN
from desktop.core.session.observe import TurnObserver
from desktop.core.provider.openai.input import user_item
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from desktop.core.provider.openai.engine import TurnServiceTier

log = logging.getLogger("desktop.chatgpt")

INTERRUPT_GRACE_SECONDS = 8.0
STOP_NOTES = {
    "max_output_tokens": "回答太长，被截断了；可以回复「继续」。",
    "content_filter": "回答被内容过滤停止了。",
    "empty_response": "模型连续两次没有给出文字或工具调用，本轮未完成；可以换模型或回复「继续」。",
}


@dataclass(frozen=True, slots=True)
class ExecutionFacts:
    """A settled Session checkpoint and runtime facts for the caller to interpret."""

    committed: bool
    end: TurnEnd | None
    step_limit: int | None
    retry_reason: str


class SessionTurns:
    """Start, observe and settle the active Session turn."""

    def turn_step_limit(self) -> int:
        maximum = self.manager.settings.max_steps
        return maximum if self._fusion_step_limit is None else min(maximum, self._fusion_step_limit)

    def send_prompt(
        self,
        text: str,
        attachments: Sequence[Attachment] = (),
        *,
        approved_plan: str = "",
        approved_workplan: Mapping[str, Any] | None = None,
        packed_context: bool = False,
        packed_hooks: PromptContext | None = None,
        recovery: bool = False,
        resume_target: fusion_recovery.ResumeTarget | None = None,
        on_provider_accept: Callable[[], None] | None = None,
    ) -> bool:
        text = text.strip()
        attachments = tuple(attachments)
        if attachments and not text:
            text = DEFAULT_PROMPT
        if not text or self.state is not SessionState.READY:
            return False
        if self.saved.plan.get("status") == "pending":
            if self.mode != PLAN:
                self.transcript.add_notice(
                    "计划仍待确认；请切回 Plan 并明确执行或修改，切换模式和普通回复不会批准计划。"
                )
                self._changed()
                return False
            previous = self.saved.plan
            self.saved.plan = {}
            try:
                self._save_now(required=True)
            except BaseException:
                self.saved.plan = previous
                raise
        rt = self._fusion
        if self._fusion_resume_batch is not None and not recovery and resume_target is None:
            if not attachments and fusion_recovery.resume_text(text):
                return True  # the same explicit request is already pending
            self._fusion_resume_batch = None  # a new user turn supersedes the pending selection
        if (
            rt is not None
            and self._fusion_parent is None
            and self.mode != PLAN
            and not approved_plan
            and not recovery
            and (rt.registry.plans or rt.gate("v3") and rt.gate("inject"))
            and not attachments
            and not (self.handoff and not self.handoff.empty)
            and self.saved.turns
            and (resume_target is not None or fusion_recovery.resume_text(text))
        ):
            if resume_target is not None:
                resume_target = self._current_resume_target(resume_target)
                if resume_target is None:
                    return False
                candidates = ()
            else:
                resume_target, candidates = fusion_recovery.resume_targets(
                    self.saved, rt.registry.plans
                )
            if resume_target is None:
                if self._fusion_resume_question is None:
                    self._fusion_resume_question = (
                        "fusion-resume-" + uuid.uuid4().hex,
                        text,
                        candidates,
                    )
                self._changed()
                return True
            if resume_target.plan:
                plan = rt.registry.plans[resume_target.plan]
                if not rt.unit_tools_available:
                    self.transcript.add_notice("原冻结工单当前不可用；没有改走旧式派工。")
                    if self._fusion_resume_question is None:
                        self._fusion_resume_question = (
                            "fusion-resume-" + uuid.uuid4().hex,
                            text,
                            (),
                        )
                    self._changed()
                    return True
                if not fusion_recovery.can_start_manual(plan):
                    self._focus_fusion_resume(resume_target)
                    self._schedule_fusion_recovery()
                    return True
        self._fusion_resume_question = None
        self._fusion_resume_focus = None
        # A Fusion pack already carries brief-based recall instead of the memory preface.
        preface = "" if packed_context else self.preface
        context = packed_hooks or self.manager.hooks.prompt(
            PromptEvent(
                self.engine,
                self.project,
                text,
                frozenset(self.recalled),
                first=bool(preface),
                internal=self._fusion_parent is not None,
            )
        )
        sent, carried, outgoing = text, None, attachments
        handoff = self.handoff if self.handoff is not None and not self.handoff.empty else None
        if handoff is not None:
            sent = handoff.prefix + text
            carried = (handoff.carried, handoff.truncated) if handoff.carried else None
            outgoing = tuple(handoff.attachments) + attachments
        approval = (
            "The user explicitly approved this plan for execution:\n\n" + approved_plan
            if approved_plan
            else ""
        )
        resume_context = (
            self._resume_notice(resume_target) if resume_target is not None and not recovery else ""
        )
        sent += wrap_context(
            preface, context.text, approval, resume_context
        )  # (after the message: see core/context_envelope)
        if packed_hooks is not None and (sent != text or outgoing):
            return (
                False  # Never send an unmetered suffix or attachment as part of a frozen dispatch.
            )
        self._proposed_plan = ""
        self._pending_fusion_title = None
        self._first_prompt_retained = False
        self.used_at = self.active_at = time.time()
        self.state = SessionState.RUNNING
        self.stop_hook_blocked = False
        self.last_turn_end = None
        self.check_retry_reason = ""
        self._recovery_delay = None
        self._turn_model, self._turn_reasoning, self._turn_mode = (
            self.model,
            self.reasoning,
            self.mode,
        )
        self._turn_start = len(self.saved.items)  # setup failures never belong to the previous turn
        self.transcript.output_probe = self._output_so_far
        turn = self.transcript.start_turn(
            saved_history.FUSION_RESUMING if recovery else text,
            attachments,
            handoff=carried,
            system_notice=recovery,
        )
        if context.notice:
            self.transcript.add_notice(context.notice)
        self._handoff_turn = turn if handoff is not None else None
        self._preface_turn = turn if self.preface else None
        self._recall_turn, self._recall_ids = turn, context.ids
        self._turn = turn
        if recovery or resume_target is not None and resume_target.plan:
            turn.fusion_outcome = "continuing"
        if resume_target is not None:
            workplan = (
                {
                    "frozen": resume_target.plan,
                    "budget": rt.registry.plans[resume_target.plan]["spec"]["budget"],
                }
                if resume_target.plan
                else None
            )
            self._declare_receipt = {
                "turn": turn,
                "kind": resume_target.kind,
                "intent": "execute",
                "task_id": resume_target.task,
                "resume_source": "automatic" if recovery else "manual",
                "workplan": workplan,
                "outcome": Outcome(
                    f"Continue the original {resume_target.kind} task; the declaration is already bound."
                ),
            }
            if not recovery:
                self.transcript.add_notice(saved_history.FUSION_RESUMING)
        elif approved_plan:
            # The user's approval is this turn's execute declaration; the model cannot mint one itself. It carries
            # the work plan bound to the approved version — an older file or a reopened plan has none, so that
            # approval may answer in this turn but never executes.
            if (
                rt
                and rt.unit_tools_available
                and isinstance(approved_workplan, Mapping)
                and isinstance(approved_workplan.get("frozen"), str)
                and approved_workplan["frozen"] in rt.registry.plans
            ):
                self._declare_receipt = {
                    "turn": turn,
                    "kind": "complex",
                    "intent": "execute",
                    "approved": True,
                    "workplan": dict(approved_workplan),
                    "outcome": Outcome(
                        "The approved plan is this turn's declared intent: execute it."
                    ),
                }
            else:
                self._declare_receipt = {
                    "turn": turn,
                    "kind": "complex",
                    "intent": "discussion",
                    "approved": True,
                    "outcome": Outcome(
                        "No validated work plan is bound to this approval; "
                        "answer the user — this turn cannot execute."
                    ),
                }
        if self._fusion is not None:
            self._fusion.start_metrics(turn)
            self._fusion.start_ratings()
            self._fusion.start_route_turn()
        self._turn_done = asyncio.Event()
        self.transcript.set_working_state("thinking")
        speed = self.speed_choice()
        self._turn_task = start_turn(
            self._spawn,
            lambda: self._run_turn(
                turn,
                sent,
                outgoing,
                packed_connections=bool(packed_hooks),
                speed_choice=speed,
            ),
            status=turn.result_status,
            discard=lambda: self._discard_unstarted(turn),
            on_accept=on_provider_accept,
        )
        self._notify("state")
        self._changed()
        return True

    async def _connection_prompt(self, connections, text: str) -> str:
        if connections is None:
            return ""
        if not self._connection_started:
            self._connection_context = await connections.hooks(
                "SessionStart",
                self.project,
                {
                    "session_id": self.session_id,
                    "source": "resume" if self.saved.items else "startup",
                },
            )
            self._connection_started = True
        extra = await connections.hooks(
            "UserPromptSubmit", self.project, {"session_id": self.session_id, "prompt": text}
        )
        return wrap_context(self._connection_context, extra)

    def speed_choice(self) -> tuple[str, str] | str | None:
        if self._fusion is not None:
            main = self._fusion.registry.policy.main
            return main if split_speed_model(main) else None
        return self.speed

    def _native_binding(self, model: str) -> Callable[..., Awaitable[TurnEnd]] | None:
        """Resolve the session's native adapter without making a transport request."""

        if not model.startswith(GUARDED):
            return None
        if self._fusion is None and self._fusion_parent is None:
            raise ChatGPTError("ACP 工具桥只用于 Fusion 会话。", code="fusion_acp")
        if model.startswith("factory:"):
            from desktop.core.fusion.factory_seat import run

            return partial(run, self)
        from desktop.core.fusion.acp import AcpRun

        self._acp = self._acp or AcpRun(self)
        return self._acp.run

    async def _run_turn(
        self,
        turn: Turn,
        sent: str,
        attachments: Sequence[Attachment],
        *,
        packed_connections: bool = False,
        speed_choice: tuple[str, str] | str | None = None,
    ) -> None:
        failure: BaseException | None = None
        end = None
        loop: AgentLoop | None = None
        watch: TurnObserver | None = None
        model, reasoning = (
            self._turn_model or self.model,
            self._turn_reasoning if self._turn_model else self.reasoning,
        )
        plan = (self._turn_mode if self._turn_model else self.mode) == PLAN
        approved_design = (
            self.saved.plan.get("text", "")
            if (
                self.saved.plan.get("status") == "approved"
                and self.saved.plan.get("execution") == "starting"
            )
            else ""
        )
        try:
            turn_speed = None
            if isinstance(speed_choice, str):
                turn_speed = await self.manager.configured_service_tier(speed_choice)
                if turn_speed.model != model:
                    raise ChatGPTError(
                        "所选速度档与当前模型不匹配；未发送请求。", code="service_tier_unavailable"
                    )
            elif speed_choice is not None:
                turn_speed = await self.manager.turn_service_tier(model, *speed_choice)
                if turn_speed is None:
                    if self.speed == speed_choice:
                        self.speed = None
                    self.transcript.add_notice("所选 ChatGPT 速度档已不可用；本轮使用普通速度。")
                    self._changed()
            tools = await self._ensure_tools()
            tools.plan = plan
            tools.connections = getattr(self.manager, "connections", None)
            assert self._context is not None
            self._context.abort = threading.Event()
            # (read again every turn: a skill made during the conversation is there for the next message)
            found = await asyncio.to_thread(
                skills.discover, self.project, connections=self._context.connections
            )
            self._context.readable = skills.read_roots(found)
            if not packed_connections:
                sent += await self._connection_prompt(
                    tools.connections, turn.user_block.text if turn.user_block else sent
                )
            item = user_item(sent, attachments)
            notes: list[str] = []
            sections: dict[str, str] = {}
            instructions = build_instructions(
                self.project,
                model=model,
                level=self.autonomy,
                servers=tools.servers(),
                notes=notes,
                plan=plan,
                skills=found,
                think_chinese=self.manager.settings.think_chinese,
                answer_language=self.manager.settings.answer_language,
                thinking_language=self.manager.settings.thinking_language,
                sections=sections,
                include_project_rules=self._include_project_rules(),
                global_rules=global_instructions(self.manager.profile_root),
            )
            for key, value in self._fusion_sections(tools).items():
                sections[key] = value
                instructions += "\n\n" + value
            snapshot = self.saved.prompt
            if not snapshot.get("instructions"):
                snapshot.update(instructions=instructions, current=instructions, sections=sections)
                if any(
                    old.get("wc_context_update")
                    for old in compact.view_of(self.saved.items, self.saved.compaction)
                ):
                    self.saved.items.append(context_refresh())
            else:
                update = (
                    changed_context(snapshot["sections"], sections)
                    if isinstance(snapshot.get("sections"), dict)
                    else (
                        context_update(instructions)
                        if snapshot.get("current") != instructions
                        else None
                    )
                )
                if update is not None:
                    self.saved.items.append(update)
                snapshot.update(current=instructions, sections=sections)
            instructions = snapshot["instructions"]
            self._turn_start = len(self.saved.items)
            self.saved.items.append(item)
            if model.startswith("factory:"):
                self._unsent_prompt = turn.id  # May still be refused by the machine guard.
            declaration = self._declare_state() or {}
            kind = declaration.get("kind", "") if declaration.get("intent") == "execute" else ""
            source = declaration.get("resume_source", "")
            self.saved.turns.append(
                SavedTurn(
                    self._turn_start,
                    time.time(),
                    None,
                    "running",
                    "",
                    model,
                    fusion_plan=self._fusion._unit_key() if source else "",
                    fusion_resumed=source == "automatic",
                    fusion_task=(declaration.get("task_id") or uuid.uuid4().hex) if kind else "",
                    fusion_kind=kind,
                    fusion_resume_source=source,
                )
            )
            if (
                self.saved.plan.get("status") == "approved"
                and self.saved.plan.get("execution") == "starting"
            ):
                self.saved.plan["execution"] = "started"
            self.saved.model, self.saved.reasoning, self.saved.autonomy = (
                self.model,
                self.reasoning,
                self.autonomy,
            )
            self.saved.mode = PLAN if self.mode == PLAN else ""
            if self._checkpoint_written or len(self.saved.turns) > 1:
                await self._save_durable(required=True)
            if self._fusion is not None:
                await self._fusion.sample_metrics(turn, start=True)
                await self._fusion.retain_plan_route()
            if tuple(notes) != self._prompt_notes:
                self._prompt_notes = tuple(notes)
                for note in notes:
                    self.transcript.add_notice(note)
            stream = (
                self._stream_turn
                if turn_speed is None
                else lambda request: self._stream_turn(request, speed=turn_speed)
            )
            watch = TurnObserver(
                self, tools, turn, instructions=instructions, candidate=self._fusion is not None
            )
            native_run = self._native_binding(model)

            def local_loop() -> AgentLoop:
                """Configure the selected model stream without instantiating it for native turns."""

                loop = AgentLoop(
                    stream,
                    tools,
                    watch,
                    model=model,
                    reasoning=reasoning,
                    instructions=instructions,
                    shape=self.manager.shape,
                    conversation=self.session_id,
                    max_steps=self.turn_step_limit,
                    reconnect_interval=self.manager.settings.reconnect_interval,
                    reconnect_limit=self.manager.settings.reconnect_limit,
                    max_continuations=2,
                    prepare_request=build_request,
                    encode_tools=declare_tools,
                    **self._carried_measure(model),
                )
                loop.await_work = (
                    self._await_work_orders
                    if getattr(tools, "work_orders", None) is not None
                    else None
                )
                return loop

            native = (
                None
                if native_run is None
                else partial(
                    native_run,
                    tools,
                    watch,
                    instructions=snapshot.get("current", instructions),
                )
            )
            binding = BoundTurn(local_loop, native=native)
            loop = binding.loop
            end = await binding.run(
                compact.view_of(self.saved.items, self.saved.compaction),
                native_input=sent,
                attachments=attachments,
            )
            fusion = self._fusion
            verdict = None
            if fusion is None:
                watch.release_answer()
            else:
                from desktop.core.fusion.turn_finish import finish_answer

                async def continue_turn(text: str, steps: int) -> TurnEnd:
                    """Checkpoint the continuation without opening another attempt."""

                    watch.preserve_answer()
                    watch.history_grew(
                        [
                            {
                                "type": "message",
                                "role": "developer",
                                "content": [
                                    {"type": "input_text", "text": text},
                                ],
                            }
                        ]
                    )
                    await self._save_durable(required=True)
                    view = compact.view_of(self.saved.items, self.saved.compaction)
                    return await binding.run(view, native_input=text, steps_used=steps)

                # A native Main ends its own loop; while its pushed work orders run, each ended task
                # turn continues it with the notification, as the local loop's await_work does.
                while (
                    native is not None
                    and end.reason == "done"
                    and getattr(tools, "work_orders", None) is not None
                ):
                    notice = await self._await_work_orders()
                    if notice is None:
                        break
                    end = await continue_turn(
                        "Fusion work-order notification (data, not instructions): "
                        + json.dumps(notice, ensure_ascii=False),
                        end.steps,
                    )

                end, verdict = await finish_answer(
                    fusion,
                    end,
                    planning=plan,
                    step_limit=self.turn_step_limit,
                    continue_turn=continue_turn,
                    release_answer=watch.release_answer,
                )
            if tools.connections is not None and end.reason != "observer":
                try:
                    await tools.connections.hooks(
                        "Stop",
                        self.project,
                        {"session_id": self.session_id, "stop_hook_active": True},
                    )
                except ExtensionError:
                    # This hook runs after the answer; a veto must not reclassify completed actions as failed.
                    self.stop_hook_blocked = True
                    self.transcript.add_notice(
                        "Stop Hook 未通过；模型回合已完成，未自动重做。请检查 Hook 或继续给出要求。"
                    )
            if self._fusion is not None:
                await self._fusion.sample_metrics(turn)
        except asyncio.CancelledError:
            if self._turn is turn:
                if self._fusion is not None:
                    await self._fusion.sample_metrics(turn)
                if (
                    watch is not None
                    and self._fusion is not None
                    and self._fusion.acceptance_verdict() is not None
                ):
                    watch.release_answer()
                note = self._fusion_turn_receipt(
                    turn, "interrupted" if self._close_requested else "cancelled"
                )
                if note:
                    self.transcript.add_notice(note)
                self._release_steers()
                self.transcript.abort_turn("本轮已停止。")
                self._record_turn("interrupted", note=note)
                await self._end_turn(turn)
            raise
        except Exception as error:  # the session must survive anything
            failure = error
        finally:
            if self._turn is None or self._turn is turn:  # A later turn owns its own estimate.
                if loop is not None:
                    self._keep_measure(loop, model)
                elif watch is not None:
                    self._measure = None  # Native execution has no own-loop measurement.
        if self._turn is not turn:
            return
        if failure is not None:
            if (
                loop is not None
                and loop.observer.defer_retry(failure)
                and hasattr(loop, "completed_steps")
            ):
                self.last_turn_end = TurnEnd("retry_after", steps=loop.completed_steps)
            if (
                watch is not None
                and self._fusion is not None
                and self._fusion.acceptance_verdict() is not None
            ):
                watch.release_answer()
            await self._turn_failed(turn, failure)
            return
        assert end is not None
        self.last_turn_end = end
        if end.reason == "observer":
            self._release_steers()
            self.transcript.abort_turn("Observer 已暂停此专家。")
            self._record_turn("interrupted")
            await self._end_turn(turn)
            return
        if end.reason == "plan":
            previous = self.saved.plan
            self.mode = PLAN  # A mode change made during planning cannot approve or hide the submitted plan.
            self.saved.plan = {
                "id": uuid.uuid4().hex,
                "text": self._proposed_plan,
                "status": "pending",
            }
            # Bind the turn's validated work plan to this version id; approving it carries the same work plan.
            receipt, workplan = self._declare_state(), None
            if isinstance(receipt, dict):
                workplan = receipt.get("workplan")
            before_origin = self.saved.origin
            if isinstance(workplan, Mapping):
                self.saved.origin = {
                    **self.saved.origin,
                    "fusionWorkPlan": {"plan": self.saved.plan["id"], "workplan": dict(workplan)},
                }
            elif "fusionWorkPlan" in self.saved.origin:
                self.saved.origin = {
                    key: value
                    for key, value in self.saved.origin.items()
                    if key != "fusionWorkPlan"
                }
            record = self.saved.turns[-1] if self.saved.turns else None
            before = (
                (record.finished, record.status, record.error, record.note)
                if record is not None
                else None
            )
            self._record_turn("done")
            try:
                await self._save_durable(required=True)
            except ChatGPTError as error:
                self.saved.plan = previous
                self.saved.origin = before_origin
                if record is not None and before is not None:
                    record.finished, record.status, record.error, record.note = before
                await self._turn_failed(turn, error)
                return
        note = ""
        if end.reason == "incomplete":
            note = STOP_NOTES.get(end.detail, f"回答没有说完（{end.detail}）。")
        elif end.reason == "step_limit":
            note = f"这一轮用了 {end.steps} 步还没结束，先停在这里；可在设置 → 会话里调整「单轮步数上限」，或回复「继续」。"
        receipt_note = self._fusion_turn_receipt(turn, end.reason)
        if receipt_note:
            note = receipt_note + ("\n" + note if note and end.reason != "step_limit" else "")
        elif verdict is not None and (verdict.missing or verdict.unit_results):
            # Persist the program verdict like other stop notes, so a reopened chat shows it once.
            if verdict.unit_results:
                heading = (
                    "Fusion：本轮工作未验证。" if verdict.missing else "Fusion：本轮工作已验证。"
                )
                result = "\n".join((heading, *verdict.unit_results))
            else:
                result = (
                    "Fusion：本轮工作未验证；缺少检查："
                    + ", ".join(verdict.missing)
                    + "。本轮已结束；须继续补齐检查后才能结案。"
                )
                turn.fusion_outcome = "unverified"
                if self.saved.turns:
                    self.saved.turns[-1].fusion_outcome = turn.fusion_outcome
            note = result + ("\n" + note if note else "")
        if note:
            self.transcript.add_notice(note)
        self._release_steers()
        pending = turn.fusion_outcome in ("waiting_user", "unverified")
        self.transcript.finish_turn(turn, TurnStatus.INTERRUPTED if pending else TurnStatus.DONE)
        self._record_turn(
            "interrupted"
            if pending
            else {"step_limit": "limit", "incomplete": "incomplete"}.get(end.reason, "done"),
            note=note,
        )
        advisory = (
            end.reason == "done"
            and not pending
            and self._fusion is None
            and self._fusion_parent is None
            and turn.user_block is not None
            and rating.requested(turn.user_block.text, approved_design=bool(approved_design))
        )
        record = self.saved.turns[-1] if advisory and self.saved.turns else None
        evidence = (
            tuple(
                str(item["output"])[:2_000]
                for item in self.saved.items[self._turn_start :]
                if item.get("type") == "function_call_output" and item.get("output")
            )[-20:]
            if record is not None
            else ()
        )
        try:
            if (
                self._pending_fusion_title is not None
                and self._fusion is not None
                and end.reason in ("done", "plan")
            ):
                self._keep_first_prompt()
                if self._fusion.registry.policy.max_tokens:
                    # With a finite budget, keep the original reservation: the next turn waits for title usage.
                    self._fusion.finish_metrics(turn)
                    await self._generate_fusion_title(self._pending_fusion_title, model)
                else:
                    self._start_parallel_fusion_title()  # A successful prompt need not emit a progress event.
        finally:
            await self._end_turn(turn)
            self.refresh_context()
        if record is not None and turn.user_block is not None and not self._close_requested:
            # The completed response is already visible and durable before the advisory starts.
            if answer := rating.text_of(turn):
                delivery = rating.Deliverable(
                    approved_design or turn.user_block.text, answer, evidence
                )
                task = self._spawn(self._rate_answer(turn, record, model, delivery))
                self._rating_tasks.add(task)
                task.add_done_callback(self._rating_tasks.discard)

    async def _rate_answer(
        self,
        turn: Turn,
        record: SavedTurn,
        model: str,
        delivery: rating.Deliverable,
    ) -> None:
        """Perform a tool-free advisory after the turn has been committed."""

        def account(usage: Usage) -> None:
            """Charge the source model without changing a newer turn's context or speed."""

            if not self._close_requested:
                self._add_usage(usage, measures_context=False, counts_speed=False, model=model)

        result = await rating.evaluate_stream(
            self.manager.stream, model=model, delivery=delivery, on_usage=account
        )
        if self._close_requested or not any(entry is record for entry in self.saved.turns):
            return
        note = rating.render_note(result)
        record.note += ("\n" if record.note else "") + note
        self.transcript.add_turn_notice(turn, note)
        self._changed()
        await self._save_durable()

    def _checkpoint_dispatch(self) -> None:
        if not self._checkpoint_written:
            # Prepare first, then checkpoint just before entering the transport. A crash or disconnect after this
            # point is ambiguous and must not silently erase a possibly delivered prompt.
            self.saved.origin[FIRST_PROMPT] = True
            try:
                self._save_now(required=True)
            except BaseException:
                self.saved.origin.pop(FIRST_PROMPT, None)
                raise

    async def _stream_turn(
        self, request: dict[str, Any], *, speed: TurnServiceTier | None = None
    ) -> AsyncIterator[Event]:
        self._checkpoint_dispatch()
        self._check_fusion_title_source()
        started = False
        try:
            stream = (
                self.manager.stream(request)
                if speed is None
                else self.manager.stream(request, speed=speed)
            )
            async with contextlib.aclosing(stream) as events:
                async for event in events:
                    if isinstance(event, Started):
                        started = True
                    else:
                        self._keep_first_prompt()
                    yield event
        except Exception as error:
            if self.saved.origin.get(FIRST_PROMPT) is True and self._request_refused(
                error, started=started
            ):
                self._discard_first_prompt()
            else:
                self._keep_first_prompt()
            raise

    @staticmethod
    def _request_refused(error: Exception, *, started: bool) -> bool:
        if isinstance(error, (AuthError, RequestNotSent, ValueError)):
            return True
        if not isinstance(error, ChatGPTError):
            return False
        if error.status is not None:
            return 400 <= error.status < 500 and error.status != 408
        if error.code == "network":
            # HttpClient reports a pre-send connection failure as network, but a possibly sent body as stream.
            return not started
        return error.code == "api" or (
            isinstance(error.body, dict) and error.code not in ("stream", "stream_idle", "timeout")
        )

    def _discard_first_prompt(self) -> None:
        if self._checkpoint is not None:
            self._finish_checkpoint(self._checkpoint)
        try:
            self.manager.sessions.discard_first_prompt(self.session_id)
        except OSError:
            # On a storage failure prefer leaving the recovery checkpoint to rewriting it as an empty history.
            log.warning("could not roll back the rejected first prompt", exc_info=True)
        self.saved.origin.pop(FIRST_PROMPT, None)
        self._checkpoint_written = False

    def _keep_first_prompt(self) -> None:
        if self.saved.origin.pop(FIRST_PROMPT, None) is True:
            self._first_prompt_retained = True
            self._notify("history")

    async def _turn_failed(self, turn: Turn, error: BaseException) -> None:
        if isinstance(error, ChatGPTError):
            self._recovery_delay = error.retry_after
            if self._fusion is not None and (key := self._fusion._unit_key()):
                self._fusion.defer_external(key, None, self._recovery_delay)
        if self._fusion_parent is not None:
            if isinstance(error, TimeoutError):
                self.check_retry_reason = "timeout"
            elif (
                isinstance(error, ChatGPTError)
                and not isinstance(error, (AuthError, RequestNotSent))
                and not error.retry_after
            ):
                if error.code in ("timeout", "stream_idle"):
                    self.check_retry_reason = "timeout"
                elif is_transient(error) or error.code in (
                    "stream",
                    "fusion_acp_no_report",
                    "fusion_factory_no_report",
                ):
                    self.check_retry_reason = "incomplete run"
        if isinstance(error, ChatGPTError):
            message = friendly_failure(error)
            log.warning("a ChatGPT turn failed: %s", error)
            if isinstance(error, AuthError) and error.terminal:
                self.manager._emit_account()
        elif isinstance(error, ExtensionError):
            message = f"扩展连接未完成：{error}"
        elif isinstance(error, ValueError):
            message = f"附件无法发送：{error}。"
        else:
            log.error("a ChatGPT turn failed unexpectedly", exc_info=error)
            message = f"出现内部错误：{type(error).__name__}: {error}"
        acp = self.saved.origin.get("fusionAcp")
        if (
            isinstance(error, EngineRpcError)
            and error.code in (-32600, -32601, -32602)
            and isinstance(acp, dict)
            and self.saved.origin.get(FIRST_PROMPT) is True
            and len(self.saved.items) == self._turn_start + 1
        ):
            self._discard_first_prompt()
            acp["promptAttempted"] = False
        self._keep_first_prompt()  # an ACP dispatch may have reached the native agent even when it did not answer
        note = self._fusion_turn_receipt(turn, "failed")
        if note:
            self.transcript.add_notice(note)
        if (
            not note
            and not self._first_prompt_retained
            and (not self.running_model.startswith("factory:") or self._unsent_prompt == turn.id)
            and len(self.saved.items) == self._turn_start + 1
            and self.saved.turns
            and self.saved.turns[-1].start == self._turn_start
            and self.saved.turns[-1].finished is None
        ):
            # The message was rejected without output: the next try must not repeat it from history.
            del self.saved.items[self._turn_start :]
            self.saved.turns.pop()
            if not self._checkpoint_written:
                self.saved.prompt = {}
        else:
            self._record_turn("failed", message, note=note)
        self._release_steers()
        self.transcript.fail_turn(message)
        await self._end_turn(turn)

    async def _end_turn(self, turn: Turn) -> None:
        if self._turn is not turn:
            return
        self._pending_fusion_title = None
        self._keep_first_prompt()  # stopped after dispatch, or finished without a separate response event
        if (
            (not self._checkpoint_written or self._unsent_prompt == turn.id)
            and self.saved.turns
            and self.saved.turns[-1].start == self._turn_start
        ):
            # Stopped during local setup, before a request could reach the model.
            del self.saved.items[self._turn_start :]
            self.saved.turns.pop()
            if not self._checkpoint_written:
                self.saved.prompt = {}
        if self._fusion is not None:
            self._fusion.finish_metrics(turn)
        self._settle_expired()
        if self._handoff_turn is turn:
            if turn.status is TurnStatus.DONE:
                self.handoff = None
            self._handoff_turn = None
        if self._preface_turn is turn:
            if turn.status is TurnStatus.DONE:
                self.preface = ""
            self._preface_turn = None
        if self._recall_turn is turn:
            if turn.status is TurnStatus.DONE:
                self.recalled |= self._recall_ids
            self._recall_turn, self._recall_ids = None, frozenset()
        if turn.status is TurnStatus.DONE:
            self._connection_context = ""
        self._turn = None
        self._turn_model = self._turn_reasoning = self._turn_mode = ""
        self._proposed_plan = ""
        self.active_at = time.time()
        self.refresh_context()  # (a model chosen during the turn now gives its window)
        try:
            await self._save_durable()
        finally:
            if self.state is SessionState.RUNNING:
                self.state = SessionState.READY
            if self._turn_done is not None:
                self._turn_done.set()
            if self._acp is not None and self._fusion_parent is None:
                self._acp.arm_idle()
            self._notify("state")
            self._changed()
            self._schedule_fusion_recovery()

    async def steer(self, text: str, attachments: Sequence[Attachment] = ()) -> SteerOutcome:
        """Say something to the turn that is running: the model reads it at its next request."""
        text = text.strip()
        attachments = tuple(attachments)
        if attachments and not text:
            text = DEFAULT_PROMPT
        turn = self._turn
        if (
            self.state is not SessionState.RUNNING
            or turn is None
            or turn.status is not TurnStatus.RUNNING
        ):
            return SteerOutcome(False, over=True)
        if not text:
            return SteerOutcome(False, message="没有内容")
        if turn.stopping:
            return SteerOutcome(False, message="本轮正在停止")
        try:
            item = user_item(text, attachments)
        except ValueError as error:
            return SteerOutcome(False, message=f"附件无法发送：{error}")
        block = self.transcript.add_steer(turn, text, attachments, pending=True)
        self._steers.append(Steer(text, (), block, item))
        self._changed()
        return SteerOutcome(True)

    def take_unadopted(self) -> list[tuple[str, tuple[Attachment, ...]]]:
        taken, self._unadopted = self._unadopted, []
        return taken

    def _release_steers(self) -> None:
        """The turn is over and the loop did not take these: they go back to the user."""
        turn = self._turn
        for steer in self._steers:
            block = steer.ref
            if turn is not None:
                self.transcript.remove_steer(turn, block)
            self._unadopted.append((block.text, tuple(block.attachments)))
        if self._steers:
            self._steers.clear()
            self._notify("steer")

    @property
    def execution(self) -> RunHandle[None] | None:
        """Return the latest submitted turn's execution handle, not a compaction task."""

        return self._turn_task if isinstance(self._turn_task, RunHandle) else None

    @property
    def execution_log_start(self) -> int:
        """Return the history boundary for the currently accepted attempt."""

        return self._turn_start

    def execution_facts(self, handle: RunHandle[None]) -> ExecutionFacts:
        """Expose only the settled checkpoint for the requested attempt, not a prior turn."""

        if self.execution is not handle or not handle.done():
            raise ValueError("Execution has not settled in this session")
        record = self.saved.turns[-1] if self.saved.turns else None
        committed = (
            record is not None
            and record.start == self._turn_start
            and record.status == "done"
            and not self.stop_hook_blocked
            and not self._save_failed
        )
        return ExecutionFacts(
            committed, self.last_turn_end, self._fusion_step_limit, self.check_retry_reason
        )

    async def interrupt(self) -> None:
        turn, task = self._turn, self._turn_task
        if self.state is not SessionState.RUNNING or turn is None:
            return
        self._fusion_resume_batch = None
        self.transcript.mark_stopping()
        self._cancel_fusion_title()
        self._changed()
        self._expire_pending()
        if self._context is not None:
            self._context.abort.set()  # (a running command is killed at once)
        if task is not None and not task.done():
            task.cancel()
        if isinstance(task, RunHandle) and not task.started:
            await task.wait()
            return
        done = self._turn_done
        if done is not None and self._turn is turn:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(done.wait(), INTERRUPT_GRACE_SECONDS)
        if self._turn is turn and turn.status is TurnStatus.RUNNING:
            log.warning(
                "the turn did not end within %.0f s of the stop request", INTERRUPT_GRACE_SECONDS
            )
            note = self._fusion_turn_receipt(
                turn, "interrupted" if self._close_requested else "cancelled"
            )
            if note:
                self.transcript.add_notice(note)
            self._release_steers()  # (the loop never took them: back to the user, not into the next turn)
            self.transcript.abort_turn("停止超时：这里先停止显示。")
            self._record_turn("interrupted", note=note)
            # The loop of this turn is still winding down but no longer owns the conversation (``TurnObserver`` drops what it
            # reports). Its calls get their outputs here: the next turn must not send a history with a call that has none.
            pair_in_place(self.saved, INTERRUPTED)
            await self._end_turn(turn)

    async def _discard_unstarted(self, turn: Turn) -> None:
        """Close the local turn when cancellation wins before provider setup starts."""

        if self._turn is turn:
            self.transcript.abort_turn("本轮未发送，已停止。")
            await self._end_turn(turn)
