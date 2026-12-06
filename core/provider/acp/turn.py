# --------------------------------------------------------------------------
# Info      :   Send one native ACP turn once; keep the first prompt visible if delivery is uncertain.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   One native request per invocation; do not resend on a missing reply.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Send one native ACP turn once and track its outstanding request.

The request is tracked independently of a stopped or switched UI turn; a refused first prompt is
retracted, while an uncertain one stays visible and is never resent. The adapter drives the turn's
notifications and settlement; Harness only sees the neutral events it emits.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any

from core.provider.acp.errors import DevinProcessError, DevinRpcError

import time
from collections.abc import Mapping
from core.extension.hooks import PromptContext, PromptEvent
from core.harness import rating
from core.harness.attempt import start_turn
from core.prompt.attachment import DEFAULT_PROMPT, Attachment
from core.prompt.outgoing import assemble
from core.provider.acp import items
from core.provider.acp.errors import DevinError, friendly_failure
from core.provider.acp.wire_values import _text
from core.provider.inference import Usage
from core.session.state import SessionState
from core.session.turn import Turn, TurnStatus, UserBlock

log = logging.getLogger(__name__)

STOP_NOTES = {
    "max_tokens": "Devin 因为达到输出上限而停止了这一轮。",
    "max_turn_requests": "Devin 因为这一轮的模型调用次数到了上限而停止。",
    "refusal": "模型拒绝了这个请求。",
}


class PromptDelivery:
    def __init__(
        self, mark_draft: Callable[[str, bool], None], visible: Callable[[], None]
    ) -> None:
        self._mark_draft = mark_draft
        self._visible = visible
        self._first_sent = False
        self.pending = 0
        self.history_ready = False

    def keep_possible_delivery(self) -> None:
        if self._first_sent and not self.history_ready:
            self.history_ready = True
            self._visible()

    async def submit(self, client: Any, sid: str, prompt: Sequence[dict[str, Any]]) -> Any:
        if client is None or not client.running:
            raise DevinProcessError("devin acp is not running")
        first = not self.history_ready and not self._first_sent
        if first:
            # This must succeed before anything could reach ACP.
            self._mark_draft(sid, False)
            self._first_sent = True
        self.pending += 1
        try:
            result = await client.request(
                "session/prompt", {"sessionId": sid, "prompt": prompt}, timeout=None
            )
        except DevinRpcError:
            if first and not self.history_ready and self.pending == 1:
                self._first_sent = False
                try:
                    self._mark_draft(sid, True)
                except OSError:
                    log.warning("could not retain the Devin draft marker", exc_info=True)
            raise
        except (Exception, asyncio.CancelledError):
            self.keep_possible_delivery()
            raise
        else:
            self.keep_possible_delivery()
            return result
        finally:
            self.pending -= 1


