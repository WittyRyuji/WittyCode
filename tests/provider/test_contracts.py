# --------------------------------------------------------------------------
# Info      :   Verify neutral contracts against real model and transport implementations.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   All files and synthetic HTTP peers belong to the managed test invocation.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Exercise the registered backends through production adapters with local HTTP and ACP peers."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, ExitStack
import json
from pathlib import Path
import subprocess
import sys
import urllib.request

import pytest

from core.error.base import WittyError
from core.provider.contracts import (
    Account,
    Engine,
    GuardedRunner,
    GuardedState,
    Models,
    Session,
    SignIn,
    Stream,
    Transport,
)
from core.provider.sources import SOURCES
from core.provider.grok import account as grok
from core.provider.grok.transport import GrokTransport
from core.provider.antigravity.locate import locate as locate_agy
from core.provider.devin.locate import locate as locate_devin
from core.provider.factory.locate import locate as locate_factory
from core.run_state import SessionState
from core.provider.chatgpt.auth import ChatGPTSignIn
from tests.fake_openai_auth import FakeBrowser, FakeOpenAIAuth
from core.provider.inference import Finished, TextDelta
from core.provider.model import ModelInfo
from core.provider.common.responses import build_request
from core.provider.api.transport import ApiTransport
from core.provider.common.http import HttpClient
from tests.chatgpt_support import make_engine, until
from tests.fake_responses import FakeResponses, call, http_error, say, usage
from tests.llm_support import FakeApi
from tests.test_llm_backend import ask, request_for, settings_with, store_for
from tests.test_grok_subscription import FakeGrok, sign_in
from tests.antigravity_support import make_engine as agy_engine
from tests.devin_support import make_engine as devin_engine
from tests.test_factory import engine_for as factory_engine


@asynccontextmanager
async def backend(root, source, monkeypatch):
    with ExitStack() as stack:
        if source.guarded:
            engine = {
                "devin": lambda: devin_engine(root).engine,
                "factory": lambda: factory_engine(root)[0],
                "antigravity": lambda: agy_engine(root).engine,
            }[source.id]()
            account, models, transport, peer = engine.account_service, engine.models, None, None
        else:
            peer = stack.enter_context(FakeResponses())
            http = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))
            if source.id == "chatgpt":
                auth = stack.enter_context(FakeOpenAIAuth())
                engine = make_engine(root, peer, endpoints=auth.endpoints)
                account, models, transport = (
                    engine.subscription,
                    engine.plan_directory,
                    engine.plan_transport,
                )
            elif source.id == "api":
                account = store_for(settings_with(root, peer.base_url, provider="openai"))
                transport = ApiTransport(account, http)
                models = transport.directory
                engine = make_engine(root, None, signed_in=False, api=transport)
            else:
                assert source.id == "grok"
                authorization = FakeGrok()
                monkeypatch.setattr(grok, "SUBSCRIPTION_URL", peer.base_url)
                monkeypatch.setattr(authorization, "stream_lines", http.stream_lines)
                account = grok.GrokAccount(
                    root / "subscription.bin", open_browser=lambda _: None, http=authorization
                )
                assert isinstance(account.sign_in, SignIn)
                await sign_in(account)
                transport = GrokTransport(account)
                models = transport.directory
                engine = make_engine(root, None, signed_in=False, grok=transport)
        try:
            yield engine, account, models, transport, peer
        finally:
            await engine.close_all()


