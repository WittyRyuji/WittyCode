# --------------------------------------------------------------------------
# Info      :   Antigravity desktop commands, model routing and guarded Main execution.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Offline peers and test-owned settings; no native credentials or model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio

import pytest

from core.session.state import SessionState
from desktop.assembly import assemble_desktop
from desktop.setting.profile import AppSettings, settings_from_dict
from tests.antigravity_support import make_engine, received
from tests.app_support import Events, FakePlatform, ready_core
from tests.chatgpt_support import finish_turn
from tests.fakes import until
from workspace.project import Workspace


def test_antigravity_preferences_are_optional_and_decode_native_levels():
    settings = settings_from_dict({})
    assert not settings.antigravity_enabled and not settings.antigravity_path
    assert settings.antigravity_autonomy == "code"
    changed = settings_from_dict(
        {
            "antigravity_enabled": True,
            "antigravity_path": "agy.exe",
            "antigravity_autonomy": "full",
        }
    )
    assert changed.antigravity_enabled and changed.antigravity_path == "agy.exe"
    assert changed.antigravity_autonomy == "full"


def test_antigravity_desktop_has_its_own_models_session_and_visibility(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        engine = harness.engine
        settings = AppSettings(
            antigravity_enabled=True,
            antigravity_path=harness.settings.antigravity_path,
            default_model="antigravity:test-other",
            think_chinese=False,
        )
        engine.settings = settings
        Workspace(settings).register(harness.project)
        events = Events()
        core = assemble_desktop(
            settings,
            FakePlatform(),
            antigravity=engine,
            persist=False,
            emit=events,
            settings_path=tmp_path / "settings.json",
        )
        try:
            await core.call("app.init")
            await until(lambda: bool(core.catalog.find("antigravity:test-other")))
            model = core.catalog.find("antigravity:test-other")
            assert model["source"] == model["fusionBackend"] == "antigravity"
            assert model["efforts"] == ["medium", "max"] and model["window"] == 0
            assert core.catalog.engine_of(model["id"]) == "antigravity"
            account = await core.call("antigravity.account", {"refresh": True})
            assert account["version"] == "1.5.28" and account["auth"] == "unknown"
            assert account["loginCommand"] == "agy acp --login" and account["enabled"]
            cid = (await core.call("session.new", {"projectId": str(harness.project)}))["id"]
            controller = core.sessions[cid].controller
            assert controller.engine == "antigravity" and controller.model == "test-other"
            assert controller.autonomy == "code"
            await core.call("session.send", {"id": cid, "text": "synthetic desktop request"})
            await until(lambda: controller.state is SessionState.READY)
            assert controller.transcript.turns[-1].status.value == "done"
            await core.call("models.setVisible", {"ids": [model["id"]], "visible": False})
            assert model["id"] in settings.hidden_models
            await core.call("antigravity.configure", {"enabled": False})
            await until(lambda: not core.catalog.find(model["id"]))
            assert not settings.antigravity_enabled and controller.state is SessionState.READY
            assert any(row.get("method") == "session/prompt" for row in received(harness))
        finally:
            await core.shutdown()
        assert not any(client.running for client in harness.clients)

    asyncio.run(scenario())


def test_antigravity_panel_reports_cli_facts_when_the_native_server_fails(tmp_path):
    from desktop.setting.antigravity_panel import AntigravityPanel

    async def scenario():
        harness = make_engine(tmp_path, FAKE_AGY_HELP_ERROR="1", FAKE_AGY_START_ERROR="1")
        panel = AntigravityPanel(
            harness.engine,
            harness.settings,
            save=None,
            catalog=None,
            reload_projects=None,
        )
        try:
            result = await panel.account({"refresh": True})
            assert result["version"] == "1.5.28" and result["acp"] is False
            assert result["error"]["ErrorCode"] == 503
            assert result["error"]["ErrorMsg"] == "原生后端连接失败"
            assert "ErrorDetail" in result["error"] and "errorCode" not in result
            assert result["auth"] == "unknown" and not harness.engine.running
            panel.engine = None
            assert (await panel.account({}))["acp"] is None
        finally:
            await harness.engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize("fusion", [False, True])
@pytest.mark.fusion_gates("v3")
def test_antigravity_searches_shared_memory_through_real_mcp(tmp_path, fusion):
    from core.memory.launch import MemoryLaunch

    async def scenario():
        harness = make_engine(tmp_path)
        project = tmp_path / "proj"
        project.mkdir()
        memory = MemoryLaunch(tmp_path / "memory")
        memory.store.create(
            title="Synthetic evidence",
            text="AG_MEMORY_EVIDENCE",
            scope="project",
            project=str(project),
            by="user",
        )
        core, _, _, _, _ = await ready_core(
            tmp_path, antigravity_engine=harness.engine, memory=memory
        )
        try:
            await until(lambda: bool(core.catalog.find("antigravity:test-gemini")))
            if fusion:
                core.settings.fusion_main = core.settings.fusion_light = "antigravity:test-gemini"
                core.settings.fusion_workers = ["antigravity:test-other"]
            params = {
                "projectId": str(project),
                "fusion": fusion,
                "modelId": "antigravity:test-gemini",
            }
            cid = (await core.call("session.new", params))["id"]
            controller = core.sessions[cid].controller
            assert controller.send_prompt("[memory] inspect shared evidence")
            await controller.execution.wait()
            assert controller.transcript.turns[-1].status.value == "done"
            assert "AG_MEMORY_EVIDENCE" in str(
                controller.saved.items if fusion else controller.transcript.turns[-1].blocks
            )
        finally:
            await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.fusion_gates("v3")
@pytest.mark.parametrize("level", ["full", "ask", "code"])
def test_antigravity_fusion_main_uses_native_permissions_and_not_plan_transport(tmp_path, level):
    async def scenario():
        harness = make_engine(tmp_path)
        core, plan, _, _, manager = await ready_core(tmp_path, antigravity_engine=harness.engine)
        try:
            await until(lambda: bool(core.catalog.find("antigravity:test-gemini")))
            info = manager.model_info("antigravity:test-gemini")
            assert info.id == "antigravity:test-gemini" and info.context_window is None
            core.settings.fusion_main = core.settings.fusion_light = "antigravity:test-gemini"
            core.settings.fusion_workers = ["antigravity:test-other"]
            project = tmp_path / "proj"
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            assert main.model == "antigravity:test-gemini", main.model
            await main.update_settings(autonomy=level)
            assert main.send_prompt("[approve] native write")
            if level == "ask":
                await until(lambda: main.transcript.pending_prompts() or main.execution.done())
                (prompt,) = main.transcript.pending_prompts()
                assert main.answer_permission(prompt.id, "proceed_once")
            await finish_turn(main)
            assert main.saved.turns[-1].status == "done", main.saved.turns[-1].error
            assert (project / "native.txt").read_text("utf-8") == "NATIVE_AGY_ARTIFACT"
            assert main.saved.origin["fusionAcp"]["session"]
            assert not plan.requests
            calls = received(harness)
            assert any(
                row.get("method") == "session/new" and row["params"]["cwd"] == str(project)
                for row in calls
            )
        finally:
            await core.shutdown()

    asyncio.run(scenario())
