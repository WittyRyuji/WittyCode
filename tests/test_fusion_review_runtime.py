# --------------------------------------------------------------------------
# Info      :   Test fixed-seat reasoning against identity defaults.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fixed-seat reasoning is independent of retired route scoring and delegation verdicts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry
from core.session.view.transcript import Transcript
from core.fusion.team.assembly import FusionTeam

pytestmark = pytest.mark.fusion_gates


def _runtime(tmp_path, preference=50, reasoning=None, **gate_overrides):
    policy = Policy(
        "chatgpt:main", ("chatgpt:worker",), "chatgpt:light", 0, 0, 60, preference, reasoning or {}
    )
    registry = FusionRegistry(tmp_path, policy)
    settings = SimpleNamespace(
        fusion_steps_min=4,
        fusion_steps_min_adaptive=True,
        fusion_steps_max=200,
        fusion_steps_max_adaptive=True,
        max_steps=1000,
        fusion_gates=dict(gate_overrides),
    )
    manager = SimpleNamespace(
        settings=settings,
        model_info=lambda native: SimpleNamespace(efforts=("low", "medium", "high", "max")),
    )
    parent = SimpleNamespace(
        manager=manager,
        project=tmp_path,
        session_id="fusion-review",
        saved=SimpleNamespace(origin={}, plan={}, goal={}),
    )
    return FusionTeam(
        parent, registry, transcript_factory=Transcript, owner="fusion-review-test", main_tokens=0
    )


def test_a_seated_expert_takes_the_seat_reasoning_before_the_identity_default(tmp_path):
    rt = _runtime(tmp_path, reasoning={"light:chatgpt:light": "low", "main:chatgpt:main": "max"})
    profile = SimpleNamespace(reasoning="low")  # the identity's declared default
    assert (
        rt.experts.expert_effort(
            SimpleNamespace(model="chatgpt:main", role="worker", seat="L1"), profile
        )
        == "max"
    ), "the seat wins over the identity's reasoning"
    assert (
        rt.experts.expert_effort(
            SimpleNamespace(model="chatgpt:light", role="light", seat=""), profile
        )
        == "low"
    ), "unseated experts keep the identity default"
