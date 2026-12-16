# --------------------------------------------------------------------------
# Info      :   Factory's thin ACP profile on a real local stdio process.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   WITTYCODE_FACTORY_ACP_E2E=1 also checks the installed CLI with an empty home and no inference.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json
import os
import subprocess
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from uuid import uuid4

import pytest

from core.provider.acp.session import AcpSession, AcpSessions
from core.provider.contracts import GuardedState
from core.provider.factory import policy
from core.provider.factory.engine import ACP_ARGS, FactoryEngine
from core.session.meter.token_count import Tokens, UsageLedger
from core.session.state import SessionState
from tests.fakes import until
from tests.test_factory import engine_for, peer_requests


@pytest.mark.parametrize(
    "level,native",
    [("off", "normal"), ("low", "auto-low"), ("medium", "auto-medium"), ("high", "auto-high")],
)
def test_factory_permission_profile_matches_native_modes(level, native):
    assert policy.to_native(level) == native
    assert policy.normalize_level(native) == policy.level_of(native) == level


def test_factory_sessions_share_the_acp_registry_process_and_running_turn(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        try:
            first, second = await asyncio.gather(engine.open_new(project), engine.open_new(project))
            assert type(first) is type(second) is AcpSession
            assert FactoryEngine.open_new is AcpSessions.open_new
            assert first.rpc_client is second.rpc_client
            assert first.can_steer and second.can_steer
            assert first.send_prompt("[hold] first")
            handle, turn = first.execution, first.transcript.active_turn
            await until(lambda: first.history_ready)
            assert second.send_prompt("second independent session")
            assert await second.execution.wait() == (0, "done")
            assert first.busy and first.transcript.active_turn is turn and not handle.done()
            assert (await first.steer("finish the first session")).ok
            assert await handle.wait() == (0, "done")
            assert first.execution is handle and len(first.transcript.turns) == 1
            assert [block.text for block in turn.blocks if block.kind == "user"] == [
                "[hold] first",
                "finish the first session",
            ]
            await engine.list_models()
            assert first.context.window == second.context.window == 64000
            assert first.usage_series() == second.usage_series() == {}
            calls = peer_requests(tmp_path / "peer")
            assert sum(row["method"] == "initialize" for row in calls) == 1
            assert sum(row["method"] == "session/prompt" for row in calls) == 3
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_factory_model_effort_spec_and_permissions_are_acknowledged_by_acp(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        try:
            controller = await engine.open_new(
                project, model="demo-model", reasoning="high", autonomy="medium", mode="spec"
            )
            assert controller.state is SessionState.READY
            assert controller.live_settings().mode == "spec"
            assert controller.reasoning == "high" and controller.autonomy == "medium"
            assert await controller.update_settings(mode="auto")
            assert controller.live_settings().mode == "auto" and controller.autonomy == "medium"
            assert controller.send_prompt("[hold] change while running")
            await until(lambda: controller.history_ready)
            assert await controller.update_settings(
                model="demo-model", reasoning="low", autonomy="high"
            )
            assert (
                controller.reasoning == "low" and controller.autonomy == "high" and controller.busy
            )
            await controller.interrupt()
            modes = [
                row["params"]["modeId"]
                for row in peer_requests(tmp_path / "peer")
                if row["method"] == "session/set_mode"
            ]
            assert modes == ["spec", "auto-medium", "auto-high"]
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_factory_idle_wake_reuses_native_history_and_index_browse_starts_nothing(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        try:
            assert await engine.list_sessions(project) == []
            assert not (tmp_path / "peer").exists()
            controller = await engine.open_new(project)
            assert controller.send_prompt("first saved prompt")
            await controller.execution.wait()
            native, client = controller.session_id, controller.rpc_client
            await until(lambda: not controller._background)
            await controller.transport.park()
            assert controller.transport.parked and not client.running
            before = engine.index.path.read_bytes()
            assert [row.id for row in await engine.list_sessions(project)] == [native]
            assert engine.index.path.read_bytes() == before and not engine.running
            assert controller.send_prompt("wake exactly once")
            assert await controller.execution.wait() == (0, "done")
            assert controller.session_id == native and controller.rpc_client is not client
            assert [turn.user_block.text for turn in controller.transcript.turns] == [
                "first saved prompt",
                "wake exactly once",
            ]
            calls = peer_requests(tmp_path / "peer")
            assert sum(row["method"] == "session/load" for row in calls) == 1
            assert sum(row["method"] == "session/prompt" for row in calls) == 2
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_factory_legacy_index_counters_remain_one_idempotent_series(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        controller = await engine.open_new(project)
        assert controller.send_prompt("seed native history")
        await controller.execution.wait()
        native = controller.session_id
        await engine.close_all()
        legacy = Tokens(70, 10, None, 20)
        restarted, _, _ = engine_for(tmp_path)
        cached = restarted.index.get(project, native)
        restarted.index.save(
            native,
            {**cached, "usage": legacy.to_json(), "models": {"demo-model": legacy.to_json()}},
        )
        try:
            restored = await restarted.open_saved(project, native)
            assert restored.usage_series() == {"self": legacy}
            assert restored.usage_model_series() == {"model:demo-model": ("demo-model", legacy)}
            ledger = UsageLedger()
            ledger.observe(restored, lambda model: "factory:" + model)
            ledger.observe(restored, lambda model: "factory:" + model)
            assert ledger.total == legacy
            assert restored.send_prompt("ACP does not invent token counters")
            await restored.execution.wait()
            assert restored.usage_series() == {"self": legacy}
        finally:
            await restarted.close_all()

    asyncio.run(scenario())


def test_factory_index_keeps_an_unnamed_session_unnamed_until_the_native_title_arrives(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        try:
            controller = await engine.open_new(project)
            assert controller.send_prompt("[hold] inventory")
            await until(lambda: controller.history_ready)
            native = controller.session_id
            await controller.interrupt()
            await controller.execution.wait()
            assert controller.title == "sidebar.new"
            assert engine.index.get(project, native)["title"] == ""
        finally:
            await engine.close_all()

        restarted, _, _ = engine_for(tmp_path)
        try:
            (row,) = await restarted.list_sessions(project)
            assert row.id == native and not row.title
            restored = await restarted.open_saved(project, native)
            assert restored.send_prompt("finish inventory")
            await restored.execution.wait()
            assert restarted.index.get(project, native)["title"] == "Factory demo task"
        finally:
            await restarted.close_all()

    asyncio.run(scenario())


def test_factory_signed_out_starts_no_session_or_prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FACTORY_SIGNED_OUT", "1")

    async def scenario():
        engine, _, project = engine_for(tmp_path)
        try:
            controller = await engine.open_new(project)
            assert controller.state is SessionState.CLOSED
            assert controller.last_error == "acp.auth.required"
            calls = peer_requests(tmp_path / "peer")
            assert [row["method"] for row in calls] == ["initialize", "auth/status"]
            assert not engine.running
        finally:
            await engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize("injected", [False, True])
def test_guarded_factory_passes_launch_options_only_to_the_requested_process(tmp_path, injected):
    peer, settings, project = engine_for(tmp_path)
    engine = peer if injected else FactoryEngine(settings, tmp_path / "index")
    default = engine.client(project).argv
    args = ("--no-cloud-sync", "--only-tools", "Read,Grep")
    client = asyncio.run(engine.guarded_profile.create_client(project, {}, {}, acp_args=args))
    assert client.argv == [*default, *args]
    assert engine.client(project).argv == default


installed_droid = pytest.mark.skipif(
    os.getenv("WITTYCODE_FACTORY_ACP_E2E") != "1", reason="requires an isolated installed Droid CLI"
)


@pytest.fixture
def droid(tmp_path_factory):
    from desktop.setting.profile import AppSettings

    root = tmp_path_factory.mktemp("acp")
    project, home = root / "inventory", root / "home"
    project.mkdir()
    env = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES", "PROGRAMDATA")
        if key in os.environ
    }
    env.update(
        TEMP=str(root),
        TMP=str(root),
        HOME=str(home),
        USERPROFILE=str(home),
        FACTORY_HOME_OVERRIDE=str(home),
        APPDATA=str(home / "roaming"),
        LOCALAPPDATA=str(home / "local"),
        PATH=str(Path(env["SYSTEMROOT"]) / "System32") if os.name == "nt" else os.defpath,
    )
    return FactoryEngine(AppSettings(factory_enabled=True), root / "index"), project, env


def _metadata_env(tmp_path, local_login):
    keys = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES", "PROGRAMDATA", "PATH")
    if local_login:
        keys += ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "USERNAME")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env.update(TEMP=str(tmp_path), TMP=str(tmp_path), FACTORY_DISABLE_SETTINGS_PERSISTENCE="1")
    return env


@pytest.mark.parametrize(
    "local_login",
    [
        False,
        pytest.param(
            True,
            marks=pytest.mark.skipif(
                os.getenv("WITTYCODE_FACTORY_LOCAL_LOGIN_E2E") != "1",
                reason="requires permission to query the signed-in Droid CLI",
            ),
        ),
    ],
)
def test_factory_login_metadata_without_opening_a_session(tmp_path, monkeypatch, local_login):
    from core.provider.acp.ordered import OrderedRpcClient
    from desktop.setting.profile import AppSettings

    metadata = ["initialize", "auth/status", "_factory/models/list"]
    calls = []
    request = OrderedRpcClient.request

    async def query(client, method, *args, **kwargs):
        assert method in metadata
        calls.append(method)
        return await request(client, method, *args, **kwargs)

    monkeypatch.setattr(OrderedRpcClient, "request", query)

    if local_login:
        engine = FactoryEngine(AppSettings(factory_enabled=True), tmp_path / "index")
        project = tmp_path / "inventory"
        project.mkdir()
    else:
        engine, _, project = engine_for(tmp_path)
    env = _metadata_env(tmp_path, local_login)
    args = ("--no-cloud-sync",)
    monkeypatch.setattr(engine, "client", partial(engine.client, env=env, acp_args=args))

    async def scenario():
        profile = engine.guarded_profile
        runner = profile.create_runner(GuardedState())
        try:
            async with engine.keep_connection():
                assert (await engine.account_service.status())["state"] == "authenticated"
                models = await engine.list_models()
                assert models and all(engine.model_info(model.id) == model for model in models)
            await runner.start_process(
                profile, root=project, environment=env, configuration={}, acp_args=args
            )
            peer = runner.state.client
            assert (await peer.request("auth/status", {}, timeout=30))["state"] == "authenticated"
            catalog = await peer.request("_factory/models/list", {}, timeout=30)
            ids = {
                row["id"] for row in catalog["models"] if row.get("id") and not row.get("disabled")
            }
            same_catalog = ids == {model.id for model in models}
            assert same_catalog
            assert not engine.controllers and not runner.state.session
        finally:
            await runner.close_process()
            await engine.close_all()
        assert not peer.running and not engine.running
        assert calls == metadata * 2

    asyncio.run(scenario())


@installed_droid
def test_installed_factory_tool_profiles_match_guarded_launch_arguments(droid):
    engine, project, env = droid
    profile = engine.guarded_profile

    async def tools(*options):
        args = ("--no-cloud-sync", *options)
        result = subprocess.run(
            [engine.binary(), "exec", *args, "--list-tools", "--output-format", "json"],
            cwd=project,
            env=env,
            capture_output=True,
            check=True,
            timeout=30,
        )
        rows = json.loads(result.stdout)
        runner = profile.create_runner(GuardedState())
        try:
            await runner.start_process(
                profile, root=project, environment=env, configuration={}, acp_args=args
            )
            assert runner.state.client.argv == [engine.binary(), *ACP_ARGS, *args]
            assert runner.state.can_load and runner.can_steer
            status = await runner.state.client.request("auth/status", {}, timeout=30)
            assert status["state"] == "unauthenticated"
        finally:
            await runner.close_process()
        return {row["llmId"] for row in rows if row["currentlyAllowed"]}

    async def scenario():
        default = await tools()
        assert {"Execute", "Read", "Grep"} <= default
        assert await tools("--only-tools", "Read,Grep") == {
            "Read",
            "Grep",
            "Script",
            "WaitForScript",
        }
        assert await tools("--remove-tools", "Execute") == default - {"Execute"}

    asyncio.run(scenario())


@asynccontextmanager
async def _inventory_session(droid, *, authenticated=False, separate=False, on_notification=None):
    from core.provider.acp.connection import CLIENT_INFO

    engine, project, env = droid
    # Fixture writes always stay under the test root, including when HOME holds a login.
    home = project.parent / ("records" if separate else "home")
    if separate:
        env = {**env, "FACTORY_SESSIONS_HOME": str(home)}
    project_key = project.as_posix().replace(":", "").replace("/", "-")
    folder = home / ".factory" / "sessions" / ("-" + project_key.lstrip("-"))
    folder.mkdir(parents=True)
    sid, title, stamp = str(uuid4()), "Inventory", "2026-01-02T03:04:05.000Z"
    records = [
        {
            "type": "session_start",
            "id": sid,
            "title": title,
            "cwd": str(project),
            "owner": "",
            "timestamp": stamp,
        },
        {
            "type": "message",
            "id": str(uuid4()),
            "timestamp": stamp,
            "message": {"role": "user", "content": [{"type": "text", "text": "Synthetic record"}]},
        },
        {
            "type": "message",
            "id": str(uuid4()),
            "timestamp": stamp,
            "message": {"role": "assistant", "content": [{"type": "text", "text": "Recorded"}]},
        },
    ]
    (folder / (sid + ".jsonl")).write_text(
        "".join(json.dumps(row) + "\n" for row in records), encoding="utf-8"
    )

    client = engine.client(
        project, env=env, acp_args=("--no-cloud-sync",), on_notification=on_notification
    )
    try:
        await client.start()
        info = await client.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientInfo": dict(CLIENT_INFO),
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                    "elicitation": {"form": {}},
                },
            },
            timeout=30,
        )
        assert info["protocolVersion"] == 1
        caps = info["agentCapabilities"]
        assert caps["loadSession"] and caps["_meta"]["factory"]["modelsList"]
        assert {"list", "resume", "fork", "close"} <= caps["sessionCapabilities"].keys()
        status = await client.request("auth/status", {}, timeout=30)
        assert status["state"] == ("authenticated" if authenticated else "unauthenticated")
        query = {"cwd": str(project)}
        # A cold Droid home can return an empty page before its local index is ready.
        async with asyncio.timeout(30):
            while True:
                result = await client.request("session/list", query, timeout=30)
                if result["sessions"]:
                    break
                await asyncio.sleep(0.1)
        (entry,) = result["sessions"]
        assert entry["sessionId"] == sid and entry["title"] == title
        assert Path(entry["cwd"]) == project and entry["updatedAt"]
        assert entry["_meta"]["messageCount"] == 2
        if not authenticated:
            assert not {"model", "createdAt", "usage"}.intersection(entry)
        facts = {
            "droid": info["agentInfo"]["version"],
            "protocol": info["protocolVersion"],
            "sessionFields": sorted(entry),
            "metadataFields": sorted(entry["_meta"]),
            "messageCount": entry["_meta"]["messageCount"],
            "separateSessionsHome": separate,
        }
        yield client, {**query, "sessionId": sid, "mcpServers": []}, folder, facts
    finally:
        await client.close()
    assert not client.running


