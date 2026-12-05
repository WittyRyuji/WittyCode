# --------------------------------------------------------------------------
# Info      :   Tests of fusion planned budget.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Plan cost estimates are pure calculations, distinct from the work-order authorization."""

from __future__ import annotations

import pytest

from core.fusion import step_budget


def test_planned_budget_resolves_the_plan_fields():
    band = step_budget.Band(20, 40, "adaptive min 20 + adaptive max 40")
    planned = step_budget.planned_budget({"turns": 30, "seconds": 120, "tokens": 5000}, band, 60)
    assert planned is not None
    assert planned.steps == 30 and planned.seconds == 60 and planned.tokens == 5000
    assert "30" in planned.note and "60" in planned.note and "5000" in planned.note


def test_planned_budget_clamps_into_the_band_and_session_cap():
    band = step_budget.Band(20, 40, "adaptive")
    planned = step_budget.planned_budget(
        {"turns": 500, "seconds": 9999, "tokens": "adaptive"}, band, 60
    )
    assert planned.steps == 40 and planned.seconds == 60 and planned.tokens is None
    low = step_budget.planned_budget({"turns": 1, "seconds": 0, "tokens": 0}, band, 60)
    # The step floor still wins; a plan can only declare positive numbers, so a stray zero adds no cap.
    assert low.steps == 20 and low.seconds is None and low.tokens == 0


def test_planned_budget_adaptive_adds_no_cap():
    band = step_budget.Band(20, 40, "adaptive")
    planned = step_budget.planned_budget(
        {"turns": "adaptive", "seconds": "adaptive", "tokens": "adaptive"}, band, 60
    )
    assert planned == step_budget.PlannedBudget(None, None, None, "plan budget adaptive")


def test_planned_budget_ignores_a_missing_plan():
    assert step_budget.planned_budget(None, step_budget.Band(20, 40, ""), 60) is None


@pytest.mark.parametrize(
    ("request_caps", "plan", "expected"),
    [
        ({"steps": 60, "seconds": 600}, {"turns": 20, "seconds": 30}, {"steps": 20, "seconds": 30}),
        (
            {"steps": 4, "seconds": 10},
            {"turns": 500, "seconds": 9999},
            {"steps": 20, "seconds": 10},
        ),
        ({"steps": 60}, {"seconds": 25}, {"steps": 40, "seconds": 25}),
        ({}, {"turns": 24, "seconds": 25}, {"steps": 24, "seconds": 25}),
        ({}, {"turns": 3}, {"steps": 3, "seconds": 60}),
        ({"steps": 60, "seconds": 600}, None, {"steps": 40, "seconds": 60}),
    ],
)
def test_task_estimate_only_tightens_the_configured_band(request_caps, plan, expected):
    result, reason = step_budget.task_estimate(
        step_budget.Band(20, 40, "band"),
        request_caps,
        plan=plan,
        max_seconds=60,
        adaptive_time=False,
    )
    assert result == expected
    assert ("plan" in reason) == (plan is not None)


@pytest.mark.parametrize(
    ("limit", "spent", "upcoming", "review"),
    [
        (1000, 0, 100, False),
        (100, 95, 5, False),
        (100, 95, 6, True),
        (10, 0, 100, True),
        (1000, None, 0, True),
        (None, None, 100000, False),
    ],
)
def test_estimate_review_uses_known_turn_spend_without_authorizing_a_run(
    limit, spent, upcoming, review
):
    assert step_budget.needs_spend_review(limit, spent=spent, next_input=upcoming) is review


# --------------------------------------------------------------------------- curve04 plan upper limits


@pytest.mark.parametrize(
    ("manual_high", "global_cap", "plan", "expected"),
    [
        (95, 100, 98, 95),  # the selected manual upper is not widened by global or plan numbers
        (95, 80, 98, 80),  # the global cap tightens it
        (95, 100, 70, 70),  # the plan cap tightens it
        (95, 80, 70, 70),  # independent upper limits never stack into a larger allowance
    ],
)
def test_curve04_manual_global_and_plan_upper_limits_never_exceed_the_tightest(
    manual_high, global_cap, plan, expected
):
    decision = step_budget.resolve_curve04(
        step_budget.Side(False, 35),
        step_budget.Side(False, manual_high),
        size=0,
        cap=global_cap,
        plan=plan,
    )
    assert (decision.m, decision.low, decision.high, decision.steps) == (35, 35, expected, 35)
    assert decision.high <= manual_high and decision.high <= global_cap and decision.high <= plan


def test_curve04_plan_upper_limit_wins_even_below_the_minimum():
    decision = step_budget.resolve_curve04(
        step_budget.Side(True, 0), step_budget.Side(True, 0), size=0, cap=1000, plan=10
    )
    assert (decision.m, decision.low, decision.high, decision.steps) == (16, 10, 10, 10)
    assert "plan cap 10" in decision.caps


def test_curve04_plan_numbers_do_not_widen_the_adaptive_ceiling_or_change_the_default_start():
    decision = step_budget.resolve_curve04(
        step_budget.Side(True, 0), step_budget.Side(True, 0), size=0, cap=1000, plan=500
    )
    assert (decision.low, decision.high, decision.steps) == (16, 69, 16)
    assert decision.steps == decision.low < decision.high
