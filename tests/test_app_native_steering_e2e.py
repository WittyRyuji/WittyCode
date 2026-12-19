# --------------------------------------------------------------------------
# Info      :   Native steering capabilities, rejected drafts and queue shortcuts in the real renderer.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Scripted ACP processes and test-owned Electron profiles only; no real model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import json
import os
from pathlib import Path

import pytest

from tests.electron_support import open_rig, run
from tests.fusion_acp_support import make_guarded_engine
from tests.fusion_backend_support import PROFILES, antigravity_peer, configure, factory_peer
from tests.test_app_fusion_e2e import build_page, select_fusion
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


def test_a_stopping_turn_keeps_one_message_and_localizes_both_steering_notices(tmp_path):
    from tests.e2e_models import new_conversation
    from tests.fake_responses import say

    async def scenario():
        rig = await open_rig(tmp_path)
        model = await new_conversation(rig)
        try:
            model.next(say("done"))
            await rig.send("first")
            await model.asked()
            tab = rig.core.order[0]
            tab.controller.transcript.mark_stopping()
            await rig.focus_composer()
            await rig.type("wait for next turn")
            await rig.click('.send[aria-label="引导"]')
            evidence = Path(os.environ.get("WITTYCODE_TEST_EVIDENCE", tmp_path))
            for state, expected in [("queued", "已改为排队"), ("waiting", "这条还在排队")]:
                if state == "waiting":
                    await rig.click('[aria-label="立即发送（交给正在运行的这一轮）"]')
                await rig.wait_text(".notice-text", expected)
                assert (
                    await rig.text(".notice-text")
                    == f"没能引导本轮：本轮正在停止。{expected}，本轮结束后发出。"
                )
                await rig.shot(".notice-text", evidence / f"steer-{state}.png")
                assert model.prompts == ["first"] and [item.text for item in tab.queue] == [
                    "wait for next turn"
                ]
            await rig.click('[aria-label="取消排队（放回输入框）"]')
            await rig.wait_for(".queue-strip", 0)
            tab.controller.transcript.clear_stopping()
        finally:
            model.go_all()
            await rig.finish()

    run(scenario())


@pytest.mark.parametrize(
    ("backend", "supported"),
    [
        ("devin", True),
        ("devin", False),
        ("factory", True),
        ("factory", False),
        ("antigravity", True),
    ],
)
def test_native_steering_capability_controls_buttons_shortcuts_and_returned_input(
    tmp_path, monkeypatch, backend, supported
):
    async def scenario():
        if backend == "antigravity":
            engine = antigravity_peer(tmp_path)
        elif backend == "devin":
            options = {} if supported else {"FAKE_DEVIN_CAPABILITIES": '{"loadSession":true}'}
            engine = make_guarded_engine(tmp_path, **options).engine
        else:
            if not supported:
                monkeypatch.setenv("FAKE_FACTORY_CAPABILITIES", '{"loadSession":true}')
            engine = factory_peer(tmp_path, monkeypatch)
        rig = await open_rig(
            tmp_path, page_file=build_page(tmp_path), **{backend + "_engine": engine}
        )
        try:
            model = backend + ":" + PROFILES[backend][0]
            await wait_for(lambda: rig.core.catalog.find(model))
            await configure(rig.core, {backend: model}, backend, backend, backend)
            await rig.core.call(
                "settings.set", {"key": "followUp", "value": "queue" if supported else "steer"}
            )
            await rig.reload()
            await select_fusion(rig)
            await rig.send("[fusion-steer][lag] wait for native input")
            await wait_for(
                lambda: bool(rig.core.order)
                and rig.core.order[0].controller.native_seat.acp is not None
                and rig.core.order[0].controller.native_seat.acp.active
            )
            main = rig.core.order[0].controller
            handle = main.execution
            assert main.can_steer is supported
            assert not await rig.exists(".plan-badge, .hint .inline-link")
            await rig.focus_composer()
            await rig.type("[fusion-refuse] return this draft" if supported else "queue this draft")
            await rig.wait_for('.send[aria-label="引导"]', 1 if supported else 0)
            placeholder = await rig.js("document.querySelector('.input').placeholder")
            assert ("引导" in placeholder) is supported
            if not supported:
                point = await rig.center('.send[aria-label="排队"]')
                await rig.mouse("mouseMoved", point)
                await rig.wait_text(".tip", "steer.not_declared")
                await rig.shot(
                    ".main",
                    Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
                    / (backend + "-steer-unsupported.png"),
                )
            await rig.press("Enter", modifiers=2)
            if supported:
                await rig.wait_text(".notice-text", "内容已放回输入框")
                assert (
                    await rig.js("document.querySelector('.input').value")
                    == "[fusion-refuse] return this draft"
                )
                await rig.focus_composer()
                await rig.press("a", modifiers=2)
                await rig.type("accepted native steering")
                await rig.press("Enter", modifiers=2)
                await rig.wait_text(".transcript", "got: accepted native steering")
                await wait_for(lambda: not main.busy)
                assert main.saved.turns[-1].status == "done"
                assert "return this draft" not in json.dumps(main.saved.items)
                await rig.shot(
                    ".main",
                    Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / (backend + "-steer-accepted.png"),
                )
            else:
                await rig.wait_text(".queue-strip", "queue this draft")
                assert not await rig.exists('[aria-label="立即发送（交给正在运行的这一轮）"]')
                assert (
                    main.execution is handle
                    and main.native_seat.acp.runner.prompt_turn.pending == 1
                )
                await rig.click('[aria-label="取消排队（放回输入框）"]')
                await rig.wait_for(".queue-strip", 0)
                assert await rig.js("document.querySelector('.input').value") == "queue this draft"
                await main.interrupt()
        finally:
            await rig.finish()

    run(scenario())
