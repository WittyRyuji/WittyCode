# --------------------------------------------------------------------------
# Info      :   Tests of fusion adaptive rounds.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-26
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations


import pytest

from desktop.core.fusion import verification_case as ledger
from tests.fake_responses import call
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _manual_steps, _output, _turn


def _run(ident, unit="stock", **kwargs):
    return call("delegate_task", {"unit": unit, **kwargs}, call_id=ident)


def _decision(ident, review, action, **kwargs):
    return _run(ident, budget_decision={"review": review["id"], "action": action, **kwargs})


def _one_step_adaptive(main):
    _manual_steps(main, 1, 5)
    main.manager.settings.fusion_steps_max_adaptive = True


async def _plan(main, fake, *units, budget=None):
    main.mode = "spec"
    data = {"units": list(units)}
    if budget:
        data["budget"] = budget
    await _turn(
        main,
        fake,
        _declare("simple", "plan"),
        call("submit_work_plan", {"data": data}, call_id="build"),
        call("submit_plan", {"plan": "Check and repair stock before updating the count notes."}),
    )
    assert "Work plan validated" in _output(main, "build")
    (key,) = main._fusion.registry.plans
    return key, main._fusion.registry.plans[key]


async def _continue(main, fake, *responses):
    await _turn(main, fake, _declare("simple", "execute"), call("submit_route", {}), *responses)


def _approve(main):
    assert main.approve_plan(main.saved.plan["id"])


async def _reopen(main):
    manager, project, session = main.manager, main.project, main.session_id
    await manager.close(main)
    return await manager.open_saved(project, session)


@pytest.mark.parametrize("adaptive", [True, False])
def test_attempt_and_repair_counters_are_round_thresholds_only_in_adaptive(adaptive):
    unit = {
        "id": "stock",
        "roster": {"worker": {}},
        "budget": {
            "steps": 10,
            "high": 20,
            "hard_steps": 100,
            "seconds": 60,
            "adaptive_steps": adaptive,
        },
    }
    case = ledger.new_case()
    case.update(
        paused="repair",
        repairs=3,
        spent={"worker": 3},
        attempts={"worker": 3},
        history=[{"stage": "worker", "steps": 1, "seconds": 1, "facts": []}] * 3,
    )
    limits = ledger.settle_budget("plan", case, unit, "worker", "repair")
    assert limits == [
        {"dimension": "attempts", "used": 3, "limit": 3, "stage": "worker"},
        {"dimension": "repairs", "used": 3, "limit": 2, "stage": None},
    ]
    if adaptive:
        assert case["next"] == "worker" and case["budgetReview"]["thresholds"] == [
            "attempts",
            "repairs",
        ]
    else:
        assert case["next"] == "stopped" and "budgetReview" not in case
