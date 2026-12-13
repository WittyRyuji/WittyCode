# --------------------------------------------------------------------------
# Info      :   Execute a bound prompt through exactly one model-loop or native turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Each attempt captures its own input, journal, selection and dispatch before submission.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from dataclasses import dataclass
from functools import partial

from core.error.base import WittyError
from core.extension import skills
from core.extension.customization import global_instructions
from core.extension.local_sources import ConnectionError as ExtensionError
from core.harness import compact, rating
from core.harness.result import TurnEnd
from core.harness.runtime import AgentLoop, BoundTurn
from core.harness.stop_note import stop_note
from core.prompt.attachment import Attachment
from core.prompt.turn_instructions import prepare as prepare_instructions
from core.provider.errors import InferenceError
from core.provider.inference import Usage
from core.provider.openai.errors import (
    AuthError,
    ChatGPTError,
    RequestNotSent,
    is_transient,
    request_refused,
)
from core.provider.common.responses import user_item
from core.provider.acp.errors import ACPRpcError
from core.session.turn.masking import mask_after_turn
from core.session.turn.attempt import AttemptRecord
from core.session.record.saved import SavedTurn
from core.session.state import PLAN
from core.session.record.store import FIRST_PROMPT
from core.session.turn.record import Turn, TurnStatus
from core.harness.checkpoint import TurnDispatch
from core.fusion import finish_binding, record_cancellation, sections_for
from core.session.view.observe import TurnObserver
from core.session.turn.lifetime import release_steers, settle

log = logging.getLogger(__name__)


async def rate_answer(
    session,
    turn: Turn,
    record: SavedTurn,
    model: str,
    delivery: rating.Deliverable,
) -> None:
    """Perform a tool-free advisory after the turn has been committed."""

    def account(usage: Usage) -> None:
        """Charge the source model without changing a newer turn's context or speed."""

        if not session._close_requested:
            session._add_usage(usage, measures_context=False, counts_speed=False, model=model)

    result = await rating.evaluate_stream(
        session.manager.stream, model=model, delivery=delivery, on_usage=account
    )
    if session._close_requested or not any(entry is record for entry in session.saved.turns):
        return
    note = rating.render_note(result)
    record.note += ("\n" if record.note else "") + note
    session.transcript.add_turn_notice(turn, note)
    session._changed()
    await session.checkpoints.durable()


