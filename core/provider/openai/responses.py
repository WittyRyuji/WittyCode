# --------------------------------------------------------------------------
# Info      :   The Responses API as the ChatGPT plan allows it: the request we send and the…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The Responses API as the ChatGPT plan allows it: the request we send and the stream we read.

The plan route (``POST https://api.openai.com/v1/responses`` with the OAuth access token) is stateless: ``store`` is false,
``stream`` is true, the whole history goes in ``input`` every time, and a list of request fields is refused outright
(``docs/chatgpt-plan-harness.md`` section 2). Output items are replayed intact, including their ids, status and assistant
phase; an output id is not an item reference when the complete item is supplied. A Responses ``reasoning`` item needs
its ``encrypted_content`` (``include`` asks for it); another provider's signed thoughts are kept for that adapter.

``Shape`` holds the choices that depend on what the service accepts and that have not been verified on a real account yet
(flat or namespaced tools, ``include``, the reasoning summary): they are the first thing to change if a request is refused.

The stream is read into neutral events (``TextDelta`` …) so the loop does not know server-sent events. A failed response
(``response.failed`` / ``error``) raises ``ChatGPTError`` with the server's code, so the usage-limit codes reach the user.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from core.prompt.history import message_text, replayable, with_tool_picture_messages
from core.provider.sse import sse_data
from core.provider.openai.errors import ChatGPTError
from core.provider.inference import (
    CallBegun,
    CallDone,
    Event,
    Finished,
    ItemDone,
    ReasoningDelta,
    ReasoningDone,
    Shape,
    Started,
    TextDelta,
    TextDone,
    Usage,
)
from core.provider.inference import build_request as inference_request

log = logging.getLogger(__name__)

BASE_URL = "https://api.openai.com/v1"


# ---------------------------------------------------------------------- the request


_GPT_MODEL = re.compile(r"gpt-([1-9][0-9]*)(?:\.(0|[1-9][0-9]*))?(?:-[a-z0-9]+)*")


def can_cache_developer_instructions(model: str) -> bool:
    """GPT-6.2+ Plan model slugs only; leave unknown and API provider ids alone."""
    match = _GPT_MODEL.fullmatch(model)
    return match is not None and (int(match[1]), int(match[2] or "0")) >= (6, 2)


def build_request(
    *,
    model: str,
    instructions: str,
    items: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]],
    reasoning: str | None,
    shape: Shape = Shape(),
    conversation: str = "",
) -> dict[str, Any]:
    """Bind common request assembly to the ChatGPT Responses wire policy."""

    return inference_request(
        model=model,
        instructions=instructions,
        items=items,
        tools=tools,
        reasoning=reasoning,
        shape=shape,
        conversation=conversation,
        cache_developer=can_cache_developer_instructions,
    )


def for_responses(
    items: Sequence[Mapping[str, Any]], *, supports_images: bool = True, origin: str | None = None
) -> list[dict[str, Any]]:
    """The history as the Responses API at ``origin`` takes it. The request the loop builds keeps every adapter's items (the
    adapters of the other APIs read them from it); whoever sends it to a Responses endpoint passes it through here.

    An item another host wrote (``wc_origin``) goes without its ids: a Responses endpoint validates ids as its own (OpenAI
    wants ``msg_…``), and a model switch from another Responses provider carried that provider's. Its reasoning means
    nothing here and is left out. The same host's reasoning goes back as it came, also without encrypted content (DeepSeek
    refuses a thinking turn whose ``reasoning_text`` is missing). Without an ``origin``, or for an item with no recorded
    origin (the plan's own output), the old rule holds."""
    sent: list[dict[str, Any]] = []
    for item in with_tool_picture_messages(replayable(items), supports_images):
        source = item.get("wc_origin")
        foreign = origin is not None and bool(source) and source != origin
        if item.get("type") == "reasoning" and (
            foreign
            or not (
                item.get("encrypted_content") or (source == origin and item.get("wc_reasoning"))
            )
        ):
            continue
        kept = {key: value for key, value in item.items() if not key.startswith("wc_")}
        if foreign:
            kept.pop("id", None)
            kept.pop("status", None)
        sent.append(kept)
    return sent


# ---------------------------------------------------------------------- the stream


def _summary_text(item: Mapping[str, Any]) -> str:
    return "\n\n".join(
        part.get("text", "")
        for part in item.get("summary") or ()
        if isinstance(part, Mapping) and part.get("text")
    )