@installed_droid
def test_installed_factory_lists_local_metadata_but_requires_login_to_attach(droid):
    from core.provider.acp.errors import ACPRpcError

    async def scenario():
        async with _inventory_session(droid) as (client, attach, _, _):
            sid = attach["sessionId"]
            for method in (
                "_factory/models/list",
                "session/load",
                "session/resume",
                "session/fork",
            ):
                with pytest.raises(ACPRpcError) as rejected:
                    await client.request(
                        method, {} if method == "_factory/models/list" else attach, timeout=30
                    )
                assert rejected.value.rpc_code == -32000, method
            with pytest.raises(ACPRpcError) as detached:
                await client.request("session/close", {"sessionId": sid}, timeout=30)
            assert detached.value.rpc_code == -32602 and detached.value.data["sessionId"] == sid
            after = await client.request("session/list", {"cwd": attach["cwd"]}, timeout=30)
            assert [row["sessionId"] for row in after["sessions"]] == [sid]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "local_login",
    [
        pytest.param(
            False,
            marks=pytest.mark.skipif(
                os.getenv("WITTYCODE_FACTORY_ACP_AUTH_E2E") != "1"
                or not os.getenv("FACTORY_API_KEY"),
                reason="requires explicit opt-in and a dedicated Factory test key",
            ),
        ),
        pytest.param(
            True,
            marks=pytest.mark.skipif(
                os.getenv("WITTYCODE_FACTORY_LOCAL_REPLAY_E2E") != "1",
                reason="requires permission to replay isolated records with the signed-in CLI",
            ),
        ),
    ],
)
def test_installed_factory_authorized_replay_resume_and_fork_without_a_prompt(droid, local_login):
    messages = []

    def receive(method, params):
        if method == "session/update":
            update = params["update"]
            kind = update["sessionUpdate"]
            if kind in ("user_message_chunk", "agent_message_chunk"):
                messages.append((params["sessionId"], kind, update["content"]["text"]))

    async def scenario():
        engine, project, env = droid
        if local_login:
            # Some Droid releases ignore FACTORY_SESSIONS_HOME. Prove it with an empty
            # login home before allowing this binary to use the local sign-in.
            probe = project.parent / "probe" / "inventory"
            probe.mkdir(parents=True)
            engine.settings.factory_path = engine.binary()
            async with _inventory_session((engine, probe, env), separate=True):
                pass
            env = _metadata_env(project.parent, True)
        else:
            env = {**env, "FACTORY_API_KEY": os.environ["FACTORY_API_KEY"]}
        async with _inventory_session(
            (engine, project, env),
            authenticated=True,
            separate=local_login,
            on_notification=receive,
        ) as (client, attach, folder, facts):
            models = await client.request("_factory/models/list", {}, timeout=30)
            facts["availableModels"] = sum(
                bool(row.get("id")) and not row.get("disabled") for row in models["models"]
            )
            assert facts["availableModels"]
            sid = attach["sessionId"]
            facts["replayedMessages"] = []

            async def replay(session_id):
                await client.request(
                    "session/load", {**attach, "sessionId": session_id}, timeout=30
                )
                assert messages == [
                    (session_id, "user_message_chunk", "Synthetic record"),
                    (session_id, "agent_message_chunk", "Recorded"),
                ]
                facts["replayedMessages"].append(len(messages))
                messages.clear()
                await client.request("session/close", {"sessionId": session_id}, timeout=30)

            await replay(sid)
            await client.request("session/resume", attach, timeout=30)
            assert not messages
            facts["resumeMessages"] = len(messages)
            fork = await client.request("session/fork", attach, timeout=30)
            branch = fork["sessionId"]
            assert branch and branch != sid
            for session_id in (branch, sid):
                await client.request("session/close", {"sessionId": session_id}, timeout=30)
            await replay(branch)
            await replay(sid)
            facts["isolatedFiles"] = sum((folder / (i + ".jsonl")).is_file() for i in (sid, branch))
            assert facts["isolatedFiles"] == 2
        if evidence := os.getenv("WITTYCODE_TEST_EVIDENCE"):
            name = "factory-local-replay.json" if local_login else "factory-key-replay.json"
            Path(evidence, name).write_text(json.dumps(facts, indent=2), encoding="utf-8")

    asyncio.run(scenario())


