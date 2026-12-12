# --------------------------------------------------------------------------
# Info      :   Exercise per-expert allowances, accounting and work-order continuation.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Use local session fixtures and synthetic usage only.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry
from desktop.setting.profile import settings_from_dict, settings_to_dict


def test_legacy_limits_are_not_grants_and_accounting_survives_a_rewrite(tmp_path):
    profile = settings_from_dict(
        {"fusion_max_tokens": 1, "fusion_max_calls": 1, "fusion_max_seconds": 45}
    )
    settings = settings_to_dict(profile)
    assert settings["fusion_max_seconds"] == 45
    assert "fusion_max_tokens" not in settings and "fusion_max_calls" not in settings

    worker = "chatgpt:worker"
    policy = Policy("chatgpt:main", (worker,), "chatgpt:light", max_seconds=45)
    old = FusionRegistry(tmp_path, policy).to_json()
    old.update(calls=2, tokens=21, unmetered=True, hadUnknown=True)
    old["policy"].update(maxCalls=1, maxTokens=1)
    team = FusionRegistry.from_json(tmp_path, old)
    first, second = (
        team.assign_workstream(name, (name,), worker, "worker")
        for name in ("inventory", "payments")
    )
    team.begin(first.id)
    team.begin(second.id)
    team.finish(first.id, status="done", tokens=None)
    team.finish(second.id, status="done", tokens=10)
    rewritten = team.to_json()
    assert rewritten["calls"] == 4 and rewritten["tokens"] == 31
    assert rewritten["policy"]["maxCalls"] == rewritten["policy"]["maxTokens"] == 0
    assert rewritten["unmetered"] is False
    assert FusionRegistry.from_json(tmp_path, rewritten).policy == policy
    for field in ("maxCalls", "maxTokens"):
        del old["policy"][field]
    assert FusionRegistry.from_json(tmp_path, old).policy == policy
