# --------------------------------------------------------------------------
# Info      :   The agent loop: ask the model, run the tools it calls, give it the results, until…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The agent loop: ask the model, run the tools it calls, give it the results, until it answers without a tool call.

The loop works on Responses items (``core/chatgpt/responses``): the history is a list of them, each model answer is
appended as it finishes, each tool result as a ``function_call_output``. It knows no UI and no provider: the model is a
function from a request to a stream of events, the tools are a ``Tools`` object, and everything the page should show goes
to an ``Observer``.

Invariants worth knowing:

- Every ``function_call`` in the history has its ``function_call_output`` before the next request is made, also when the
  turn is cancelled halfway (the missing outputs are written as "interrupted"): the API refuses a history with a call that
  has no output, and the conversation could never go on.
- A step is one request. A turn ends when a step brings no tool call and nothing the user said meanwhile is waiting
  (``Observer.take_steer``), or at the configured step budget (default ``MAX_STEPS``).
- A request that fails before any of its answer arrived, in a way that may pass (the connection broke, the server is busy or
  overloaded: ``errors.is_transient``), is sent again after a pause (fixed for HTTP 502, otherwise ``RETRY_DELAYS`` or
  the server's ``Retry-After``), and the user is told. Nothing of the failed attempt is in the history, so the repeat is the same request.
- A tool never raises into the loop: its failure is its result, which the model reads and reacts to.
- Whatever the model wrote as the arguments of a call is checked here (valid JSON, an object); the tool checks the rest.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from core.harness.attempt import execute_turn, report_acceptance
from core.harness.command_call import (
    INTERRUPTED,
    Call,
    Outcome,
    ToolDispatcher,
    Tools,
    Verdict,
    parse_call,
)
from core.harness.compact import estimate_items, fixed_tokens, is_overflow
from core.harness.result import TurnEnd
from core.limits import DEFAULT_MAX_STEPS, DEFAULT_RECONNECT_INTERVAL, DEFAULT_RECONNECT_LIMIT
from core.prompt.history import replayable
from core.prompt.input import user_message
from core.provider.contracts import Stream
from core.error.base import message_key
from core.harness.errors import WittyHarnessError
from core.provider.errors import is_transient
from core.provider.inference import (
    CallBegun,
    CallDone,
    Finished,
    ItemDone,
    ReasoningDelta,
    ReasoningDone,
    Shape,
    Started,
    TextDelta,
    TextDone,
    ToolEncoder,
    Usage,
    build_request,
    call_output,
    declare_tools,
    history_item,
)
from core.session.input.steering import Steer

log = logging.getLogger(__name__)

NOTICE_TOOL = "work_order_notice"
"""The name a delivered work-order notification takes in the history: the result of a wait."""

MAX_STEPS = DEFAULT_MAX_STEPS
RETRY_DELAYS = (1.5, 4.0, 10.0, 25.0)
"""Default backoff and retry limit for transient failures other than HTTP 502."""
RETRY_LONGEST = 60.0
"""The longest pause a server's ``Retry-After`` is obeyed for (a turn that waits longer is better stopped and said so)."""


class Observer:
    """What the loop reports; the default does nothing. The controller overrides what the page shows."""

    def working(self, state: str | None) -> None: ...

    def text_delta(self, item_id: str, text: str) -> None: ...

    def text_done(self, item_id: str, text: str) -> None: ...

    def message_snapshot(self, item_id: str, kind: str, text: str, *, streaming=False) -> None: ...

    def thinking_delta(self, item_id: str, text: str) -> None: ...

    def thinking_done(self, item_id: str, text: str) -> None: ...

    def call_begun(self, item_id: str, call_id: str, name: str) -> None: ...

    def call_ready(self, call: Call) -> None:
        """The arguments are complete (or unusable: ``call.problem``)."""

    async def ask(self, call: Call, verdict: Verdict) -> str:
        """Ask the user about ``call``: ``proceed_once``, ``proceed_always`` or anything else for no."""
        return "cancel"

    def call_running(self, call: Call) -> Awaitable[None] | None: ...

    def call_done(self, call: Call, outcome: Outcome) -> None: ...

    async def retain_output(self, call: Call, outcome: Outcome) -> None:
        """Persist complete evidence before a preview is appended to model history."""

    def usage(self, usage: Usage) -> None: ...

    def request_done(
        self, request: dict[str, Any], finished: Finished | None, seconds: float, failed: bool
    ) -> None:
        """A request ended (also a failed attempt); observers must not persist raw request/response content as diagnostics."""

    def history_grew(self, items: Sequence[dict[str, Any]]) -> None:
        """Items were appended to the history (to be saved)."""

    async def prepare(self, history: list[dict[str, Any]], estimate: int, overflow: bool) -> bool:
        """Asked before every request. ``estimate``: the tokens the request would hold; ``overflow``: the server has just
        refused a request as too big. The observer may replace what ``history`` holds, in place (a compaction, see
        ``harness.compact``); ``True`` when it did."""
        return False

    def tool_room(self, estimate: int, step: int) -> int | None:
        """How many tokens the results of the tool calls about to run may hold together, for the request that carries
        them to stay one that can be sent. ``estimate``: the tokens of that request without them (as ``prepare`` is told);
        ``step``: those of the model's answer that made the calls. ``None``: no limit but that of one result
        (``OUTPUT_LIMIT``)."""
        return None

    def finish_requested(self) -> str:
        """The tool-driven end reason (e.g. plan or report), or empty if the turn should continue."""
        return ""

    def has_steer(self) -> bool:
        """Is something the user said waiting to be given to the model? (Asked when a step brought no tool call.)"""
        return False

    def take_steer(self) -> list[Steer]:
        return []

    def steer_given(self, steer: Steer) -> None:
        """The model will see this at its next request."""

    def begin_step(self) -> None:
        """A new model request starts; any per-request answer staging resets (item ids repeat between responses)."""

    def hold_answer(self) -> bool:
        """Keep the staged final answer out of the transcript: a continuation supersedes it. Whether one was held."""
        return False

    def release_answer(self) -> None:
        """Publish the staged final answer, if any: the turn settled without a continuation."""

    def present(self, key: str, **values: object) -> str:
        return message_key(key, **values)

    def notice(self, text: str) -> None: ...


class BoundTurn:
    """Select one execution strategy and keep it bound throughout this attempt."""

    def __init__(
        self,
        model: Callable[[], AgentLoop],
        *,
        native: Callable[..., Awaitable[TurnEnd]] | None = None,
    ) -> None:
        """A native binding must not construct the local model loop."""

        self._native = native
        self.loop = None if native is not None else model()

    @classmethod
    def bind(cls, stream, tools, observer, *, native=None, pending_input=None, **loop_options):
        """The host supplies transport and tools, not a second model loop for a native agent."""

        def model():
            loop = AgentLoop(stream, tools, observer, **loop_options)
            loop.pending_input = pending_input
            return loop

        return cls(model, native=native)

    async def run(
        self,
        history: list[dict[str, Any]],
        *,
        native_input: str,
        attachments: Sequence[Any] = (),
        steps_used: int = 0,
    ) -> TurnEnd:
        """Run an entire native turn or advance the local loop in the start task."""

        if self._native is not None:
            return await execute_turn(
                lambda: self._native(history, native_input, attachments, steps_used=steps_used)
            )
        loop = self.loop
        assert loop is not None
        return await execute_turn(lambda: loop.run(history, steps_used=steps_used))


class AgentLoop(ToolDispatcher):
    """Run the single own-model tool loop inside the caller's turn task."""

    def __init__(
        self,
        stream: Stream,
        tools: Tools,
        observer: Observer,
        *,
        model: str,
        reasoning: str | None,
        instructions: str,
        shape: Shape = Shape(),
        conversation: str = "",
        max_steps: int | Callable[[], int] = MAX_STEPS,
        measured: tuple[int, int] | None = None,
        floor: int = 0,
        retry_delays: Sequence[float] | None = None,
        reconnect_interval: int = DEFAULT_RECONNECT_INTERVAL,
        reconnect_limit: int = DEFAULT_RECONNECT_LIMIT,
        pause: Callable[[float], Awaitable[object]] | None = None,
        jitter: Callable[[], float] | None = None,
        max_continuations: int = 0,
        prepare_request: Callable[..., dict[str, Any]] = build_request,
        encode_tools: ToolEncoder = declare_tools,
    ) -> None:
        super().__init__(tools, observer, instructions=instructions)
        self.stream = stream
        self.pending_input: Callable[[], Awaitable[str | None]] | None = None
        """A Fusion Main's wait for its running work orders: the next notification, or None when none run."""
        self._prepare_request = prepare_request
        self._encode_tools = encode_tools
        self._retry_delays = tuple(RETRY_DELAYS if retry_delays is None else retry_delays)
        self._reconnect_interval = reconnect_interval
        self._reconnect_limit = reconnect_limit
        self._pause = pause or asyncio.sleep
        self._jitter = jitter or random.random
        self.model = model
        self.reasoning = reasoning
        self.shape = shape
        self.conversation = conversation
        self.max_steps = max_steps
        self._measured: tuple[int, int] | None = measured
        """``(len(history), tokens)`` as of the last response: its input and its answer, which is all of the history then.
        A turn starts with the figure the last turn ended with when the caller knows it is still true of this history."""
        self._floor = floor
        """Tokens the conversation was known to hold at some earlier time, by another model's count or before a restart: not
        exact for this request, but it cannot have shrunk since, so the estimate is never below it."""
        self._events = 0
        self._acknowledged = False
        self._answer = 0
        """Tokens of the items the last response added to the history."""
        self._continuations = 0
        self._max_continuations = max_continuations
        """How many calls in a row were exactly the one before (``reminder``)."""

    def answer_size(self) -> int:
        """The size of the last model answer before its tools ran."""

        return self._answer

    def _image_prefix_changed(self, first: int) -> None:
        """Invalidate measurements that include an evicted image."""

        if self._measured is not None and first < self._measured[0]:
            self._measured = None
        self._floor = 0

    @property
    def measured(self) -> tuple[int, int] | None:
        """``(items, tokens)`` of the last response, as the next turn may start from it."""
        return self._measured

    def estimate(self, history: Sequence[dict[str, Any]]) -> int:
        """Tokens of the next request: the last measure plus an estimate of what came after it (all estimated when there
        is no measure yet, instructions and tool declarations included)."""
        if self._measured is not None and self._measured[0] <= len(history):
            return self._measured[1] + estimate_items(history[self._measured[0] :])
        fixed = fixed_tokens(
            self.instructions,
            self.tools.declarations(),
            self.shape,
            encode_tools=self._encode_tools,
        )
        return max(estimate_items(history) + fixed, self._floor)

    async def _prepare(self, history: list[dict[str, Any]], overflow: bool = False) -> bool:
        replaced = await self.observer.prepare(history, self.estimate(history), overflow)
        if replaced:
            self.instructions = getattr(self.observer, "instructions", self.instructions)
            self._measured = None
            self._floor = 0
        return replaced

    async def run(self, history: list[dict[str, Any]], *, steps_used: int = 0) -> TurnEnd:
        """Run steps on ``history`` (which already ends with the user's message) until the turn is over. ``history`` is
        extended in place; the exception ``asyncio.CancelledError`` leaves it valid (see the module docstring). Before a
        request the observer may shorten ``history`` (``Observer.prepare``)."""
        incomplete = ""
        step = steps_used
        recovered_empty = False
        # A callable lets the app apply a saved change to an already running turn, without interrupting a request or tool.
        self.completed_steps = step
        while step < (self.max_steps() if callable(self.max_steps) else self.max_steps):
            step += 1
            self._deliver_steers(history)
            await self._prepare(history)
            if self.observer.finish_requested() == "token_limit":
                return TurnEnd("token_limit", steps=self.completed_steps)
            calls, incomplete = await self._step(history)
            self.completed_steps = step
            if not calls:
                if self.observer.finish_requested() == "token_limit":
                    return TurnEnd("token_limit", steps=step)
                if self.observer.has_steer():
                    continue
                if (
                    not incomplete
                    and self.pending_input is not None
                    and (notice := await self.pending_input()) is not None
                ):
                    # A tool result, not a new message: a message would close the model's turn,
                    # and DeepSeek then wants reasoning for every step it answered without one.
                    call_id = f"call_notice_{uuid.uuid4().hex[:16]}"
                    updates = [
                        {
                            "type": "function_call",
                            "call_id": call_id,
                            "name": NOTICE_TOOL,
                            "arguments": "{}",
                        },
                        {"type": "function_call_output", "call_id": call_id, "output": notice},
                    ]
                    history.extend(updates)
                    self.observer.history_grew(updates)
                    continue
                if not incomplete and not self._visible_text:
                    if recovered_empty:
                        return TurnEnd("incomplete", "empty_response", step)
                    recovered_empty = True
                    update = {
                        "type": "message",
                        "role": "developer",
                        "content": [
                            {
                                "type": "input_text",
                                "text": (
                                    "Your last response had no visible answer and no tool call. Give the user an answer now, or call "
                                    "a tool if work remains. Do not repeat completed actions."
                                ),
                            }
                        ],
                    }
                    history.append(update)
                    self.observer.history_grew([update])
                    continue
                return TurnEnd("incomplete" if incomplete else "done", incomplete, step)
            await self.run_calls(history, calls, incomplete=bool(incomplete))
            if incomplete:
                return TurnEnd("incomplete", incomplete, step)
            if reason := self.observer.finish_requested():
                return TurnEnd(reason, steps=step)
        return TurnEnd("step_limit", steps=step)

    # ------------------------------------------------------------------ a step

    def _deliver_steers(self, history: list[dict[str, Any]]) -> None:
        steers = self.observer.take_steer()
        if not steers:
            return
        items = [
            steer.item if steer.item is not None else user_message(steer.text, steer.images)
            for steer in steers
        ]
        history.extend(items)
        self.observer.history_grew(items)
        for steer in steers:
            self.observer.steer_given(steer)

    def _request(self, history: Sequence[dict[str, Any]]) -> dict[str, Any]:
        return self._prepare_request(
            model=self.model,
            instructions=self.instructions,
            items=history,
            tools=self.tools.declarations(),
            reasoning=self.reasoning,
            shape=self.shape,
            conversation=self.conversation,
        )

    async def _step(self, history: list[dict[str, Any]]) -> tuple[list[Call], str]:
        repeats = 0
        shortened = False
        while True:
            previous_size = len(history)
            try:
                return await self._read(history, self._request(history))
            except Exception as error:  # (a stop is a CancelledError and passes)
                defer_retry = getattr(self.observer, "defer_retry", None)
                if defer_retry is not None and defer_retry(error):
                    raise  # Fusion persists this wait outside the active execution budget.
                network = getattr(error, "provider_code", None) in (
                    "network",
                    "stream",
                    "stream_idle",
                    "timeout",
                )
                # A recovery instruction alone is not progress: another request would replay the input.
                if (
                    network
                    and len(history) > previous_size
                    and self._continuations < self._max_continuations
                ):
                    self._continuations += 1
                    self.observer.notice(
                        self.observer.present(
                            "retry.continue",
                            count=self._continuations,
                            limit=self._max_continuations,
                        )
                    )
                    update = {
                        "type": "message",
                        "role": "developer",
                        "content": [
                            {
                                "type": "input_text",
                                "text": (
                                    "WittyCode transport recovery: the previous response was interrupted. Continue from the preserved "
                                    "history and current state. Do not repeat completed actions. Check state before repeating any tool "
                                    "whose result is unknown; do not assume a partial answer completed the task."
                                ),
                            }
                        ],
                    }
                    history.append(update)
                    self.observer.history_grew([update])
                    await self._prepare(history)
                    continue
                if self._events:
                    raise  # output was preserved; never blindly resend the original request
                if is_overflow(error):
                    # Refused as too big before the answer began: the observer may be able to shorten the history; once, then it is the error.
                    log.warning(
                        "the request was refused as too big (%s); compacting and asking again",
                        error,
                    )
                    if shortened or not await self._prepare(history, overflow=True):
                        raise
                    shortened = True
                elif (
                    network
                    and (
                        self._acknowledged or error.sent != "no" or error.provider_code != "network"
                    )
                ) or getattr(error, "status", None) in (408, 504):
                    raise  # Only a known pre-send connection failure is safe to retry without a reply.
                else:
                    reconnect = getattr(error, "status", None) == 502
                    limit = self._reconnect_limit if reconnect else len(self._retry_delays)
                    if repeats >= limit or not is_transient(error):
                        raise
                    delay = (
                        self._reconnect_interval if reconnect else self._retry_pause(repeats, error)
                    )
                    repeats += 1
                    log.warning(
                        "the request failed (%s); asking again in %.1f s (%d of %d)",
                        error,
                        delay,
                        repeats,
                        limit,
                    )
                    self.observer.notice(
                        self.observer.present(
                            "retry.scheduled",
                            cause=self._why(error),
                            delay=f"{delay:.0f}",
                            count=repeats,
                            limit=limit,
                        )
                    )
                    await self._pause(delay)

    def _retry_pause(self, repeats: int, error: BaseException) -> float:
        base = self._retry_delays[repeats]
        asked = getattr(error, "retry_after", None)
        if isinstance(asked, (int, float)) and asked > 0:
            return min(max(float(asked), base), RETRY_LONGEST)
        return base * (1 + 0.25 * self._jitter())

    def _why(self, error: BaseException) -> str:
        status = getattr(error, "status", None)
        code = str(getattr(error, "provider_code", "") or "")
        if status == 429 or "rate" in code.lower() or "throttl" in code.lower():
            cause = self.observer.present("retry.rate")
        elif code in ("network", "stream"):
            return self.observer.present("retry.network" if code == "network" else "retry.stream")
        else:
            cause = self.observer.present("retry.service")
        return self.observer.present("retry.http", cause=cause, status=status) if status else cause

    async def _read(
        self, history: list[dict[str, Any]], request: dict[str, Any]
    ) -> tuple[list[Call], str]:
        self.observer.working("thinking")
        kept: list[dict[str, Any]] = []
        calls: list[Call] = []
        incomplete = ""
        context = 0
        self._events = 0
        self._acknowledged = False
        finished: Finished | None = None
        started = time.monotonic()
        texts: dict[str, str] = {}
        self._visible_text = False
        failed = True
        stream = self.stream(request)
        try:
            async for event in stream:
                if isinstance(
                    event,
                    (
                        Started,
                        Finished,
                        TextDelta,
                        TextDone,
                        ReasoningDelta,
                        ReasoningDone,
                        CallBegun,
                        CallDone,
                        ItemDone,
                    ),
                ):
                    report_acceptance()
                if isinstance(event, Started):
                    self._acknowledged = True
                elif not isinstance(event, Finished):
                    self._events += 1
                if isinstance(event, TextDelta):
                    texts[event.item_id] = texts.get(event.item_id, "") + event.text
                    self.observer.text_delta(event.item_id, event.text)
                elif isinstance(event, TextDone):
                    texts[event.item_id] = event.text
                    self.observer.text_done(event.item_id, event.text)
                elif isinstance(event, ReasoningDelta):
                    self.observer.thinking_delta(event.item_id, event.text)
                elif isinstance(event, ReasoningDone):
                    self.observer.thinking_done(event.item_id, event.text)
                elif isinstance(event, CallBegun):
                    self.observer.call_begun(event.item_id, event.call_id, event.name)
                elif isinstance(event, CallDone):
                    call = parse_call(event)
                    calls.append(call)
                    self.observer.call_ready(call)
                elif isinstance(event, ItemDone):
                    item = history_item(event.item)
                    if item is not None:
                        kept.append(item)
                elif isinstance(event, Finished):
                    finished = event
                    incomplete = event.incomplete
                    if event.usage is not None:
                        context = event.usage.context
                        self.observer.usage(event.usage)
                    break
            if finished is None:
                raise WittyHarnessError(
                    "harness.stream.interrupted", provider_code="stream", transient=False
                )
            self._visible_text = any(text.strip() for text in texts.values())
            failed = False
        finally:
            if failed:
                # A locally reconstructed partial message is not the protocol item a reasoning id was attached to.
                kept = replayable(kept)
                # Completed output is useful even if the response never finished. Preserve visible partial text, but
                # never execute an incomplete call. Completed calls receive an explicit unknown/interrupted result.
                for item_id, text in texts.items():
                    if text and not any(
                        item.get("type") == "message"
                        and (
                            item.get("id") == item_id
                            or "".join(str(p.get("text") or "") for p in item.get("content") or ())
                            == text
                        )
                        for item in kept
                    ):
                        kept.append(
                            {
                                "type": "message",
                                "role": "assistant",
                                "content": [{"type": "output_text", "text": text}],
                            }
                        )
                kept.extend(
                    call_output(str(item.get("call_id") or ""), INTERRUPTED)
                    for item in list(kept)
                    if item.get("type") == "function_call"
                )
            kept = replayable(kept)
            history.extend(kept)
            self._answer = estimate_items(kept)
            if context and not failed:
                self._measured = (len(history), context)
            if kept:
                self.observer.history_grew(kept)
            try:
                self.observer.request_done(request, finished, time.monotonic() - started, failed)
            finally:
                close = getattr(stream, "aclose", None)
                if close is not None:
                    with contextlib.suppress(Exception):
                        await close()
        return calls, incomplete
