# --------------------------------------------------------------------------
# Info      :   Choose a ChatGPT subscription speed in the real Electron composer against a…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-30
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Choose a ChatGPT subscription speed in the real Electron composer against a loopback service."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


from tests.chatgpt_support import ACCESS_TOKEN, finish_turn, make_desktop_engine
from tests.electron_support import open_rig, run
from tests.fake_responses import DEFAULT_MODELS, FakeResponses, say
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def test_the_composer_sends_the_speed_selected_on_the_landing_page_and_in_the_open_session(
    tmp_path,
):
    async def scenario():
        sol, luna, _ = DEFAULT_MODELS
        models = [
            {
                **sol,
                "slug": "gpt-6.2-sol",
                "display_name": "GPT-6.2-Sol",
                "service_tiers": ["priority", "ultrafast"],
            },
            {
                "slug": "gpt-6.2-astra",
                "display_name": "GPT-6.2-Astra",
                "service_tiers": ["priority"],
            },
            {
                "slug": "gpt-6.1-terra",
                "display_name": "GPT-6.1-Terra",
                "service_tiers": ["priority"],
            },
            {**luna, "service_tiers": ["priority"]},
        ]
        with FakeResponses(models=models, token=ACCESS_TOKEN) as fake:
            fake.script(say("First answer."), say("Second answer."), say("Third answer."))
            engine = make_desktop_engine(tmp_path, fake)
            rig = await open_rig(tmp_path, chatgpt_engine=engine)
            try:
                ultra, fast, ordinary = "GPT-6.2-Sol  UltraFast", "GPT-6.2-Sol  Fast", "GPT-6.2-Sol"
                await rig.click(".chip-model")
                await rig.wait_text(".menu-label", ultra)
                labels = await rig.texts(".menu-label")
                assert [label for label in labels if label.startswith("GPT-")] == [
                    ordinary,
                    fast,
                    ultra,
                    "GPT-6.2-Astra",
                    "GPT-6.2-Astra  Fast",
                    "GPT-6.1-Terra",
                    "GPT-6.1-Terra  Fast",
                    "GPT-6-Luna",
                    "GPT-6-Luna  Fast",
                ]
                assert await rig.count(".menu-label .label-suffix") == 5
                assert await rig.js("""[...document.querySelectorAll('.menu-label .label-suffix')].every(suffix => {
                    const style = getComputedStyle(suffix);
                    return style.fontStyle === 'italic' && style.fontWeight === '400' && style.whiteSpace === 'pre'
                        && getComputedStyle(suffix.parentElement).fontWeight === '600';
                })""")
                await rig.wait_text(".menu-desc", "可能消耗更多套餐额度")
                if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                    await rig.shot(".menu", Path(evidence) / "chatgpt-plan-speeds.png")
                await rig.click_text(".menu-label", ultra)
                await rig.wait_text(".chip-model .chip-v", ultra)
                assert await rig.js("""(() => {
                    const style = getComputedStyle(document.querySelector('.chip-model .label-suffix'));
                    return style.fontStyle === 'italic' && style.fontWeight === '400' && style.whiteSpace === 'pre';
                })()""")
                await rig.send("First message.")
                await rig.wait_text(".text-block", "First answer.")
                await rig.wait_for(".send.stop", 0)
                await rig.wait_text(".chip-model .chip-v", ultra)

                await rig.click(".chip-model")
                await rig.click_text(".menu-label", fast)
                await rig.wait_text(".chip-model .chip-v", fast)
                await rig.send("Second message.")
                await rig.wait_text(".text-block", "Second answer.")
                await rig.wait_for(".send.stop", 0)

                await rig.click(".chip-model")
                await rig.click_text(".menu-label", ordinary)
                await wait_for(
                    lambda: rig.js(
                        f"document.querySelector('.chip-model .chip-v').textContent === '{ordinary}'"
                    )
                )
                await rig.send("Third message.")
                await rig.wait_text(".text-block", "Third answer.")
                await rig.wait_for(".send.stop", 0)
                assert [request.get("service_tier") for request in fake.requests] == [
                    "ultrafast",
                    "priority",
                    None,
                ]
                assert {request["model"] for request in fake.requests} == {"gpt-6.2-sol"}
                assert fake.title_requests and all(
                    "service_tier" not in request for request in fake.title_requests
                )
                assert len({header["session_id"] for header in fake.headers}) == 1
                assert await rig.count(".tab") == 1
            finally:
                await rig.finish()

    run(scenario())


