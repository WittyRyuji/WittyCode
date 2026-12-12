# --------------------------------------------------------------------------
# Info      :   Authorize and settle ordered batches of model or native calls.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Await write checkpoints before execution; do not replay calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One ordered tool-call path shared by both execution bindings."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import re
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from core.prompt.estimate import estimate_text
from core.harness.compact import estimate_item, estimate_items, fixed_tokens
from core.prompt.history import prune_tool_images
from core.provider.inference import CallDone, call_output


log = logging.getLogger("desktop.harness")

OUTPUT_LIMIT = 60_000
"""A tool result longer than this is cut (head and tail kept) before the model sees it."""
MAX_PARALLEL_READS = 4
OUTPUT_FLOOR = 1_000
"""Tokens one tool result keeps however little room the next request has left (``Observer.tool_room``)."""
REPEAT_AFTER = 3
"""The call that is the same as the one before it this many times in a row gets a reminder with its result."""
REPEATED = (
    "\n\n[Reminder: you have now called {name} with exactly these arguments {count} times in a row. Repeating it will not give a "
    "different result. Change your approach (other arguments, another tool, a closer look at the error), or stop and tell the user "
    "what is blocking you.]"
)
INTERRUPTED = (
    "The user interrupted this turn before the tool ran or finished; its result is unknown."
)
DECLINED = "The user declined this action. Do not try again unless they ask; say what you could not do and why."

ALLOW, ASK, DENY = "allow", "ask", "deny"


@dataclass(slots=True)
class Call:
    """One tool call the model made."""

    item_id: str
    call_id: str
    name: str
    raw: str
    args: dict[str, Any] = field(default_factory=dict)
    problem: str = ""
    """Why the arguments are unusable (not JSON, not an object); the model is told and nothing runs."""


@dataclass(frozen=True, slots=True)
class Verdict:
    verdict: str
    reason: str = ""


@dataclass(slots=True)
class Outcome:
    output: str
    is_error: bool = False
    diffs: tuple[Any, ...] = ()
    cancelled: bool = False
    """The user said no (or the turn was stopped): shown as cancelled rather than failed."""
    reference: str = ""
    """Immutable full output, retained separately from the model preview."""
    images: list[dict[str, str]] = field(default_factory=list)
    write_receipt: tuple[str, str, str] | None = None


class ToolObserver(Protocol):
    """Only the events and decisions a tool batch needs from the surrounding turn."""

    def working(self, state: str | None) -> None: ...
    def tool_room(self, estimate: int, step: int) -> int | None: ...
    async def ask(self, call: Call, verdict: Verdict) -> str: ...
    def call_running(self, call: Call) -> Awaitable[None] | None: ...
    async def retain_output(self, call: Call, outcome: Outcome) -> None: ...
    def call_done(self, call: Call, outcome: Outcome) -> None: ...
    def history_grew(self, items: Sequence[dict[str, Any]]) -> None: ...
    def finish_requested(self) -> str: ...


class Tools(Protocol):
    def declarations(self) -> list[dict[str, Any]]:
        """``{name, description, parameters}`` of every tool the model may call."""

    def known(self, name: str) -> bool: ...

    def check(self, call: Call) -> Verdict:
        """May the call run now, must the user be asked, or is it refused outright."""

    def remember(self, call: Call) -> None:
        """The user allowed this kind of call for the rest of the conversation."""

    async def run(self, call: Call) -> Outcome: ...


def clip_output(text: str, limit: int = OUTPUT_LIMIT) -> str:
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head
    return f"{text[:head]}\n[... {len(text) - limit} characters omitted ...]\n{text[-tail:]}"


_SHARED = (
    "\n[... {omitted} characters omitted: the results of this step had to share what is left of the context window. Ask "
    "for a smaller part to see more ...]\n"
)


