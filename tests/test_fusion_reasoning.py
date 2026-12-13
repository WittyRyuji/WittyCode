# --------------------------------------------------------------------------
# Info      :   Fusion efforts are role/model-scoped, validated, and frozen with each new…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fusion efforts are role/model-scoped, validated, and frozen with each new conversation."""

from __future__ import annotations

import asyncio
import json

import pytest

from desktop.ui.service.platform import AppError
from core.fusion.errors import WittyFusionError
from core.fusion.team.policy import Policy
from desktop.setting.profile import load_settings, settings_from_dict, settings_to_dict
from tests.app_support import MODEL, OTHER_MODEL, ready_core
from tests.fake_responses import call


INVALID_MAPS = [
    None,
    [],
    "high",
    True,
    {MODEL: ""},
    {MODEL: False},
    {MODEL: {}},
    {"unsupported:demo": "high"},
    {"router:" + MODEL: "high"},
    {"worker:unsupported:demo": "high"},
    {"main:" + MODEL: ""},
    {MODEL: "a" * 65},
    {"api:" + "a" * 513: "low"},
    {f"chatgpt:demo-{index}": "low" for index in range(257)},
]


def test_global_and_saved_worker_pools_preserve_order_and_reject_oversized_updates(tmp_path):
    assert settings_from_dict({"fusion_workers": [MODEL, OTHER_MODEL, MODEL]}).fusion_workers == [
        MODEL,
        OTHER_MODEL,
    ]
    assert settings_from_dict({"fusion_workers": []}).fusion_workers == []
    policy = Policy(MODEL, (MODEL, OTHER_MODEL), OTHER_MODEL)
    assert Policy.from_json(policy.to_json()).workers == (MODEL, OTHER_MODEL)

    async def go():
        core, _, _, _, _ = await ready_core(tmp_path)
        try:
            for selected in ([MODEL], [OTHER_MODEL], [OTHER_MODEL, MODEL]):
                await core.call("settings.set", {"key": "fusionWorkers", "value": selected})
                assert core.settings.fusion_workers == selected
            with pytest.raises(AppError):
                await core.call(
                    "settings.set",
                    {"key": "fusionWorkers", "value": [f"chatgpt:demo-{n}" for n in range(33)]},
                )
            assert core.settings.fusion_workers == [OTHER_MODEL, MODEL]
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_settings_and_policy_copy_and_round_trip_per_model_efforts():
    levels = {MODEL: "high", OTHER_MODEL: "low", "api:demo:small": "off", "devin:demo": "dynamic"}
    restored = settings_from_dict({"fusion_reasoning": levels})
    policy = Policy(MODEL, (OTHER_MODEL,), OTHER_MODEL, reasoning=levels)
    levels[MODEL] = "low"
    assert restored.fusion_reasoning[MODEL] == policy.reasoning[MODEL] == "high"
    assert settings_from_dict(settings_to_dict(restored)).fusion_reasoning == policy.reasoning
    assert Policy.from_json(json.loads(json.dumps(policy.to_json()))).reasoning == policy.reasoning
    view = policy.to_json()
    view["reasoning"][MODEL] = "low"
    assert policy.reasoning[MODEL] == "high"
    del view["reasoning"]
    assert Policy.from_json(view).reasoning == {}
    assert settings_from_dict({}).fusion_reasoning == {}


@pytest.mark.parametrize("value", INVALID_MAPS)
def test_invalid_saved_efforts_do_not_reach_a_policy(value):
    assert settings_from_dict({"fusion_reasoning": value}).fusion_reasoning == {}
    with pytest.raises(WittyFusionError) as refusal:
        Policy(MODEL, (OTHER_MODEL,), OTHER_MODEL, reasoning=value)
    assert refusal.value.reason == "fusion.policy.invalid"


def test_setting_validates_supported_levels_before_saving_and_can_clear(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setenv("WITTYCODE_SETTINGS", str(path))

    async def go():
        core, service, _, _, _ = await ready_core(tmp_path)
        try:
            core.preferences.persist = True
            levels = {MODEL: "high", OTHER_MODEL: "low"}
            view = await core.call("settings.set", {"key": "fusionReasoning", "value": levels})
            assert view["fusionReasoning"] == load_settings(path).fusion_reasoning == levels
            before = path.read_bytes()
            for invalid in [
                *INVALID_MAPS,
                {MODEL: "ultra"},
                {OTHER_MODEL: "high"},
                {"chatgpt:missing": "low"},
            ]:
                with pytest.raises(AppError):
                    await core.call("settings.set", {"key": "fusionReasoning", "value": invalid})
                assert path.read_bytes() == before and core.settings.fusion_reasoning == levels
            # An unrelated edit can retain an older model that is temporarily missing from the catalogue.
            core.settings.fusion_reasoning["api:missing:old"] = "max"
            await core.call(
                "settings.set",
                {
                    "key": "fusionReasoning",
                    "value": {**core.settings.fusion_reasoning, MODEL: "low"},
                },
            )
            assert load_settings(path).fusion_reasoning["api:missing:old"] == "max"
            await core.call("settings.set", {"key": "fusionReasoning", "value": {}})
            assert load_settings(path).fusion_reasoning == {} and not service.requests
        finally:
            await core.shutdown()

    asyncio.run(go())
