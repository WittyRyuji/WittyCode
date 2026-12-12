# --------------------------------------------------------------------------
# Info      :   Read recorded attempt usage and calculate per-round stage allowances.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   A quote or displayed limit cannot authorize a run or mutate a verification cursor.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.fusion.budget.step import MAX_SECONDS

# Bounds for validating grants in previously saved plans, not limits on cumulative usage.
MAX_DIMENSION = {"steps": 2**53 - 1, "seconds": MAX_SECONDS}


def usage(case, stage):
    return {
        "steps": case["spent"].get(stage, 0),
        "seconds": sum(row["seconds"] for row in case.get("history", ()) if row["stage"] == stage),
        "attempts": case["attempts"].get(stage, 0),
    }


def round_limits(unit):
    """Apply the frozen settings afresh; old grants and attempts are historical facts only."""
    budget = unit["budget"]
    steps, seconds = budget["high"], budget["seconds"]
    if budget.get("adaptive_steps"):
        steps = min(steps, budget["steps"], budget["hard_steps"])
    if budget.get("adaptive_seconds"):
        seconds = min(seconds, budget["hard_seconds"])
    return {"steps": steps, "seconds": min(seconds, MAX_SECONDS)}
