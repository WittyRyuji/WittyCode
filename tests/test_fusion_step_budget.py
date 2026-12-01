"""The configured step band is frozen with each unit and governs actual expert attempts."""
from __future__ import annotations

import asyncio

import pytest

from desktop.core.app_core import AppError
from desktop.core.fusion import step_budget
from desktop.core.fusion.step_budget import Band, Side
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn, until
from tests.fake_responses import call, say
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _output, _turn
from tests.test_fusion_route_runtime import UNIT_GATES, _report

pytestmark = pytest.mark.fusion_gates


# --------------------------------------------------------------------------- pure helpers


def test_acceptance_items_count_discernible_list_lines():
    assert step_budget.acceptance_items("") == 0 and step_budget.acceptance_items("  ") == 0
    assert step_budget.acceptance_items("Counts match the inventory.") == 1
    assert step_budget.acceptance_items("- a passes\n- b passes") == 2
    assert step_budget.acceptance_items("1. first\n2) second\n3、third") == 3
    wrapped = "One long criterion\nthat keeps going on a second line."
    assert step_budget.acceptance_items(wrapped) == 1, "plain wrapped text stays one item"


def test_task_size_is_bounded_and_monotonic_in_each_signal():
    base = step_budget.task_size(paths=0, acceptance="", text="")
    assert base == 0
    bigger = step_budget.task_size(paths=1, acceptance="- a", text="x" * 1200)
    assert bigger == 1 + 0 + 1
    assert step_budget.task_size(paths=999, acceptance="\n".join(f"- {i}" for i in range(99)), text="x" * 99999) == 8 + 7 + 4
    for paths, acceptance, text in ((0, "", ""), (2, "- a\n- b\n- c", "x" * 2500)):
        small = step_budget.task_size(paths=paths, acceptance=acceptance, text=text)
        assert small <= step_budget.task_size(paths=paths + 1, acceptance=acceptance, text=text)
        assert small <= step_budget.task_size(paths=paths, acceptance=acceptance + "\n- a", text=text)


def test_the_adaptive_band_grows_from_16_32_and_stays_bounded():
    assert step_budget.adaptive_band(0) == (16, 32), "a minimal task suggests 16-32"
    assert step_budget.adaptive_band(4) == (32, 64)
    assert step_budget.adaptive_band(19) == (92, 184)
    assert step_budget.adaptive_band(100) == (96, 192)
    lows = [step_budget.adaptive_band(size) for size in range(20)]
    assert all(a[0] <= b[0] and a[1] <= b[1] for a, b in zip(lows, lows[1:])), "monotone in size"


@pytest.mark.parametrize(("low", "high", "expected", "source"), [
    (Side(True, 9), Side(True, 9), (16, 32), "adaptive 16-32"),
    (Side(False, 5), Side(False, 15), (5, 15), "manual 5-15"),
    (Side(True, 9), Side(False, 60), (16, 60), "adaptive min 16 + manual max 60"),
    (Side(False, 40), Side(True, 9), (40, 40), "manual min 40 + adaptive max 40"),
])
def test_resolve_band_mixes_manual_and_adaptive_sides(low, high, expected, source):
    band = step_budget.resolve_band(low, high, size=0, cap=1000)
    assert (band.low, band.high) == expected and band.source == source


def test_a_mixed_inversion_keeps_the_manual_side():
    # Adaptive ceiling 32 under a manual floor 50: the manual side wins.
    band = step_budget.resolve_band(Side(False, 50), Side(True, 9), size=0, cap=1000)
    assert (band.low, band.high) == (50, 50) and band.source == "manual min 50 + adaptive max 50"
    band = step_budget.resolve_band(Side(True, 9), Side(False, 10), size=4, cap=1000)
    assert (band.low, band.high) == (10, 10) and band.source == "adaptive min 10 + manual max 10"


def test_the_global_cap_truncates_last_and_is_named_in_the_source():
    band = step_budget.resolve_band(Side(True, 9), Side(True, 9), size=2, cap=10)
    assert (band.low, band.high) == (10, 10) and "global cap 10" in band.source
    band = step_budget.resolve_band(Side(False, 20), Side(False, 40), size=0, cap=5)
    assert (band.low, band.high) == (5, 5), "the cap wins even under a manual floor"


