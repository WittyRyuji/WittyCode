# --------------------------------------------------------------------------
# Info      :   Reconcile unfinished turns and unpaired tool receipts without replaying their effects.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Recovery is explicit; a missing receipt represents an unknown outcome, not a retry instruction.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from core.error.base import ui_text
from core.prompt.history import CANDIDATE
from core.session.record.saved import SavedSession, SavedTurn
from core.harness.compact import mend_boundary


log = logging.getLogger(__name__)

LOST = (
    "Result unknown: WittyCode was closed or crashed while this tool call was waiting or running, so no result was "
    "recorded. It may or may not have run, completely or in part. Do not blindly repeat it or any other action with side "
    "effects: first check the current state (read the files, look at what it would have changed), then decide."
)
"""The output of a call whose result never reached the disk."""
CUT_OFF = "checkpoint.interrupted"
CUT_OFF_UNKNOWN = "checkpoint.unknown"


def _call_id(item: Mapping[str, Any]) -> str:
    return str(item.get("call_id") or "")


def _is_user(item: Mapping[str, Any]) -> bool:
    return item.get("type") == "message" and item.get("role") == "user"


def _pair(
    items: list[dict[str, Any]], missing: str = LOST
) -> tuple[list[dict[str, Any]], list[int]] | None:
    """``None`` when every ``function_call`` already has exactly one ``function_call_output`` after it. Else the items with
    that made true, and ``position[i]``: where item ``i`` went (where what followed it went, when it was left out).

    The loop's order is kept: the outputs of a step come after all the items of the model's answer and before the next
    step (the next answer, or a user message). A call without an output there gets the one that comes later in the list
    (a turn stopped late), else ``missing`` (``LOST``); an output with no call before it, or a second one for a call, is left out."""
    later: dict[str, int] = {}
    called: set[str] = set()
    for index, item in enumerate(items):
        if item.get("type") == "function_call":
            called.add(_call_id(item))
        elif item.get("type") == "function_call_output" and _call_id(item) in called:
            later.setdefault(_call_id(item), index)
    out: list[dict[str, Any]] = []
    position = [0] * len(items)
    waiting: dict[str, None] = {}
    used: set[int] = set()
    changed = False
    after_output = False

    def settle() -> None:
        for call_id in waiting:
            index = later.get(call_id)
            if index is not None and index not in used:
                used.add(index)
                position[index] = len(out)
                out.append(items[index])
            else:
                out.append({"type": "function_call_output", "call_id": call_id, "output": missing})
        waiting.clear()

    for index, item in enumerate(items):
        if index in used:
            continue
        kind = item.get("type")
        if kind != "function_call_output" and waiting and (after_output or _is_user(item)):
            settle()
            changed = True
        position[index] = len(out)
        if kind == "function_call_output":
            if _call_id(item) not in waiting:
                changed = True
                continue
            del waiting[_call_id(item)]
            used.add(index)
            after_output = True
        else:
            after_output = False
            if kind == "function_call":
                waiting[_call_id(item)] = None
        out.append(item)
    if waiting:
        settle()
        changed = True
    return (out, position) if changed else None


def pair_calls(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``items`` as a history the next request could send: every call with exactly one output after it (``_pair``).
    ``items`` itself when it is one already; else a new list (``items`` is not changed)."""
    paired = _pair(items)
    return items if paired is None else paired[0]


def _remapped(
    session: SavedSession, items: list[dict[str, Any]], position: list[int], *, copy: bool
) -> tuple[list[SavedTurn], dict[str, Any]]:
    """The turns and the compaction of ``session`` for ``items``, the paired version of its items: every index that
    pointed into the old list (where a turn begins, where the summary stops) is moved to where that item went. The turns
    are changed where they are, or copied (``copy``)."""
    count = len(session.items)
    turns = []
    for turn in session.turns:
        start = position[turn.start] if 0 <= turn.start < count else turn.start
        if copy:
            turn = replace(turn)
        turn.start = start
        turns.append(turn)
    compaction = session.compaction
    if compaction:
        upto = int(compaction.get("upto") or 0)
        compaction = {**compaction, "upto": position[upto] if upto < count else len(items)}
    return turns, compaction


def pair_in_place(session: SavedSession, missing: str = LOST) -> bool:
    """Make every call of ``session`` have exactly one output after it, in place (``_pair``; ``missing`` is the output of a
    call that has none), the indices of its turns and of its compaction following their items. Whether anything changed."""
    pairing = _pair(session.items, missing)
    if pairing is None:
        return False
    items, position = pairing
    session.turns, session.compaction = _remapped(session, items, position, copy=False)
    session.items = items
    return True


def paired(session: SavedSession) -> SavedSession:
    """``session`` as a history the next request could send: itself when its calls are paired already, else a copy that is
    (the log of a running turn has calls that have no output yet; what is saved must not)."""
    pairing = _pair(session.items)
    if pairing is None:
        return session
    items, position = pairing
    turns, compaction = _remapped(session, items, position, copy=True)
    return replace(session, items=items, turns=turns, compaction=compaction)


def interruption_note(unknown: int, *, fusion: bool) -> str:
    notice = ui_text(CUT_OFF_UNKNOWN, count=unknown) if unknown else ui_text(CUT_OFF)
    return ui_text("checkpoint.fusion", notice=notice) if fusion else notice


def recover(session: SavedSession) -> bool:
    """Make a conversation the application did not live to finish a turn of one that can go on, in place: the calls are
    paired (``_pair``), and a turn saved before it ended (``running``, or no end in a file of the earlier version) is
    ``interrupted``, ends where the next one began or at the last save, and gets a note for the page. A compaction whose
    summary stops inside a step (an earlier version put it one place too early when the conversation began with a
    message that looked like a summary) is moved to the end of that step, so that no tool result is sent without its
    call. Whether anything changed (the caller saves it then, once: a recovered conversation has nothing left to recover)."""
    from core.prompt.history import NATIVE_MESSAGE, orphan_reasoning

    changed = pair_in_place(session)
    dropped = {
        index
        for index in orphan_reasoning(session.items)
        if not session.items[index].get(NATIVE_MESSAGE)
    }
    if dropped:
        items, position = [], []
        for index, item in enumerate(session.items):
            position.append(len(items))
            if index not in dropped:
                items.append(item)
        session.turns, session.compaction = _remapped(session, items, position, copy=False)
        session.items = items
        session.context_used = 0
        changed = True
    if session.compaction:
        upto = int(session.compaction.get("upto") or 0)
        mended = mend_boundary(session.items, upto)
        if mended != upto:
            log.warning(
                "the summary of the conversation %s stopped inside a step (at %d); moved to %d",
                session.id,
                upto,
                mended,
            )
            session.compaction = {**session.compaction, "upto": mended}
            changed = True
    for number, turn in enumerate(session.turns):
        if turn.status != "running" and turn.finished is not None:
            continue
        following = session.turns[number + 1] if number + 1 < len(session.turns) else None
        end = following.start if following is not None else len(session.items)
        unknown = sum(
            1
            for item in session.items[turn.start : end]
            if item.get("type") == "function_call_output" and item.get("output") == LOST
        )
        turn.status = "interrupted"
        turn.finished = max(turn.at, following.at if following is not None else session.modified_at)
        turn.note = interruption_note(unknown, fusion=bool(turn.fusion_plan))
        if turn.fusion_plan:
            turn.fusion_outcome = "unverified"
            turn.fusion_recovery = True
            for item in session.items[turn.start : end]:
                if item.get("type") == "message" and item.get("role") == "assistant":
                    item.pop(CANDIDATE, None)
        changed = True
    return changed
