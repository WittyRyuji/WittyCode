# --------------------------------------------------------------------------
# Info      :   Antigravity account, dynamic models and shared ordinary and guarded ACP execution.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Real offline child processes only; no native account or model inference.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.provider.acp.errors import ACPError, ACPRpcError
from core.provider.acp.session import AcpSession
from core.provider.antigravity import policy
from core.provider.antigravity.models import AntigravityModels
from core.provider.contracts import Engine, GuardedState, Models
from core.provider.sources import SOURCE_BY_ID
from core.session.state import SessionState
from core.session.turn.record import TurnStatus
from tests.antigravity_support import make_engine, received
from tests.fakes import until


@pytest.mark.parametrize(
    "level,native", [("ask", "default"), ("code", "accept-edits"), ("full", "auto")]
)
def test_antigravity_permission_modes_match_reported_modes(level, native):
    assert policy.to_native(level) == native
    assert policy.normalize_level(native) == policy.level_of(native) == level
    assert policy.to_native("full") != "bypass"


@pytest.mark.skipif(
    os.getenv("WITTYCODE_AGY_ACP_E2E") != "1", reason="requires an isolated installed agy CLI"
)
def test_installed_antigravity_advertises_ordinary_and_guarded_capabilities(tmp_path):
    from core.provider.acp.items import wire_value
    from core.provider.acp.options import SessionOptions
    from core.provider.acp.ordered import OrderedRpcClient
    from core.provider.antigravity.engine import AntigravityEngine
    from core.provider.antigravity.locate import locate

    async def scenario():
        binary = locate()
        assert binary is not None
        project = tmp_path / "project"
        project.mkdir()
        env = {
            key: os.environ[key]
            for key in (
                "SYSTEMROOT",
                "WINDIR",
                "COMSPEC",
                "TEMP",
                "TMP",
                "PATHEXT",
                "PROGRAMFILES",
                "PROGRAMDATA",
                "PROGRAMW6432",
                "ALLUSERSPROFILE",
            )
            if key in os.environ
        }
        clients = []

        def isolated(argv, **options):
            home = tmp_path / f"home-{len(clients)}"
            home.mkdir()
            options["env"] = dict(
                env,
                HOME=str(home),
                USERPROFILE=str(home),
                GEMINI_HOME=str(home),
                APPDATA=str(home / "roaming"),
                LOCALAPPDATA=str(home / "local"),
                PATH=str(Path(env["SYSTEMROOT"]) / "System32"),
            )
            client = OrderedRpcClient(
                [*argv, "--gemini-dir", str(home / "gemini"), "--app-data-dir", str(home / "app")],
                **options,
            )
            clients.append(client)
            return client

        engine = AntigravityEngine(
            SimpleNamespace(antigravity_enabled=True, antigravity_path=str(binary)),
            tmp_path / "profile",
            project=lambda: project,
            client_factory=isolated,
            cli_env=env,
        )
        profile = engine.guarded_profile
        runner = profile.create_runner(GuardedState())
        evidence = {}
        try:
            await engine.connection(project=project)
            session = AcpSession(engine, project, SessionOptions(engine.session_profile))
            await runner.start_process(
                profile,
                root=project,
                cwd=project,
                environment=profile.environment,
                configuration={},
            )
            for name, caps, enabled in (
                ("ordinary", engine.capabilities, session.can_steer),
                ("guarded", runner.state.capabilities, runner.can_steer),
            ):
                assert caps and caps.get("_meta", {}).get("antigravity")
                path = engine.session_profile.source.steer_capability
                assert enabled == (wire_value(caps, path) is True)
                evidence[name] = {
                    "capabilities": sorted(caps),
                    "extensions": sorted(caps["_meta"]["antigravity"]),
                    "steeringPath": path,
                    "canSteer": enabled,
                }
        finally:
            try:
                await engine.close_all()
                assert len(clients) == 2 and all(not client.running for client in clients)
            finally:
                await asyncio.gather(*(client.close() for client in clients))
        evidence["processesClosed"] = len(clients)
        evidence["modelPrompts"] = 0
        if folder := os.getenv("WITTYCODE_TEST_EVIDENCE"):
            (Path(folder) / "agy-capabilities.json").write_text(json.dumps(evidence, indent=2))
        print(evidence)

    asyncio.run(scenario())