class NativeTurns:
    """One native ACP turn from sending to settlement, for the controller that owns the session.

    The controller keeps the session's identity, state and listeners; this owner sends the turn
    once, follows what the engine reports, records failure or completion and ends the turn.
    """

    def __init__(self, host: Any) -> None:
        self.host = host

    def send(self, text: str, attachments: Sequence[Attachment] = ()) -> bool:
        """Start a turn. With attachments the text may be empty (``DEFAULT_PROMPT`` is sent instead)."""
        host = self.host
        text = text.strip()
        attachments = tuple(attachments)
        if attachments and not text:
            text = DEFAULT_PROMPT
        if (
            not text
            or host.state is not SessionState.READY
            or not host.session_id
            or (host.transport.client is None and not host.transport.parked)
            or host._close_requested
        ):
            return False
        if host.delivery.pending:
            # ACP notifications carry the native session ID, not the originating prompt. A late
            # update from an unconfirmed stop must never be recorded against a new writable turn.
            host.transcript.add_notice("Devin 尚未确认上一轮结束；新消息没有发出。")
            host._changed()
            return False
        host.transport.cancel_idle()
        host.used_at = host.active_at = time.time()
        host.state = SessionState.RUNNING
        summary = getattr(host, "_switch_summary", False)
        host._approved_design = ""
        if not summary and rating.confirms_design(text) and host.transcript.turns:
            prior = host.transcript.turns[-1]
            if prior.status is TurnStatus.DONE and prior.plan is not None and prior.plan.steps:
                host._approved_design = "\n".join(step.text for step in prior.plan.steps)
        context = (
            PromptContext()
            if summary
            else host.manager.hooks.prompt(
                PromptEvent(
                    host.engine,
                    host.project,
                    text,
                    frozenset(host.recalled),
                    first=bool(host.preface),
                )
            )
        )
        payload = assemble(
            text,
            attachments,
            handoff=host.handoff,
            preface="" if summary else host.preface,
            hook=context.text,
            recalled=context.ids,
        )
        host.transcript.output_probe = host._output_so_far
        turn = host.transcript.start_turn(
            "/compact" if summary else text, attachments, handoff=payload.carried
        )
        host._usage_model = host.model
        if context.notice:
            host.transcript.add_notice(context.notice)
        host.input_receipt.bind(turn, payload)
        host._turn = turn
        host._turn_done = asyncio.Event()
        host._outstanding, host._stop = 0, None
        host._calls.clear()
        host._block = ""
        host.transcript.set_working_state("thinking")
        done = host._turn_done
        host.execution = start_turn(
            host._spawn,
            lambda: self.drive(turn, payload.text, payload.attachments, done),
            status=turn.result_status,
            cancel=lambda: self.request_stop(turn),
            discard=lambda: self.discard_unstarted(turn),
        )
        host._notify("state")
        host._changed()
        return True

    async def drive(
        self,
        turn: Turn,
        sent: str,
        attachments: Sequence[Attachment],
        done: asyncio.Event,
    ) -> None:
        """Submit the native turn once and wait for all adopted inputs to settle."""

        await self.run_prompt(turn, sent, attachments, None)
        await done.wait()

    def request_stop(self, turn: Turn) -> None:
        """Route handle cancellation only to the native turn it owns."""

        host = self.host

        if host._turn is turn and not turn.stopping:
            host._spawn(host.interrupt())

    async def discard_unstarted(self, turn: Turn) -> None:
        """Return to ready without sending an ACP stop or prompt."""

        host = self.host

        if host._turn is turn:
            host.transcript.abort_turn("本轮未发送，已停止。")
            self.end_turn(turn)

    async def run_prompt(
        self, turn: Turn, sent: str, attachments: Sequence[Attachment], steer: UserBlock | None
    ) -> None:
        """One ``session/prompt``: it is answered when the turn is over (all prompts sent to a turn are answered together)."""
        host = self.host
        if host.transport.parked:
            host._wake_task = asyncio.current_task()
            try:
                if turn.stopping:
                    raise asyncio.CancelledError
                await host.transport.wake(host._restore_native)
            except (Exception, asyncio.CancelledError) as error:
                if host._turn is turn and not host._close_requested:
                    host._unsent_prompt = turn.id
                    if isinstance(error, asyncio.CancelledError):
                        host.transcript.abort_turn("已停止恢复，消息没有发出。")
                    else:
                        host.transcript.fail_turn(
                            f"恢复 Devin 会话失败，消息没有发出：{friendly_failure(error)}"
                        )
                    self.end_turn(turn)
                if isinstance(error, asyncio.CancelledError):
                    raise
                return
            finally:
                host._wake_task = None
        if host._turn is not turn or host._close_requested:
            return
        host._outstanding += 1
        try:
            assert host.session_id is not None
            result = await host.delivery.submit(
                host.transport.client, host.session_id, items.prompt_blocks(sent, attachments)
            )
        except asyncio.CancelledError:
            if host._turn is turn:
                host.transcript.abort_turn("本轮已取消。")
                self.end_turn(turn)
            raise
        except Exception as error:
            if host._turn is turn:
                host._outstanding -= 1
                self.prompt_failed(turn, error, steer)
            return
        if host._turn is not turn:
            return  # The native reply belongs to the stopped turn, not to a later one.
        host._outstanding -= 1
        if host._stop is None or not steer:
            host._stop = result if isinstance(result, Mapping) else {}
        if host._outstanding <= 0:
            self.complete(turn)

    def prompt_failed(self, turn: Turn, error: BaseException, steer: UserBlock | None) -> None:
        host = self.host
        if isinstance(error, DevinProcessError):
            host._connection_lost(error)
            return
        if steer is not None:
            # The turn goes on without what was said to it: the words go back to the user.
            host.transcript.remove_steer(turn, steer)
            host._unadopted.append((steer.text, tuple(steer.attachments)))
            host.transcript.add_notice(f"引导没有送达：{friendly_failure(error)}")
            host._notify("steer")
            host._changed()
            if host._outstanding <= 0:
                self.complete(turn)
            return
        if isinstance(error, ValueError):
            message = f"附件无法发送：{error}。"
        elif isinstance(error, (DevinError,)):
            message = friendly_failure(error)
        else:
            log.error("a Devin prompt failed", exc_info=error)
            message = f"出现内部错误：{type(error).__name__}: {error}"
        host.transcript.fail_turn(message)
        self.end_turn(turn)

    def complete(self, turn: Turn) -> None:
        """Every prompt of the turn has been answered."""
        host = self.host
        reason = _text(host._stop.get("stopReason")) if host._stop else ""
        note = STOP_NOTES.get(reason)
        if not note and reason not in ("end_turn", "cancelled"):
            note = "未收到正常结束的回执；请检查记录，本轮未标记完成。"
        if note:
            host.transcript.add_notice(note)
        # (a turn that was stopped reports no figures of its own: what its model calls said is all there is)
        host.transcript.finish_turn(
            turn, TurnStatus.DONE if reason == "end_turn" else TurnStatus.INTERRUPTED
        )
        model, design = host._usage_model, host._approved_design
        self.end_turn(turn, consumed=reason != "cancelled")
        host.refresh_context()
        if reason == "end_turn" and model and not host._close_requested:
            if delivery := rating.native_deliverable(turn, approved_design=design):
                host._spawn(self.rate_answer(turn, model, delivery))

    async def rate_answer(self, turn: Turn, model: str, delivery: rating.Deliverable) -> None:
        """Keep the original ACP session idle or available while a guarded review runs."""

        host = self.host

        def account(usage: Usage) -> None:
            """Attribute auxiliary usage without changing the native session's context."""

            key = f"rating-{host.run}-{turn.id}"
            host._turn_usage[key] = usage.tokens()
            host._turn_models[key] = model

        stream = host.manager.rating_stream
        result = (
            await rating.evaluate_stream(stream, model=model, delivery=delivery, on_usage=account)
            if stream is not None
            else None
        )
        if not host._close_requested:
            host.transcript.add_turn_notice(turn, rating.render_note(result))
            host._changed()

    def end_turn(self, turn: Turn, *, quiet: bool = False, consumed: bool = False) -> None:
        """The running turn is over (finished, failed, stopped or abandoned): back to READY."""
        host = self.host
        if host._turn is not turn:
            return
        host.interaction.settle()
        host.handoff, host.preface = host.input_receipt.settle(
            turn,
            consumed=consumed,
            handoff=host.handoff,
            preface=host.preface,
            recalled=host.recalled,
        )
        host._turn = None
        host._outstanding, host._stop = 0, None
        host._calls.clear()
        host._outputs.clear()
        host._exits.clear()
        host._started.clear()
        host._block = ""
        if host._turn_done is not None:
            host._turn_done.set()
        host.active_at = time.time()
        if host.state is SessionState.RUNNING:
            host.state = SessionState.READY
        if not quiet:
            host._notify("state")
            host._changed()
