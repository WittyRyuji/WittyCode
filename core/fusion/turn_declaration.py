# --------------------------------------------------------------------------
# Info      :   Bind a manual continuation or a plan discussion to one Main turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Build a receipt only; this function may not dispatch a worker.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Only an active Fusion Main can bind an execution declaration to a turn."""

from __future__ import annotations

import asyncio
from typing import Any

from core.harness.command_call import Outcome
from core.session.turn import Turn
from core.fusion.recovery import ResumeTarget


def _initial(
    turn: Turn,
    *,
    target: ResumeTarget | None,
    approved: bool,
) -> dict[str, Any] | None:
    """A manual continuation identifies the original simple task, not an expert execution grant."""

    if target is not None:
        return {
            "turn": turn,
            "kind": target.kind,
            "intent": "execute",
            "task_id": target.task,
            "resume_source": "manual",
            "outcome": Outcome(
                f"Continue the original {target.kind} task; the declaration is already bound."
            ),
        }
    if not approved:
        return None
    return {
        "turn": turn,
        "kind": "complex",
        "intent": "discussion",
        "approved": True,
        "outcome": Outcome(
            "No validated work plan is bound to this approval; answer the user; this turn cannot execute."
        ),
    }


class TurnDeclaration:
    """One intent and one in-flight review per Main turn. A late answer cannot unlock its successor."""

    def __init__(self):
        self._turn = self._receipt = None

    def begin(self, turn, *, target=None, approved=False):
        self._turn = turn
        self._receipt = _initial(turn, target=target, approved=approved)

    def state(self, turn):
        return self._receipt if self._turn is turn else None

    async def declare(self, turn, kind, intent, *, route, opened, commit, current):
        def valid():
            return turn is not None and self._turn is turn and current()

        if not valid():
            return Outcome("The Main turn changed before declaration.", True)
        if self._receipt is not None:
            if task := self._receipt.get("task"):
                return await asyncio.shield(task)
            return self._receipt["outcome"]

        async def review():
            try:
                outcome = await route()
            except Exception as error:
                outcome = Outcome(f"Declare failed: {type(error).__name__}.", True)
            if not valid():
                return Outcome("The Main turn changed during declaration.", True)
            receipt = {
                "turn": turn,
                "kind": kind,
                "intent": intent,
                "failed": outcome.is_error,
                "outcome": outcome,
            }
            self._receipt = receipt
            return commit(receipt)

        task = asyncio.create_task(review())
        self._receipt = {"turn": turn, "task": task}
        try:
            opened()
            return await task
        finally:
            if not task.done():
                task.cancel()
