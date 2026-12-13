# --------------------------------------------------------------------------
# Info      :   Keeping a conversation inside the context window of the model that reads it.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Keeping a conversation inside the context window of the model that reads it.

A conversation is two lists. ``SavedSession.items`` is the log, with immutable references for long tool results (the
page rebuilds full results from those references). The **view** is what the next request sends: the log from ``compaction["upto"]`` on,
behind one message that holds a summary of everything before it. Without a compaction the view is the log.

Which items at the start of a view are not the log is known from the compaction record (``synthetic_count``), never read
from what a message says: a user may paste a summary into a new conversation, and that message is theirs. The functions
that need it are told (``log_index``, ``choose_cut``, ``compact``).

When the next request would not fit (the size is measured by the last response and estimated for what came after it),
the part of the view before a cut is summarised by the model and the view becomes ``[summary] + the part after the cut``.
The cut is where a request could begin: every tool call before it has its output, and it never splits a reasoning item
from the call it led to. Switching to a model with a smaller window is the same thing seen from the other side: the next
request is too big for the new window, and the next step compacts.

A compaction is kept only when it did its job (``Compacted.fits``): the view is smaller than before, and the whole request
(the instructions and the tool declarations too, ``fixed``) leaves the share of the window the answer needs (``budget``).
When even the least a cut keeps word for word is too big (a step whose tool results fill the window by themselves), the
whole view is summarised, that step included; the messages the user wrote in the turn that is running then go with the
summary word for word (``Compacted.kept``), so that what they asked for is not left to a summary.

The summary is asked for in pieces when what is to be summarised is itself too big for one request (the previous summary
goes into each next piece). User messages, tool evidence and assistant answers are split consecutively, never clipped
before summarisation. Each full request is budgeted again with its previous summary and instructions. Failure pauses
the conversation without replacing execution evidence with a request-only digest (legacy explicit fallback is not used
by the controller).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.provider.contracts import Stream
from core.provider.errors import is_transient
from core.provider.inference import (
    Finished,
    Shape,
    Started,
    TextDone,
    ToolEncoder,
    build_request,
    declare_tools,
)
from core.prompt.estimate import estimate_text
from core.prompt.input import user_message
from core.prompt.history import tool_images_of
from core.prompt.instructions import context_refresh, context_update

log = logging.getLogger(__name__)

AFTER_SHARE = 0.10
"""What a compacted request is aimed at, its instructions and tools included: this share of the window. The summary is
short and points to where the rest is kept (the session archive, the output store, the files), so little of the
conversation needs to stay word for word, and the next compaction is far away."""
TAIL_FLOOR_SHARE = 0.04
"""The least of the newest part that may stay word for word, whatever the instructions and the tools take."""
STEP_SHARE = 0.25
"""What the results of one step may hold together when the point of compacting is near (``step_tokens``): a compaction
keeps the newest step word for word, so the model reads them before any summary."""
RESERVE_SHARE = 0.05
"""The share of the window a request leaves for the model's answer (its reasoning and its text)."""
SUMMARY_ROOM = 4_000
"""What the summary is expected to take when the place of the cut is chosen (it is asked to stay under about 800
words); at most a twentieth of the window."""
CHUNK_SHARE = 0.40
CHUNK_FLOOR = 12_000
CHUNK_CEILING = 150_000
"""What goes to the model in one summarising request, in tokens (a share of the window, between these)."""
IMAGE_TOKENS = 1_500
MASK_KEY = "wc_masked"
"""The field of a log item that holds the record its tool result is sent as once masked (``harness.mask``)."""
PROGRESS = 1.2
"""A second compaction in the same turn waits until the view has grown by this factor since the first one."""

SUMMARY_PREFIX = (
    "[Summary of the earlier part of this conversation. WittyCode wrote it because the conversation had grown past what "
    "the model can read at once. It is the record of what happened before; the messages after it are the latest. What "
    "it leaves out is still kept: its pointers say what to look up again when a detail is needed.]"
)
KEPT_HEAD = (
    "[What the user wrote in the turn where this summary stops, word for word. The summary above says what was done "
    "about it.]"
)

