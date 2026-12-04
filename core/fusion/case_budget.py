# --------------------------------------------------------------------------
# Info      :   Read recorded attempt usage and calculate remaining stage allowances.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   A quote or displayed limit cannot authorize a run or mutate a verification cursor.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import math

from core.fusion import step_budget

MAX_ATTEMPTS = 3
MAX_REPAIRS = 2
STAGE_LABELS = {"worker": "作者交付", "runner": "Runner 检查", "review": "QS 独立复核"}


def adaptive(unit):
    b = unit["budget"]
    return b.get("adaptive_steps", False) or b.get("adaptive_seconds", False)


def usage(case, stage, start=0):
    rows = [row for row in case.get("history", [])[start:] if row["stage"] == stage]
    return {
        "steps": sum(row["steps"] for row in rows) if start else case["spent"].get(stage, 0),
        "seconds": sum(row["seconds"] for row in rows),
        "attempts": len(rows) if start else case["attempts"].get(stage, 0),
    }


DIMENSIONS = ("steps", "seconds")
PLAN_DIMENSIONS = {"steps": "turns", "seconds": "seconds"}
MAX_DIMENSION = {"steps": 2**53 - 1, "seconds": step_budget.MAX_SECONDS}


def budget_sources(unit, requested):
    b = unit["budget"]
    return {
        d: "fixed"
        if type(requested.get(PLAN_DIMENSIONS[d])) is int or not b.get("adaptive_" + d)
        else "adaptive"
        if requested.get(PLAN_DIMENSIONS[d]) == "adaptive"
        else "unknown"
        for d in DIMENSIONS
    }


def hard_limits(unit, *, case=None, stage=None, step_cap=None, seconds_cap=None):
    b = unit["budget"]
    steps = b["hard_steps"] if b.get("adaptive_steps") else b["high"]
    seconds = b["hard_seconds"] if b.get("adaptive_seconds") else b["seconds"]
    limits = {
        "steps": min(steps, step_cap or steps),
        "seconds": min(seconds, seconds_cap or seconds),
    }
    # Per-attempt safeguards are applied again at dispatch. A recorded extension is an aggregate authorization.
    if case is not None:
        limits.update(case.get("budgetTotals", {}).get(stage, {}))
    return limits


def remaining(case, unit, stage, **caps):
    b, grant = unit["budget"], case.get("grant", {})
    total, current = usage(case, stage), usage(case, stage, grant.get("start", 0))
    hard = {
        d: limit - total[d]
        for d, limit in hard_limits(unit, case=case, stage=stage, **caps).items()
    }
    soft = {
        d: (grant.get(d, b[d]) if grant.get("stage", stage) == stage else b[d]) - current[d]
        for d in DIMENSIONS
        if b.get("adaptive_" + d) or d in grant
    }
    return hard, soft, current["attempts"]


def reforecast(case, unit, stage, requested, demand, *, step_cap, seconds_cap):
    """Estimate and authorization are separate. Return a quote without changing any cursor or spending anything."""
    band = unit["budget"]
    sources = budget_sources(unit, requested)
    totals = hard_limits(unit, case=case, stage=stage, step_cap=step_cap, seconds_cap=seconds_cap)
    used = usage(case, stage)
    grant = {"start": len(case.get("history", ())), "repairs": case["repairs"], "stage": stage}
    changes = {}
    for d, initial, run_cap in [
        ("steps", "high", step_cap),
        ("seconds", "seconds", step_budget.MAX_SECONDS),
    ]:
        left = max(0, math.floor(totals[d] - used[d]))
        if sources[d] != "adaptive" and d not in demand and left:
            continue  # Keep the existing authorization for a fixed dimension that was not requested.
        needed = demand.get(d, band[initial])
        if not 1 <= needed <= run_cap:
            raise ValueError(
                f"The new {d} allowance must be between 1 and {run_cap} for one run; split larger work."
            )
        required = math.ceil(used[d] + needed)
        if required > MAX_DIMENSION[d]:
            raise ValueError(
                f"The absolute {d} limit cannot be raised; choose a compliant next action."
            )
        if required > totals[d]:
            changes[d] = {
                "old": totals[d],
                "new": required,
                "needed": needed,
                "left": left,
                "source": sources[d],
            }
        grant[d] = needed
    return grant, changes


def reached_limits(case, unit, stages, *, stage=None, cause="", **caps):
    """Persist the counter that actually prevented another dispatch, not just its diagnostic code."""
    hard, round_limits = [], []
    b, grant = unit["budget"], case.get("grant", {})
    is_adaptive = adaptive(unit)

    def hit(target, dimension, used, limit, owner=None):
        target.append({"dimension": dimension, "used": used, "limit": limit, "stage": owner})

    for owner in stages:
        total, current = usage(case, owner), usage(case, owner, grant.get("start", 0))
        for d, limit in hard_limits(unit, case=case, stage=owner, **caps).items():
            if limit - total[d] < 1 or (
                owner == stage
                and d == "seconds"
                and cause == "time limit"
                and not b.get("adaptive_seconds")
                and d not in grant
            ):
                hit(hard, d, total[d], limit, owner)
            elif b.get("adaptive_" + d) or d in grant:
                allowance = grant.get(d, b[d]) if grant.get("stage", owner) == owner else b[d]
                if allowance - current[d] < 1:
                    hit(round_limits, d, current[d], allowance, owner)
                elif owner == stage and (
                    d == "seconds"
                    and cause == "time limit"
                    or d == "steps"
                    and cause.startswith("soft limit")
                ):
                    last = case["history"][-1]
                    hit(round_limits, d, last[d], last["applied_budget"][d], owner)
        if current["attempts"] >= MAX_ATTEMPTS:
            hit(
                round_limits if is_adaptive else hard,
                "attempts",
                current["attempts"],
                MAX_ATTEMPTS,
                owner,
            )
    repairs = case["repairs"] - grant.get("repairs", 0)
    if repairs > MAX_REPAIRS:
        hit(round_limits if is_adaptive else hard, "repairs", repairs, MAX_REPAIRS)
    return hard, round_limits


def hard_limit_reason(limits):
    dimensions = {limit["dimension"] for limit in limits}
    return (
        "hard limit"
        if dimensions & {"steps", "attempts"}
        else "hard time limit"
        if "seconds" in dimensions
        else "repair limit"
    )


LIMIT_LABELS = {
    "steps": "步数",
    "seconds": "时间",
    "attempts": "阶段尝试次数",
    "repairs": "返修次数",
}


def format_limits(limits, *, chinese=False):
    labels = LIMIT_LABELS if chinese else {}
    stages = STAGE_LABELS if chinese else {}
    parts = []
    for hit in limits:
        dimension, stage = hit["dimension"], hit["stage"]
        used = (
            f"{hit['used']:.2f}".rstrip("0").rstrip(".")
            if dimension == "seconds"
            else str(hit["used"])
        )
        counter = f"{labels.get(dimension, dimension)} {used}/{hit['limit']}"
        if dimension == "seconds":
            counter += " 秒" if chinese else "s"
        parts.append((f"{stages.get(stage, stage)} " if stage else "") + counter)
    return ("、" if chinese else ", ").join(parts)
