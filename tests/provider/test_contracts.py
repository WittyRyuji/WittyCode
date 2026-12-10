# --------------------------------------------------------------------------
# Info      :   Verify neutral contracts against real model and transport implementations.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   All files and synthetic HTTP peers belong to the managed test invocation.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Contract definitions do not imply that the unfinished six-backend migration has passed."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

from core.provider.contracts import Account, Models, SignIn, Stream, Transport
from core.provider.chatgpt.auth import ChatGPTSignIn
from tests.fake_openai_auth import FakeBrowser, FakeOpenAIAuth
from core.provider.inference import Finished, TextDelta
from core.provider.model import ModelInfo
from core.provider.common.responses import build_request
from core.provider.api.transport import ApiTransport
from core.provider.common.http import HttpClient
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses, say, usage
from tests.llm_support import FakeApi
from tests.test_llm_backend import settings_with, store_for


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
