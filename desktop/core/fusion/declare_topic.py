# --------------------------------------------------------------------------
# Info      :   Own team-specific state on the live conversation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Keep routing, recovery, title policy and roles outside Harness.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bind optional debate and progress publication to the same active Main turn."""

from __future__ import annotations

import asyncio
import uuid

from core.harness.command_call import Outcome
from core.provider.openai.errors import ChatGPTError
from core.session.record import SavedTurn
from core.session.turn import Turn


async def declare(main, runtime, kind, intent, topic, next_step=""):
    turn = main._turn
    return await runtime.declarations.declare(
        turn,
        kind,
        intent,
        route=lambda: _route_topic(main, kind, intent, topic),
        opened=lambda: _opening(main, turn, next_step),
        commit=lambda receipt: _commit(main, receipt),
        current=lambda: main.active_team is runtime
        and main._turn is turn
        and not main._close_requested,
    )


def record_cancellation(main, turn):
    record = _record(main, turn)
    if not main._close_requested and record is not None and record.fusion_task:
        turn.fusion_outcome = record.fusion_outcome = "cancelled"


def _record(main, turn: Turn | None) -> SavedTurn | None:
    if (
        main.active_team is None
        or main._fusion_identity is not None
        or turn is None
        or turn is not main._turn
        or not turn.running
        or not main.saved.turns
    ):
        return None
    record = main.saved.turns[-1]
    return record if record.start == main.slot.record.start and record.finished is None else None


def _opening(main, turn: Turn | None, text: str) -> None:
    if text and (record := _record(main, turn)) is not None and not record.opening:
        assert turn is not None
        record.opening = text
        main.transcript.set_turn_opening(turn, text)
        main.checkpoints.schedule()
        main._changed()


def _commit(main, receipt: dict) -> Outcome:
    record = _record(main, receipt["turn"])
    if (
        receipt["intent"] == "execute"
        and not receipt["outcome"].is_error
        and record is not None
        and record.start == main.slot.record.start
        and record.finished is None
    ):
        record.fusion_task = record.fusion_task or uuid.uuid4().hex
        record.fusion_kind = receipt["kind"]
        try:
            main.checkpoints.now(required=True)
        except ChatGPTError:
            record.fusion_task = record.fusion_kind = ""
            receipt.update(
                failed=True,
                outcome=Outcome("Could not save the Fusion task before dispatch.", True),
            )
    return receipt["outcome"]


async def _route_topic(main, kind: str, intent: str, topic: str) -> Outcome:
    from desktop.core.fusion import debate_bridge
    from core.fusion.debate import DebateError
    from core.fusion.policy import FusionError

    if main.active_team is None:
        return Outcome("Fusion mode is not active; answer directly.", True)
    if kind == "simple":
        from core.fusion.work_order_tools import SIMPLE_GUIDE

        text = "Declared simple: no debate."
        if intent == "execute":
            text += " " + SIMPLE_GUIDE
    else:
        try:
            result = await debate_bridge.discuss(main, topic)
        except (DebateError, FusionError) as error:
            # A failed declare stays failed: this turn cannot plan or delegate off it.
            return Outcome(
                f"Declare failed: {error} Do not plan or delegate on this declaration.", True
            )
        text = debate_bridge.result_text(result)
    if intent == "plan" or kind == "complex" and intent == "execute":
        text += "\n\n" + await team_snapshot(main.active_team, main.manager.profile_root)
    return Outcome(text)


async def team_snapshot(fusion, profile_root) -> str:
    """Local model profiles of the Fusion seats, read-only, for planning and work split."""
    from core.fusion.work_order_tools import PLAN_GUIDE

    return PLAN_GUIDE + await _frontiercode_reference(fusion, profile_root)


async def _frontiercode_reference(fusion, profile_root) -> str:
    from core.fusion import cognition_benchmark, profiles
    from core.fusion.policy import FusionError

    policy = fusion.registry.policy
    seats = []
    for seat, role, models in (
        ("L1", "main", (policy.main,)),
        ("L2", "worker", policy.workers),
        ("L3", "light", policy.lights),
    ):
        for model in models:
            if cognition_benchmark.matches(model):
                try:
                    seats.append((seat, model, fusion.reasoning_for(model, role)))
                except FusionError:
                    continue  # No confirmed effort; never infer one from the native model ID.
    if not seats:
        return ""
    reference = await asyncio.to_thread(profiles.frontiercode_snapshot, profile_root, seats)
    return "\n\n" + reference if reference else ""


def sections_for(runtime, tools) -> dict[str, str]:
    if runtime is None:
        return {}
    extra = {"fusion": runtime.instructions()}
    if tools.known("declare_topic"):
        from desktop.core.fusion import debate_bridge

        extra["debate"] = debate_bridge.DECLARE_TOPIC_GUIDANCE
    return extra
