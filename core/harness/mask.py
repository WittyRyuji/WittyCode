# --------------------------------------------------------------------------
# Info      :   Old tool results the model has moved past, sent as a fixed record instead of their text.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Pure; the session decides when to run it and applies the result itself.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Old tool results the model has moved past, sent as a fixed record instead of their text.

The log keeps every result word for word. A tool result whose full text is retained in the session's output store
(``wc_output_ref``) and lies in the log before ``SavedSession.masked`` is sent by the view (``compact.view_of``) as
the record a turn-end pass wrote into it (``compact.MASK_KEY``): the output's id and its result, never its text.
``read_output`` finds the text again by that id in this session.

Which results and when is decided here, by rule and never by a model: at the end of a turn the boundary may move to
the start of the turns that stay word for word (the one that just ended and ``keep`` before it), and only when what
it would hide reaches ``share`` of the window. Otherwise nothing changes, so the request prefix the provider caches
stays the same and the model is not sent back to read what it just saw.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.harness.compact import MASK_KEY, estimate_item
from core.prompt.estimate import estimate_text
from core.tool.description import exit_code

FIRST_LINE = 160
"""Characters of the first line of a failed command's output kept in its record."""


def maskable(item: Mapping[str, Any]) -> bool:
    return item.get("type") == "function_call_output" and bool(item.get("wc_output_ref"))


def _text(item: Mapping[str, Any]) -> str:
    """The output the model was given, without the note that names its retained copy."""
    text = str(item.get("output") or "")
    reference = str(item.get("wc_output_ref") or "")
    cut = text.rfind("\n[Full tool output retained as " + reference)
    return text[:cut] if reference and cut >= 0 else text


def record(item: Mapping[str, Any]) -> str:
    """The fixed record a masked result is sent as: its id and its result (exit code, size, a failure's first line)."""
    text = _text(item)
    code = exit_code(text)
    lines = text.count("\n") + 1 if text else 0
    result = ("" if code is None else f"exit {code} · ") + f"{lines} lines · {len(text)} chars"
    if code not in (None, 0):
        first = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if first:
            result += " · " + first[:FIRST_LINE]
    return json.dumps(
        {"id": str(item["wc_output_ref"]), "result": result}, ensure_ascii=False, indent=2
    )


@dataclass(frozen=True, slots=True)
class Masking:
    boundary: int
    """The new ``SavedSession.masked``."""
    records: dict[int, str]
    """The record of each newly masked result, by its index in the log."""
    saved: int
    """Estimated tokens the view gets smaller by."""


def plan(
    items: Sequence[Mapping[str, Any]],
    starts: Sequence[int],
    *,
    start: int,
    masked: int,
    keep: int,
    share: float,
    window: int,
) -> Masking | None:
    """What a turn-end pass masks, or ``None`` when it changes nothing. ``starts``: where each turn begins in the log,
    oldest first; ``start``: where the view's part of the log begins (``compaction["upto"]``); ``masked``: the current
    boundary. The new boundary is the start of the turn ``keep`` turns before the last one."""
    if keep < 0 or window <= 0 or len(starts) <= keep + 1:
        return None
    boundary = min(starts[-(keep + 1)], len(items))
    records: dict[int, str] = {}
    saved = 0
    for index in range(max(start, masked, 0), boundary):
        item = items[index]
        if maskable(item) and MASK_KEY not in item:
            text = record(item)
            saved += estimate_item(item) - estimate_text(text)
            records[index] = text
    if boundary <= masked or saved < share * window:
        return None
    return Masking(boundary, records, saved)
