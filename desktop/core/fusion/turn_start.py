# --------------------------------------------------------------------------
# Info      :   Bind a resumed task or an approved work plan to one Main turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Build a receipt only; this function may not dispatch a worker.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Only an active Fusion Main can bind an execution declaration to a turn."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from core.harness.command_call import Outcome
from core.session.turn import Turn
from desktop.core.fusion.recovery import ResumeTarget

if TYPE_CHECKING:
    from desktop.core.fusion.runtime import FusionRuntime


def declaration(
    runtime: FusionRuntime,
    turn: Turn,
    *,
    target: ResumeTarget | None,
    recovery: bool,
    approved: bool,
    workplan: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Resume the original task or bind the exact frozen plan the user approved."""

    if target is not None:
        return {
            "turn": turn,
            "kind": target.kind,
            "intent": "execute",
            "task_id": target.task,
            "resume_source": "automatic" if recovery else "manual",
            "workplan": {
                "frozen": target.plan,
                "budget": runtime.registry.plans[target.plan]["spec"]["budget"],
            }
            if target.plan
            else None,
            "outcome": Outcome(
                f"Continue the original {target.kind} task; the declaration is already bound."
            ),
        }
    if not approved:
        return None
    if (
        runtime.unit_tools_available
        and isinstance(workplan, Mapping)
        and isinstance(workplan.get("frozen"), str)
        and workplan["frozen"] in runtime.registry.plans
    ):
        return {
            "turn": turn,
            "kind": "complex",
            "intent": "execute",
            "approved": True,
            "workplan": dict(workplan),
            "outcome": Outcome("The approved plan is this turn's declared intent: execute it."),
        }
    return {
        "turn": turn,
        "kind": "complex",
        "intent": "discussion",
        "approved": True,
        "outcome": Outcome(
            "No validated work plan is bound to this approval; answer the user — this turn cannot execute."
        ),
    }