def test_effective_steps_clamps_the_request_and_defaults_to_the_ceiling():
    band = Band(20, 40, "x")
    assert step_budget.effective_steps(8, band) == 20
    assert step_budget.effective_steps(30, band) == 30
    assert step_budget.effective_steps(99, band) == 40
    assert step_budget.effective_steps(None, band) == 40
    assert step_budget.note(band, 8) == "x; requested 8" and step_budget.note(band, None) == "x"


# --------------------------------------------------------------------------- runtime


def _band(main, low=1, high=1, *, low_adaptive=False, high_adaptive=False):
    settings = main.manager.settings
    settings.fusion_steps_min, settings.fusion_steps_min_adaptive = low, low_adaptive
    settings.fusion_steps_max, settings.fusion_steps_max_adaptive = high, high_adaptive


def _dispatch(call_id="delegate", **facts):
    args = {"task": "Count the stock.", "paths": [], "acceptance": "Count confirmed.", **facts}
    return call("delegate_task", args, call_id=call_id)


def _frozen(plan):
    return plan["spec"]["units"]["task"]["budget"], plan["cases"]["task"]


@pytest.mark.parametrize(("manual", "cap", "expected"), [(False, 100, None), (True, 100, 5), (True, 3, 3)],
                         ids=["adaptive-start", "manual-start", "global-cap-below-floor"])
def test_frozen_budget_is_applied_to_worker_and_checker(tmp_path, manual, cap, expected):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES, max_seconds=12) as (main, fake):
            main.manager.settings.max_steps = cap
            if manual:
                _band(main, 5, 15)
            await _turn(main, fake, _declare(), _dispatch(), _report(evidence=["Counted."]),
                        _report(evidence=["Verified."]), say("Reviewed."))
            plan, = main._fusion.registry.plans.values()
            budget, case = _frozen(plan)
            if expected is None:
                assert budget["m"] >= 16 and budget["low"] == budget["m"] < budget["high"]
            else:
                assert budget["low"] == expected
                assert budget["high"] == min(cap, 15)
            if cap < 5:
                assert budget["caps"] == ("global cap 3",)
            assert case["next"] == "done", _output(main, "delegate")
            assert [row["stage"] for row in case["history"]] == ["worker", "runner"]
            assert main._fusion.registry.calls == 2
            for row in case["history"]:
                assert row["applied_budget"] == {"steps": budget["low"], "seconds": 12}
                agent = main.agents[row["expert"]]
                assert agent.record.status == "done" and agent.controller.turn_step_limit() == budget["low"]
    asyncio.run(go())


@pytest.mark.parametrize("budget", [
    "12 steps", 12, [12], None, {"steps": 0}, {"steps": "many"}, {"tokens": 5},
    {"steps": True}, {"steps": 12, "tokens": 5},
], ids=["text", "integer", "list", "null", "zero", "bad-steps", "tokens", "bool", "partial"])
def test_legacy_budget_is_refused_then_valid_dispatch_can_write(tmp_path, budget):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES, max_seconds=12) as (main, fake):
            _band(main, 5, 15)
            facts = {"paths": ["inventory.txt"], "artifacts": ["inventory.txt"]}
            write = call("create_file", {"file_path": "inventory.txt", "content": "Counted."})
            await _turn(main, fake, _declare(), _dispatch("old", **facts, budget=budget), _dispatch(**facts),
                        write, _report(evidence=["Saved the count."]), _report(evidence=["Checked the file."]),
                        say("Reviewed."))
            assert "Legacy briefs cannot execute" in _output(main, "old")
            plan, = main._fusion.registry.plans.values()
            _, case = _frozen(plan)
            assert case["next"] == "done", _output(main, "delegate")
            assert case["attempts"] == {"worker": 1, "runner": 1} and main._fusion.registry.calls == 2
            assert case["history"][0]["applied_budget"] == {"steps": 5, "seconds": 12}
            assert (main.project / "inventory.txt").read_text(encoding="utf-8") == "Counted."
    asyncio.run(go())


@pytest.mark.parametrize("field", ["steps", "seconds"])
def test_oversized_legacy_budget_is_refused_without_echoing_its_value(tmp_path, field):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            huge = 10 ** 1199
            await _turn(main, fake, _declare(), _dispatch(budget={field: huge}), say("No dispatch."))
            receipt = _output(main, "delegate")
            assert "Legacy briefs cannot execute" in receipt and str(huge) not in receipt
            assert not main._fusion.registry.plans and not main.agents and main._fusion.registry.calls == 0
    asyncio.run(go())


