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


@pytest.mark.parametrize("kind", ["permission", "question"])
def test_expert_approval_is_answered_on_main_while_it_waits_for_the_order(tmp_path, kind):
    import json
    import os
    from pathlib import Path

    from tests.fake_responses import say
    from tests.fusion_verified_support import read_constraints
    from tests.test_app_fusion_e2e import build_page, select_fusion

    async def scenario():
        rig = await open_rig(tmp_path, page_file=build_page(tmp_path))
        try:
            settings = rig.core.settings
            settings.fusion_gates = _gates("v3")
            settings.fusion_main, settings.fusion_workers, settings.fusion_light = (
                MAIN,
                [WORKER],
                LIGHT,
            )
            settings.fusion_preference = 25
            if kind == "question":
                await rig.core.call(
                    "experts.update",
                    {
                        "stableId": "Coder",
                        "markdown": "---\ntools: all\n---\nAsk about the fixture.",
                    },
                )
            (rig.project / "evidence.txt").write_text("fixture", encoding="utf-8")
            await rig.reload()
            await select_fusion(rig)
            await rig.click(".chip-permission")
            await rig.click_text(".menu-item", "询问")

            def task(body):
                output = next(
                    i["output"]
                    for i in body["input"]
                    if i.get("type") == "function_call_output" and i.get("call_id") == "plan"
                )
                assert output.startswith("["), output
                receipt = json.loads(output)
                assert receipt[0] == 0, receipt
                return receipt[1]["tasks"][0]["task_id"]

            def plan_reply(body):
                outputs = [i for i in body["input"] if i.get("type") == "function_call_output"]
                assert outputs and "skipped" in outputs[-1]["output"], outputs
                return call(
                    "plan_init",
                    {"goal": "Check a fixture", "constraints": read_constraints("Check a fixture")},
                    call_id="plan",
                )

            rig.plan.script(
                call(
                    "declare_topic",
                    {"intent": "execute", "topic": "Permission fixture", "discussion": False},
                ),
                plan_reply,
                lambda body: call("task_join", {"task_id": task(body)}, call_id="join"),
                lambda body: call(
                    "task_budget", {"task_id": task(body), "is_newrun": 1}, call_id="budget"
                ),
                lambda body: call("task_push", {"task_id": task(body)}, call_id="push"),
                call("create_file", {"file_path": "approved.txt", "content": "approved"})
                if kind == "permission"
                else call(
                    "ask_user",
                    {"questions": [{"question": "Which fixture?", "options": ["Keep", "Change"]}]},
                    call_id="question",
                ),
                call("work_order_notice", {}, call_id="waiting"),
                say("The expert write completed."),
                lambda body: call(
                    "task_get_result", {"task_id": task(body), "run_turn": 0}, call_id="result"
                ),
                say("Main checked the approved delivery."),
            )
            await rig.send("Check the permission fixture")
            await wait_for(lambda: bool(rig.plan.requests))
            main = rig.core.order[0].controller
            assert main.autonomy == "ask"
            await wait_for(lambda: main.agent_prompts() or not main.busy)
            assert main.agent_prompts(), main.saved.items
            card = ".prompt.perm" if kind == "permission" else ".prompt.ask"
            await rig.wait_for(card)
            await wait_for(
                lambda: "waiting" in main.transcript.active_turn.tools
                and main.transcript.active_turn.tools["waiting"].status == "running"
            )
            assert not (rig.project / "approved.txt").exists()
            await rig.shot(card, Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / f"expert-{kind}.png")
            if kind == "question":
                await rig.click_text(card + " .opt", "Keep")
            await rig.click(card + " .btn.primary")
            await rig.wait_for(card, 0)
            await rig.wait_text(".transcript", "Main checked the approved delivery.")
            await wait_for(lambda: not main.busy)
            if kind == "permission":
                assert (rig.project / "approved.txt").read_text() == "approved"
            else:
                from tests.test_fusion_identity_runtime import _output

                child = next(view.controller for view in main.agents.values())
                assert "Keep" in _output(child, "question")
            assert main.saved.turns[-1].status == "done"
        finally:
            await rig.finish()

    run(scenario())


