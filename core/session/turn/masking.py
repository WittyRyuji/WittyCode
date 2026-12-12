# --------------------------------------------------------------------------
# Info      :   The turn-end pass that masks old tool results of one own-loop session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Computed in a worker thread; applied on the loop only while no turn runs.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The turn-end pass that masks old tool results of one own-loop session (``harness.mask``).

The plan is computed in a worker thread from a snapshot, so the session's loop never waits for it. It is applied only
when nothing changed in the meantime and no turn is running: a running turn holds the view it began with, and its
compaction is checked against that same view (``summary_commit``), so the boundary never moves under it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from core.harness import compact, mask

log = logging.getLogger(__name__)


def _state(session) -> tuple:
    saved = session.saved
    record = saved.compaction or {}
    return len(saved.items), record.get("upto"), record.get("at"), saved.masked


async def mask_after_turn(session) -> bool:
    """Move the masking boundary of ``session`` when the rule says so; ``True`` when it moved. A failure only leaves
    the boundary where it was."""
    try:
        return await _mask(session)
    except Exception:  # (a stop is a CancelledError and passes)
        log.warning("masking old tool results of %s failed", session.session_id, exc_info=True)
        return False


async def _mask(session) -> bool:
    settings = session.manager.settings
    window = session.context_window()
    if not settings.chatgpt_mask or not window or session.slot.turn is not None:
        return False
    window = session._economic_window(window) or window
    saved = session.saved
    before = _state(session)
    start = int((saved.compaction or {}).get("upto") or 0)
    found = await asyncio.to_thread(
        mask.plan,
        list(saved.items),
        [turn.start for turn in saved.turns],
        start=start,
        masked=saved.masked,
        keep=settings.chatgpt_mask_keep,
        share=settings.chatgpt_mask_at / 100,
        window=window,
    )
    if (
        found is None
        or _state(session) != before
        or session.slot.turn is not None
        or session._close_requested
    ):
        return False
    for index, record in found.records.items():
        saved.items[index][compact.MASK_KEY] = record
    saved.masked = found.boundary
    # The next request is smaller than the last one measured: neither that measure nor a floor from it holds.
    saved.context_used = 0
    session.meter.measure = None
    session._publish_context(replace(session.context, used=None))
    session.checkpoints.schedule()
    session._changed()
    log.info(
        "masked %d old tool results of %s (~%d tokens)",
        len(found.records),
        session.session_id,
        found.saved,
    )
    return True