async def exercise_native(source, engine, project, model):
    assert isinstance(engine, Engine)
    locate = {"factory": locate_factory, "antigravity": locate_agy, "devin": locate_devin}[
        source.id
    ]
    assert locate(sys.executable) == Path(sys.executable).resolve()
    policy = engine.session_profile.policy
    assert policy.levels() == source.permissions
    for level in policy.levels():
        assert policy.level_of(policy.to_native(level)) == level
    assert isinstance(engine.guarded_profile.create_runner(GuardedState()), GuardedRunner)
    assert model in await engine.list_models()
    session = await engine.open_new(project, model=model.id)
    assert isinstance(session, Session) and session.state is SessionState.READY
    client, native = session.rpc_client, session.session_id
    assert session.can_steer is bool(source.steer_capability or source.steer_documented)
    assert session.send_prompt("[slow] [hold] contract turn")
    await until(lambda: session.history_ready)
    turn = session.execution
    outcome = await session.steer("contract followup")
    assert outcome.ok is session.can_steer and not outcome.over
    if not outcome.ok:
        assert outcome.reason == "steer.unsupported"
        await session.interrupt()
        await turn.wait()
        assert session.send_prompt("contract followup")
    assert await session.execution.wait() == (0, "done")
    assert len(session.transcript.turns) == (1 if outcome.ok else 2)
    assert (await session.steer("late")).over
    await session.close()
    assert not client.running
    with pytest.raises(WittyError) as caught:
        await client.request("initialize", {})
    assert caught.value.backend == source.id and caught.value.sent == "no"
    assert caught.value.reason == "acp.connection.closed"
    assert native in {row.id for row in await engine.list_sessions(project)}
    reopened = await engine.open_saved(project, native)
    assert reopened.session_id == native and reopened.transcript.turns
    assert await engine.path_changed() is False
    await reopened.close()
    assert await engine.path_changed() is True


async def exercise_transport(source, engine, project, model, transport, peer):
    assert isinstance(transport, Transport) and isinstance(transport.stream, Stream)
    request = request_for(model.id)
    peer.script(say("hello", used=usage(12, 3)), http_error(403, {"error": {"message": "denied"}}))
    events = await ask(transport, request)
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "hello"
    assert isinstance(events[-1], Finished) and events[-1].usage.input_tokens == 12
    with pytest.raises(WittyError) as caught:
        await ask(transport, request)
    error = caught.value
    assert error.detail == {"status": 403} and "denied" not in error.to_payload()["ErrorDetail"]
    assert error.sent == "yes" and error.backend == source.id and len(peer.requests) == 2
    (project / "proof.txt").write_text("contract read", encoding="utf-8")
    peer.script(
        [("hold", "busy"), *call("read_file", {"file_path": "proof.txt"}, call_id="read")],
        say("complete"),
    )
    session = await engine.open_new(project, model=model.id)
    assert isinstance(session, Session) and session.can_steer and source.steering == "harness"
    assert session.send_prompt("read the file")
    await until(lambda: len(peer.requests) == 3)
    assert (await session.steer("contract followup")).ok
    peer.release("busy")
    await until(lambda: session.state is SessionState.READY)
    assert len(peer.requests) == 4 and len(session.transcript.turns) == 1
    last = json.dumps(peer.requests[-1]["input"])
    assert "contract read" in last and "contract followup" in last
    assert (await session.steer("late")).over
    await session.close()


@pytest.mark.parametrize("source", SOURCES, ids=lambda source: source.id)
def test_backend_failure_classification_distinguishes_inference_from_sign_in(source):
    from core.provider.acp import errors as acp_errors
    from core.provider.api import errors as api_errors
    from core.provider.chatgpt import errors as plan_errors
    from core.provider.grok import errors as grok_errors
    from core.provider.common.http import response_failure
    from tests.test_llm_backend import spec_of

    marker = "private upstream response"
    if source.guarded:
        error = acp_errors.classify(TimeoutError(marker), backend=source.id)
        assert isinstance(error, acp_errors.ACPError) and error.sent == "unknown"
    else:
        wire = response_failure(marker, code="timeout", status=504)
        if source.id == "api":
            error = api_errors.classify(wire, spec_of("openai"))
        elif source.id == "chatgpt":
            error = plan_errors.classify(wire)
        else:
            error = grok_errors.classify(wire)
        assert error.sent == "yes" and error.reason == "harness.request.timeout"
    assert isinstance(error, WittyError) and error.backend == source.id
    payload = error.to_payload()
    assert payload["ErrorCode"] == 504 and "sign-in" not in payload["ErrorMsg"]
    assert marker not in str(payload) + str(error)


