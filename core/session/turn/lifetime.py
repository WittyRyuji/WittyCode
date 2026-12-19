# --------------------------------------------------------------------------
# Info      :   Settle or interrupt the specific turn that holds a session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Record cancellation, release queued input and publish readiness after durable settlement.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from core.harness.attempt import RunHandle
from core.harness.command_call import INTERRUPTED
from core.session.checkpoint.repair import pair_in_place
from core.session.state import SessionState
from core.session.turn.record import Turn, TurnStatus
from core.fusion import record_cancellation

log = logging.getLogger(__name__)

INTERRUPT_GRACE_SECONDS = 8.0


def release_steers(session, turn) -> None:
    if session.steering.release(turn, session.transcript):
        session.notify("steer")


async def settle(session, turn: Turn) -> None:
    if session.slot.turn is not turn:
        return
    session.team.title.pending = None
    if session.slot.dispatch is not None:
        session.slot.dispatch.keep()
    if not session.checkpoints.written or session.unsent_prompt == turn.id:
        session.slot.record.retract(written=session.checkpoints.written, unsent=True)
    if session.active_team is not None:
        session.active_team.metrics.settle(turn, session.usage)
    session.approvals.settle()
    session.questions.settle()
    session.handoff, session.preface = session.input_receipt.settle(
        turn,
        consumed=turn.status is TurnStatus.DONE,
        handoff=session.handoff,
        preface=session.preface,
        recalled=session.recalled,
    )
    if turn.status is TurnStatus.DONE:
        session.hook_context.consumed()
    if session.fusion_parent is not None and (order := session.saved.origin.get("fusionOrder")):
        handle = session.execution
        if handle is not None and session.slot.record.current:
            if session.slot.end and session.slot.end.reason in (
                "time_limit",
                "token_limit",
                "step_limit",
            ):
                order["stop"] = session.slot.end.reason
            order.update(
                steps=session.slot.end.steps if session.slot.end else 0,
                approvalSeconds=handle.approval_seconds,
                tokensKnown=handle.usage_known,
            )
    signal = session.slot.release(turn)
    session.proposed_plan = ""
    session.active_at = time.time()
    session.refresh_context()  # (a model chosen during the turn now gives its window)
    try:
        await session.checkpoints.durable()
    finally:
        if session.state is SessionState.RUNNING:
            session.state = SessionState.READY
        if signal is not None:
            signal.set()
        if session.active_team is not None:
            session.native_seat.arm_idle()
        session.notify("state")
        session.changed()
        session.schedule_fusion_recovery()


async def interrupt(session) -> None:
    turn, task = session.slot.turn, session.slot.task
    if session.state is not SessionState.RUNNING or turn is None:
        return
    session.team.resume.clear()
    session.transcript.mark_stopping()
    session.team.title.cancel()
    session.changed()
    session.approvals.expire()
    session.questions.expire()
    if session.tool_context is not None:
        session.tool_context.abort.set()  # (a running command is killed at once)
    if task is not None and not task.done():
        task.cancel()
    if session.active_team is not None:
        session.active_team.orders.stop_turn(turn.id)
    if isinstance(task, RunHandle) and not task.started:
        await task.wait()
        return
    done = session.slot.done
    if done is not None and session.slot.turn is turn:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(done.wait(), INTERRUPT_GRACE_SECONDS)
    if session.slot.turn is turn and turn.status is TurnStatus.RUNNING:
        log.warning(
            "the turn did not end within %.0f s of the stop request", INTERRUPT_GRACE_SECONDS
        )
        record_cancellation(session, turn)
        release_steers(
            session, turn
        )  # (the loop never took them: back to the user, not into the next turn)
        session.transcript.abort_turn(session.manager.present("session.stop_timeout"))
        session.slot.record.finish("interrupted")
        # The loop of this turn is still winding down but no longer owns the conversation (``TurnObserver`` drops what it
        # reports). Its calls get their outputs here: the next turn must not send a history with a call that has none.
        pair_in_place(session.saved, INTERRUPTED)
        await settle(session, turn)


async def discard_unstarted(session, turn: Turn) -> None:
    """Close the local turn when cancellation wins before provider setup starts."""

    if session.slot.turn is turn:
        session.transcript.abort_turn(session.manager.present("session.unsent"))
        await settle(session, turn)
