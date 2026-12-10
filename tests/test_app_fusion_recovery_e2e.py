# --------------------------------------------------------------------------
# Info      :   Use the normal desktop bundle and Electron preload for the durable Fusion question.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-27
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Use the normal desktop bundle and Electron preload for the durable Fusion question."""

from __future__ import annotations


import pytest

from tests.electron_support import open_rig, run
from tests.fake_responses import call, fail
from tests.test_fusion_identity_runtime import LIGHT, MAIN, WORKER, _gates
from tests.test_fusion_route_runtime import UNIT_GATES
from tests.ui_support import wait_for

pytestmark = pytest.mark.ui
TURN = ".transcript > .turn:last-child"


def test_returning_a_queued_resume_does_not_continue_a_fusion_task(tmp_path):
    async def scenario():
        rig = await open_rig(tmp_path)
        try:
            settings = rig.core.settings
            settings.fusion_gates = _gates(*UNIT_GATES)
            settings.fusion_main, settings.fusion_workers, settings.fusion_light = (
                MAIN,
                [WORKER],
                LIGHT,
            )
            settings.fusion_preference = 25
            result = await rig.core.call(
                "session.new", {"projectId": str(rig.project), "fusion": True}
            )
            main = rig.core.sessions[result["id"]].controller
            await wait_for(lambda: not main.busy)
            rig.plan.script(
                [("hold", "first-failure"), *fail("invalid_request_error", "test failure")]
            )
            assert main.send_prompt("Check the inventory.")
            await wait_for(lambda: bool(rig.plan.requests))
            await rig.send("继续")
            await rig.wait_for(".qs-row", 1)
            before = len(rig.plan.requests)
            rig.plan.release("first-failure")
            await rig.wait_for(".qs-row", 0)
            assert await rig.js("document.querySelector('.input').value") == "继续"
            assert not main.fusion_resume_waiting and len(rig.plan.requests) == before
        finally:
            rig.plan.release("first-failure")
            await rig.finish()

    run(scenario())


def test_restore_error_payload_reaches_the_real_preload_and_renderer(tmp_path, monkeypatch):
    import os
    from pathlib import Path

    from core.fusion.errors import WittyFusionRestoreError

    async def scenario():
        rig = await open_rig(tmp_path)
        original = rig.core.call
        error = WittyFusionRestoreError("fusion.restore.state", detail={"line": 7})

        async def dispatch(method, params=None):
            if method == "session.new":
                raise error
            return await original(method, params)

        monkeypatch.setattr(rig.core, "call", dispatch)
        try:
            response = await rig.js("wittycode.commands['session.new']({})")
            assert response["ok"] is False
            assert response["error"]["ErrorCode"] == 422
            assert response["error"]["ErrorDetail"] == '{"line": 7}'
            await rig.send("Check synthetic inventory")
            await wait_for(
                lambda: rig.js(
                    "document.querySelector('.notice-text')?.textContent.includes('[422]')"
                )
            )
            assert not rig.plan.requests
            await rig.shot(
                ".statusbar", Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "restore-error.png"
            )
        finally:
            await rig.finish()

    run(scenario())