def test_speed_options_in_defaults_fusion_settings_and_an_active_fusion_session(tmp_path):
    async def scenario():
        sol, luna, _ = DEFAULT_MODELS
        models = [
            {
                **sol,
                "slug": "gpt-6.2-sol",
                "display_name": "GPT-6.2-Sol",
                "service_tiers": ["priority", "ultrafast"],
            },
            {**luna, "service_tiers": ["priority"]},
        ]
        with FakeResponses(models=models, token=ACCESS_TOKEN) as fake:
            fake.script(say("Fusion first turn."), say("Fusion next turn."))
            rig = await open_rig(tmp_path, chatgpt_engine=make_desktop_engine(tmp_path, fake))
            try:
                fast, ultra, light = (
                    "GPT-6.2-Sol  Fast",
                    "GPT-6.2-Sol  UltraFast",
                    "GPT-6-Luna  Fast",
                )
                await rig.press(",", modifiers=2)
                await rig.click_text(".snav", "会话")
                default = ".sessions-columns section:first-child .selectbox"
                await rig.click(default)
                await rig.wait_text(".menu-label", ultra)
                if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                    await rig.shot(".menu", Path(evidence) / "plan-speed-default-settings.png")
                await rig.click_text(".menu-label", fast)
                await rig.wait_text(default, fast)
                assert rig.core.settings.default_model == "chatgpt:gpt-6.2-sol@priority"

                await rig.click_text(".snav", "Fusion")
                for role, choice in (("main", ultra), ("worker", light), ("light", light)):
                    picker = (
                        f'.fusion-model-row[data-role="{role}"] .fusion-model-picker .selectbox'
                    )
                    await rig.click(picker)
                    await rig.wait_text(".menu-label", choice)
                    await rig.click_text(".menu-label", choice)
                    await rig.wait_text(picker, choice)
                assert rig.core.settings.fusion_main == "chatgpt:gpt-6.2-sol@ultrafast"
                assert (
                    rig.core.settings.fusion_workers
                    == rig.core.settings.fusion_lights
                    == ["chatgpt:gpt-6-luna@priority"]
                )
                if evidence:
                    await rig.shot(
                        ".fusion-seats", Path(evidence) / "plan-speed-fusion-settings.png"
                    )

                await rig.click('.settings-body button[aria-label="关闭"]')
                await rig.click(".chip-model")
                await rig.click_text(".menu-item .menu-label", "Fusion")
                await rig.send("First question.")
                await rig.wait_text(".transcript", "Fusion first turn.")
                controller = rig.core.order[0].controller
                sid = controller.session_id
                await finish_turn(controller)
                await rig.wait_for(".chip-model:not(:disabled)")
                await rig.click(".chip-model")
                await rig.wait_text(".menu-head", "Fusion 主模型速度")
                if evidence:
                    await rig.shot(".menu", Path(evidence) / "plan-speed-fusion-session.png")
                await rig.click_text(".menu-label", fast)
                await wait_for(
                    lambda: controller._fusion.registry.policy.main
                    == "chatgpt:gpt-6.2-sol@priority"
                )
                assert await rig.text(".chip-model .chip-v") == "Fusion"
                await rig.send("Second question.")
                await rig.wait_text(".transcript", "Fusion next turn.")
                await finish_turn(controller)
                assert controller.session_id == sid and not controller.saved.compaction
                assert [(r["model"], r["service_tier"]) for r in fake.requests] == [
                    ("gpt-6.2-sol", "ultrafast"),
                    ("gpt-6.2-sol", "priority"),
                ]
            finally:
                await rig.finish()

    run(scenario())
