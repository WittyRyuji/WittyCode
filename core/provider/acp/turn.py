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
import contextlib
import logging
import inspect
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from core.provider.acp.errors import ACPError, ACPProcessError, ACPRpcError, classify

import time
from collections.abc import Mapping
from core.extension.hooks import PromptContext, PromptEvent
from core.harness import rating
from core.harness.attempt import start_turn
from core.prompt.attachment import DEFAULT_PROMPT, Attachment
from core.prompt.context_envelope import wrap as wrap_context
from core.prompt.outgoing import assemble
from core.provider.acp import items
from core.provider.acp.values import _text
from core.provider.inference import Usage
from core.session.state import SessionState, SteerOutcome
from core.session.turn.record import Turn, TurnStatus, UserBlock

log = logging.getLogger(__name__)

INTERRUPT_GRACE_SECONDS = 8.0

STOP_NOTES = {
    "max_tokens": "acp.max_tokens",
    "max_turn_requests": "acp.max_requests",
    "refusal": "acp.refusal",
}


def prepare_prompt(text, attachments, *, extensions, backend):
    try:
        return items.prompt_blocks(text, attachments, extensions=extensions)
    except ValueError as error:
        raise ACPError("acp.prompt.attachment", backend=backend, sent="no") from error


class PromptRequest:
    """One cancellable RPC, distinct from SDK admission and from the native turn."""

    def __init__(self, client, *, on_admitted=None, on_retracting=None):
        self.client = client
        self.id = uuid.uuid4().hex
        self.on_admitted, self.on_retracting = on_admitted, on_retracting
        self.sent = asyncio.Event()
        self.admitted = self.finished = self.retracting = False

    async def admit(self, message_id):
        self.admitted = True
        if self.on_admitted is not None:
            result = self.on_admitted(message_id)
            if inspect.isawaitable(result):
                await result

    async def send(self, sid, prompt):
        self.sent.set()
        try:
            return await self.client.request(
                "session/prompt",
                {"sessionId": sid, "prompt": prompt},
                timeout=None,
                request_id=self.id,
                on_admitted=self.admit,
            )
        finally:
            self.finish()

    def finish(self):
        self.finished = True
        self.sent.set()

    def was_withdrawn(self, error):
        return (
            self.retracting
            and not self.admitted
            and isinstance(error, ACPRpcError)
            and error.rpc_code == -32800
        )

    async def retract(self):
        await self.sent.wait()
        if self.admitted or self.finished:
            return False
        self.retracting = True
        if self.on_retracting is not None:
            self.on_retracting()
        await self.client.notify("$/cancel_request", {"requestId": self.id})
        return True


class PromptDelivery:
    def __init__(
        self, mark_draft: Callable[[str, bool], None], visible: Callable[[], None], *, backend: str
    ) -> None:
        self._backend = backend
        self._mark_draft = mark_draft
        self._visible = visible
        self._first_sent = False
        self.pending = 0
        self.history_ready = False

    def keep_possible_delivery(self) -> None:
        if self._first_sent and not self.history_ready:
            self.history_ready = True
            self._visible()

    async def submit(
        self, client: Any, sid: str, prompt: Sequence[dict[str, Any]], *, request=None
    ) -> Any:
        if client is None or not client.running:
            raise ACPProcessError(backend=self._backend, sent="no")
        if request is None and getattr(client, "request_cancellation", False):
            request = PromptRequest(
                client, on_admitted=lambda _message_id: self.keep_possible_delivery()
            )
        first = not self.history_ready and not self._first_sent
        if first:
            # This must succeed before anything could reach ACP.
            self._mark_draft(sid, False)
            self._first_sent = True
        self.pending += 1
        try:
            result = (
                await request.send(sid, prompt)
                if request is not None
                else await client.request(
                    "session/prompt", {"sessionId": sid, "prompt": prompt}, timeout=None
                )
            )
        except (Exception, asyncio.CancelledError) as error:
            refused = (
                isinstance(error, ACPError)
                and error.sent == "no"
                and (request is None or not request.admitted)
            )
            if refused:
                if first and not self.history_ready and self.pending == 1:
                    self._first_sent = False
                    try:
                        self._mark_draft(sid, True)
                    except OSError:
                        log.warning("could not retain the native draft marker", exc_info=True)
            else:
                self.keep_possible_delivery()
            raise
        else:
            self.keep_possible_delivery()
            return result
        finally:
            self.pending -= 1


