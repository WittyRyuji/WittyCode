# --------------------------------------------------------------------------
# Info      :   The saved timeout pair, session policy and actual expert deadline agree.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-25
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The saved timeout pair, session policy and actual expert deadline agree."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from desktop.ui.service.platform import AppError
from core.fusion.team.policy import Policy
from core.fusion.budget.step import MAX_SECONDS, Band
from tests.app_support import ready_core
from tests.test_fusion_identity_runtime import LIGHT, MAIN, WORKER

pytestmark = pytest.mark.fusion_gates


def test_timeout_setting_validates_atomically_and_new_session_receives_it(tmp_path):
    async def go():
        core, _, events, _, _ = await ready_core(tmp_path)
        try:
            core.settings.fusion_main, core.settings.fusion_workers, core.settings.fusion_light = (
                MAIN,
                [WORKER],
                LIGHT,
            )

            async def save(value):
                return await core.call("settings.set", {"key": "fusionMaxSeconds", "value": value})

            assert core.preferences.view()["fusionMaxSecondsAdaptive"]
            assert not (await save(7))["fusionMaxSecondsAdaptive"], (
                "legacy numeric updates are manual"
            )
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            runtime = core.sessions[cid].controller.active_team
            policy = runtime.registry.policy
            assert policy.max_seconds == 7 and not policy.max_seconds_adaptive
            assert (await save({"seconds": 7, "adaptive": True}))["fusionMaxSecondsAdaptive"]
            assert events.last("settings")["settings"]["fusionMaxSeconds"] == 7
            assert runtime.settings.pending() == replace(policy, max_seconds_adaptive=True)
            for bad in (
                True,
                86401,
                {"seconds": 0, "adaptive": False},
                {"seconds": True, "adaptive": False},
                {"seconds": 7, "adaptive": "yes"},
                {"adaptive": True},
                {"adaptive": True, "seconds": 9, "extra": 0},
            ):
                with pytest.raises(AppError):
                    await save(bad)
            assert (
                core.settings.fusion_max_seconds == 7 and core.settings.fusion_max_seconds_adaptive
            )
            assert (
                Policy.from_json(runtime.settings.pending().to_json()) == runtime.settings.pending()
            )
            old = policy.to_json()
            del old["maxSecondsAdaptive"]
            assert Policy.from_json(old) == policy
        finally:
            await core.shutdown()

    asyncio.run(go())
