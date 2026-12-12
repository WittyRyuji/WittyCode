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

from core.fusion import FusionError, FusionTeam, Policy, session_policy
from core.fusion.errors import WittyFusionError
from core.fusion.team.registry import FusionRegistry
from core.session.view.transcript import Transcript
from desktop.setting.profile import settings_from_dict


def test_public_session_policy_snapshots_the_selected_seats_and_reports_invalid_settings():
    settings = settings_from_dict({})
    settings.fusion_main = "chatgpt:main"
    settings.fusion_workers = ["factory:worker"]
    settings.fusion_lights = ["devin:small", "chatgpt:other"]
    settings.fusion_reasoning = {"worker:factory:worker": "medium"}
    policy = session_policy(settings)
    settings.fusion_workers.clear()
    settings.fusion_lights.reverse()
    settings.fusion_reasoning.clear()
    assert policy.main == "chatgpt:main" and policy.workers == ("factory:worker",)
    assert policy.lights == ("devin:small", "chatgpt:other")
    assert policy.reasoning == {"worker:factory:worker": "medium"}
    with pytest.raises(WittyFusionError) as failure:
        session_policy(settings)
    assert failure.value.reason == "fusion.policy.invalid" and failure.value.sent == "no"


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
    team = FusionTeam(parent, restored, transcript_factory=Transcript)
    view = team.agents[expert.id]
    assert isinstance(view.transcript, Transcript) and not view.transcript.turns
    assert view.controller is None
    snapshot = json.loads(team.packet.context_snapshot())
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