def clip_tokens(text: str, tokens: int) -> str:
    """``text`` cut in the middle (head and tail kept) to at most about ``tokens`` (``estimate_text``), saying why: the
    results of one step share the room the next request has (``Observer.tool_room``)."""
    if estimate_text(text) <= tokens:
        return text

    def kept(keep: int) -> str:
        head = keep * 2 // 3
        tail = text[len(text) - (keep - head) :] if keep > head else ""
        return text[:head] + _SHARED.format(omitted=len(text) - keep) + tail

    low, high = 0, len(text) - 1
    while (
        low < high
    ):  # (the most characters that fit: the head and the tail may be denser than the text on the whole)
        middle = (low + high + 1) // 2
        if estimate_text(kept(middle)) <= tokens:
            low = middle
        else:
            high = middle - 1
    return kept(low)


def clip_read_output(text: str, tokens: int) -> str:
    """A read page is a consecutive line range, never a head/tail splice with a misleading EOF footer."""
    if estimate_text(text) <= tokens:
        return text
    numbered = [
        (int(match[1]), line)
        for line in text.splitlines()
        if (match := re.match(r"^\s*(\d+)\t", line))
    ]
    if not numbered:
        return clip_tokens(text, tokens)
    kept: list[str] = []
    used = 0
    last = numbered[0][0] - 1
    for number, line in numbered:
        cost = estimate_text(line + "\n")
        if used + cost > max(tokens - 120, 0):
            break
        kept.append(line)
        used += cost
        last = number
    if not kept:
        return f"No file lines fit in this step's remaining context. Read a smaller part with offset={last + 1}, limit=1, or use grep; a very long single line may need a shell command."
    return (
        "\n".join(kept)
        + f"\n[Showing lines {numbered[0][0]}-{last} only: the results of this step had to share what is left of the context window. Later lines were not shown. Call read_file again with offset={last + 1} to continue.]"
    )


_OUTPUT_ITEM = estimate_item(call_output("", "")) - estimate_text("")
"""What a ``function_call_output`` costs besides its text."""


def parse_call(done: CallDone) -> Call:
    call = Call(done.item_id, done.call_id, done.name, done.arguments)
    text = done.arguments.strip() or "{}"
    try:
        parsed = json.loads(text)
    except ValueError as error:
        call.problem = f"The arguments are not valid JSON ({error}). Send a JSON object."
        return call
    if not isinstance(parsed, dict):
        call.problem = "The arguments must be a JSON object."
        return call
    call.args = parsed
    return call