@dataclass(frozen=True, slots=True)
class SubmittedTurn:
    turn: Turn
    sent: str
    attachments: tuple[Attachment, ...]
    record: AttemptRecord
    receipt: TurnDispatch
    model: str
    reasoning: str
    plan: bool
    packed_connections: bool
    speed_choice: tuple[str, str] | str | None

    async def run(self, session) -> None:
        turn, sent, attachments = self.turn, self.sent, self.attachments
        receipt = self.receipt
        receipt.ensure_current()
        failure: BaseException | None = None
        end = None
        loop: AgentLoop | None = None
        watch: TurnObserver | None = None
        model, reasoning, plan = self.model, self.reasoning, self.plan
        speed_choice, packed_connections = self.speed_choice, self.packed_connections
        approved_design = (
            session.saved.plan.get("text", "")
            if (
                session.saved.plan.get("status") == "approved"
                and session.saved.plan.get("execution") == "starting"
            )
            else ""
        )
        try:
            turn_speed = None
            if isinstance(speed_choice, str):
                turn_speed = await session.manager.plan_directory.configured_service_tier(
                    speed_choice
                )
                receipt.ensure_current()
                if turn_speed.model != model:
                    raise ChatGPTError(
                        "所选速度档与当前模型不匹配；未发送请求。", code="service_tier_unavailable"
                    )
            elif speed_choice is not None:
                turn_speed = await session.manager.plan_directory.turn_service_tier(
                    model, *speed_choice
                )
                receipt.ensure_current()
                if turn_speed is None:
                    if session.speed == speed_choice:
                        session.speed = None
                    session.transcript.add_notice("所选 ChatGPT 速度档已不可用；本轮使用普通速度。")
                    session._changed()
            tools = await session._ensure_tools()
            receipt.ensure_current()
            tools.plan = plan
            tools.connections = getattr(session.manager, "connections", None)
            assert session._context is not None
            session._context.abort = threading.Event()
            # (read again every turn: a skill made during the conversation is there for the next message)
            found = await asyncio.to_thread(
                skills.discover, session.project, connections=session._context.connections
            )
            receipt.ensure_current()
            session._context.readable = skills.read_roots(found)
            if not packed_connections:
                sent += await session._hook_context.prompt(
                    tools.connections,
                    session.project,
                    session.session_id,
                    turn.user_block.text if turn.user_block else sent,
                    resumed=bool(session.saved.items),
                )
            item = user_item(sent, attachments)
            receipt.ensure_current()
            pack = prepare_instructions(
                session.saved.prompt,
                session.project,
                visible=lambda: compact.view_of(
                    session.saved.items, session.saved.compaction, session.saved.masked
                ),
                extra_sections=sections_for(session.active_team, tools),
                model=model,
                level=session.autonomy,
                servers=tools.servers(),
                plan=plan,
                skills=found,
                think_chinese=session.manager.settings.think_chinese,
                answer_language=session.manager.settings.answer_language,
                thinking_language=session.manager.settings.thinking_language,
                include_project_rules=session._fusion_parent is None,
                global_rules=global_instructions(session.manager.profile_root),
            )
            self.record.append(
                item,
                model=model,
                update=pack.update,
                declaration=session.active_team.declarations.state(turn)
                if session.active_team is not None
                else None,
            )
            if (
                session.saved.plan.get("status") == "approved"
                and session.saved.plan.get("execution") == "starting"
            ):
                session.saved.plan["execution"] = "started"
            session.saved.model, session.saved.reasoning, session.saved.autonomy = (
                session.model,
                session.reasoning,
                session.autonomy,
            )
            session.saved.mode = PLAN if session.mode == PLAN else ""
            if session.checkpoints.written or len(session.saved.turns) > 1:
                await session.checkpoints.durable(required=True)
            if session.active_team is not None:
                await session.active_team.metrics.sample(turn, start=True)
            receipt.ensure_current()
            if pack.notes != session._prompt_notes:
                session._prompt_notes = pack.notes
                for note in pack.notes:
                    session.transcript.add_notice(note)
            stream = partial(
                receipt.stream,
                open_stream=session.manager.stream
                if turn_speed is None
                else partial(session.manager.stream, speed=turn_speed),
                before_send=session._check_fusion_title_source,
                refused=request_refused,
            )
            watch = TurnObserver(
                session,
                tools,
                turn,
                instructions=pack.cached,
                candidate=session.active_team is not None,
            )
            if session._fusion_parent is not None and (team := session._fusion_parent.active_team):
                watch.expert_watch = team.watch_for(session)
            native_run = session.native_seat.bind(
                model,
                session,
                active=session.active_team is not None or session._fusion_parent is not None,
            )

            pending_notice = tools.turn_operations.next_notice

            native = (
                partial(native_run, tools, watch, instructions=pack.current)
                if native_run is not None
                else None
            )
            binding = BoundTurn.bind(
                stream,
                tools,
                watch,
                native=native,
                pending_input=pending_notice,
                model=model,
                reasoning=reasoning,
                instructions=pack.cached,
                shape=session.manager.shape,
                conversation=session.session_id,
                max_steps=session.turn_step_limit,
                reconnect_interval=session.manager.settings.reconnect_interval,
                reconnect_limit=session.manager.settings.reconnect_limit,
                max_continuations=2,
                prepare_request=session.manager.prepare_request,
                **session.meter.carry(model, session.saved.compaction, session.context),
            )
            loop = binding.loop
            end = await binding.run(
                compact.view_of(
                    session.saved.items, session.saved.compaction, session.saved.masked
                ),
                native_input=sent,
                attachments=attachments,
            )
            receipt.ensure_current()
            fusion = session.active_team
            if fusion is None:
                watch.release_answer()
            else:
                end = await finish_binding(
                    end,
                    settle_ratings=fusion.ratings.settle,
                    binding=binding,
                    watcher=watch,
                    save=partial(session.checkpoints.durable, required=True),
                    history=lambda: compact.view_of(
                        session.saved.items, session.saved.compaction, session.saved.masked
                    ),
                    next_notice=pending_notice if native is not None else None,
                    completion_problem=fusion.orders.for_turn(turn.id).completion_problem,
                    budget_reminder=fusion.orders.for_turn(turn.id).budget_reminder,
                )
            receipt.ensure_current()
            if end.reason == "unverified":
                turn.fusion_outcome = session.saved.turns[-1].fusion_outcome = "unverified"
            if tools.connections is not None and end.reason != "observer":
                try:
                    await tools.connections.hooks(
                        "Stop",
                        session.project,
                        {"session_id": session.session_id, "stop_hook_active": True},
                    )
                except ExtensionError:
                    # This hook runs after the answer; a veto must not reclassify completed actions as failed.
                    receipt.ensure_current()
                    session.slot.blocked = True
                    session.transcript.add_notice(
                        "Stop Hook 未通过；模型回合已完成，未自动重做。请检查 Hook 或继续给出要求。"
                    )
            if session.active_team is not None:
                await session.active_team.metrics.sample(turn)
        except asyncio.CancelledError:
            if session.slot.turn is turn:
                if session.active_team is not None:
                    await session.active_team.metrics.sample(turn)
                receipt.ensure_current()
                record_cancellation(session, turn)
                release_steers(session, turn)
                session.transcript.abort_turn("本轮已停止。")
                if session.execution is not None and session.execution.time_expired:
                    session.slot.end = TurnEnd(
                        "time_limit", steps=getattr(loop, "completed_steps", 0)
                    )
                    self.record.finish("limit", note="Fusion 工单本轮时间已用完。")
                else:
                    self.record.finish("interrupted")
                await settle(session, turn)
            raise
        except Exception as error:  # the session must survive anything
            failure = error
        finally:
            if (
                session.slot.record is self.record
            ):  # Even an idle slot can belong to a newer, settled turn.
                if loop is not None:
                    session.meter.keep(model, session.saved.compaction, loop.measured)
                elif watch is not None:
                    session.meter.measure = None  # Native execution has no own-loop measurement.
        if session.slot.turn is not turn:
            return
        if failure is not None:
            if (
                loop is not None
                and loop.observer.defer_retry(failure)
                and hasattr(loop, "completed_steps")
            ):
                session.slot.end = TurnEnd("retry_after", steps=loop.completed_steps)
            await self.fail(session, failure)
            return
        assert end is not None
        session.slot.end = end
        if end.reason == "observer":
            release_steers(session, turn)
            note = await watch.expert_watch.pause(receipt.ensure_current)
            session.transcript.abort_turn("Observer 已暂停此专家。")
            self.record.finish("interrupted", note=note)
            await settle(session, turn)
            return
        if end.reason == "plan":
            previous = session.saved.plan
            session.mode = PLAN  # A mode change made during planning cannot approve or hide the submitted plan.
            session.saved.plan = {
                "id": uuid.uuid4().hex,
                "text": session._proposed_plan,
                "status": "pending",
            }
            record = session.saved.turns[-1] if session.saved.turns else None
            before = (
                (record.finished, record.status, record.error, record.note)
                if record is not None
                else None
            )
            self.record.finish("done")
            try:
                await session.checkpoints.durable(required=True)
            except ChatGPTError as error:
                receipt.ensure_current()
                session.saved.plan = previous
                if record is not None and before is not None:
                    record.finished, record.status, record.error, record.note = before
                await self.fail(session, error)
                return
            receipt.ensure_current()
        note = (
            f"Fusion 未验收：{end.detail}"
            if end.reason == "unverified"
            else stop_note(end, session.execution.step_ceiling if session.execution else None)
        )
        if note:
            session.transcript.add_notice(note)
        release_steers(session, turn)
        pending = turn.fusion_outcome in ("waiting_user", "unverified")
        session.transcript.finish_turn(turn, TurnStatus.INTERRUPTED if pending else TurnStatus.DONE)
        self.record.finish(
            "interrupted"
            if pending
            else {
                "step_limit": "limit",
                "token_limit": "limit",
                "time_limit": "limit",
                "incomplete": "incomplete",
            }.get(end.reason, "done"),
            note=note,
        )
        advisory = (
            end.reason == "done"
            and not pending
            and session.active_team is None
            and session._fusion_parent is None
            and turn.user_block is not None
            and rating.requested(turn.user_block.text, approved_design=bool(approved_design))
        )
        record = session.saved.turns[-1] if advisory and session.saved.turns else None
        evidence = (
            tuple(
                str(item["output"])[:2_000]
                for item in session.saved.items[self.record.start :]
                if item.get("type") == "function_call_output" and item.get("output")
            )[-20:]
            if record is not None
            else ()
        )
        try:
            if (
                session.team.title.pending is not None
                and session.active_team is not None
                and end.reason in ("done", "plan")
            ):
                session._model_progress()  # A successful prompt need not emit a progress event.
        finally:
            await settle(session, turn)
            session.refresh_context()
        session._spawn(mask_after_turn(session))
        if record is not None and turn.user_block is not None and not session._close_requested:
            # The completed response is already visible and durable before the advisory starts.
            if answer := rating.text_of(turn):
                delivery = rating.Deliverable(
                    approved_design or turn.user_block.text, answer, evidence
                )
                task = session._spawn(rate_answer(session, turn, record, model, delivery))
                session._rating_tasks.add(task)
                task.add_done_callback(session._rating_tasks.discard)

    async def fail(self, session, error: BaseException) -> None:
        turn = self.turn
        self.receipt.ensure_current()
        if session._fusion_parent is not None:
            if isinstance(error, TimeoutError):
                session.slot.retry_reason = "timeout"
            elif isinstance(error, WittyError) and error.reason == "acp.prompt.no_report":
                session.slot.retry_reason = "incomplete run"
            elif (
                isinstance(error, ChatGPTError)
                and not isinstance(error, (AuthError, RequestNotSent))
                and not error.retry_after
            ):
                if error.code in ("timeout", "stream_idle"):
                    session.slot.retry_reason = "timeout"
                elif is_transient(error) or error.code == "stream":
                    session.slot.retry_reason = "incomplete run"
        if isinstance(error, InferenceError):
            message = session.manager.failure_message(error)
            log.warning(
                "WittyHarness inference failed (source=%s, status=%s)",
                session.running_source,
                error.status if type(error.status) is int else None,
            )
            if isinstance(error, AuthError) and error.terminal:
                session.manager.subscription.publish()
        elif isinstance(error, WittyError):
            message = session.manager.failure_message(error)
            if error.sent == "no":
                self.receipt.refuse()
        elif isinstance(error, ExtensionError):
            message = f"扩展连接未完成：{error}"
        elif isinstance(error, ValueError):
            message = (
                "响应无法解析，消息可能已送达；未自动重发。"
                if self.receipt.attempted
                else f"附件无法发送：{error}。"
            )
        else:
            log.error("WittyHarness turn failed unexpectedly")
            message = f"出现内部错误：{type(error).__name__}: {error}"
        acp = session.saved.origin.get("fusionAcp")
        if (
            isinstance(error, ACPRpcError)
            and error.rpc_code in (-32600, -32601, -32602)
            and isinstance(acp, dict)
            and session.saved.origin.get(FIRST_PROMPT) is True
            and len(session.saved.items) == self.record.start + 1
        ):
            self.receipt.refuse()
            acp["promptAttempted"] = False
        self.receipt.keep()  # an ACP dispatch may have reached the native agent even when it did not answer
        if not (
            not self.receipt.retained and self.record.retract(written=session.checkpoints.written)
        ):
            self.record.finish("failed", message)
        release_steers(session, turn)
        session.transcript.fail_turn(message)
        await settle(session, turn)
