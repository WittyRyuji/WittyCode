# --------------------------------------------------------------------------
# Info      :   Tests of fusion route runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

import pytest

from tests.fake_responses import call, say
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import (
    LEGACY,
    LIGHT,
    WORKER,
    _brief,
    _fusion,
    _manual_steps,
    _output,
    _turn,
)

ROUTE_GATES = ("drive", "brief", "report", "route")
pytestmark = pytest.mark.fusion_gates("drive", "brief", "report", "route")


def _route(
    destination="coder",
    verification="runner",
    *,
    reason="Matches the size of the task.",
    call_id="route",
):
    return call(
        "submit_route",
        {"destination": destination, "verification": verification, "reason": reason},
        call_id=call_id,
    )


def _report(status="done", *, call_id="report", evidence=(), used=None):
    return call(
        "submit_report",
        {
            "status": status,
            "summary": "Inventory checked.",
            "evidence": list(evidence),
            "notes": [],
            "ratings": [],
        },
        call_id=call_id,
        used=used,
    )


def _edit(call_id="edit"):
    return call(
        "create_file", {"file_path": "marker.txt", "content": "route test"}, call_id=call_id
    )


def _delegate(call_id="delegate", **kwargs):
    return call("delegate_task", _brief(**kwargs), call_id=call_id)


@pytest.mark.parametrize("enabled", [False, True])
def test_gate_off_and_legacy_writing_delegation(tmp_path, enabled):
    async def go():
        active = ("route",) if enabled else ()
        async with _fusion(tmp_path, active=active) as (main, fake):
            legacy = call("delegate_task", LEGACY, call_id="legacy")
            await _turn(main, fake, _edit(), legacy, say("Reviewed."))
            assert "submit_route" not in {item["name"] for item in fake.requests[0]["tools"]}
            assert not (main.project / "marker.txt").exists() and not main.agents
            assert "no tool named" in _output(main, "legacy")

    asyncio.run(go())


UNIT_GATES = ("unit_plan", "v3", "route", "acceptance", "brief", "report", "inject")


def _unit(name="stock", **overrides):
    return {
        "id": name,
        "task": "Repair the stock count.",
        "basis": "One calculation affects the exported count.",
        "paths": ["stock.txt"],
        "acceptance": "Count equals four.",
        "J": 4,
        "I": 4,
        "C": 4,
        "review_required": True,
        **overrides,
    }


def test_unit_contract_uses_a_plan_budget_not_a_per_unit_step_request():
    from desktop.core.fusion.planning import UNIT_CONTRACT, unit_facts

    assert "data.budget" in UNIT_CONTRACT and "computes unit steps" in UNIT_CONTRACT
    facts, budget = unit_facts({"units": [_unit()], "budget": {"turns": 20}})
    assert budget["turns"] == 20 and "budget" not in facts[0]
    with pytest.raises(ValueError, match="Unknown unit field"):
        unit_facts({"units": [_unit(budget={"turns": 20})]})


async def _prepare_single(main, fake):
    from tests.test_fusion_debate_runtime import _declare

    main.mode = "spec"
    await _turn(
        main,
        fake,
        _declare("simple", "plan"),
        call(
            "submit_work_plan",
            {"data": {"units": [_unit(review_required=False)]}},
            call_id="unit-plan",
        ),
        call("submit_plan", {"plan": "Check the stock file."}),
    )
    assert "validated" in _output(main, "unit-plan")
    return next(iter(main._fusion.registry.plans.values()))["cases"]["stock"]


def _write(name, call_id):
    return call("create_file", {"file_path": name, "content": "route test"}, call_id=call_id)