@pytest.mark.parametrize("source", SOURCES, ids=lambda source: source.id)
def test_backend_contracts(tmp_path, monkeypatch, source):
    async def scenario():
        project = tmp_path / "project"
        project.mkdir()
        async with backend(tmp_path, source, monkeypatch) as (
            engine,
            account,
            models,
            transport,
            peer,
        ):
            assert isinstance(account, Account) and isinstance(account.snapshot(), dict)
            assert isinstance(models, Models)
            rows = await models.list_models(refresh=True)
            assert rows and all(isinstance(row, ModelInfo) for row in rows)
            for row in rows:
                assert models.model_info(row.id) == row
                assert models.model_window(row.id) == row.context_window
            models.invalidate()
            assert rows[0] in await models.list_models(refresh=True)
            if source.guarded:
                await exercise_native(source, engine, project, rows[0])
            else:
                await exercise_transport(source, engine, project, rows[0], transport, peer)
            changes = []
            account.add_listener(changes.append)
            result = await account.sign_out()
            assert changes[-1] == result == account.snapshot()
            if source.id in {"factory", "antigravity", "api"}:
                assert result["externallyManaged"] and result["auth"] != "signed-out"
            else:
                assert result["auth"] == "signed-out"
            account.remove_listener(changes.append)
            before = list(changes)
            await account.sign_out()
            assert changes == before

    asyncio.run(scenario())


@pytest.mark.parametrize("backend_id", ["devin", "factory", "antigravity"])
def test_engine_shutdown_reaps_guarded_process_even_before_runner_release(tmp_path, backend_id):
    from tests.fusion_acp_support import make_guarded_engine

    async def scenario():
        if backend_id == "devin":
            engine = make_guarded_engine(tmp_path).engine
        elif backend_id == "factory":
            engine = factory_engine(tmp_path)[0]
        else:
            engine = agy_engine(tmp_path).engine
        profile = engine.guarded_profile
        runner = profile.create_runner(GuardedState())
        root = tmp_path / "worker"
        root.mkdir()
        try:
            await runner.start_process(
                profile,
                root=root,
                environment=profile.environment,
                configuration=profile.configuration(),
            )
            client = runner.state.client
            assert client.running
            await engine.close_all()
            assert not client.running
        finally:
            await runner.close_process()
            await engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize("backend_id", ["factory", "antigravity"])
def test_external_sign_out_closes_only_its_own_native_processes_and_preserves_history(
    tmp_path, backend_id
):
    async def scenario():
        factory, _, project = factory_engine(tmp_path)
        agy = agy_engine(tmp_path).engine
        engine, other = (factory, agy) if backend_id == "factory" else (agy, factory)
        profile = engine.guarded_profile
        runner = profile.create_runner(GuardedState())
        try:
            session, survivor = await asyncio.gather(
                engine.open_new(project), other.open_new(project)
            )
            assert session.send_prompt("preserve this") and survivor.send_prompt("[hold] stay open")
            await until(lambda: survivor.history_ready)
            assert await session.execution.wait() == (0, "done")
            native, original = session.session_id, session.rpc_client
            (first, *_) = await engine.list_models()
            engine.models.learn_window(first.id, 123456)
            assert (await engine.list_models())[0].context_window == 123456
            await runner.start_process(
                profile, root=project, environment=profile.environment, configuration={}
            )
            guarded = runner.state.client
            assert original.running and guarded.running and original is not guarded
            result = await engine.account_service.sign_out()
            assert result["externallyManaged"] and result["enabled"]
            assert not original.running and not guarded.running and not engine.closing
            assert not engine.controllers and not engine.capabilities and not engine.running
            assert engine.model_info(first.id) is None and engine.model_window(first.id) is None
            if backend_id == "antigravity":
                assert (result["version"], result["acp"], result["auth"]) == ("", None, "unknown")
            assert other.running and survivor.busy
            await survivor.interrupt()
            await survivor.execution.wait()
            assert native in {row.id for row in await engine.list_sessions(project)}
            restored = await engine.open_saved(project, native)
            assert restored.rpc_client is not original and restored.transcript.turns
            assert restored.send_prompt("continue")
            assert await restored.execution.wait() == (0, "done")
        finally:
            await runner.close_process()
            await asyncio.gather(engine.close_all(), other.close_all())

    asyncio.run(scenario())