class ToolDispatcher:
    """Apply one tool policy to own-loop calls and to delegated native callbacks."""

    def __init__(self, tools: Tools, observer: ToolObserver, *, instructions: str = "") -> None:
        """Bind the current turn's tool policy, history observer and instruction text."""

        self.tools = tools
        self.observer = observer
        self.instructions = instructions
        self._last_call = ""
        self._repeats = 0

    def estimate(self, history: Sequence[dict[str, Any]]) -> int:
        """Estimate native tool context without an own-loop model request."""

        return estimate_items(history) + fixed_tokens(self.instructions, self.tools.declarations())

    def answer_size(self) -> int:
        """Native callbacks do not have a measured own-loop answer prefix."""

        return 0

    def _image_prefix_changed(self, first: int) -> None:
        """Native callbacks have no model measurement to invalidate."""

    async def run_calls(
        self, history: list[dict[str, Any]], calls: list[Call], *, incomplete: bool = False
    ) -> None:
        """Settle ordered tool results before returning control to the same turn."""

        answered: set[str] = set()
        # (the results of one step share the room the next request has: one long result must not crowd out the others,
        # nor all of them together make a request that cannot be sent)
        room = self.observer.tool_room(self.estimate(history), self.answer_size())
        share, released = divmod(room, len(calls)) if room is not None else (0, 0)
        outcomes: dict[int, Outcome] = {}
        attempted: set[int] = set()
        notified: set[int] = set()
        tasks: list[asyncio.Task[Any]] = []
        safe = getattr(self.tools, "parallel_safe", lambda call: False)
        group = getattr(self.tools, "parallel_group", lambda call: "safe" if safe(call) else "")

        async def commit(index: int, call: Call, outcome: Outcome) -> None:
            nonlocal room, released
            attempted.add(index)
            await self.observer.retain_output(call, outcome)
            notified.add(index)
            self.observer.call_done(call, outcome)
            from core.session.record.output import hint

            reference_note = "\n" + hint(outcome.reference) if outcome.reference else ""
            _, reminder, _ = self.reminder(call, outcome)
            output = clip_output(outcome.output) + reminder
            if room is not None:
                extra = released // (len(calls) - index)
                released -= extra
                quota = min(room, share + extra)
                budget = max(OUTPUT_FLOOR, quota) - _OUTPUT_ITEM - estimate_text(reference_note)
                fits = estimate_text(output) <= budget
                clip = (
                    clip_read_output
                    if call.name == "read_file" and not outcome.is_error
                    else clip_tokens
                )
                output = clip(output, budget)
            item = call_output(call.call_id, output + reference_note)
            if outcome.images:
                item["wc_images"] = outcome.images
            if outcome.reference:
                item["wc_output_ref"] = outcome.reference
            if room is not None:
                used = estimate_item(item)
                room = max(0, room - used)
                if fits:
                    released += max(
                        0, quota - used
                    )  # Redistribute genuinely short results, not line-rounding slack.
            history.append(item)
            if outcome.images:
                first = prune_tool_images(history)
                if first is not None:
                    self._image_prefix_changed(first)
            answered.add(call.call_id)
            self.observer.history_grew([item])
            if not outcome.cancelled and (
                completed := getattr(self.observer, "tool_completed", None)
            ):
                if review := completed(call, outcome):
                    await review()

        async def execute(index: int) -> None:
            outcomes[index] = await self._execute(calls[index])

        try:
            index = 0
            while index < len(calls):
                if incomplete:
                    for position in range(index, len(calls)):
                        await commit(
                            position,
                            calls[position],
                            Outcome(
                                "Not run: the model response was incomplete.", True, cancelled=True
                            ),
                        )
                    break
                if reason := self.observer.finish_requested():
                    message = (
                        "Not run: Observer paused the expert."
                        if reason == "observer"
                        else "Not run: no confirmed token allowance remains."
                        if reason == "token_limit"
                        else f"Not run: this turn ended after the {reason} was submitted."
                    )
                    for position in range(index, len(calls)):
                        await commit(
                            position, calls[position], Outcome(message, True, cancelled=True)
                        )
                    break
                ending = getattr(self.tools, "finish_call", None)
                if len(calls) > 1 and ending is not None and (reason := ending(calls[index])):
                    # Accepting a bundled submission would drop the rest of the step; the other calls still ran.
                    await commit(
                        index,
                        calls[index],
                        Outcome(
                            f"Not submitted: the {reason} must be the only call of its step, not bundled with other calls. "
                            f"The other calls of this step will be processed normally; submit the {reason} alone once their results are in.",
                            True,
                        ),
                    )
                    index += 1
                    continue
                if getattr(self.tools, "strict_context", False):
                    check = getattr(self.observer, "before_tools", None)
                    if check is None or not await check():
                        for position in range(index, len(calls)):
                            await commit(
                                position,
                                calls[position],
                                Outcome(
                                    "Not run: session rules changed; review the updated context before retrying.",
                                    True,
                                    cancelled=True,
                                ),
                            )
                        break
                end = index + 1
                category = group(calls[index])
                if category:
                    while (
                        end < min(index + MAX_PARALLEL_READS, len(calls))
                        and group(calls[end]) == category
                    ):
                        end += 1
                tasks = [asyncio.create_task(execute(position)) for position in range(index, end)]
                await asyncio.gather(*tasks)
                for position in range(index, end):
                    await commit(position, calls[position], outcomes[position])
                    outcomes.pop(position)
                tasks = []
                index = end
        except BaseException:
            for task in tasks:
                # A cancelled gather has already signalled its children. Don't interrupt their durable stop cleanup.
                if not task.done() and not task.cancelling():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            # Keep completed concurrent reads, and pair every unfinished call without executing it again. A failed
            # commit must not be retried: retention may still be unavailable, and cleanup must pair the other calls too.
            for index, call in enumerate(calls):
                if call.call_id in answered:
                    continue
                outcome = outcomes.get(index)
                if outcome is not None and index not in attempted:
                    try:
                        await commit(index, call, outcome)
                    except (Exception, asyncio.CancelledError):
                        pass  # Preserve the original failure, then record a bounded fallback for this result.
                if call.call_id in answered:
                    continue
                if outcome is None:
                    item = call_output(call.call_id, INTERRUPTED)
                else:
                    if index not in notified:
                        with contextlib.suppress(Exception):
                            self.observer.call_done(call, outcome)
                    note = "The tool finished, but its result could not be committed normally. "
                    if not outcome.reference:
                        note += "A full retained artifact is not available; the preview may be incomplete. "
                    note += "Inspect the state before repeating any side effect.\n"
                    item = call_output(call.call_id, note + clip_output(outcome.output))
                    if outcome.reference:
                        from core.session.record.output import hint

                        item["output"] += "\n" + hint(outcome.reference)
                        item["wc_output_ref"] = outcome.reference
                history.append(item)
                answered.add(call.call_id)
                self.observer.history_grew([item])
            raise

    def reminder(self, call: Call, outcome: Outcome) -> tuple[int, str, int]:
        """Report repeated calls without denying a call that already ran."""

        key = f"{call.name}\0{json.dumps(call.args, sort_keys=True, default=str)}"
        if key == self._last_call:
            self._repeats += 1
        else:
            self._last_call, self._repeats = key, 1
        if self._repeats < REPEAT_AFTER or outcome.cancelled:
            return 0, "", self._repeats
        return 1, REPEATED.format(name=call.name, count=self._repeats), self._repeats

    async def _execute(self, call: Call) -> Outcome:
        if call.problem:
            return Outcome(call.problem, True)
        if not self.tools.known(call.name):
            refusal = getattr(self.tools, "identity_refusal", None)
            if refusal is not None and (reason := refusal(call.name)):
                return Outcome(f"Refused: {reason}", True)
            return Outcome(
                f"There is no tool named {call.name!r}. Use one of: {', '.join(d['name'] for d in self.tools.declarations())}.",
                True,
            )
        verdict = self.tools.check(call)
        if verdict.verdict == DENY:
            return Outcome(
                f"Refused: {verdict.reason}" if verdict.reason else "Refused.", True, cancelled=True
            )
        if verdict.verdict == ASK:
            self.observer.working("waiting_for_tool_confirmation")
            answer = await self.observer.ask(call, verdict)
            if answer == "deferred":
                return Outcome(
                    "Not executed. This exact action is waiting for a durable user decision. Continue other authorized work.",
                    True,
                )
            if answer not in ("proceed_once", "proceed_always"):
                return Outcome(DECLINED, True, cancelled=True)
            if answer == "proceed_always":
                self.tools.remember(call)
        self.observer.working("running_tool")
        checkpoint = self.observer.call_running(call)
        if inspect.isawaitable(checkpoint):
            await checkpoint
        try:
            return await self.tools.run(call)
        except asyncio.CancelledError:
            raise
        except (
            Exception
        ) as error:  # a tool's bug is the model's information, not the end of the conversation
            log.exception("tool %s failed", call.name)
            return Outcome(f"The tool failed unexpectedly: {type(error).__name__}: {error}", True)