class PromptTurn:
    """Reserve inputs before scheduling them and settle one native turn after all replies."""

    def __init__(self):
        self.pending = 0
        self.closed = False
        self.first = asyncio.Event()
        self.done = asyncio.Event()

    def reserve(self) -> bool:
        if self.closed:
            return False
        self.pending += 1
        return True

    def settle(self) -> None:
        self.pending -= 1
        if self.pending == 0:
            self.close()

    def close(self) -> None:
        self.closed = True
        self.first.set()
        self.done.set()


class NativeTurns:
    """One native ACP turn from sending to settlement, for the controller that owns the session.

    The controller keeps the session's identity, state and listeners; this owner sends the turn
    once, follows what the engine reports, records failure or completion and ends the turn.
    """

    def __init__(self, host: Any) -> None:
        self.host = host
        self.inputs = {}

    async def retract_input(self, input_id):
        request = self.inputs.get(input_id)
        return await request.retract() if request is not None else False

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
            or host.close_requested
        ):
            return False
        if host.delivery.pending:
            # ACP notifications carry the native session ID, not the originating prompt. A late
            # update from an unconfirmed stop must never be recorded against a new writable turn.
            host.transcript.add_notice(
                host.manager.present("acp.pending_turn", backend=host.profile.name)
            )
            host.changed()
            return False
        host.transport.cancel_idle()
        host.used_at = host.active_at = time.time()
        host.state = SessionState.RUNNING
        summary = host.summarizing_switch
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
        host.prompt_turn, host._stop = PromptTurn(), None
        host.prompt_turn.reserve()
        host._calls.clear()
        host._block = ""
        host.transcript.set_working_state("thinking")
        done, prompts = host._turn_done, host.prompt_turn
        host.execution = start_turn(
            host.spawn,
            lambda: self.drive(turn, payload.text, payload.attachments, done, prompts),
            status=turn.result_status,
            cancel=lambda: self.request_stop(turn),
            discard=lambda: self.discard_unstarted(turn),
        )
        host.notify("state")
        host.changed()
        return True

    async def drive(
        self,
        turn: Turn,
        sent: str,
        attachments: Sequence[Attachment],
        done: asyncio.Event,
        prompts: PromptTurn,
    ) -> None:
        """Submit the native turn once and wait for all adopted inputs to settle."""

        await self.run_prompt(turn, sent, attachments, None, prompts)
        await done.wait()

    def request_stop(self, turn: Turn) -> None:
        """Route handle cancellation only to the native turn it owns."""

        host = self.host

        if host._turn is turn and not turn.stopping:
            host.spawn(host.interrupt())

    async def discard_unstarted(self, turn: Turn) -> None:
        """Return to ready without sending an ACP stop or prompt."""

        host = self.host

        if host._turn is turn:
            host.transcript.abort_turn(host.manager.present("session.unsent"))
            self.end_turn(turn)

    async def run_prompt(
        self,
        turn: Turn,
        sent: str,
        attachments: Sequence[Attachment],
        steer: UserBlock | None,
        prompts: PromptTurn,
        *,
        request=None,
    ) -> None:
        """One ``session/prompt``: it is answered when the turn is over (all prompts sent to a turn are answered together)."""
        host = self.host
        if steer is not None:
            await prompts.first.wait()
        if host._turn is not turn or host.close_requested:
            prompts.settle()
            if steer is not None:
                host.transcript.remove_steer(turn, steer)
                host._unadopted.append((steer.text, tuple(steer.attachments)))
                host.notify("steer")
                host.changed()
            return
        if host.transport.parked:
            host._wake_task = asyncio.current_task()
            try:
                if turn.stopping:
                    raise asyncio.CancelledError
                await host.transport.wake(host._restore_native)
            except (Exception, asyncio.CancelledError) as error:
                if host._turn is turn and not host.close_requested:
                    host.unsent_prompt = turn.id
                    if isinstance(error, asyncio.CancelledError):
                        host.transcript.abort_turn(host.manager.present("acp.restore_stopped"))
                    else:
                        host.transcript.fail_turn(
                            host.describe_error(error, "acp.restore_failed"),
                            failure=classify(error, backend=host.profile.source.id),
                        )
                    self.end_turn(turn)
                prompts.settle()
                if isinstance(error, asyncio.CancelledError):
                    raise
                return
            finally:
                host._wake_task = None
        if host._turn is not turn or host.close_requested:
            prompts.settle()
            return
        try:
            assert host.session_id is not None
            if steer is None:
                prompts.first.set()
            blocks = prepare_prompt(
                sent,
                attachments,
                extensions=host.profile.extensions,
                backend=host.profile.source.id,
            )
            result = await host.delivery.submit(
                host.transport.client,
                host.session_id,
                blocks,
                request=request,
            )
        except asyncio.CancelledError:
            prompts.settle()
            if host._turn is turn:
                host.transcript.abort_turn(host.manager.present("session.cancelled"))
                self.end_turn(turn)
            raise
        except Exception as error:
            prompts.settle()
            if host._turn is turn:
                self.prompt_failed(turn, error, steer)
            return
        prompts.settle()
        if host._turn is not turn:
            return  # The native reply belongs to the stopped turn, not to a later one.
        # agy answers the prompt a steer joined at once with end_turn; a stop arrives on the steer's own answer.
        answer = result if isinstance(result, Mapping) else {}
        if _text(answer.get("stopReason")) == "cancelled" or (
            _text((host._stop or {}).get("stopReason")) != "cancelled"
            and (host._stop is None or not steer)
        ):
            host._stop = answer
        if prompts.closed:
            self.complete(turn)

    def prompt_failed(self, turn: Turn, error: BaseException, steer: UserBlock | None) -> None:
        host = self.host
        if steer is None and isinstance(error, ACPError) and error.sent == "no":
            host.unsent_prompt = turn.id
        if isinstance(error, ACPProcessError):
            host._connection_lost(error)
            return
        request = self.inputs.get(steer.id) if steer is not None else None
        withdrawn = request is not None and request.was_withdrawn(error)
        if steer is not None and not (request is not None and request.admitted):
            if withdrawn or (isinstance(error, ACPError) and error.sent == "no"):
                host.transcript.remove_steer(turn, steer)
                host._unadopted.append((steer.text, tuple(steer.attachments)))
                failure = None if withdrawn else classify(error, backend=host.profile.source.id)
                notice = (
                    host.manager.present("steer.returned")
                    if failure is None
                    else host.describe_error(failure, "steer.failed")
                )
            else:
                host.transcript.settle_steer(turn, steer)
                failure = ACPError("acp.steer.unknown", backend=host.profile.source.id)
                notice = host.describe_error(failure)
            host.transcript.add_notice(notice, failure=failure)
            host.notify("steer")
            host.changed()
            if host.prompt_turn.closed:
                self.complete(turn)
            return
        if not isinstance(error, ACPError):
            log.error("a %s prompt failed", host.profile.name)
        failure = classify(error, backend=host.profile.source.id)
        host.transcript.fail_turn(host.describe_error(failure), failure=failure)
        self.end_turn(turn)

    def complete(self, turn: Turn) -> None:
        """Every prompt of the turn has been answered."""
        host = self.host
        reason = _text(host._stop.get("stopReason")) if host._stop else ""
        if key := STOP_NOTES.get(reason):
            host.transcript.add_notice(host.manager.present(key, backend=host.profile.name))
        elif reason not in ("end_turn", "cancelled"):
            failure = ACPError("acp.prompt.incomplete", backend=host.profile.source.id, sent="yes")
            host.transcript.add_notice(host.describe_error(failure), failure=failure)
        # (a turn that was stopped reports no figures of its own: what its model calls said is all there is)
        host.transcript.finish_turn(
            turn, TurnStatus.DONE if reason == "end_turn" else TurnStatus.INTERRUPTED
        )
        model, design = host._usage_model, host._approved_design
        self.end_turn(turn, consumed=reason != "cancelled")
        host.refresh_context()
        if reason == "end_turn" and model and not host.close_requested:
            if delivery := rating.native_deliverable(turn, approved_design=design):
                host.spawn(self.rate_answer(turn, model, delivery))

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
            await rating.evaluate_stream(
                lambda request: stream(host.project, request),
                model=model,
                delivery=delivery,
                on_usage=account,
            )
            if stream is not None
            else None
        )
        if not host.close_requested:
            host.transcript.add_turn_notice(turn, rating.render_note(result))
            host.changed()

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
        host.prompt_turn.close()
        host._stop = None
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
            host.notify("state")
            host.changed()

    async def steer(self, text: str, attachments: Sequence[Attachment] = ()) -> SteerOutcome:
        """Say something to the turn that is running, now: a prompt sent mid-turn is merged into that turn and the model
        reads it at its next step. It is shown at once; it is answered together with the turn."""
        host = self.host
        text = text.strip()
        attachments = tuple(attachments)
        if attachments and not text:
            text = DEFAULT_PROMPT
        turn = host._turn
        if (
            host.state is not SessionState.RUNNING
            or turn is None
            or host.transport.parked
            or host.transport.client is None
            or not host.session_id
        ):
            return SteerOutcome(False, over=True)
        turn_active = getattr(host.transport.client, "turn_active", None)
        if turn_active is not None and not turn_active(host.session_id):
            return SteerOutcome(False, over=True)
        if not host.can_steer:
            return SteerOutcome(False, reason="steer.unsupported")
        if not text:
            return SteerOutcome(False, reason="steer.empty")
        if turn.stopping:
            return SteerOutcome(False, reason="steer.stopping")
        try:
            items.prompt_blocks(text, attachments, extensions=host.profile.extensions)
        except ValueError:
            return SteerOutcome(
                False, reason="steer.attachment", params={"count": len(attachments)}
            )
        context = host.manager.hooks.prompt(
            PromptEvent(host.engine, host.project, text, frozenset(host.recalled))
        )
        sent = text + wrap_context(context.text)
        if not host.prompt_turn.reserve():
            return SteerOutcome(False, over=True)
        cancellable = getattr(host.transport.client, "request_cancellation", False)
        block = host.transcript.add_steer(
            turn, text, attachments, pending=cancellable, retractable=cancellable
        )
        request = None
        if cancellable:

            def admitted(message_id):
                block.message_id = message_id
                host.transcript.settle_steer(turn, block)
                host.changed()

            def retracting():
                host.transcript.mark_steer_retracting(turn, block)
                host.changed()

            request = self.inputs[block.id] = PromptRequest(
                host.transport.client, on_admitted=admitted, on_retracting=retracting
            )
        if context.notice:
            host.transcript.add_notice(context.notice)
        host.changed()
        prompts = host.prompt_turn

        async def deliver():
            try:
                await self.run_prompt(turn, sent, attachments, block, prompts, request=request)
            finally:
                if request is not None:
                    request.finish()
                    self.inputs.pop(block.id, None)

        host.spawn(deliver())
        return SteerOutcome(True)

    def take_unadopted(self) -> list[tuple[str, tuple[Attachment, ...]]]:
        """Words said to a running turn that Devin did not take (the prompt was refused): they go back to the user."""
        host = self.host
        taken, host._unadopted = host._unadopted, []
        return taken

    async def interrupt(self) -> None:
        host = self.host
        turn, client = host._turn, host.transport.client
        if host.state is not SessionState.RUNNING or turn is None:
            return
        if host.execution is not None and not host.execution.started:
            host.execution.cancel()
            await host.execution.wait()
            return
        host.transcript.mark_stopping()
        host.changed()
        if host.transport.parked:
            if (wake := host._wake_task) is not None:
                wake.cancel()
                await asyncio.gather(wake, return_exceptions=True)
            return  # No prompt has been sent on this connection.
        host.interaction.expire()  # a question waiting for the user is answered "cancelled" and the turn can end
        if client is not None and host.session_id:
            try:
                await client.notify("session/cancel", {"sessionId": host.session_id})
            except ACPProcessError as error:
                host._connection_lost(error)
                return
            except ACPError as error:
                host.transcript.clear_stopping()
                host.transcript.add_notice(
                    host.describe_error(error, "acp.stop_failed"), failure=error
                )
                host.changed()
                return
        done = host._turn_done
        if done is not None and host._turn is turn:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(done.wait(), INTERRUPT_GRACE_SECONDS)
        if host._turn is turn:
            log.warning(
                "Devin did not end the turn within %.0f s of the stop request",
                INTERRUPT_GRACE_SECONDS,
            )
            host.transcript.abort_turn(
                host.manager.present("acp.stop_timeout", backend=host.profile.name)
            )
            self.end_turn(turn)
