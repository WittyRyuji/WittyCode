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

from typing import Any

from core.harness.command_call import Outcome
from core.session.turn import Turn
from desktop.core.fusion.recovery import ResumeTarget


def declaration(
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
            "No validated work plan is bound to this approval; answer the user â€” this turn cannot execute."
        ),
    }