@pytest.mark.parametrize("limit", ["steps", "seconds"])
@pytest.mark.parametrize("lower_live_cap", [False, True])
def test_frozen_interruption_records_the_budget_limit(tmp_path, limit, lower_live_cap):
    async def go():
        steps = 5 if lower_live_cap or limit == "seconds" else 1
        seconds = 2 if limit == "seconds" else 12
        async with _fusion(tmp_path, active=UNIT_GATES, max_seconds=seconds) as (main, fake):
            _band(main, steps, steps)
            worker = call("list_dir", {"directory_path": "."}) if limit == "steps" else say("Too late.")
            fake.script(_declare(), _dispatch(), [("hold", "expert"), *worker], say("Reviewed the interruption."))
            assert main.send_prompt("Check the inventory.")
            try:
                await until(lambda: len(fake.requests) >= 3)
                agent, = main.agents.values()
                assert agent.controller.turn_step_limit() == steps
                if lower_live_cap:
                    main.manager.settings.max_steps = 1
                    assert agent.controller.turn_step_limit() == 1
                if limit == "steps":
                    fake.release("expert")
                await finish_turn(main)
            finally:
                fake.release("expert")
            plan, = main._fusion.registry.plans.values()
            budget, case = _frozen(plan)
            row, = case["history"]
            assert case["next"] == "worker" and not case["receipts"]
            assert agent.record.status == "interrupted" and main._fusion.registry.calls == 1
            assert row["applied_budget"] == {"steps": budget["steps"], "seconds": budget["seconds"]}
            assert row["stop_reason"] == ("soft limit; inspect handoff" if limit == "steps" else "time limit")
            assert limit in case["budgetReview"]["thresholds"]
            if limit == "steps":
                assert row["steps"] == 1
            else:
                detail = main._outputs.read(row["detail"])
                assert f"Applied budget: {1 if lower_live_cap else steps} steps, {seconds} seconds" in detail
    asyncio.run(go())


