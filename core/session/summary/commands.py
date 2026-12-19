# --------------------------------------------------------------------------
# Info      :   Coordinate manual compaction and source-model handoff without submitting a new user message.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep summary generation separate from the saved history commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Coordinate manual compaction and source-model handoff without submitting a new user message."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from core.error.base import WittyError
from core.harness import compact
from core.harness.errors import WittyHarnessError
from core.session.turn.attempt import AttemptRecord
from core.session.turn.slot import ExecutionSlot
from core.session.state import SessionState
from core.session.turn.record import Turn, TurnStatus
from core.session.summary.source import compact_turn
from core.session.turn.lifetime import settle

log = logging.getLogger(__name__)


async def summarize_binding(source, window: int, *, current) -> str:
    from core.harness.switcher import SwitchError
    from core.prompt.continuation import recall_for_switch

    if not current():
        raise SwitchError("session.summary.prepare")
    summary = await source.compact_for_switch(window)
    if not current():
        raise SwitchError("session.summary.commit")
    previous, prompt = source.saved.compaction, source.saved.prompt
    if not summary or not previous:
        return summary
    # Refresh recalled notes, not the saved goal/plan. Reusing a summary must not append old notes again.
    record = dict(previous)
    memory = recall_for_switch(
        source.manager.memory, source.engine, source.project, source.transcript
    )
    if memory:
        record["switchRecall"] = memory
    else:
        record.pop("switchRecall", None)
    source.saved.compaction, source.saved.prompt = record, {}
    try:
        if not source.checkpoints.now(required=True):
            raise SwitchError("session.summary.save")
    except BaseException:
        source.saved.compaction, source.saved.prompt = previous, prompt
        raise
    await source.native_seat.retire_context(source)
    return summary


async def compact_for_switch(source, window: int = 0) -> str:
    """Finish a source-model summary before changing model; cancellation/failure never changes the model."""
    if not source.saved.items:
        return (
            (source.handoff.summary or source.handoff.prefix)
            if source.handoff is not None and not source.handoff.empty
            else ""
        )
    if source.state is not SessionState.READY or source.current_turn is not None:
        raise WittyHarnessError("harness.summary.not_ready")
    record = source.saved.compaction
    if (
        record
        and record.get("upto") == len(source.saved.items)
        and record.get("summary")
        and (
            not window
            or compact.estimate_items(
                compact.view_of(source.saved.items, record, source.saved.masked)
            )
            <= compact.budget(window)
        )
    ):
        return str(record["summary"])
    with switch_turn(source) as turn:
        view = compact.view_of(source.saved.items, source.saved.compaction, source.saved.masked)
        done = await compact_turn(
            source,
            turn,
            view,
            compact.estimate_items(view),
            False,
            manual=True,
            for_switch=True,
            switch_window=window,
        )
        record = source.saved.compaction
        if not done or not record or record.get("upto") != len(source.saved.items):
            raise WittyHarnessError("harness.summary.handoff")
        return str(record["summary"])


def start_compaction(source, *, for_switch: bool = False, window: int = 0) -> str | None:
    """``/compact``: turn the conversation so far into a summary now. It runs as a turn of its own (the page shows the command,
    the working state and the result; the stop button works) that adds nothing to the conversation but the summary.
    Why it cannot start (a sentence for the user), or ``None`` when it has started."""
    if source.state is not SessionState.READY:
        return source.manager.present("session.compact.busy")
    if source.model.startswith("devin:") and not for_switch:
        return (
            None
            if source.send_prompt("/compact")
            else source.manager.present("session.compact.native")
        )
    if not source.saved.items:
        return source.manager.present("session.compact.empty")
    return start_summary_turn(source, for_switch, window)


async def run_manual(source, turn: Turn, *, for_switch: bool = False, window: int = 0) -> None:
    failure: BaseException | None = None
    done = False
    try:
        view = compact.view_of(source.saved.items, source.saved.compaction, source.saved.masked)
        done = await compact_turn(
            source,
            turn,
            view,
            compact.estimate_items(view),
            False,
            manual=True,
            for_switch=for_switch,
            switch_window=window,
        )
    except asyncio.CancelledError:
        if source.current_turn is turn:
            source.transcript.abort_turn(source.manager.present("session.compact.stopped"))
            await settle(source, turn)
        raise
    except Exception as error:
        failure = error
    if source.current_turn is not turn:
        return
    if failure is not None:
        if not isinstance(failure, WittyError):
            failure = WittyHarnessError("harness.loop.internal")
        log.warning("a compaction the user asked for failed: %s", failure.reason)
        source.transcript.fail_turn(
            source.manager.present("session.compact.failed", failure=failure), failure=failure
        )
    else:
        if not done:
            source.transcript.add_notice(
                source.manager.present(
                    "session.compact.already"
                    if source.saved.compaction
                    else "session.compact.short"
                )
            )
        source.transcript.finish_turn(turn, TurnStatus.DONE)
    await settle(source, turn)


@contextlib.contextmanager
def switch_turn(source):
    # A handoff is part of sending, not a synthetic user command. Keep the ownership needed by _compact without
    # creating, completing or saving an independent /compact turn (or invoking prompt/stop hooks).
    turn = Turn(id=source.transcript.new_id("switch"))
    previous = source.slot
    source.slot = ExecutionSlot(AttemptRecord(source.saved))
    source.slot.begin(
        turn, source.saved, model=source.model, reasoning=source.reasoning, mode=source.mode
    )
    source.slot.task = asyncio.current_task()
    source.state = SessionState.RUNNING
    source.notify("state")
    try:
        yield turn
    finally:
        source.slot.release(turn)
        source.slot = previous
        if source.state is SessionState.RUNNING:
            source.state = SessionState.READY
        source.transcript.set_working_state(None)
        source.notify("state")
        source.changed()


def start_summary_turn(source, for_switch, window):
    source.used_at = time.time()
    source.state = SessionState.RUNNING
    source.transcript.output_probe = source.output_so_far
    turn = source.transcript.start_turn("/compact")
    source.slot.begin(
        turn, source.saved, model=source.model, reasoning=source.reasoning, mode=source.mode
    )
    source.transcript.set_working_state("compacting_conversation")
    source.slot.compacting = True
    source.slot.task = source.spawn(run_manual(source, turn, for_switch=for_switch, window=window))
    source.notify("state")
    source.changed()
    return None
