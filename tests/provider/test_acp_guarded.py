# --------------------------------------------------------------------------
# Info      :   Shared guarded ACP execution through both native backend profiles.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Real local stdio peers only; all configuration and sessions belong to this test.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.provider.acp.guarded import AcpGuardedRunner
from core.provider.acp.ordered import OrderedRpcClient
from core.provider.acp.errors import ACPError
from core.provider.antigravity.session import AntigravitySessionProfile
from core.provider.contracts import GuardedRunner, GuardedState
from core.provider.devin.guarded import DevinGuardedProfile
from core.provider.devin.session import DevinSessionProfile
from core.provider.factory.guarded import FactoryGuardedProfile
from core.provider.factory.session import FactorySessionProfile
from tests.devin_support import fake_binary, fake_env
from tests.test_factory import peer_requests


@pytest.mark.parametrize("backend", ["devin", "factory"])
def test_shared_guarded_runner_reuses_then_loads_native_session_and_instruction_snapshot(
    tmp_path, backend
):
    async def scenario():
        home, root = tmp_path / "peer", tmp_path / "scope"
        clients = []

        def client(*_args, **handlers):
            environment = handlers.pop("env")
            cwd = handlers.pop("cwd", root)
            handlers.pop("acp_args", None)
            environment["FAKE_FACTORY_HOME"] = str(home)
            peer = Path(__file__).parents[1] / (
                "fake_devin.py" if backend == "devin" else "fake_factory.py"
            )
            arguments = ["acp"] if backend == "devin" else []
            result = OrderedRpcClient(
                [sys.executable, str(peer), *arguments], cwd=cwd, env=environment, **handlers
            )
            clients.append(result)
            return result

        session_profile = DevinSessionProfile() if backend == "devin" else FactorySessionProfile()
        engine = SimpleNamespace(
            session_profile=session_profile,
            client=client,
            guarded_client=client,
            closing=False,
            cli=SimpleNamespace(
                env=fake_env(home, FAKE_DEVIN_ACCOUNT="signed-in"),
                binary=AsyncMock(return_value=fake_binary()),
            ),
            account_service=SimpleNamespace(ensure_signed_in=AsyncMock(), snapshot=lambda: {}),
        )
        profile = (
            DevinGuardedProfile(engine) if backend == "devin" else FactoryGuardedProfile(engine)
        )
        runner = profile.create_runner(GuardedState())
        model = "swe-2-high" if backend == "devin" else "demo-model"
        mode = session_profile.policy.to_native(session_profile.policy.DEFAULT_LEVEL)

        async def start():
            await runner.start_process(
                profile, root=root, environment=profile.environment, configuration={}
            )
            assert runner.state.can_load

        async def send(saved, text):
            result, candidate = await runner.run_prompt(
                saved,
                instructions="SHARED_ROLE",
                sections={"role": "SHARED_ROLE"},
                bridge="SHARED_MCP",
                tool_index="SHARED_INDEX",
                prior="",
                sent=text,
            )
            assert result["stopReason"] == "end_turn"
            saved["instructionsSent"] = candidate
            saved["promptAttempted"] = True

        try:
            await start()
            saved = await runner.open_session(root, [], {}, replace_empty=True)
            native = runner.state.session
            await runner.configure(model, "high", mode=mode)
            await send(saved, "First shared prompt")
            await send(saved, "Second shared prompt")
            assert len(clients) == 1
            expected = json.loads(json.dumps(saved))
            await runner.close_process()
            assert not clients[0].running
            await start()
            restored = await runner.open_session(root, [], expected, replace_empty=False)
            assert runner.state.session == native and restored == expected
            await runner.configure(model, "high", mode=mode)
            await send(restored, "Third shared prompt after load")
        finally:
            await runner.close_process()
        assert not any(item.running for item in clients)
        messages = (
            [json.loads(line) for line in (home / "received.jsonl").read_text("utf-8").splitlines()]
            if backend == "devin"
            else peer_requests(home)
        )
        prompts = [
            message["params"]["prompt"][0]["text"]
            for message in messages
            if message.get("method") == "session/prompt"
        ]
        assert len(prompts) == 3
        first = next(text for text in prompts if text.endswith("First shared prompt"))
        assert all(value in first for value in ("SHARED_ROLE", "SHARED_MCP", "SHARED_INDEX"))
        assert all(
            value not in text
            for text in prompts
            if text != first
            for value in ("SHARED_ROLE", "SHARED_MCP", "SHARED_INDEX")
        )
        assert sum(message.get("method") == "session/new" for message in messages) == 1
        assert sum(message.get("method") == "session/load" for message in messages) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "profile", [DevinSessionProfile(), FactorySessionProfile(), AntigravitySessionProfile()]
)
def test_guarded_receipts_keep_backend_and_distinguish_pauses_from_missing_reports(profile):
    runner = AcpGuardedRunner(GuardedState(extensions=profile.extensions))
    runner.profile = SimpleNamespace(session_profile=profile)
    assert isinstance(runner, GuardedRunner)
    runner.finish({"stopReason": "end_turn"}, reported=True, stopped=False)
    runner.finish({"stopReason": "cancelled"}, reported=False, stopped=True)
    for receipt, reason in (
        ({"stopReason": "end_turn"}, "acp.prompt.no_report"),
        ({"stopReason": "cancelled"}, "acp.prompt.interrupted"),
        ({"stopReason": "max_tokens"}, "acp.prompt.incomplete"),
        (None, "acp.prompt.incomplete"),
    ):
        with pytest.raises(ACPError) as failed:
            runner.finish(receipt, reported=False, stopped=False)
        error = failed.value
        assert (error.backend, error.reason, error.sent) == (profile.source.id, reason, "yes")


