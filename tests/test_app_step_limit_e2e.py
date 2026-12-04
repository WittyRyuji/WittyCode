# --------------------------------------------------------------------------
# Info      :   The real settings UI saves a larger budget and updates an already running own-loop…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-12
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The real settings UI saves a larger budget and updates an already running own-loop turn."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.e2e_models import new_conversation
from tests.electron_support import open_rig, run
from tests.fake_responses import call, say
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def test_the_step_limit_can_be_saved_in_settings_and_raised_while_a_turn_runs(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        rig = await open_rig(tmp_path)
        try:
            await rig.core.call(
                "settings.set",
                {
                    "key": "fusionSteps",
                    "value": {"min": 1, "max": 1, "minAdaptive": False, "maxAdaptive": False},
                },
            )
            model = await new_conversation(rig)

            async def settings() -> None:
                await rig.press(",", modifiers=2)
                await rig.wait_for(".settings")
                await rig.click_text(".snav", "会话")
                await rig.wait_for(".step-limit-setting")

            async def type_limit(text: str) -> None:
                await rig.click(".step-limit-setting input")
                await rig.press("a", modifiers=2)
                await rig.type(text)

            async def save_limit(value: int) -> None:
                await type_limit(str(value))
                await rig.click(".step-limit-setting .btn")
                await wait_for(lambda: rig.core.settings.max_steps == value)

            await settings()
            assert await rig.js("document.querySelector('.step-limit-setting input').value") == "80"
            assert "单对话不使用 Fusion 工单的步数预算" in await rig.text(".settings")
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".settings", Path(evidence) / "single-conversation-step-setting.png")
            await type_limit("0")
            assert await rig.js("document.querySelector('.step-limit-setting .btn').disabled")
            assert rig.core.settings.max_steps == 80
            await type_limit("240")
            assert rig.core.settings.max_steps == 80, (
                "typing a prefix must not change a running turn's budget"
            )
            await rig.click(".step-limit-setting .btn")
            await wait_for(lambda: rig.core.settings.max_steps == 240)
            await rig.press("Escape")
            await settings()
            assert (
                await rig.js("document.querySelector('.step-limit-setting input').value") == "240"
            )
            await save_limit(1)
            await rig.press("Escape")
            model.next(call("list_dir", {"directory_path": str(rig.project)}))
            model.next(say("continued after raising the limit"), hold=False)
            await rig.send("keep working")
            await model.asked()
            await settings()
            await type_limit("2")
            assert rig.core.settings.max_steps == 1
            await rig.click(".step-limit-setting .btn")
            await wait_for(lambda: rig.core.settings.max_steps == 2)
            await rig.press("Escape")
            model.go()
            await rig.wait_text(".text-block", "continued after raising the limit")
            await rig.wait_for(".send.stop", 0)
            assert len(model.requests) == 2 and rig.core.settings.fusion_steps_max == 1
            assert "步还没结束" not in await rig.text(".transcript")
        finally:
            await rig.finish()

    run(scenario())
