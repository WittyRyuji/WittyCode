# --------------------------------------------------------------------------
# Info      :   Tests of fusion recovery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-27
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.fusion import case_budget
from core.fusion import recovery_ledger as recovery
from core.fusion import verification_case as ledger
from tests.chatgpt_support import finish_turn
from tests.fake_responses import say
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _output, _turn
from tests.test_fusion_route_runtime import UNIT_GATES


def test_manual_resume_inherits_a_simple_execution(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            await _turn(main, fake, _declare("simple", "execute"), say("Partial details."))
            original = main.saved.turns[-1]
            fake.script(
                _declare("complex", "execute", call_id="new-declaration"), say("More details.")
            )
            assert main.send_prompt("继续")
            await finish_turn(main)
            resumed = main.saved.turns[-1]
            assert resumed.fusion_task == original.fusion_task and resumed.fusion_kind == "simple"
            assert not resumed.fusion_plan and not main.active_team.registry.plans
            assert "continue" in _output(main, "new-declaration").lower()
            fake.script(say("More on the original task."))
            assert main.send_prompt("继续")
            await finish_turn(main)
            assert "Original task: Check the inventory." in str(fake.requests[-1]["input"])

    asyncio.run(go())


def test_reopening_a_frozen_unit_keeps_the_reservation_without_running_it(tmp_path):
    from copy import deepcopy

    from core.fusion.recovery import resume_targets

    async def scenario():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            await _turn(main, fake, _declare("simple", "execute"), say("Partial details."))
            record = main.saved.turns[-1]
            unit = {
                "roster": {"worker": {"model": "demo"}},
                "deps": [],
                "budget": {"high": 6, "seconds": 12},
            }
            spec = {"format": 1, "goal": "Count items", "budget": {}, "units": {"item": unit}}
            key = ledger.digest(spec)
            plan = {
                "spec": spec,
                "cases": {"item": {**ledger.new_case(), "reserved": 3}},
                "activated": True,
            }
            expected = deepcopy(plan)
            main.active_team.registry.plans[key] = plan
            record.fusion_kind, record.fusion_plan, record.fusion_recovery = "complex", key, True
            main.saved.origin["fusionResumeFocus"] = {
                "task": record.fusion_task,
                "plan": key,
                "after": record.start,
                "armed": True,
            }
            main.active_team._checkpoint()
            before = len(fake.requests)
            await main.manager.close(main)
            restored = await main.manager.open_saved(main.project, main.session_id)
            try:
                await asyncio.sleep(0)
                assert restored.execution is None and not restored.agents
                assert restored.active_team.registry.plans[key] == expected
                assert restored.saved.fusion["unitPlans"][key] == expected
                assert resume_targets(restored.saved) == (None, ())
                assert restored.send_prompt("continue") and restored.fusion_resume_waiting
                assert restored.execution is None and len(fake.requests) == before
                assert restored.cancel_waiting_fusion()
                restored.saved.plan = {"status": "pending", "id": "old", "text": "Count items"}
                restored.saved.origin["fusionWorkPlan"] = {
                    "plan": "old",
                    "workplan": {"frozen": key},
                }
                restored.mode = "spec"
                assert (
                    not restored.approve_plan("old") and restored.saved.plan["status"] == "pending"
                )
                assert restored.execution is None and len(fake.requests) == before
            finally:
                await restored.close()

    asyncio.run(scenario())


def test_adaptive_quote_adds_only_shortfall_without_resetting_accounting():
    unit = {
        "budget": {
            "steps": 50,
            "high": 50,
            "hard_steps": 50,
            "seconds": 60,
            "hard_seconds": 60,
            "adaptive_steps": True,
            "adaptive_seconds": False,
        }
    }
    case = ledger.new_case()
    case.update(spent={"worker": 45}, history=[{"stage": "worker", "steps": 45, "seconds": 5}])
    for original, source in [("adaptive", "adaptive"), (50, "fixed"), (None, "unknown")]:
        grant, changes = case_budget.reforecast(
            case, unit, "worker", {"turns": original}, {"steps": 50}, step_cap=80, seconds_cap=60
        )
        assert changes == {
            "steps": {"old": 50, "new": 95, "needed": 50, "left": 5, "source": source}
        }
        assert grant["steps"] == 50 and case["spent"] == {"worker": 45}
    assert unit["budget"]["hard_steps"] == 50


def test_wait_bounds_do_not_create_an_unlimited_model_poll():
    owner = {"revision": 1, "next": "runner"}
    for index in range(2):
        owner["externalWait"] = recovery.wait_record(owner, 10, now=100 + index)
        assert owner["externalWait"]["until"] == 110 + index
    assert recovery.wait_record(owner, 10, now=102) is None
    assert recovery.wait_record({}, float("nan")) is None
    assert recovery.wait_record({}, 3600) is None