def _failure(response: Mapping[str, Any] | None, event: Mapping[str, Any]) -> ChatGPTError:
    error = (response or {}).get("error") if isinstance(response, Mapping) else None
    if not isinstance(error, Mapping):
        error = event.get("error") if isinstance(event.get("error"), Mapping) else event
    code = error.get("code") if isinstance(error.get("code"), str) else None
    message = (
        error.get("message") if isinstance(error.get("message"), str) else "The response failed."
    )
    param = error.get("param")
    if isinstance(param, str) and param:
        message = f"{message} (param: {param})"
    return ChatGPTError(message, code=code, body=dict(error))


async def read_events(lines: AsyncIterator[str], origin: str = "") -> AsyncIterator[Event]:
    """Server-sent events -> neutral events. Raises ``ChatGPTError`` for a failed response or a stream that ends early.
    ``origin``: the host that answers; its output items record it, so ``for_responses`` knows whose they are."""
    reasoning_parts: dict[str, dict[int, str]] = {}
    async for text in sse_data(lines):
        if text.strip() == "[DONE]":
            continue
        try:
            event = json.loads(text)
        except ValueError:
            log.warning("ignoring malformed Responses stream event")
            continue
        if isinstance(event, Mapping):
            for item in _translate(event, reasoning_parts):
                if origin and isinstance(item, ItemDone):
                    item = ItemDone(_own(item.item, origin))
                yield item
                if isinstance(item, Finished):
                    return  # A late transport reset cannot undo a protocol-confirmed end.
    raise ChatGPTError(
        "The stream ended before the response was complete.", code="stream", transient=False
    )


_PARAGRAPHS = "\n\n"


def _own(item: Mapping[str, Any], origin: str) -> dict[str, Any]:
    """Record who wrote an output item; unencrypted reasoning keeps its text so the history replays it to the same host."""
    owned = {**item, "wc_origin": origin}
    if item.get("type") == "reasoning" and not item.get("encrypted_content"):
        text = _summary_text(item) or _PARAGRAPHS.join(
            str(part.get("text") or "")
            for part in item.get("content") or ()
            if isinstance(part, Mapping) and part.get("text")
        )
        if text:
            owned["wc_reasoning"] = text
    return owned


def _translate(event: Mapping[str, Any], reasoning_parts: dict[str, dict[int, str]]) -> list[Event]:
    kind = event.get("type")
    item = event.get("item") if isinstance(event.get("item"), Mapping) else {}
    item_id = str(event.get("item_id") or item.get("id") or "")
    if kind in ("response.created", "response.in_progress"):
        return [Started()]
    if kind in ("response.output_text.delta", "response.refusal.delta"):
        return [TextDelta(item_id, str(event.get("delta") or ""))]
    if kind in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
        index = event.get("summary_index") if isinstance(event.get("summary_index"), int) else 0
        parts = reasoning_parts.setdefault(item_id, {})
        parts[index] = parts.get(index, "") + str(event.get("delta") or "")
        return [ReasoningDelta(item_id, str(event.get("delta") or ""))]
    if kind == "response.output_item.added" and item.get("type") == "function_call":
        return [
            CallBegun(
                str(item.get("id") or ""),
                str(item.get("call_id") or ""),
                str(item.get("name") or ""),
            )
        ]
    if kind == "response.output_item.done":
        out: list[Event] = []
        item_kind = item.get("type")
        if item_kind == "message":
            out.append(TextDone(item_id, message_text(item)))
        elif item_kind == "reasoning":
            text = _summary_text(item) or "\n\n".join(reasoning_parts.pop(item_id, {}).values())
            out.append(ReasoningDone(item_id, text))
        elif item_kind == "function_call":
            out.append(
                CallDone(
                    item_id,
                    str(item.get("call_id") or ""),
                    str(item.get("name") or ""),
                    str(item.get("arguments") or ""),
                )
            )
        out.append(ItemDone(dict(item)))
        return out
    if kind in ("response.completed", "response.incomplete"):
        response = event.get("response") if isinstance(event.get("response"), Mapping) else {}
        details = response.get("incomplete_details")
        reason = (
            str(details.get("reason") or "incomplete")
            if isinstance(details, Mapping)
            else ("incomplete" if kind == "response.incomplete" else "")
        )
        diagnostics = {
            key: copy.deepcopy(response[key])
            for key in ("reasoning", "input_transformations", "prompt_cache_diagnostics")
            if key in response
        }
        return [
            Finished(
                Usage.of(response.get("usage")), str(response.get("id") or ""), reason, diagnostics
            )
        ]
    if kind == "response.failed":
        response = event.get("response") if isinstance(event.get("response"), Mapping) else None
        raise _failure(response, event)
    if kind == "error":
        raise _failure(None, event)
    return []
