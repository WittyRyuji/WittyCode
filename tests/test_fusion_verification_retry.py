# --------------------------------------------------------------------------
# Info      :   A failed check recovers inside its original tool call, never by asking the main…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-25
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A failed check recovers inside its original tool call, never by asking the main model to replay the batch."""

from __future__ import annotations

import asyncio

import pytest

from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, calls, say
from tests.test_fusion_acceptance_runtime import GATES
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _manual_steps, _output, _turn
from tests.test_fusion_observer_runtime import _records
from tests.test_fusion_route_runtime import UNIT_GATES, _unit

pytestmark = pytest.mark.fusion_gates(*GATES)


def _evidence():
    return call(
        "submit_report",
        {
            "status": "done",
            "summary": "Inventory check complete.",
            "evidence": ["Listed the delivery directory: inventory.txt exists."],
        },
    )


@pytest.mark.fusion_gates
def test_queued_observer_finding_beats_check_deadline(tmp_path, monkeypatch):
    """An Observer finding recorded before the deadline must pause the same frozen checker."""

    async def go():
        async with _fusion(tmp_path, active=(*UNIT_GATES, "observer", "drive"), max_seconds=2) as (
            main,
            fake,
        ):
            rt = main._fusion
            (main.project / "inventory.txt").write_text("Stock counted.", encoding="utf-8")
            stall, held = asyncio.Event(), False
            real_observe = rt._observe_tool

            async def gated(run, task, call, outcome, kind):
                nonlocal held
                await real_observe(run, task, call, outcome, kind)
                if run.report is not None and not held:
                    held = True
                    await stall.wait()  # the fact is logged while this call is still inside run()

            monkeypatch.setattr(rt, "_observe_tool", gated)
            read = '{"file_path":"inventory.txt"}'
            batch = calls(
                [
                    ("read_file", read, "read-a", "item-a"),
                    ("read_file", read, "read-b", "item-b"),
                    ("read_file", read, "read-c", "item-c"),
                ]
            )
            check = call(
                "delegate_task",
                {"task": "Inspect the stock.", "paths": [], "acceptance": "Stock checked."},
                call_id="check",
            )
            try:
                await _turn(
                    main,
                    fake,
                    _declare(),
                    check,
                    _evidence(),
                    batch,
                    say("Paused."),
                    say("Not verified."),
                )
            finally:
                stall.set()
            case = next(iter(rt.registry.plans.values()))["cases"]["task"]
            assert held and case["next"] == "runner" and set(case["receipts"]) == {"worker"}
            assert case["history"][-1]["stop_reason"] == "Observer: repeat"
            assert "Observer: repeat. [U08]" in _output(main, "check")
            assert rt.registry.calls == 2
            (checker,) = [a for a in main.agents.values() if a.record.identity == "Runner"]
            assert [turn.status for turn in checker.controller.saved.turns] == ["interrupted"]
            (finding,) = _records(main, "finding")
            assert "Observer [repeat]" in finding.summary
            assert rt.registry.task_metrics[-1]["observer_reports"] == 1

    asyncio.run(go())


@pytest.mark.fusion_gates
def test_check_budget_bounds_model_steps_not_tool_calls(tmp_path):
    """Three calls in one model step still leave the second step available for the report."""

    async def go():
        async with _fusion(tmp_path, active=(*UNIT_GATES, "observer")) as (main, fake):
            rt = main._fusion
            _manual_steps(main, 2, 2)
            main.mode = "spec"
            unit = _unit("stock", paths=["inventory.txt"], review_required=True)
            await _turn(
                main,
                fake,
                _declare("simple", "plan"),
                call("submit_work_plan", {"data": {"units": [unit]}}),
                call("submit_plan", {"plan": "Count and verify the inventory."}),
            )
            write = call(
                "create_file",
                {"file_path": "inventory.txt", "content": "Counted."},
                call_id="write",
            )
            batch = calls(
                [
                    ("list_dir", '{"directory_path":"."}', "scan-a", "item-a"),
                    ("glob", '{"patterns":["*.txt"]}', "scan-b", "item-b"),
                    ("read_file", '{"file_path":"inventory.txt"}', "scan-c", "item-c"),
                ]
            )
            fake.script(
                call("delegate_task", {"unit": "stock"}, call_id="check"),
                write,
                _evidence(),
                batch,
                _evidence(),
                _evidence(),
                say("Finished."),
            )
            assert main.approve_plan(main.saved.plan["id"])
            await finish_turn(main)
            case = next(iter(rt.registry.plans.values()))["cases"]["stock"]
            assert case["next"] == "done", _output(main, "check")
            assert [row["stage"] for row in case["history"]] == ["worker", "runner", "review"]
            _, check, _ = case["history"]
            assert check["steps"] == check["applied_budget"]["steps"] == 2
            assert all(
                check["journal"]["calls"][cid]["status"] == "done"
                for cid in ("scan-a", "scan-b", "scan-c", "call_1")
            )
            checker = main.agents[check["expert"]]
            assert checker.record.identity == "Runner" and [
                t.status for t in checker.controller.saved.turns
            ] == ["done"]
            assert rt.registry.calls == 3 and main.saved.turns[-1].fusion_outcome == "verified"

    asyncio.run(go())
