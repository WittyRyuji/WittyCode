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

from core.fusion import verification_case as ledger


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
