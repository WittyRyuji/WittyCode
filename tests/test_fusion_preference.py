# --------------------------------------------------------------------------
# Info      :   Fusion's model-selection preference is session-scoped, without new-session budget…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fusion's model-selection preference is session-scoped, without new-session budget caps."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core.fusion.team.policy import FusionError, Policy
from core.fusion.team.registry import FusionRegistry
from core.fusion.team.assembly import FusionTeam
from desktop.setting.profile import settings_from_dict


def test_unlimited_calls_and_preference_round_trip(tmp_path):
    policy = Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:small", 0, 0, 60, 75)
    registry = FusionRegistry(tmp_path, policy)
    expert = registry.assign("src", "chatgpt:worker", "worker")
    for _ in range(10):
        registry.begin(expert.id)
        registry.finish(expert.id, status="done", tokens=None)
    restored = FusionRegistry.from_json(tmp_path, json.loads(json.dumps(registry.to_json())))
    assert restored.policy.preference == 75 and restored.calls == 10
    parent = SimpleNamespace(
        session_id="fusion-preference", saved=SimpleNamespace(origin={}, plan={}, goal={})
    )
    snapshot = json.loads(FusionTeam(parent, restored).packet.context_snapshot())
    assert snapshot["max_calls"] is None and snapshot["max_tokens"] is None
    restored.begin(expert.id)  # unknown usage does not impose a hidden budget
    legacy = policy.to_json()
    del legacy["preference"]
    assert Policy.from_json(legacy).preference == 50
    for invalid in (-1, 101, True, 1.5, "50"):
        with pytest.raises(FusionError):
            Policy("chatgpt:main", ("chatgpt:worker",), "chatgpt:small", 0, 0, 60, invalid)


def test_invalid_saved_preferences_do_not_become_instructions():
    for value in (-1, 101, True, None, 1.5, "50"):
        assert settings_from_dict({"fusion_preference": value}).fusion_preference == 50
