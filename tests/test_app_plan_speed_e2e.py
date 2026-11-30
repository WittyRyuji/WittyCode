"""Choose a ChatGPT subscription speed in the real Qt composer against a loopback service."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.chatgpt_support import ACCESS_TOKEN, make_engine
from tests.e2e_support import open_rig
from tests.fake_responses import DEFAULT_MODELS, FakeResponses, say
from tests.ui_support import run

pytestmark = pytest.mark.ui


def test_the_composer_sends_the_speed_selected_on_the_landing_page_and_in_the_open_session(qapp, loop, tmp_path):
    async def scenario():
        sol, luna, _ = DEFAULT_MODELS
        with FakeResponses(models=[{**sol, "service_tiers": ["priority", "ultrafast"]}, luna], token=ACCESS_TOKEN) as fake:
            fake.script(say("First answer."), say("Second answer."), say("Third answer."))
            engine = make_engine(tmp_path, fake)
            rig = await open_rig(tmp_path, chatgpt_engine=engine)
            try:
                await rig.click(".chip-model")
                await rig.wait_text(".menu-label", "GPT-6.1-Sol · Ultrafast")
                labels = await rig.texts(".menu-label")
                assert [label for label in labels if label.startswith("GPT-")] == [
                    "GPT-6.1-Sol · 普通", "GPT-6.1-Sol · Fast", "GPT-6.1-Sol · Ultrafast", "GPT-6-Luna",
                ]
                await rig.wait_text(".menu-desc", "可能消耗更多套餐额度")
                if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                    await rig.shot(".menu", Path(evidence) / "chatgpt-plan-speeds.png")
                await rig.click_text(".menu-label", "GPT-6.1-Sol · Ultrafast")
                await rig.wait_text(".chip-model .chip-v", "GPT-6.1-Sol · Ultrafast")
                await rig.send("First message.")
                await rig.wait_text(".text-block", "First answer.")
                await rig.wait_for(".send.stop", 0)
                await rig.wait_text(".chip-model .chip-v", "GPT-6.1-Sol · Ultrafast")

                await rig.click(".chip-model")
                await rig.click_text(".menu-label", "GPT-6.1-Sol · Fast")
                await rig.wait_text(".chip-model .chip-v", "GPT-6.1-Sol · Fast")
                await rig.send("Second message.")
                await rig.wait_text(".text-block", "Second answer.")
                await rig.wait_for(".send.stop", 0)

                await rig.click(".chip-model")
                await rig.click_text(".menu-label", "GPT-6.1-Sol · 普通")
                assert await rig.text(".chip-model .chip-v") == "GPT-6.1-Sol"
                await rig.send("Third message.")
                await rig.wait_text(".text-block", "Third answer.")
                await rig.wait_for(".send.stop", 0)
                assert [request.get("service_tier") for request in fake.requests] == ["ultrafast", "priority", None]
                assert len({header["session_id"] for header in fake.headers}) == 1
                assert await rig.count(".tab") == 1
            finally:
                await rig.finish()

    run(loop, scenario())