def test_factory_auxiliary_usage_is_not_rebooked_as_a_native_index_counter(tmp_path):
    from core.provider.inference import Finished, TextDone, Usage

    async def scenario():
        engine, _, project = engine_for(tmp_path)

        async def rate(owner_project, request):
            assert owner_project == project and request["model"] == "demo-model"
            yield TextDone(
                "score", '{"goal":8,"evidence":0,"citations":[],"reason":"Local check."}'
            )
            yield Finished(Usage(input_tokens=13, output_tokens=7))

        engine.rating_stream = rate
        controller = await engine.open_new(project)
        try:
            assert controller.send_prompt("Rate this inventory response.")
            await controller.execution.wait()
            await until(lambda: controller.usage is not None)
            ledger = UsageLedger()
            ledger.observe(controller, lambda model: "factory:" + model)
            assert ledger.total.total == 20
            native = controller.session_id
            assert "usage" not in engine.index.get(project, native)
        finally:
            await engine.close_all()
        restarted, _, _ = engine_for(tmp_path)
        try:
            restored = await restarted.open_saved(project, native)
            ledger.observe(restored, lambda model: "factory:" + model)
            assert restored.usage_series() == {} and ledger.total.total == 20
        finally:
            await restarted.close_all()

    asyncio.run(scenario())


def test_factory_native_usage_window_overrides_directory_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FACTORY_WINDOW", "98765")

    async def scenario():
        engine, _, project = engine_for(tmp_path)
        try:
            await engine.list_models()
            assert engine.model_window("demo-model") == 64000
            controller = await engine.open_new(project)
            assert controller.send_prompt("report the native context window")
            await controller.execution.wait()
            assert controller.context.window == 98765 and controller.context.used == 130
            assert engine.model_info("demo-model").context_window == 98765
            assert controller.usage is None and controller.usage_series() == {}
        finally:
            await engine.close_all()

    asyncio.run(scenario())
