# --------------------------------------------------------------------------
# Info      :   Sign in to a fake Grok subscription through the real Electron and React page and…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Sign in to a fake Grok subscription through the real Electron and React page and run a Harness tool turn."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from core.provider.grok import account as grok
from core.provider.grok.transport import GrokTransport
from core.provider.api.transport import ApiTransport
from tests.electron_support import open_rig, run
from tests.chatgpt_support import make_engine
from tests.fake_responses import call, say
from tests.test_grok_subscription import (
    ACCESS,
    MODEL,
    REFRESH,
    VERIFY,
    FakeGrok,
    make_store,
    reply,
    token_reply,
)
from tests.ui_support import wait_for

pytestmark = [
    pytest.mark.ui,
    pytest.mark.skipif(sys.platform != "win32", reason="Windows current-user DPAPI"),
]


def test_grok_device_login_model_selection_harness_tools_and_logout(tmp_path, monkeypatch):
    async def scenario():
        http, pages = FakeGrok(), []
        http.auth.clear()
        http.responses = [
            say("File check"),
            call("read_file", {"file_path": "sample.txt"}),
            say("Grok saw the local file."),
        ]
        subscription = grok.GrokAccount(tmp_path / "grok.bin", open_browser=pages.append, http=http)
        providers = make_store(tmp_path)
        engine = make_engine(
            tmp_path,
            None,
            signed_in=False,
            api=ApiTransport(providers, http),
            grok=GrokTransport(subscription),
        )
        rig = await open_rig(tmp_path, chatgpt_engine=engine, providers=providers, plan=False)
        (rig.project / "sample.txt").write_text("Local sample for Grok.", encoding="utf-8")
        card = ".grok-card"

        async def capture_card(name):
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.js(
                    "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
                )
                await rig.shot(card, Path(evidence) / name)

        try:
            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.click_text(".snav", "账号与模型")
            await rig.wait_text(card, "Grok 订阅（实验性）")
            await rig.click_text(f"{card} .btn", "登录 Grok 订阅")
            await rig.wait_text(f"{card} code.selectable", "DEMO-2048")
            await rig.click_text(f"{card} .btn", "打开登录页")
            await wait_for(lambda: pages == [VERIFY, VERIFY], 5, "the browser to be reopened")
            await capture_card("grok-subscription-device-code.png")
            await rig.click_text(f"{card} .btn", "取消")
            await rig.wait_text(card, "未登录")
            assert not subscription.path.exists()

            await rig.click_text(f"{card} .btn", "登录 Grok 订阅")
            await rig.wait_text(card, "DEMO-2048")
            http.auth.set()
            await rig.wait_text(card, "已登录")
            await rig.wait_for(f'{card} .mvis[data-source="api:grok-subscription"]')
            assert (
                ACCESS.encode() not in subscription.path.read_bytes()
                and REFRESH.encode() not in subscription.path.read_bytes()
            )
            assert ACCESS not in await rig.text(card)
            await rig.press("Escape")
            await rig.wait_for(".settings", 0)

            await rig.core.call("session.new", {"projectId": str(rig.project), "autonomy": "full"})
            await rig.wait_for(".tab")
            await rig.wait_text(".statusbar .st-left", "就绪")
            await rig.click(".controls .chip", 0)
            await rig.wait_text(".menu-head", "GROK 订阅")
            await rig.click_text(".menu-item", "grok-4.7")
            await rig.wait_text(".controls .src-tag", "订阅")
            await rig.wait_for(".chip-reasoning:not(:disabled)")
            await rig.click(".chip-reasoning")
            await rig.wait_text(".menu-item", "XHigh")
            assert await rig.texts(".menu-item .menu-label") == ["Low", "Medium", "High", "XHigh"]
            await rig.click_text(".menu-item", "XHigh")
            await rig.wait_text(".chip-reasoning", "XHigh")
            await rig.send("Read sample.txt")
            await rig.wait_text(".text-block", "Grok saw the local file.")
            assert rig.core.catalog.engine_of(MODEL) == "wittyharness"
            assert len(http.inference) == 3  # title, prompt with tools, and tool output
            for method, url, headers, body in http.inference:
                assert (method, url, headers["Authorization"], body["model"]) == (
                    "POST",
                    grok.SUBSCRIPTION_URL + "/responses",
                    "Bearer " + ACCESS,
                    "grok-4.7",
                )
                assert headers["x-grok-model-override"] == "grok-4.7"
            assert [request[3]["reasoning"]["effort"] for request in http.inference[1:]] == [
                "xhigh",
                "xhigh",
            ]
            assert any(
                item.get("type") == "function_call_output"
                and "Local sample for Grok." in str(item.get("output"))
                for item in http.inference[-1][3]["input"]
            )

            await rig.press(",", modifiers=2)
            await rig.wait_for(".settings")
            await rig.core.call("settings.set", {"key": "fusionWorkers", "value": [MODEL]})
            await rig.click_text(".snav", "Fusion")
            picker = f'.fusion-model-row[data-role="worker"][data-model="{MODEL}"] .fusion-effort-picker .selectbox'
            await rig.wait_text(picker, "默认")
            await rig.click(picker)
            await rig.wait_text(".menu-item", "XHigh")
            assert await rig.texts(".menu-item .menu-label") == [
                "默认",
                "Low",
                "Medium",
                "High",
                "XHigh",
            ]
            if evidence := os.environ.get("WITTYCODE_TEST_EVIDENCE"):
                await rig.shot(".settings", Path(evidence) / "grok-fusion-effort.png")
            await rig.click_text(".menu-item", "Medium")
            await wait_for(
                lambda: rig.core.settings.fusion_reasoning.get(f"worker:{MODEL}") == "medium",
                5,
                "Fusion worker effort",
            )
            await rig.click_text(".snav", "账号与模型")
            await rig.wait_text(card, "已登录")
            await rig.click_text(f"{card} .btn", "退出登录")
            await rig.wait_text(card, "未登录")
            assert not subscription.path.exists()
            await rig.wait_for(f"{card} .mvis", 0)
            http.poll.append(token_reply())
            http.rows = reply(403, error_description=ACCESS)
            await rig.click_text(f"{card} .btn", "登录 Grok 订阅")
            await rig.wait_text(f'{card} [role="alert"]', "[403] Grok 订阅访问被拒绝")
            assert not subscription.path.exists() and ACCESS not in await rig.text(card)
            await capture_card("grok-subscription-denied.png")
        finally:
            await rig.finish()

    run(scenario())