def test_api_sign_out_cancels_only_api_streams_on_a_shared_http_client(tmp_path, monkeypatch):
    async def scenario():
        with FakeResponses() as peer:
            engine = make_engine(tmp_path, peer)
            path = settings_with(tmp_path, peer.base_url, provider="openai")
            store = store_for(path)
            transport = ApiTransport(store, http=engine.http)
            monkeypatch.setattr(store, "api_stamp", lambda: (1, 1))
            (spec,) = transport.specs()
            request = request_for(spec.id)
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved["customModels"][0]["maxContextLimit"] = 128000
            path.write_text(json.dumps(saved), encoding="utf-8")
            before = path.read_bytes()
            assert transport.directory.model_window(spec.id) == 64000
            peer.script(
                [("hold", "api"), *say("stale")],
                [("hold", "plan"), *say("survived")],
                say("reconnected"),
            )
            try:
                pending = asyncio.create_task(ask(transport, request))
                await until(lambda: len(peer.requests) == 1)
                plan = asyncio.create_task(ask(engine.plan_transport, request_for("gpt-6.1-sol")))
                await until(lambda: len(peer.requests) == 2)
                account = engine.subscription.snapshot()
                await store.sign_out()
                await until(pending.done)
                assert pending.cancelled() and not plan.done()
                assert engine.subscription.snapshot() == account and path.read_bytes() == before
                assert transport.directory.model_window(spec.id) == 128000
                peer.release("plan")
                assert "".join(e.text for e in await plan if isinstance(e, TextDelta)) == "survived"
                events = await ask(transport, request)
                assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "reconnected"
                assert peer.headers[0]["authorization"] == peer.headers[2]["authorization"]
            finally:
                peer.release("api")
                peer.release("plan")
                await engine.close_all()

    asyncio.run(scenario())


def test_api_sign_out_discards_late_credentials_and_model_probes(tmp_path, monkeypatch):
    import threading
    from tests.test_providers import Opener, conn

    async def scenario():
        with FakeResponses() as peer:
            store = store_for(settings_with(tmp_path, peer.base_url, provider="openai"))
            transport = ApiTransport(store)
            (spec,) = transport.specs()
            started, probing, release = threading.Event(), threading.Event(), threading.Event()
            original = store.api_key

            def read_key(model):
                started.set()
                assert release.wait(10)
                return original(model)

            def opener(request, **options):
                probing.set()
                assert release.wait(10)
                return Opener({"data": [{"id": "late"}]})(request, **options)

            monkeypatch.setattr(store, "api_key", read_key)
            monkeypatch.setattr(store, "_opener", opener)
            pending = asyncio.create_task(ask(transport, request_for(spec.id)))
            probe = asyncio.create_task(store.list_models(conn(keyHint="${TEST_API_KEY}")))
            try:
                await until(lambda: started.is_set() and probing.is_set())
                await store.sign_out()
            finally:
                release.set()
            for task in (pending, probe):
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert not peer.requests

    asyncio.run(scenario())


def test_contracts_import_without_a_backend_or_execution_runtime(tmp_path):
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            (
                "import sys; from core.provider import contracts; "
                "assert all(getattr(contracts, name)._is_protocol for name in "
                "('Account', 'SignIn', 'Models', 'Stream', 'Transport', 'Engine', 'Session', 'GuardedRunner')); "
                "assert not any(m.startswith(('core.harness', 'core.fusion', 'desktop')) for m in sys.modules); "
                "assert {m for m in sys.modules if m.startswith('core.provider.')} == "
                "{'core.provider.contracts', 'core.provider.model', 'core.provider.inference'}"
            ),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    assert not list(tmp_path.iterdir())


def test_models_and_stream_contracts_use_the_production_plan_directory_and_transport(tmp_path):
    async def run():
        with FakeResponses() as peer:
            engine = make_engine(tmp_path, peer)
            try:
                models: Models = engine.plan_directory
                transport: Transport = engine.plan_transport
                stream: Stream = transport.stream
                assert isinstance(models, Models) and isinstance(transport, Transport)
                assert isinstance(stream, Stream)
                available = await models.list_models(refresh=True)
                assert available and all(type(model) is ModelInfo for model in available)
                model = available[0]
                assert models.model_info(model.id) == model
                assert models.model_window(model.id) == model.context_window
                peer.script(say("contract reply", used=usage(12, 3)))
                request = build_request(
                    model=model.id, instructions="", items=[], tools=[], reasoning=None
                )
                events = [event async for event in stream(request)]
                assert (
                    "".join(event.text for event in events if isinstance(event, TextDelta))
                    == "contract reply"
                )
                assert isinstance(events[-1], Finished) and events[-1].usage.input_tokens == 12
                assert len(peer.requests) == 1 and peer.requests[0]["model"] == model.id
                models.invalidate()
                assert models.model_window(model.id) is None
            finally:
                await engine.close_all()

    asyncio.run(run())


