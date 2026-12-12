# --------------------------------------------------------------------------
# Info      :   Provider-neutral history validation shared by the loop, recovery and wire adapters.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-15
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Provider-neutral history validation shared by the loop, recovery and wire adapters."""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

CANDIDATE = "wc_candidate"
"""Private flag on an unpublished candidate message: kept for the model, never shown as the answer."""


def message_text(item: Mapping[str, Any]) -> str:
    """Refusals are visible output, not empty replies; preserve their text across adapters, summary and restart."""
    parts = []
    for part in item.get("content") or ():
        if not isinstance(part, Mapping) or part.get("type") not in (
            "input_text",
            "output_text",
            "text",
            "refusal",
        ):
            continue
        value = part.get("refusal") if part.get("type") == "refusal" else part.get("text")
        if isinstance(value, str):
            parts.append(value)
    return "".join(parts)


NATIVE_MESSAGE = "wc_native_message"


class NativeMessages:
    """Mutable SDK messages become immutable revisions at native delivery boundaries."""

    def __init__(self):
        self.items = {}
        self.dirty = {}

    def clear(self):
        self.items.clear()
        self.dirty.clear()

    def update(self, kind, source_id, text):
        key = kind, source_id
        if key not in self.items:
            ident = uuid.uuid4().hex
            self.items[key] = {"id": ident, NATIVE_MESSAGE: ident, "wc_origin": "acp"}
        item = self.items[key]
        present = bool(item.get("content") or item.get("summary"))
        if kind == "text":
            item.update(
                type="message",
                role="assistant",
                content=[{"type": "output_text", "text": text}] if text else [],
            )
        else:
            item.update(
                type="reasoning", summary=[{"type": "summary_text", "text": text}] if text else []
            )
        self.dirty[key] = None
        return item, present

    @property
    def reported(self):
        return any(
            key[0] == "text" and any(part["text"].strip() for part in row["content"])
            for key, row in self.items.items()
        )

    def flush(self):
        revisions = [dict(self.items[key]) for key in self.dirty]
        self.dirty.clear()
        return revisions


def snapshot_items(items: Sequence[Mapping[str, Any]]) -> list[tuple[int, Mapping[str, Any]]]:
    """Project native message revisions without changing their append-only source positions."""
    positions: dict[str, int] = {}
    visible: list[tuple[int, Mapping[str, Any]]] = []
    for index, item in enumerate(items):
        key = item.get(NATIVE_MESSAGE)
        if isinstance(key, str) and key:
            if key in positions:
                visible[positions[key]] = index, item
            else:
                positions[key] = len(visible)
                visible.append((index, item))
        else:
            visible.append((index, item))
    return [
        (index, item)
        for index, item in visible
        if not (isinstance(item.get(NATIVE_MESSAGE), str) and item[NATIVE_MESSAGE])
        or item.get("content")
        or item.get("summary")
    ]


def orphan_reasoning(items: Sequence[Mapping[str, Any]]) -> set[int]:
    """Reasoning needs a following assistant output in the same response, not a later user's turn.

    Do not invent text or signatures to repair it. Dropping an unpaired thought cannot replay a side effect; complete
    calls and their outputs are preserved. Consecutive thinking blocks may all belong to one following answer/call.
    """
    orphaned: set[int] = set()
    linked = False
    for index, item in reversed(snapshot_items(items)):
        kind = item.get("type")
        if kind == "reasoning":
            if not linked:
                orphaned.add(index)
        elif kind == "function_call":
            linked = True
        elif kind == "message" and item.get("role") == "assistant":
            linked = bool(message_text(item).strip())
        else:
            linked = False
    return orphaned


def replayable(items: Sequence[Mapping[str, Any]]) -> list[Any]:
    dropped = orphan_reasoning(items)
    return [item for index, item in snapshot_items(items) if index not in dropped]


MAX_TOOL_IMAGES = 8
EXPIRED_TOOL_IMAGES = "[picture no longer attached: read the file again if needed]"
NO_TOOL_IMAGES = "[picture not attached: the current model does not support images]"


def tool_images_of(item: Mapping[str, Any]) -> list[Mapping[str, str]]:
    if item.get("type") != "function_call_output" or not isinstance(item.get("wc_images"), list):
        return []
    return [
        image
        for image in item["wc_images"]
        if isinstance(image, Mapping)
        and isinstance(image.get("media_type"), str)
        and isinstance(image.get("data"), str)
        and image["data"]
    ]


def _tool_image_updates(items: Sequence[Mapping[str, Any]]) -> Iterator[tuple[int, dict[str, Any]]]:
    remaining = MAX_TOOL_IMAGES
    for index in range(len(items) - 1, -1, -1):
        item = items[index]
        pictures = tool_images_of(item)
        if len(pictures) > remaining:
            replacement = dict(item)
            if remaining:
                replacement["wc_images"] = pictures[-remaining:]
            else:
                del replacement["wc_images"]
            text = str(item.get("output", ""))
            if not text.endswith(EXPIRED_TOOL_IMAGES):
                replacement["output"] = f"{text}\n{EXPIRED_TOOL_IMAGES}"
            yield index, replacement
        remaining = max(0, remaining - len(pictures))


def bounded_tool_images(items: Sequence[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    """A bounded view without changing the caller's history."""
    updates = dict(_tool_image_updates(items))
    return [updates.get(index, item) for index, item in enumerate(items)] if updates else items


def prune_tool_images(items: list[dict[str, Any]]) -> int | None:
    """Drop old pictures in place (the active view shares items with the log). Return the first changed index."""
    first = None
    for index, replacement in _tool_image_updates(items):
        items[index].clear()
        items[index].update(replacement)
        first = index
    return first


def tool_output_text(item: Mapping[str, Any], supports_images: bool) -> str:
    output = str(item.get("output", ""))
    return output if supports_images or not tool_images_of(item) else f"{output}\n{NO_TOOL_IMAGES}"


def with_tool_picture_messages(
    items: Sequence[Mapping[str, Any]], supports_images: bool
) -> Iterator[Mapping[str, Any]]:
    """At the wire only: place tool pictures after all the contiguous outputs of their batch."""
    from core.prompt.input import user_message

    labels: list[str] = []
    urls: list[str] = []
    for _, item in snapshot_items(bounded_tool_images(items)):
        if item.get("type") != "function_call_output":
            if urls:
                yield user_message("Pictures from tools:\n" + "\n".join(labels), urls)
                labels, urls = [], []
            yield item
            continue
        pictures = tool_images_of(item)
        if pictures and supports_images:
            labels.append(str(item.get("output", "")).partition("\n")[0])
            urls.extend(f"data:{image['media_type']};base64,{image['data']}" for image in pictures)
        elif pictures:
            item = {**item, "output": tool_output_text(item, supports_images)}
        yield item
    if urls:
        yield user_message("Pictures from tools:\n" + "\n".join(labels), urls)
