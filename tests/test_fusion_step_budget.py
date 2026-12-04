# --------------------------------------------------------------------------
# Info      :   Every delegation's step budget is resolved from the shared configured band and the…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-21
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Every delegation's step budget is resolved from the shared configured band and the task's size."""

from __future__ import annotations

import asyncio

import pytest

from desktop.app_core import AppError
from desktop.core.fusion import step_budget
from desktop.core.fusion.step_budget import Band, Side
from tests.app_support import ready_core
from tests.fake_responses import call

pytestmark = pytest.mark.fusion_gates


# --------------------------------------------------------------------------- pure helpers


def test_acceptance_items_count_discernible_list_lines():
    assert step_budget.acceptance_items("") == 0 and step_budget.acceptance_items("  ") == 0
    assert step_budget.acceptance_items("Counts match the inventory.") == 1
    assert step_budget.acceptance_items("- a passes\n- b passes") == 2
    assert step_budget.acceptance_items("1. first\n2) second\n3、third") == 3
    assert step_budget.acceptance_items("* one\n• two\n– three") == 3
    wrapped = "One long criterion\nthat keeps going on a second line."
    assert step_budget.acceptance_items(wrapped) == 1, "plain wrapped text stays one item"


def test_task_size_is_bounded_and_monotonic_in_each_signal():
    base = step_budget.task_size(paths=0, acceptance="", text="")
    assert base == 0
    bigger = step_budget.task_size(paths=1, acceptance="- a", text="x" * 1200)
    assert bigger == 1 + 0 + 1
    assert (
        step_budget.task_size(
            paths=999, acceptance="\n".join(f"{i}. x" for i in range(99)), text="x" * 99999
        )
        == 8 + 7 + 4
    )
    for paths, acceptance, text in ((0, "", ""), (2, "- a\n- b\n- c", "y" * 2500)):
        small = step_budget.task_size(paths=paths, acceptance=acceptance, text=text)
        assert small <= step_budget.task_size(paths=paths + 1, acceptance=acceptance, text=text)
        assert small <= step_budget.task_size(
            paths=paths, acceptance=acceptance + "\n- extra", text=text
        )
        assert small <= step_budget.task_size(
            paths=paths, acceptance=acceptance, text=text + "z" * 1000
        )


def test_the_adaptive_band_grows_from_16_32_and_stays_bounded():
    assert step_budget.adaptive_band(0) == (16, 32), "a minimal task suggests 16-32"
    assert step_budget.adaptive_band(4) == (32, 64)
    assert step_budget.adaptive_band(19) == (92, 184)
    assert step_budget.adaptive_band(100) == (96, 192)
    lows = [step_budget.adaptive_band(size) for size in range(20)]
    assert all(a[0] <= b[0] and a[1] <= b[1] for a, b in zip(lows, lows[1:])), "monotone in size"


@pytest.mark.parametrize(
    ("low", "high", "expected", "source"),
    [
        (Side(True, 9), Side(True, 9), (16, 32), "adaptive 16-32"),
        (Side(False, 5), Side(False, 15), (5, 15), "manual 5-15"),
        (Side(True, 9), Side(False, 60), (16, 60), "adaptive min 16 + manual max 60"),
        (Side(False, 40), Side(True, 9), (40, 40), "manual min 40 + adaptive max 40"),
    ],
)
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


def test_the_band_setting_is_saved_and_rejected_atomically(tmp_path):
    async def go():
        core, _, events, _, _ = await ready_core(tmp_path)
        view = core.settings_view()
        assert (
            view["fusionStepsMin"],
            view["fusionStepsMinAdaptive"],
            view["fusionStepsMax"],
            view["fusionStepsMaxAdaptive"],
        ) == (16, True, 32, True)
        view = await core.call(
            "settings.set",
            {
                "key": "fusionSteps",
                "value": {"min": 5, "minAdaptive": False, "max": 15, "maxAdaptive": True},
            },
        )
        assert (
            view["fusionStepsMin"],
            view["fusionStepsMinAdaptive"],
            view["fusionStepsMax"],
            view["fusionStepsMaxAdaptive"],
        ) == (5, False, 15, True)
        assert (core.settings.fusion_steps_min, core.settings.fusion_steps_max_adaptive) == (
            5,
            True,
        )
        saved = events.last("settings")["settings"]
        assert (saved["fusionStepsMin"], saved["fusionStepsMaxAdaptive"]) == (5, True)
        # A manual floor above an adaptive ceiling is allowed; only a both-manual inversion is refused.
        await core.call(
            "settings.set",
            {
                "key": "fusionSteps",
                "value": {"min": 90, "minAdaptive": False, "max": 10, "maxAdaptive": True},
            },
        )
        assert (core.settings.fusion_steps_min, core.settings.fusion_steps_max_adaptive) == (
            90,
            True,
        )
        for value in (
            {"min": 91, "minAdaptive": False, "max": 90, "maxAdaptive": False},
            {"min": 5, "minAdaptive": False, "max": 15},
            {"min": 5, "minAdaptive": False, "max": 15, "maxAdaptive": True, "extra": 1},
            {"min": 0, "minAdaptive": False, "max": 15, "maxAdaptive": False},
            {"min": 5, "minAdaptive": "yes", "max": 15, "maxAdaptive": False},
            {"min": 5.5, "minAdaptive": False, "max": 15, "maxAdaptive": False},
            "5-15",
            [5, False, 15, False],
        ):
            with pytest.raises(AppError):
                await core.call("settings.set", {"key": "fusionSteps", "value": value})
        assert (core.settings.fusion_steps_min, core.settings.fusion_steps_max_adaptive) == (
            90,
            True,
        ), "refused pairs change nothing"
        await core.shutdown()

    asyncio.run(go())


# --------------------------------------------------------------------------- curve04 pure API (new dispatch)


def test_curve04_anchor_ceilings_and_monotonicity():
    assert step_budget.curve04_ceiling(10) == 50
    assert step_budget.curve04_ceiling(35) == 90
    assert step_budget.curve04_ceiling(100) == 150
    ceilings = [step_budget.curve04_ceiling(m) for m in range(1, 201)]
    assert all(first <= second for first, second in zip(ceilings, ceilings[1:])), (
        "curve04 ceilings are monotone in m"
    )


def test_curve04_minimum_uses_the_existing_size_scale_and_normalized_difficulty():
    assert step_budget.curve04_minimum(0, 0) == 16
    assert step_budget.curve04_minimum(1, 0.5) == 25  # base 20 plus floor(20 * 0.5 / 2)
    assert step_budget.curve04_minimum(99, 0) == 92, "S is clamped to the existing 0..19 scale"
    assert step_budget.curve04_minimum(19, 1) == 138


def test_curve04_manual_min_auto_max_uses_the_actual_minimum_and_defaults_to_m_not_max():
    decision = step_budget.resolve_curve04(Side(False, 35), Side(True, 0), size=0, cap=1000)
    assert (decision.m, decision.low, decision.high, decision.steps) == (35, 35, 90, 35)
    assert decision.steps == decision.m < decision.high, (
        "an omitted steps value starts at m, not the ceiling"
    )
    assert "manual min 35" in decision.source and "adaptive max 90" in decision.source


def test_curve04_explicit_requests_clamp_inside_the_resolved_band():
    band = lambda requested: step_budget.resolve_curve04(
        Side(False, 35), Side(True, 0), size=0, cap=1000, requested=requested
    )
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