def test_failed_restore_and_linked_head_keep_their_fusion_source(tmp_path):
    import os
    from pathlib import Path
    from types import SimpleNamespace

    from core.fusion.team.policy import Policy
    from core.fusion.team.registry import FusionRegistry
    from core.session.record.indexed import IndexedSessionStore
    from core.session.state import SessionState
    from desktop.setting.profile import AppSettings
    from tests.app_support import MODEL, OTHER_MODEL, save_conversation
    from tests.devin_support import make_engine as make_devin

    project = (tmp_path / "proj").resolve()
    project.mkdir()
    store = IndexedSessionStore(tmp_path / "chatgpt")
    original, linked = "a" * 32, "b" * 32
    for ident, title in ((original, "Inventory review"), (linked, "Linked inventory")):
        save_conversation(SimpleNamespace(sessions=store), project, ident, title)
        saved = store.load(ident)
        registry = FusionRegistry(project, Policy(MODEL, (OTHER_MODEL,), OTHER_MODEL))
        saved.fusion = registry.to_json()
        if ident == original:
            saved.fusion["version"] = -1
        store.save(saved)
    settings = AppSettings(default_model=MODEL, session_links={f"cg:{linked}": "dv:linked"})

    async def scenario():
        native = make_devin(tmp_path, FAKE_DEVIN_OPEN_FAIL="1")
        rig = await open_rig(tmp_path, settings=settings, devin_engine=native.engine)
        try:
            row = f'.srow[data-session-id="cg:{original}"]'
            head = '.srow[data-session-id="dv:linked"] .ssub'
            await rig.wait_text(head, "WittyFusion")
            await rig.wait_text(row + " .ssub", "WittyFusion")
            await rig.click(row)
            await rig.wait_text(".transcript", "Inventory review: done.")
            await rig.send("Continue the review")
            await rig.wait_text(".notice-text", "[422]")
            assert rig.core.order[0].controller.state is SessionState.READY
            await rig.wait_text(".srow.current .ssub", "WittyFusion")
            await rig.wait_text(head, "WittyFusion")
            evidence = Path(os.environ["WITTYCODE_TEST_EVIDENCE"])
            await rig.shot(".slist", evidence / "fusion-restore-failed.png")
            controller = await native.engine.open_saved(project, "linked", title="Linked inventory")
            assert controller.state is SessionState.DEAD
            assert len(native.requests("session/load")) == 1
            await rig.wait_for(".srow.m-dead")
            assert "WittyFusion" in await rig.text(".srow.m-dead .ssub")
            assert not rig.plan.requests and not native.requests("session/prompt")
            await rig.shot(".slist", evidence / "fusion-linked-dead.png")
        finally:
            await rig.finish()

    run(scenario())


def test_restore_error_payload_reaches_the_real_preload_and_renderer(tmp_path, monkeypatch):
    import os
    from pathlib import Path

    from core.fusion.errors import WittyFusionRestoreError

    async def scenario():
        rig = await open_rig(tmp_path)
        original = rig.core.call
        error = WittyFusionRestoreError(
            "fusion.restore.state", detail={"line": 7, "body": "private replay text"}
        )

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
            await rig.click(".notice-text button")
            await rig.wait_for(".error-details:modal")
            assert await rig.text(".error-details pre") == '{"line": 7}'
            assert "private replay text" not in await rig.text(".error-details")
            await rig.shot(
                ".error-details",
                Path(os.environ["WITTYCODE_TEST_EVIDENCE"]) / "restore-details.png",
            )
            await rig.click_text(".error-details button", "关闭")
            await rig.wait_for(".error-details", 0)
            assert not rig.plan.requests
        finally:
            await rig.finish()

    run(scenario())