def test_a_larger_frozen_unit_gets_a_larger_adaptive_band(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            report = _report(evidence=["Counted."])
            await _turn(main, fake, _declare(), _dispatch("small"), report, report, say("Reviewed."))
            small_plan, = main._fusion.registry.plans.values()
            write = call("create_file", {"file_path": "a.txt", "content": "Counted."})
            await _turn(main, fake, _declare(),
                        _dispatch("large", paths=["a.txt", "b.txt", "c.txt"],
                                  acceptance="The count is correct and all three files were checked."),
                        write, report, report, say("Reviewed."))
            assert "next=done" in _output(main, "large"), _output(main, "large")
            large_plan, = [p for p in main._fusion.registry.plans.values() if p is not small_plan]
            small, small_case = _frozen(small_plan)
            large, case = _frozen(large_plan)
            assert small_case["next"] == case["next"] == "done", _output(main, "large")
            assert large["low"] > small["low"] and large["high"] > small["high"]
            assert case["history"][0]["applied_budget"]["steps"] == large["low"]
    asyncio.run(go())


def test_new_unit_uses_current_band_without_rewriting_earlier_frozen_budget(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=UNIT_GATES) as (main, fake):
            main.manager.settings.max_steps = 200
            report = _report(evidence=["Counted."])
            _band(main, 5, 15)
            await _turn(main, fake, _declare(), _dispatch("manual"), report, report, say("Reviewed."))
            first, = main._fusion.registry.plans.values()
            _band(main, 50, 9, high_adaptive=True)
            await _turn(main, fake, _declare(), _dispatch("mixed"), report, report, say("Reviewed."))
            second, = [p for p in main._fusion.registry.plans.values() if p is not first]
            for plan, low, high in [(first, 5, 15), (second, 50, step_budget.curve04_ceiling(50))]:
                budget, case = _frozen(plan)
                assert (budget["low"], budget["high"]) == (low, high)
                assert case["next"] == "done"
                assert [row["applied_budget"]["steps"] for row in case["history"]] == [low, low]
    asyncio.run(go())


def test_the_band_setting_is_saved_and_rejected_atomically(tmp_path):
    async def go():
        core, _, events, _, _ = await ready_core(tmp_path)
        view = core.settings_view()
        assert (view["fusionStepsMin"], view["fusionStepsMinAdaptive"], view["fusionStepsMax"], view["fusionStepsMaxAdaptive"]) == (16, True, 32, True)
        view = await core.call("settings.set", {"key": "fusionSteps",
                                                "value": {"min": 5, "minAdaptive": False, "max": 15, "maxAdaptive": True}})
        assert (view["fusionStepsMin"], view["fusionStepsMinAdaptive"], view["fusionStepsMax"], view["fusionStepsMaxAdaptive"]) == (5, False, 15, True)
        assert (core.settings.fusion_steps_min, core.settings.fusion_steps_max_adaptive) == (5, True)
        saved = events.last("settings")["settings"]
        assert (saved["fusionStepsMin"], saved["fusionStepsMaxAdaptive"]) == (5, True)
        # A manual floor above an adaptive ceiling is allowed; only a both-manual inversion is refused.
        await core.call("settings.set", {"key": "fusionSteps",
                                         "value": {"min": 90, "minAdaptive": False, "max": 10, "maxAdaptive": True}})
        assert (core.settings.fusion_steps_min, core.settings.fusion_steps_max_adaptive) == (90, True)
        for value in ({"min": 91, "minAdaptive": False, "max": 90, "maxAdaptive": False},
                      {"min": 5, "minAdaptive": False, "max": 15},
                      {"min": 5, "minAdaptive": False, "max": 15, "maxAdaptive": True, "extra": 1},
                      {"min": 0, "minAdaptive": False, "max": 15, "maxAdaptive": False},
                      {"min": 5, "minAdaptive": "yes", "max": 15, "maxAdaptive": False},
                      (5, 15), [5, 15, True, False]):
            with pytest.raises(AppError):
                await core.call("settings.set", {"key": "fusionSteps", "value": value})
        assert (core.settings.fusion_steps_min, core.settings.fusion_steps_max_adaptive) == (90, True), "refused pairs change nothing"
        await core.shutdown()
    asyncio.run(go())


# --------------------------------------------------------------------------- curve04 pure API (new dispatch)


def test_curve04_anchor_ceilings_and_monotonicity():
    assert step_budget.curve04_ceiling(10) == 50
    assert step_budget.curve04_ceiling(35) == 90
    assert step_budget.curve04_ceiling(100) == 150
    ceilings = [step_budget.curve04_ceiling(m) for m in range(1, 201)]
    assert all(first <= second for first, second in zip(ceilings, ceilings[1:])), "curve04 ceilings are monotone in m"


def test_curve04_minimum_uses_the_existing_size_scale_and_normalized_difficulty():
    assert step_budget.curve04_minimum(0, 0) == 16
    assert step_budget.curve04_minimum(1, 0.5) == 25  # base 20 plus floor(20 * 0.5 / 2)
    assert step_budget.curve04_minimum(99, 0) == 92, "S is clamped to the existing 0..19 scale"
    assert step_budget.curve04_minimum(19, 1) == 138


def test_curve04_manual_min_auto_max_uses_the_actual_minimum_and_defaults_to_m_not_max():
    decision = step_budget.resolve_curve04(Side(False, 35), Side(True, 0), size=0, cap=1000)
    assert (decision.m, decision.low, decision.high, decision.steps) == (35, 35, 90, 35)
    assert decision.steps == decision.m < decision.high, "an omitted steps value starts at m, not the ceiling"
    assert "manual min 35" in decision.source and "adaptive max 90" in decision.source


def test_curve04_explicit_requests_clamp_inside_the_resolved_band():
    band = lambda requested: step_budget.resolve_curve04(Side(False, 35), Side(True, 0), size=0, cap=1000,
                                                         requested=requested)
    assert band(8).steps == 35 and band(60).steps == 60 and band(200).steps == 90


def test_curve04_upper_limits_win_even_below_the_floor():
    decision = step_budget.resolve_curve04(Side(True, 0), Side(True, 0), size=0, cap=10)
    assert (decision.m, decision.low, decision.high, decision.steps) == (16, 10, 10, 10)
    assert "global cap 10" in decision.caps


def test_curve04_manual_max_is_the_selected_upper_before_global_caps():
    decision = step_budget.resolve_curve04(Side(False, 35), Side(False, 85), size=0, cap=1000)
    assert (decision.low, decision.high, decision.steps) == (35, 85, 35)
    decision = step_budget.resolve_curve04(Side(False, 35), Side(False, 85), size=0, cap=80)
    assert (decision.low, decision.high, decision.steps) == (35, 80, 35)