def test_antigravity_discovers_runtime_models_efforts_and_windows_without_prompts(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        engine = harness.engine
        try:
            assert isinstance(engine, Engine) and isinstance(engine.models, Models)
            assert SOURCE_BY_ID["antigravity"].row_prefix == "ag:"
            first = await engine.list_models()
            assert [(row.id, row.efforts, row.default_effort) for row in first] == [
                ("test-gemini", ("low", "high"), "high"),
                ("test-other", ("medium", "max"), "max"),
            ]
            assert all(row.context_window is None for row in first)
            count = len(received(harness))
            assert await engine.list_models() == first and len(received(harness)) == count
            engine.models.learn_window("test-other", 87654)
            assert (
                engine.model_window("test-other")
                == engine.model_info("test-other").context_window
                == 87654
            )
            assert (await engine.list_models())[1].context_window == 87654
            assert not any(row.get("method") == "session/prompt" for row in received(harness))
            assert not engine.running
            snapshot = await engine.account(refresh=True)
            assert snapshot["version"] == "1.5.28" and snapshot["auth"] == "unknown"
            assert snapshot["loginCommand"] == "agy acp --login"
            engine.models.invalidate()
            assert engine.model_window("test-other") is None
            await engine.list_models()
            assert sum(row.get("method") == "session/new" for row in received(harness)) == 3
        finally:
            await engine.close_all()
        assert not any(client.running for client in harness.clients)

    asyncio.run(scenario())


@pytest.mark.parametrize("invalidate", ["path", "refresh", "shutdown"])
def test_antigravity_delayed_probe_cannot_replace_new_facts_or_restart_models(tmp_path, invalidate):
    from core.provider.antigravity.locate import CliProbe

    async def scenario():
        harness = make_engine(tmp_path)
        engine = harness.engine
        started, release = asyncio.Event(), asyncio.Event()
        probe = engine.cli.probe
        published = []
        engine.account_service.add_listener(published.append)

        async def delayed():
            started.set()
            await release.wait()
            return CliProbe("old", False)

        engine.cli.probe = delayed
        pending = asyncio.create_task(engine.account(refresh=True))
        try:
            await until(started.is_set)
            if invalidate == "path":
                engine.settings.antigravity_path = str(tmp_path / "missing")
                await engine.path_changed()
            elif invalidate == "refresh":
                engine.cli.probe = probe
                engine.settings.antigravity_enabled = False
                await engine.account(refresh=True)
                engine.settings.antigravity_enabled = True
            else:
                engine.stop_starting()
            release.set()
            result = await pending
            assert not harness.clients
            if invalidate != "shutdown":
                assert all(view["version"] != "old" for view in published)
                assert result["version"] == ("1.5.28" if invalidate == "refresh" else "")
                assert result["acp"] is (True if invalidate == "refresh" else None)
        finally:
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
            await engine.close_all()

    asyncio.run(scenario())


def test_antigravity_invalidated_model_refresh_cannot_publish_a_late_native_reply(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        engine = harness.engine
        reached, release = asyncio.Event(), asyncio.Event()
        marked = []

        @asynccontextmanager
        async def connect():
            async with engine.keep_connection():
                client = await engine.connection(project=harness.project)

                async def request(method, params=None, **options):
                    result = await client.request(method, params, **options)
                    if method == "session/set_config_option" and params["value"] == "test-other":
                        reached.set()
                        await release.wait()
                    return result

                yield SimpleNamespace(request=request)

        models = AntigravityModels(
            engine.session_profile,
            connect,
            lambda: harness.project,
            lambda session, draft: marked.append((session, draft)),
        )
        models.learn_window("test-other", 87654)
        refreshing = asyncio.create_task(models.list_models())
        try:
            await until(reached.is_set)
            models.invalidate()
            release.set()
            assert await refreshing == []
            assert models.model_info("test-other") is None
            assert models.model_window("test-other") is None
            fresh = await models.list_models()
            assert [row.id for row in fresh] == ["test-gemini", "test-other"]
            assert all(row.context_window is None for row in fresh)
            calls = received(harness)
            assert sum(row.get("method") == "session/new" for row in calls) == 2
            assert sum(row.get("method") == "session/close" for row in calls) == 2
            assert not any(row.get("method") == "session/prompt" for row in calls)
            assert len(marked) == 2 and all(draft for _, draft in marked)
        finally:
            release.set()
            await asyncio.gather(refreshing, return_exceptions=True)
            await engine.close_all()
        assert not any(client.running for client in harness.clients)

    asyncio.run(scenario())


def test_antigravity_ordinary_sessions_use_shared_acp_then_load_and_replay(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        engine, project = harness.engine, harness.project
        try:
            first, second = await asyncio.gather(engine.open_new(project), engine.open_new(project))
            assert type(first) is type(second) is AcpSession
            assert first.rpc_client is second.rpc_client
            assert first.state is SessionState.READY
            assert first.send_prompt("first synthetic request")
            assert await first.execution.wait() == (0, "done")
            assert first.context.used == 1234 and first.context.window == 98765
            native = first.session_id
            await first.close()
            await second.close()
            restored = await engine.open_saved(project, native)
            assert restored.state is SessionState.READY
            assert restored.transcript.turns[0].user_block.text == "first synthetic request"
            assert restored.send_prompt("second synthetic request")
            assert await restored.execution.wait() == (0, "done")
            assert len(restored.transcript.turns) == 2
            rows = await engine.list_sessions(project)
            assert [row.id for row in rows] == [native]
            assert sum(row.get("method") == "session/load" for row in received(harness)) == 1
            assert sum(row.get("method") == "session/prompt" for row in received(harness)) == 2
            startup = json.loads((harness.home / "startup.json").read_text("utf-8"))
            assert startup["cwd"] == str(project)
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_antigravity_running_input_steers_without_an_initialize_declaration_and_replays_one_turn(
    tmp_path,
):
    async def scenario():
        harness = make_engine(tmp_path)
        engine, project = harness.engine, harness.project

        def prompts():
            return [r["params"] for r in received(harness) if r.get("method") == "session/prompt"]

        try:
            controller = await engine.open_new(project)
            assert set(controller.manager.capabilities["_meta"]) == {"antigravity"}
            assert controller.can_steer
            assert controller.send_prompt("[hold][linger] first")
            handle, turn, native = (
                controller.execution,
                controller.transcript.active_turn,
                controller.session_id,
            )
            await until(lambda: controller.history_ready)
            rejected = await controller.steer("[refuse] draft")
            assert rejected.ok and not rejected.over
            await until(lambda: bool(controller._unadopted))
            assert controller.take_unadopted() == [("[refuse] draft", ())]
            assert controller.take_unadopted() == [] and not handle.done()
            assert (await controller.steer("accepted input")).ok
            # agy answers the prompt a steer joins at once; the turn ends with the steer's own answer.
            await until((harness.home / "early").exists)
            await asyncio.sleep(0.2)
            assert controller.state is SessionState.RUNNING and not handle.done()
            (harness.home / "release").touch()
            assert await handle.wait() == (0, "done")
            assert controller.execution is handle and controller.transcript.turns == [turn]
            assert (await controller.steer("late")).over
            assert len(prompts()) == 3 and {p["sessionId"] for p in prompts()} == {native}
            await controller.close()
            restored = await engine.open_saved(project, native)
            (replayed,) = restored.transcript.turns
            for current in (turn, replayed):
                assert [(b.text, b.steer) for b in current.blocks if b.kind == "user"] == [
                    ("[hold][linger] first", False),
                    ("accepted input", True),
                ]
                assert any(
                    b.kind == "text" and b.text == "got: accepted input" for b in current.blocks
                )
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_antigravity_stop_after_a_steer_ends_the_turn_interrupted(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        engine, project = harness.engine, harness.project
        try:
            controller = await engine.open_new(project)
            assert controller.send_prompt("[hold][linger] first")
            turn = controller.transcript.active_turn
            await until(lambda: controller.history_ready)
            assert (await controller.steer("accepted input")).ok
            # The prompt the steer joined was answered end_turn at once; the stop comes on the steer's answer.
            await until((harness.home / "early").exists)
            await controller.interrupt()
            assert controller.state is SessionState.READY
            assert turn.status is TurnStatus.INTERRUPTED
            assert controller.send_prompt("next")
            assert await controller.execution.wait() == (0, "done")
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_antigravity_server_error_without_auth_rejection_keeps_delivery_unknown(tmp_path):
    account = make_engine(tmp_path).engine.account_service
    account.observe("session/prompt", {})
    error = ACPRpcError(-32000, "Model unavailable", backend="antigravity")
    assert account.rpc_error(error) is None
    assert error.sent == "unknown" and account.snapshot()["auth"] == "available"


def test_antigravity_native_auth_error_is_401_and_does_not_freeze_external_login_retry(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path, FAKE_AGY_SIGNED_OUT="1")
        engine = harness.engine
        seen = []
        engine.account_service.add_listener(seen.append)
        try:
            with pytest.raises(ACPError) as failed:
                await engine.list_models()
            assert failed.value.code == 401 and failed.value.backend == "antigravity"
            assert failed.value.reason == "acp.auth.required" and failed.value.sent == "no"
            assert seen[-1]["auth"] == "signed-out" and seen[-1]["errorCode"] == 401
            assert not any(
                row.get("method") in ("auth/status", "authenticate", "session/prompt")
                for row in received(harness)
            )
            engine.cli.env["FAKE_AGY_SIGNED_OUT"] = "0"
            assert await engine.path_changed()
            assert [row.id for row in await engine.list_models()] == ["test-gemini", "test-other"]
            controller = await engine.open_new(harness.project)
            assert controller.send_prompt("now available")
            assert await controller.execution.wait() == (0, "done")
            assert engine.account_service.snapshot()["auth"] == "available"
        finally:
            engine.account_service.remove_listener(seen.append)
            await engine.close_all()

    asyncio.run(scenario())


def test_antigravity_prompt_auth_refusal_restores_the_unsent_first_draft(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        try:
            controller = await harness.engine.open_new(harness.project)
            assert controller.send_prompt("[auth] rejected before inference")
            await controller.execution.wait()
            assert controller.transcript.turns[-1].status.value == "failed"
            assert not controller.history_ready and "内部错误" not in controller.last_error
            assert harness.engine.account_service.snapshot()["errorCode"] == 401
        finally:
            await harness.engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize("answer,allowed", [("allow", True), ("cancel", False)])
def test_antigravity_native_permission_roundtrip_uses_offered_option_ids(tmp_path, answer, allowed):
    async def scenario():
        harness = make_engine(tmp_path)
        try:
            controller = await harness.engine.open_new(harness.project)
            assert controller.send_prompt("[approve] native write")
            await until(lambda: controller.transcript.pending_prompts())
            (prompt,) = controller.transcript.pending_prompts()
            assert controller.answer_permission(prompt.id, answer)
            assert await controller.execution.wait() == (0, "done")
            path = harness.project / "native.txt"
            assert path.exists() is allowed
            if allowed:
                assert path.read_text("utf-8") == "NATIVE_AGY_ARTIFACT"
        finally:
            await harness.engine.close_all()

    asyncio.run(scenario())


def test_antigravity_interrupts_the_same_native_turn(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        try:
            controller = await harness.engine.open_new(harness.project)
            assert controller.send_prompt("[hold] original native turn")
            await until(lambda: controller.delivery.pending == 1)
            await controller.interrupt()
            assert controller.state is SessionState.READY
            assert len(controller.transcript.turns) == 1
            assert sum(row.get("method") == "session/prompt" for row in received(harness)) == 1
        finally:
            await harness.engine.close_all()

    asyncio.run(scenario())


def test_antigravity_guarded_profile_reuses_project_session_and_incremental_instructions(tmp_path):
    async def scenario():
        harness = make_engine(tmp_path)
        profile = harness.engine.guarded_profile
        runner = profile.create_runner(GuardedState())
        root = tmp_path / "private-config"
        root.mkdir()
        try:
            await runner.start_process(
                profile,
                root=root,
                cwd=harness.project,
                environment=profile.environment,
                configuration={},
            )
            saved = await runner.open_session(harness.project, [], {}, replace_empty=True)
            native = runner.state.session
            await runner.configure("test-other", "max", mode=profile.mode)
            for index in range(2):
                result, snapshot = await runner.run_prompt(
                    saved,
                    instructions="AG_ROLE",
                    sections={"role": "AG_ROLE"},
                    bridge="AG_MCP",
                    tool_index="AG_INDEX",
                    prior="",
                    sent=f"request-{index}",
                )
                assert result["stopReason"] == "end_turn"
                saved["instructionsSent"] = snapshot
            await runner.close_process()
            await runner.start_process(
                profile,
                root=root,
                cwd=harness.project,
                environment=profile.environment,
                configuration={},
            )
            restored = await runner.open_session(harness.project, [], saved, replace_empty=False)
            assert (
                runner.state.session == native
                and restored["instructionsSent"] == saved["instructionsSent"]
            )
            assert runner.state.cwd == str(harness.project)
            assert not (harness.project / ".gemini").exists()
            calls = received(harness)
            prompts = [
                row["params"]["prompt"][0]["text"]
                for row in calls
                if row.get("method") == "session/prompt"
            ]
            assert prompts[0].count("AG_ROLE") == 1 and "AG_ROLE" not in prompts[1]
            assert all(
                row["params"]["cwd"] == str(harness.project)
                for row in calls
                if row.get("method") in ("session/new", "session/load")
            )
            assert all(
                "--dangerously-skip-permissions" not in client.argv for client in harness.clients
            )
        finally:
            await runner.close_process()
            await harness.engine.close_all()

    asyncio.run(scenario())
