# --------------------------------------------------------------------------
# Info      :   Withdraw a submitted SDK input from ordinary and Fusion native sessions in Electron.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Test-owned v2 peer, profiles and synthetic attachments; no native account or model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import base64
import json
import os
from pathlib import Path

import pytest

from tests.electron_support import open_rig, run
from tests.fusion_backend_support import configure
from tests.test_app_fusion_e2e import build_page, select_fusion
from tests.test_factory import engine_for, peer_requests
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui


@pytest.mark.fusion_gates("v3")
@pytest.mark.parametrize("fusion", [False, True])
def test_factory_sdk_input_can_be_withdrawn_without_stopping_the_live_turn(tmp_path, fusion):
    async def scenario():
        engine, _, _ = engine_for(tmp_path, peer="fake_factory_v2.py")
        rig = await open_rig(tmp_path, page_file=build_page(tmp_path), factory_engine=engine)
        try:
            model = "factory:demo-model"
            await wait_for(lambda: rig.core.catalog.find(model))
            if fusion:
                await configure(rig.core, {"factory": model}, "factory", "factory", "factory")
                await rig.reload()
                await select_fusion(rig)
            else:
                await rig.click(".chip-model")
                await rig.click_text(".menu-item", "Factory V2 Demo")
            await rig.send("[hold] [notice] original native request")
            await wait_for(lambda: bool(rig.core.order) and rig.core.order[0].controller.busy)
            session = rig.core.order[0]
            controller = session.controller
            await wait_for(
                lambda: controller.native_seat.acp is not None and controller.native_seat.acp.active
                if fusion
                else controller.history_ready
            )
            await rig.wait_text(".transcript", "Synthetic native notice")
            await rig.wait_text(".transcript", "The native turn is still running.")
            handle = controller.execution
            native_id = controller.native_seat.acp.session if fusion else controller.session_id
            await rig.core.call(
                "attachments.add",
                {
                    "id": session.cid,
                    "files": [
                        {
                            "name": "synthetic-note.txt",
                            "data": base64.b64encode(b"synthetic attachment").decode(),
                        }
                    ],
                },
            )
            await rig.focus_composer()
            await rig.type("[queued] withdraw only this SDK input")
            await rig.press("Enter", modifiers=2)
            await rig.wait_for(".native-retract")
            await wait_for(
                lambda: any(
                    row.get("method") == "session/prompt"
                    and "withdraw only this SDK input" in str(row.get("params"))
                    for row in peer_requests(tmp_path / "peer")
                )
            )
            variant = "fusion" if fusion else "ordinary"
            await rig.shot(
                ".transcript",
                Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
                / ("factory-v2-pending-" + variant + ".png"),
            )
            await rig.click(".native-retract")
            await rig.wait_for(".native-retract", 0)
            await wait_for(
                lambda: not any(
                    block.kind == "user" and block.steer
                    for block in controller.transcript.active_turn.blocks
                )
            )
            assert (
                await rig.js("document.querySelector('.input').value")
                == "[queued] withdraw only this SDK input"
            )
            assert "synthetic-note.txt" in await rig.text(".composer-wrap")
            await rig.wait_text(".transcript", "引导已撤回")
            assert "Request cancelled" not in await rig.text(".transcript")
            assert controller.busy and controller.execution is handle and not handle.done()
            assert not any(
                row.get("method") == "session/cancel"
                and row.get("params", {}).get("sessionId") == native_id
                for row in peer_requests(tmp_path / "peer")
            )
            await rig.shot(
                ".main",
                Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
                / ("factory-v2-withdrawn-" + variant + ".png"),
            )
            prefix = []
            if fusion:
                await rig.focus_composer()
                await rig.press("a", modifiers=2)
                await rig.type("[partial-output] retain a provisional native message")
                await rig.press("Enter", modifiers=2)
                await wait_for(
                    lambda: any(
                        part.get("text") == "obsolete"
                        for row in controller.saved.items
                        for part in row.get("content", [])
                    )
                )
                await controller.checkpoints.durable(required=True)
                prefix = json.loads(json.dumps(controller.saved.items))
                assert not controller.archive_mirror.broken
            await rig.focus_composer()
            await rig.press("a", modifiers=2)
            await rig.type("[finish] complete the original turn")
            await rig.press("Enter", modifiers=2)
            await wait_for(lambda: not controller.busy)
            assert await handle.wait() == (0, "done")
            assert controller.transcript.turns[-1].status.value == "done"
            await rig.wait_text(".transcript", "Factory v2 answer")
            assert "obsolete" not in await rig.text(".transcript")
            if fusion:
                from core.prompt.history import replayable

                def check_history(saved):
                    visible = replayable(saved.items)
                    answers = [
                        row
                        for row in visible
                        if row.get("type") == "message" and row.get("role") == "assistant"
                    ]
                    thoughts = [row for row in visible if row.get("type") == "reasoning"]
                    assert len(answers) == len(thoughts) == 1
                    assert answers[0]["content"][0]["text"] == "Factory v2 answer"
                    assert thoughts[0]["summary"][0]["text"] == "Factory v2 reasoning"
                    assert answers[0]["id"] != thoughts[0]["id"]
                    assert "obsolete" not in json.dumps(visible)
                    assert "withdraw only this SDK input" not in json.dumps(saved.items)
                    assert saved.items[: len(prefix)] == prefix

                check_history(controller.saved)
                assert not controller.archive_mirror.broken
                await controller.close()
                reopened = await controller.manager.open_saved(
                    controller.project, controller.session_id
                )
                try:
                    check_history(reopened.saved)
                finally:
                    await reopened.close()
        except AssertionError:
            print(await rig.text("body"))
            print("peer methods:", [row.get("method") for row in peer_requests(tmp_path / "peer")])
            await rig.shot(
                ".main",
                Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
                / ("factory-v2-failure-" + ("fusion" if fusion else "ordinary") + ".png"),
            )
            raise
        finally:
            await rig.finish()

    run(scenario(), timeout=120)