def test_guarded_stats_replace_each_message_then_sum_the_prompt():
    from tests.acp_extension_support import EXTENSIONS, STATS

    state = GuardedState(extensions=EXTENSIONS)
    runner = AcpGuardedRunner(state)
    assert state.prompt_usage() is None
    runner.update(EXTENSIONS.stats_method, STATS)
    runner.update(EXTENSIONS.stats_method, STATS)
    runner.update(
        EXTENSIONS.stats_method,
        {
            "native": {
                "message": {"id": "prompt-2"},
                "counts": {"received": 90, "reused": 20, "sent": 3},
            }
        },
    )
    assert state.prompt_usage().tokens().to_json() == {
        "input": 160,
        "cacheRead": 50,
        "cacheWrite": None,
        "output": 11,
    }


def test_guarded_turn_waits_for_reserved_steer_and_its_history_receipt():
    async def scenario():
        replied = asyncio.Event()
        recorded = asyncio.Event()
        release = asyncio.Event()
        requests = []

        async def request(method, params, **_options):
            requests.append((method, params))
            replied.set()
            return {"stopReason": "end_turn"}

        state = GuardedState()
        state.session = "native-test"
        state.client = SimpleNamespace(request=request, backend="devin")
        state.extensions = DevinSessionProfile().extensions
        state.capabilities = {"_meta": {"cognition.ai/midTurnPrompts": True}}
        runner = AcpGuardedRunner(state)
        assert runner.can_steer
        follow = None

        async def after_reply(_result):
            recorded.set()
            await release.wait()

        async def before_send():
            nonlocal follow
            follow = runner.steer(sent="reserved steer", after_reply=after_reply)
            assert follow is not None

        initial = asyncio.create_task(
            runner.run_prompt(
                {},
                instructions="ROLE",
                sections={"role": "ROLE"},
                bridge="MCP",
                tool_index="INDEX",
                prior="",
                sent="initial",
                before_send=before_send,
            )
        )
        await replied.wait()
        assert not initial.done() and runner.prompt_turn.pending == 1
        delivery = asyncio.create_task(follow)
        await recorded.wait()
        assert not initial.done()
        release.set()
        await delivery
        result, snapshot = await initial
        assert result == {"stopReason": "end_turn"} and snapshot["session"] == "native-test"
        assert [params["prompt"][0]["text"] for _, params in requests][-1] == "reserved steer"
        assert runner.prompt_turn.pending == 0 and runner.steer(sent="too late") is None
        state.capabilities = {}
        assert not runner.can_steer

    asyncio.run(scenario())


def test_cancelled_guarded_handshake_releases_its_client(tmp_path):
    async def scenario():
        entered = asyncio.Event()

        async def request(*_args, **_kwargs):
            entered.set()
            await asyncio.Event().wait()

        client = SimpleNamespace(start=AsyncMock(), close=AsyncMock(), request=request)
        profile = SimpleNamespace(
            session_profile=DevinSessionProfile(),
            account=None,
            create_client=AsyncMock(return_value=client),
        )
        runner = AcpGuardedRunner(GuardedState())
        opening = asyncio.create_task(
            runner.start_process(profile, root=tmp_path, environment={}, configuration={})
        )
        await entered.wait()
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        client.close.assert_awaited_once()
        assert runner.state.client is None

    asyncio.run(scenario())


def test_guarded_load_keeps_opaque_native_session_ids(tmp_path):
    async def scenario():
        runner = AcpGuardedRunner(GuardedState())
        runner.profile = SimpleNamespace(missing_session_codes=())
        runner.state.client = SimpleNamespace(request=AsyncMock(return_value={}))
        native = "urn:native:会话/" + "s" * 200
        saved = {"session": native, "upto": 1, "promptAttempted": True}
        loaded = await runner.open_session(tmp_path, [], saved, replace_empty=False)
        assert loaded == {**saved, "loadSession": True}
        assert runner.state.client.request.call_args.args[1]["sessionId"] == native

    asyncio.run(scenario())