def test_plan_account_and_sign_in_execute_the_shared_contracts(tmp_path):
    async def run():
        with FakeOpenAIAuth() as auth:
            engine = make_engine(tmp_path, None, signed_in=False, endpoints=auth.endpoints)
            try:
                account: Account = engine.subscription
                assert isinstance(account, Account) and account.snapshot()["auth"] == "signed-out"
                host = engine.accounts.host_id()
                browser = FakeBrowser(auth, host_id=host, app_name="Contract")
                flow: SignIn = ChatGPTSignIn(
                    engine.http,
                    auth.endpoints,
                    host_id=host,
                    app_name="Contract",
                    open_browser=browser,
                    store=engine.accounts,
                )
                assert isinstance(flow, SignIn)
                flow.start()
                flow.start()
                record = await flow.result()
                assert await flow.result() is record and len(auth.forms("token")) == 1
                browser.wait()
                assert account.snapshot()["auth"] == "signed-in"
                views = []
                account.add_listener(views.append)
                signed_out = await account.sign_out(record.client_id)
                assert signed_out["auth"] == "signed-out" and views[-1] == signed_out
                assert len(auth.forms("revoke")) == 1
                account.remove_listener(views.append)
                before = list(views)
                await account.sign_out()
                assert views == before
            finally:
                await engine.close_all()

    asyncio.run(run())


def test_api_models_contract_owns_cache_refresh_and_neutral_capabilities(tmp_path, monkeypatch):
    config = settings_with(tmp_path, "https://catalog.invalid/v1")
    store = store_for(config)
    reads = []
    original = store.api_models

    def read():
        reads.append(True)
        return original()

    monkeypatch.setattr(store, "api_models", read)
    monkeypatch.setattr(store, "api_stamp", lambda: (1, 1))
    directory: Models = ApiTransport(store).directory
    assert isinstance(directory, Models)
    models = asyncio.run(directory.list_models())
    assert len(models) == 1 and type(models[0]) is ModelInfo
    model = models[0]
    assert directory.model_info(model.id) == model
    assert directory.model_window(model.id) == 64_000 and len(reads) == 1
    data = json.loads(config.read_text(encoding="utf-8"))
    data["customModels"][0]["maxContextLimit"] = 128_000
    config.write_text(json.dumps(data), encoding="utf-8")
    assert directory.model_window(model.id) == 64_000 and len(reads) == 1
    directory.invalidate()
    assert directory.model_window(model.id) == 128_000 and len(reads) == 2
    assert asyncio.run(directory.list_models(refresh=True))[0].context_window == 128_000
    assert len(reads) == 3 and directory.model_info("missing") is None


def test_transport_contract_executes_api_responses_without_a_plan_account(tmp_path):
    async def run():
        with FakeApi() as peer:
            config = settings_with(tmp_path, peer.base_url, provider="openai", apiKey=None)
            backend = ApiTransport(store_for(config), http=HttpClient())
            transport: Transport = backend
            spec = backend.providers.api_models()[0]
            peer.script(say("API reply", used=usage(8, 2)))
            request = build_request(
                model=spec.id, instructions="", items=[], tools=[], reasoning=None
            )
            assert isinstance(transport, Transport)
            events = [event async for event in transport.stream(request)]
            assert (
                "".join(event.text for event in events if isinstance(event, TextDelta))
                == "API reply"
            )
            assert isinstance(events[-1], Finished) and events[-1].usage.input_tokens == 8
            assert len(peer.posts) == 1 and peer.posts[0][0] == "/v1/responses"
            assert "authorization" not in peer.posts[0][1]

    asyncio.run(run())