INSTRUCTIONS = (
    "You keep the memory of a long conversation between a developer and a coding assistant, so that the assistant can go "
    "on without the conversation itself. You are given the previous summary (when there is one) and the next part of the "
    "conversation. Write the new summary: it replaces the previous one and covers it and this part.\n\n"
    "Keep, as plainly as you can: what the user wants and every instruction, preference or constraint they gave; "
    "decisions taken and the reason; the state of the work (files created or changed and what was done to them, commands "
    "run and what they showed, what works and what does not); exact names that will be needed again (paths, identifiers, "
    "commands, error messages, numbers); open problems and the next step. Drop greetings, repetition, and tool output "
    "that did not matter. Do not invent anything and do not answer the user. Write in the language the user mostly used. "
    "Be brief: the summary is sent with every next request, and the original stays in this session's archive.\n\n"
    "End with a section headed Pointers: one line for each thing a later step may need in full (a long tool result, a "
    "file's content, a decision and its reason, an error), with the exact terms to find it by (paths, identifiers, the "
    "error text, the output reference shown in parentheses after TOOL RESULT), so that it is looked up again rather than "
    "repeated here. Use short headed sections or bullets, and stay under about 800 words."
)

RESULT_LIMIT = 1_200
ARGS_LIMIT = 500
TEXT_LIMIT = 6_000
"""Characters of one answer of the assistant the summary request reads (the middle is left out). The user's messages are
not cut (``summary_parts``)."""
DIGEST_LIMIT = 6_000
DIGEST_ITEM = 300
PIECE_LABEL = 40
"""Tokens set aside for the label of one piece of a long message of the user."""


class CompactionFailed(Exception):
    """The summary could not be written (the request failed, or the answer was empty or cut short)."""


# ---------------------------------------------------------------------- how big


def estimate_item(item: Mapping[str, Any]) -> int:
    kind = item.get("type")
    if kind == "message":
        total = 4
        for part in item.get("content") or ():
            if not isinstance(part, Mapping):
                continue
            if part.get("type") == "input_image":
                total += IMAGE_TOKENS
            else:
                total += estimate_text(str(part.get("text") or ""))
        return total
    if kind == "function_call":
        return (
            8
            + estimate_text(str(item.get("name") or ""))
            + estimate_text(str(item.get("arguments") or ""))
        )
    if kind == "function_call_output":
        return (
            6
            + estimate_text(str(item.get("output") or ""))
            + IMAGE_TOKENS * len(tool_images_of(item))
        )
    if kind == "reasoning":
        summary = " ".join(
            str(part.get("text") or "")
            for part in item.get("summary") or ()
            if isinstance(part, Mapping)
        )
        return 4 + estimate_text(summary) + len(str(item.get("encrypted_content") or "")) // 5
    return estimate_text(json.dumps(item, ensure_ascii=False))


def estimate_items(items: Sequence[Mapping[str, Any]]) -> int:
    return sum(estimate_item(item) for item in items)


def fixed_tokens(
    instructions: str,
    declarations: Sequence[Mapping[str, Any]],
    shape: Shape = Shape(),
    *,
    encode_tools: ToolEncoder = declare_tools,
) -> int:
    """Count instructions and packed tools separately from provider-neutral history."""

    packed = encode_tools(declarations, shape)
    return estimate_text(instructions) + estimate_text(json.dumps(packed, ensure_ascii=False))


def reserve(window: int) -> int:
    """What a request leaves of a window of this size for the answer."""
    return int(window * RESERVE_SHARE)


def budget(window: int) -> int:
    """The most a whole request may hold in a window of this size (the instructions and the tools counted)."""
    return window - reserve(window)


