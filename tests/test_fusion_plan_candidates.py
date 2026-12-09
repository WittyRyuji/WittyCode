# --------------------------------------------------------------------------
# Info      :   Test fusion plan candidates.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio

from core.fusion.protocol import FusionProtocol


def test_preview_does_not_touch_store_or_driver():
    class Forbidden:
        def __getattr__(self, name):
            raise AssertionError(name)

    api = FusionProtocol(Forbidden(), Forbidden(), owner="owner", user_turn="turn")
    rows = [
        {"level": level, "model_id": str(i), "aa_index": None}
        for level, count in (("L1", 1), ("L2", 3), ("L3", 2))
        for i in range(count)
    ]
    api.plan_candidates = lambda: rows
    api.plan_quality = lambda: 50
    result = asyncio.run(api.plan_init("goal", preview=True))
    assert result == [0, {"candidates": rows}]
    assert len(result[1]["candidates"]) == 6


def test_managed_commit_requires_preview():
    api = FusionProtocol(None, None, owner="owner", user_turn="turn")
    api.plan_candidates = lambda: []
    api.plan_quality = lambda: 50
    assert asyncio.run(api.plan_init("goal"))[0] == 409