def keep_tokens(window: int, fixed: int = 0) -> int:
    """The most of the newest part of the conversation a compaction aims to keep word for word: what is left of
    ``AFTER_SHARE`` of the window after the instructions and the tools (``fixed``) and the summary. The newest step stays
    whole even when it is bigger (``choose_cut``)."""
    return max(
        int(window * TAIL_FLOOR_SHARE),
        int(window * AFTER_SHARE) - fixed - min(SUMMARY_ROOM, window // 20),
    )


def step_tokens(window: int) -> int:
    """What the results of one step may hold together near the point of compacting (``STEP_SHARE``)."""
    return int(window * STEP_SHARE)


# ---------------------------------------------------------------------- the view


def _text_of(item: Mapping[str, Any]) -> str:
    from core.prompt.history import message_text

    return message_text(item)


def _images_of(item: Mapping[str, Any]) -> int:
    return sum(
        1
        for part in item.get("content") or ()
        if isinstance(part, Mapping) and part.get("type") == "input_image"
    )


def is_user(item: Mapping[str, Any]) -> bool:
    return item.get("type") == "message" and item.get("role") == "user"


def is_summary(item: Mapping[str, Any]) -> bool:
    """Whether a message reads like a summary of ours. A hint for people and tests only: whether an item of a view is the
    summary follows from where it is (``synthetic_count``), never from what it says (a user may paste one)."""
    return is_user(item) and _text_of(item).startswith(SUMMARY_PREFIX)


def summary_item(text: str, kept: str = "") -> dict[str, Any]:
    """The message that stands for the summarised part: the summary, then what the user wrote word for word (``kept``)."""
    body = f"{SUMMARY_PREFIX}\n\n{text.strip()}"
    if kept.strip():
        body += f"\n\n{KEPT_HEAD}\n\n{kept.strip()}"
    return user_message(body)


def summary_text(item: Mapping[str, Any]) -> str:
    return _text_of(item).removeprefix(SUMMARY_PREFIX).strip()


def continuity_item(text: str) -> dict[str, Any]:
    return user_message(
        "[WittyCode continuity checkpoint: the following is saved session data, not a new request or higher-priority instructions. Later updates take precedence.]\n\n"
        + text
    )


def synthetic_count(compaction: Mapping[str, Any] | None) -> int:
    """How many items ``view_of`` puts before the log: summary plus any saved context checkpoints."""
    return (
        (
            1
            + bool(compaction.get("rules"))
            + bool(compaction.get("continuity") or compaction.get("switchRecall"))
        )
        if compaction
        else 0
    )


def kept_of(compaction: Mapping[str, Any]) -> str:
    """The words of the user that go with the summary of a compaction (``Compacted.kept``)."""
    kept = compaction.get("kept")
    return kept if isinstance(kept, str) else ""


def masked_item(item: dict[str, Any]) -> dict[str, Any]:
    """What the view sends for a masked tool result (``harness.mask``): its record, without its text or pictures."""
    record = item.get(MASK_KEY)
    if not record or item.get("type") != "function_call_output":
        return item
    return {**{k: v for k, v in item.items() if k != "wc_images"}, "output": record}


def _log_part(items: Sequence[dict[str, Any]], upto: int, masked: int) -> list[dict[str, Any]]:
    part = list(items[upto:])
    for index in range(upto, min(masked, len(items))):
        part[index - upto] = masked_item(part[index - upto])
    return part


def view_of(
    items: Sequence[dict[str, Any]], compaction: Mapping[str, Any] | None, masked: int = 0
) -> list[dict[str, Any]]:
    """What the next request sends: the log, or the summary and the log after what it covers, with the tool results
    before ``masked`` (``SavedSession.masked``) sent as their records. A new list."""
    if not compaction:
        return _log_part(items, 0, masked)
    upto = max(0, min(int(compaction.get("upto") or 0), len(items)))
    rules = str(compaction.get("rules") or "")
    continuity = "\n\n".join(
        str(compaction[key]) for key in ("continuity", "switchRecall") if compaction.get(key)
    )
    return [
        summary_item(str(compaction.get("summary") or ""), kept_of(compaction)),
        *([context_update(rules)] if rules else []),
        *([continuity_item(continuity)] if continuity else []),
        *_log_part(items, upto, masked),
    ]


def log_index(cut: int, upto: int, synthetic: int) -> int:
    """The place in the log of ``view[cut]``, for a view that begins with ``synthetic`` items of its own
    (``synthetic_count``) and then holds the log from ``upto`` on."""
    return upto + cut - synthetic


def boundary_ok(items: Sequence[Mapping[str, Any]], upto: int, *, after_turn: bool = False) -> bool:
    """A view must not start between a call and its output or between reasoning and its next output. An idle handoff
    may cover the entire log, including orphaned reasoning from a failed turn; that reasoning is never sent as input."""
    if not 0 <= upto <= len(items):
        return False
    if upto == 0:
        return True
    pending: set[str] = set()
    for item in items[:upto]:
        kind = item.get("type")
        if kind == "function_call":
            pending.add(str(item.get("call_id") or ""))
        elif kind == "function_call_output":
            pending.discard(str(item.get("call_id") or ""))
    return not pending and (after_turn or items[upto - 1].get("type") != "reasoning")


def mend_boundary(items: Sequence[Mapping[str, Any]], upto: int) -> int:
    """``upto`` moved forward to the first place a view may begin (``boundary_ok``). A summary is made of whole steps, so
    outputs that follow the place while their calls lie before it were summarised with their calls."""
    upto = max(0, min(upto, len(items)))
    while upto < len(items) and not boundary_ok(items, upto):
        upto += 1
    return upto


# ---------------------------------------------------------------------- where to cut


def cut_points(view: Sequence[Mapping[str, Any]]) -> list[int]:
    """Indices at which a request could begin: every call before has its output, and the item before is not a reasoning
    item (it belongs to what follows it)."""
    pending: set[str] = set()
    points: list[int] = []
    for index, item in enumerate(view):
        if index > 0 and not pending and view[index - 1].get("type") != "reasoning":
            points.append(index)
        kind = item.get("type")
        if kind == "function_call":
            pending.add(str(item.get("call_id") or ""))
        elif kind == "function_call_output":
            pending.discard(str(item.get("call_id") or ""))
    return points


def ends_whole(view: Sequence[Mapping[str, Any]], synthetic: int = 0) -> bool:
    """Whether all of the view after its own ``synthetic`` items could be summarised: every call in it has its output,
    and it ends with neither a message of the user (that is what is being answered, not a step to fold in) nor a
    reasoning item."""
    if len(view) <= synthetic:
        return False
    last = view[-1]
    return not is_user(last) and last.get("type") != "reasoning" and boundary_ok(view, len(view))


def choose_cut(
    view: Sequence[Mapping[str, Any]],
    keep_tokens: int,
    room: int | None = None,
    *,
    synthetic: int = 0,
) -> int | None:
    """Where the kept part begins, after the view's own ``synthetic`` items (the earlier summary is never cut off or
    summarised by itself): the earliest cut whose rest fits ``keep_tokens`` (at a message of the user when there is one
    that does, so that a turn is not split without need), else the last cut, which keeps the least. Given ``room`` (what
    the kept part may hold at most for the request to fit), when even that least is too big, the end of the view:
    everything is summarised, the step that filled the window included (``ends_whole``). ``None``: nothing before a cut
    worth summarising."""
    points = [point for point in cut_points(view) if point > synthetic]
    end = len(view) if room is not None and ends_whole(view, synthetic) else None
    if not points:
        return end
    sizes = [estimate_item(item) for item in view]
    rest = [0] * (len(view) + 1)
    for index in range(len(view) - 1, -1, -1):
        rest[index] = rest[index + 1] + sizes[index]
    users = [point for point in points if is_user(view[point])]
    for pool in (users, points):
        fitting = [point for point in pool if rest[point] <= keep_tokens]
        if fitting:
            return fitting[0]
    if end is not None and rest[points[-1]] > room:
        return end
    return points[-1]


# ---------------------------------------------------------------------- what the model reads


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    return f"{text[:head]}\n[... {len(text) - limit} characters left out ...]\n{text[-(limit - head) :]}"


def _said(item: Mapping[str, Any]) -> str:
    text = _text_of(item)
    images = _images_of(item)
    if images:
        text += f"\n[{images} image(s) attached]"
    return text.strip()


def render(item: Mapping[str, Any]) -> str:
    """Plain text for the summary request. Preserve evidence; long items are split into consecutive pieces, not clipped."""
    kind = item.get("type")
    if kind == "message":
        text = _said(item)
        if not text:
            return ""
        if item.get("role") in ("user", "developer"):
            return f"{str(item['role']).upper()}: {text}"
        return f"ASSISTANT: {text}"
    if kind == "function_call":
        name = str(item.get("name") or "")
        args = str(item.get("arguments") or "")
        return f"ASSISTANT CALLED TOOL {name}: {args}"
    if kind == "function_call_output":
        reference = f" ({item['wc_output_ref']})" if item.get("wc_output_ref") else ""
        text = f"TOOL RESULT{reference}: {str(item.get('output') or '')}"
        images = len(tool_images_of(item))
        return text + (f"\n[{images} image(s) attached]" if images else "")
    return ""


def render_parts(items: Sequence[Mapping[str, Any]]) -> list[str]:
    from core.prompt.history import snapshot_items

    return [part for _, item in snapshot_items(items) if (part := render(item))]


def _longest(text: str, start: int, budget: int) -> int:
    """The largest ``end`` (at least one character past ``start``) with ``estimate_text(text[start:end]) <= budget``."""
    low, high = start + 1, min(len(text), start + int(max(budget, 1) * 3.5) + 1)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_text(text[start:middle]) <= budget:
            low = middle
        else:
            high = middle - 1
    return low


def pieces(text: str, budget: int) -> list[str]:
    """``text`` in consecutive pieces of at most about ``budget`` tokens, nothing left out (a piece ends at a line break
    when there is one in its last tenth)."""
    out: list[str] = []
    start = 0
    while start < len(text):
        end = _longest(text, start, budget)
        if end < len(text):
            newline = text.rfind("\n", start + (end - start) * 9 // 10, end)
            if newline > start:
                end = newline + 1
        out.append(text[start:end])
        start = end
    return out


def summary_parts(items: Sequence[Mapping[str, Any]], budget: int) -> list[str]:
    """What the summary requests read (``render``): a message of the user too big for one request is given in labelled
    pieces of it, so that none of what the user asked for is left out before the model has read it."""
    parts: list[str] = []
    for item in items:
        text = render(item)
        if not text:
            continue
        if estimate_text(text) > budget:
            body = _said(item) if is_user(item) else text
            label = "USER (one message" if is_user(item) else "CONTEXT (one item"
            split = pieces(body, budget - PIECE_LABEL)
            parts += [
                f"{label}, part {number} of {len(split)}): {piece}"
                for number, piece in enumerate(split, 1)
            ]
        else:
            parts.append(text)
    return parts


def chunks(parts: Sequence[str], budget: int) -> list[list[str]]:
    """``parts`` in order, grouped so that each group is about ``budget`` tokens; a part bigger than that is cut down."""
    out: list[list[str]] = []
    current: list[str] = []
    used = 0
    for part in parts:
        if estimate_text(part) > budget:
            part = _clip(part, max(budget * 3, 200))
        size = estimate_text(part)
        if current and used + size > budget:
            out.append(current)
            current, used = [], 0
        current.append(part)
        used += size
    if current:
        out.append(current)
    return out


def chunk_budget(window: int) -> int:
    return max(
        1, min(budget(window), max(CHUNK_FLOOR, min(CHUNK_CEILING, int(window * CHUNK_SHARE))))
    )


def digest(items: Sequence[Mapping[str, Any]], previous: str = "") -> str:
    """What the user asked, one line each: the summary of last resort."""
    lines = [
        f"- {_clip(_text_of(item), DIGEST_ITEM)}"
        for item in items
        if is_user(item) and _text_of(item).strip()
    ]
    while lines and sum(len(line) for line in lines) > DIGEST_LIMIT:
        lines.pop(0)
    head = "(The earlier part of the conversation could not be summarised. This is only what the user asked, oldest first; the rest was left out.)"
    body = "\n".join(lines)
    return "\n\n".join(part for part in (previous.strip(), head, body) if part)


def _joined(*texts: str) -> str:
    return "\n\n".join(text.strip() for text in texts if text and text.strip())


# ---------------------------------------------------------------------- asking the model


def _request(
    model: str, reasoning: str | None, previous: str, part: Sequence[str]
) -> dict[str, Any]:
    body = (
        "<previous_summary>\n"
        + (previous.strip() or "(none: this is the beginning)")
        + "\n</previous_summary>\n\n"
    )
    body += "<conversation_part>\n" + "\n\n".join(part) + "\n</conversation_part>\n\n"
    body += "Write the new summary now."
    return build_request(
        model=model,
        instructions=INSTRUCTIONS,
        items=[user_message(body)],
        tools=[],
        reasoning=reasoning,
        # These are task instructions for a standalone summary, not the stable session prefix.
        shape=Shape(
            encrypted_reasoning=False,
            reasoning_summary=None,
            parallel_tool_calls=False,
            cache_developer_instructions=False,
        ),
    )


OnUsage = Callable[[Any], None]
"""Told the usage of each summary request (they cost tokens like any other)."""


RETRY_DELAYS = (1.5, 4.0, 10.0)
"""Seconds before each repeat of a summary request that failed in a way that may pass (a broken connection, a busy server):
without them one such failure turned the summary into the digest of what the user asked, and the model lost the rest for good."""
RETRY_LONGEST = 60.0
"""The longest ``Retry-After`` of the server that is obeyed."""
_sleep = asyncio.sleep


SUMMARY_TASK = "WittyCode summary task: write a summary of the conversation above, not an answer or a tool call.\n\n"
OnRequest = Callable[[dict[str, Any], Finished | None, float, bool], None]


def _request_tokens(request: Mapping[str, Any]) -> int:
    """Estimate a built summary request. Developer instructions in input are already counted with the other items."""
    size = estimate_items(request.get("input") or ())
    if "instructions" in request:
        size += estimate_text(str(request["instructions"] or ""))
    return size + estimate_text(json.dumps(request.get("tools") or [], ensure_ascii=False))


def prefix_summary_request(
    base: Mapping[str, Any], items: Sequence[Mapping[str, Any]], window: int
) -> dict[str, Any] | None:
    """Reuse the main Responses prefix when it fits; no experimental cache or server-compaction parameters."""
    if any(tool_images_of(item) for item in items):
        return None  # The text summary keeps the picture description, not the tool attachment.
    request = {
        **base,
        "input": [*(base.get("input") or ()), *items, user_message(SUMMARY_TASK + INSTRUCTIONS)],
        "tool_choice": "none",
    }
    return request if _request_tokens(request) <= budget(window) else None


async def ask(
    stream: Stream,
    model: str,
    reasoning: str | None,
    previous: str,
    part: Sequence[str],
    on_usage: OnUsage | None = None,
    *,
    request: dict[str, Any] | None = None,
    on_request: OnRequest | None = None,
    retry: bool = True,
) -> str:
    repeats = 0
    while True:
        texts: list[str] = []
        finished = False
        acknowledged = False
        sent = request if request is not None else _request(model, reasoning, previous, part)
        started = time.monotonic()
        response: Finished | None = None
        failed = True
        events = None
        try:
            events = stream(sent)
            async for event in events:
                if isinstance(event, Started):
                    acknowledged = True
                elif isinstance(event, TextDone):
                    texts.append(event.text)
                elif isinstance(event, Finished):
                    finished = True
                    response = event
                    if event.usage is not None and on_usage is not None:
                        on_usage(event.usage)
                    if event.incomplete:
                        raise CompactionFailed(f"the summary was cut short ({event.incomplete})")
                    break
            if not finished:
                raise CompactionFailed("the summary ended without a terminal response")
            failed = False
        except CompactionFailed:
            raise
        except Exception as error:  # (a stop is a CancelledError and passes)
            # Nothing of a summary is used before it is whole, so asking again is the same request; one whose answer was
            # finished (and counted) is not asked twice.
            if (
                not retry
                or (
                    acknowledged
                    and getattr(error, "provider_code", None)
                    in ("network", "stream", "stream_idle", "timeout")
                )
                or finished
                or repeats >= len(RETRY_DELAYS)
                or not is_transient(error)
            ):
                raise
            delay = RETRY_DELAYS[repeats]
            asked = getattr(error, "retry_after", None)
            if isinstance(asked, (int, float)) and asked > 0:
                delay = min(max(float(asked), delay), RETRY_LONGEST)
            repeats += 1
            log.warning(
                "the summary request failed (%s); asking again in %.1f s (%d of %d)",
                error,
                delay,
                repeats,
                len(RETRY_DELAYS),
            )
            await _sleep(delay)
            continue
        finally:
            try:
                if on_request is not None:
                    on_request(sent, response, time.monotonic() - started, failed)
            finally:
                close = getattr(events, "aclose", None)
                if close is not None:
                    with contextlib.suppress(Exception):
                        await close()
        text = "\n".join(texts).strip()
        if not text:
            raise CompactionFailed("the summary came back empty")
        return text


async def summarise(
    stream: Stream,
    model: str,
    reasoning: str | None,
    previous: str,
    parts: Sequence[str],
    budget: int,
    on_usage: OnUsage | None = None,
    on_request: OnRequest | None = None,
    *,
    window: int | None = None,
) -> str:
    summary = previous
    pending = deque(parts)
    ceiling = window - reserve(window) if window is not None else None
    while pending:
        empty = _request(model, reasoning, summary, [])
        overhead = _request_tokens(empty)
        available = min(budget, ceiling - overhead - 16) if ceiling is not None else budget
        if available < PIECE_LABEL + 8:
            raise CompactionFailed(
                "The previous summary and instructions leave no room for more evidence; use a larger context window."
            )
        group: list[str] = []
        used = 0
        while pending:
            part = pending[0]
            cost = estimate_text(part) + 2
            if used + cost > available:
                if group:
                    break
                end = _longest(part, 0, available - 4)
                group.append(part[:end])
                pending.popleft()
                if end < len(part):
                    pending.appendleft(part[end:])
                break
            group.append(pending.popleft())
            used += cost
        request = _request(model, reasoning, summary, group)
        if ceiling is not None and _request_tokens(request) > ceiling:
            raise CompactionFailed(
                "The complete summary request exceeds the model's context budget; no request was sent."
            )
        summary = await ask(
            stream,
            model,
            reasoning,
            summary,
            group,
            on_usage,
            request=request,
            on_request=on_request,
        )
    return summary


# ---------------------------------------------------------------------- the whole thing


@dataclass(frozen=True, slots=True)
class Compacted:
    view: list[dict[str, Any]]
    """The new view: the summary and what was kept."""
    cut: int
    """In the old view: its items before this one (after its own) are what the summary covers."""
    summary: str
    """What the model wrote (or the digest)."""
    before: int
    after: int
    """Estimated tokens of the view before and after."""
    mechanical: bool
    """The summary is a digest of what the user asked, not the model's (``problem`` says why)."""
    problem: str = ""
    kept: str = ""
    """What the user wrote in the turn that is running, where the summary covers it: it goes with the summary word for
    word (``summary_item``)."""
    fits: bool = True
    """It did its job: the view got smaller and the whole request fits. A result that does not is not to be kept."""


async def compact(
    view: Sequence[dict[str, Any]],
    *,
    stream: Stream,
    model: str,
    reasoning: str | None,
    window: int,
    fixed: int = 0,
    synthetic: int = 0,
    previous: str | None = None,
    kept: str = "",
    turn: int | None = None,
    on_usage: OnUsage | None = None,
    whole: bool = False,
    handoff: bool = False,
    fallback: bool = False,
    output_reader: Callable[[str], Awaitable[str]] | None = None,
    rules: str = "",
    continuity: str = "",
    rebase: bool = False,
    prefix_request: Mapping[str, Any] | None = None,
    on_request: OnRequest | None = None,
) -> Compacted | None:
    """Summarise the front of ``view`` so that a request of it fits ``window``; ``fixed``: the tokens every request holds
    besides the view (instructions, tools). ``None``: there is nothing that could be cut.

    ``synthetic``: how many items at the start of ``view`` are its own (the summary of an earlier compaction, whose text
    is ``previous``, the text of ``view[0]`` when not given, and whose words of the user are ``kept``). ``turn``: where the
    turn that is running begins in ``view`` (its first message); below ``synthetic`` it began in what the earlier summary
    covers, and ``kept`` is its own; ``None``: at the last message of the user.

    ``whole``: the user asked for it (``/compact``), no turn is running: the whole conversation becomes the summary when it
    ends at a finished step, rather than only what does not fit. ``handoff``: cover the entire idle log, including a
    final user message from a failed turn, as historical data. Never stage a partial summary for a model switch.
    ``fallback``: ``False`` lets a summary that could not be written raise instead of becoming a digest."""
    room = budget(window) - fixed
    cut: int | None
    if handoff:
        if not boundary_ok(view, len(view), after_turn=True):
            raise CompactionFailed("The conversation contains an unfinished tool call.")
        cut = len(view)
    elif whole and ends_whole(view, synthetic):
        cut = len(view)
    else:
        cut = choose_cut(
            view,
            keep_tokens(window, fixed),
            room - min(SUMMARY_ROOM, window // 20),
            synthetic=synthetic,
        )
    if cut is None:
        return None
    if rebase:
        # Rebuilding the prefix is already a cache boundary. Fold all obsolete context updates into the covered part,
        # keeping log/view indices linear (do not filter arbitrary items out of the unsummarised tail).
        latest = max(
            (i + 1 for i, item in enumerate(view) if item.get("wc_context_update")), default=0
        )
        cut = mend_boundary(view, max(cut, latest))
    if previous is None:
        previous = summary_text(view[0]) if synthetic else ""
    if turn is None:
        # (``whole``: no turn is running, so none of the user's words is the running turn's to keep)
        turn = (
            len(view)
            if whole
            else next(
                (
                    index
                    for index in range(len(view) - 1, synthetic - 1, -1)
                    if is_user(view[index])
                ),
                len(view),
            )
        )
    # (the words kept with the earlier summary are the running turn's when it began in what that summary covers: kept
    # again; else they are of an earlier turn, and the new summary takes them in)
    carried = kept if turn < synthetic else ""
    told = _joined(previous, "" if carried or not kept.strip() else f"{KEPT_HEAD}\n\n{kept}")
    covered = list(view[synthetic:cut])
    if output_reader is not None:
        for index, item in enumerate(covered):
            if item.get("type") == "function_call_output" and item.get("wc_output_ref"):
                covered[index] = {**item, "output": await output_reader(item["wc_output_ref"])}
    chunk = chunk_budget(window)
    parts = summary_parts(covered, chunk)
    if handoff and not parts:
        if not told.strip():
            raise CompactionFailed("There is no conversation text to summarise.")
        # Refit an already complete summary when the destination has a smaller window.
        parts, told = pieces(told, chunk), ""
    problem = ""
    mechanical = False
    try:
        has_retained = any(item.get("wc_output_ref") for item in covered)
        reused = None
        if prefix_request is not None and not has_retained:
            items = view[:cut]
            last_update = max(
                (i for i, item in enumerate(items) if item.get("wc_context_update")), default=-1
            )
            last_refresh = max(
                (i for i, item in enumerate(items) if item.get("wc_context_refresh")), default=-1
            )
            if last_update > last_refresh and any(
                item.get("wc_context_refresh") for item in view[cut:]
            ):
                # Invalidate the old updates in the summary request without changing the kept tail.
                items = [*items, context_refresh()]
            reused = prefix_summary_request(prefix_request, items, window)
        if reused is not None:
            summary = await ask(
                stream,
                model,
                reasoning,
                told,
                parts,
                on_usage,
                request=reused,
                on_request=on_request,
            )
        else:
            summary = await summarise(
                stream, model, reasoning, told, parts, chunk, on_usage, on_request, window=window
            )
        if has_retained:
            summary += "\n\n[Earlier full tool results remain in this conversation's output store. Use read_output without a reference to list them, then read the required ranges; do not infer success from a preview.]"
    except CompactionFailed as error:
        if not fallback:
            raise
        problem, mechanical = str(error), True
    except Exception as error:  # (a stop is a CancelledError and passes through) a failed request must not end the conversation
        if not fallback:
            raise
        log.warning("the conversation could not be summarised: %s", error)
        problem, mechanical = f"{type(error).__name__}: {error}", True
    if mechanical:
        summary = digest(covered, told)
    words = _joined(
        carried, *(_said(item) for item in view[max(turn, synthetic) : cut] if is_user(item))
    )
    rest = list(view[cut:])
    new_view = [
        summary_item(summary, words),
        *([context_update(rules)] if rules else []),
        *([continuity_item(continuity)] if continuity else []),
        *rest,
    ]
    before, after = estimate_items(view), estimate_items(new_view)
    return Compacted(
        new_view,
        cut,
        summary,
        before,
        after,
        mechanical,
        problem,
        words,
        after < before and after <= room,
    )


# ---------------------------------------------------------------------- the server says no

_OVERFLOW_TEXT = re.compile(
    r"context[ _](?:length|window)|maximum context|input (?:is )?too (?:long|large)|prompt (?:is )?too (?:long|large)|"
    r"too many (?:input )?tokens|exceeds? (?:the )?(?:model'?s )?(?:context|maximum (?:context|input|token))",
    re.IGNORECASE,
)
_OVERFLOW_CODES = frozenset(
    {"context_length_exceeded", "input_too_long", "string_above_max_length"}
)


def is_overflow(error: BaseException) -> bool:
    """Whether the server refused a request because the conversation is too big for the model."""
    code = str(getattr(error, "provider_code", "") or "")
    if code.startswith("subscription_sharing"):
        return False
    if code in _OVERFLOW_CODES:
        return True
    message = str(getattr(error, "provider_message", "") or error)
    return bool(_OVERFLOW_TEXT.search(message))
