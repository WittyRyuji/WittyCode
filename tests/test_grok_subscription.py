# --------------------------------------------------------------------------
# Info      :   Grok device sign-in and routing against a fake subscription service; never use a…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Grok device sign-in and routing against a fake subscription service; never use a real account."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

from desktop.setting.catalog import build_catalog
from core.harness.errors import WittyHarnessError
from core.provider.common.http import response_failure
from core.provider.errors import request_refused
from core.provider.common.http import HttpClient
from core.http_response import HttpResponse
from core.provider.inference import Shape, TextDone
from core.provider.common.responses import build_request
from core.provider.grok import account as grok
from core.provider.grok.transport import GrokTransport
from core.provider.grok import auth, models as catalog, transport
from core.provider.grok.errors import GrokPlanError
from core.provider.sources import GROK_PREFIX
from core.provider.api.transport import ApiTransport
from core.provider.api.account import ApiAccount
from tests.chatgpt_support import make_engine
from tests.fake_responses import say

ACCESS = "access-" + "demo-subscription-token"
REFRESH = "refresh-" + "demo-subscription-token"
DEVICE = "device-" + "demo-subscription-token"
VERIFY = "https://accounts.x.ai/activate"
MODEL = GROK_PREFIX + "grok-4.7"


def reply(status, **data):
    return HttpResponse(status, {}, json.dumps(data).encode())


def token_reply(access=ACCESS, refresh=REFRESH, expires=3600):
    return reply(200, access_token=access, refresh_token=refresh, expires_in=expires)


class FakeGrok(HttpClient):
    def __init__(self):
        self.auth = asyncio.Event()
        self.auth.set()
        self.device = reply(
            200,
            device_code=DEVICE,
            user_code="DEMO-2048",
            verification_uri=VERIFY,
            expires_in=60,
            interval=1,
        )
        self.poll = [token_reply()]
        self.refresh = token_reply(ACCESS + "-rotated", REFRESH + "-rotated")
        self.rows = reply(
            200,
            data=[
                {
                    "id": "grok-4.7",
                    "api_backend": "responses",
                    "context_window": 420_000,
                    "input_modalities": ["text", "image"],
                },
                {"id": "grok-imagine-image", "api_backend": "image", "context_window": 100_000},
                {"id": "grok-4-multi-agent", "api_backend": "responses", "context_window": 100_000},
                {
                    "id": "no-tools",
                    "api_backend": "responses",
                    "context_window": 100_000,
                    "supports_tools": False,
                },
            ],
        )
        self.requests = []
        self.inference = []
        self.responses = [say("A subscription answer.")]

    async def request(self, method, url, *, form=None, headers=None, **kwargs):
        self.requests.append((method, url, form, headers))
        if url == auth.DEVICE_URL:
            return self.device
        if url == auth.TOKEN_URL and form["grant_type"] == "refresh_token":
            await asyncio.sleep(0)
            return self.refresh
        if url == auth.TOKEN_URL:
            await self.auth.wait()
            return self.poll.pop(0)
        assert url == grok.SUBSCRIPTION_URL + "/models"
        return self.rows

    async def stream_lines(self, method, url, *, headers=None, json_body=None, **kwargs):
        self.inference.append((method, url, headers, json_body))
        packets = self.responses.pop(0)
        if isinstance(packets, Exception):
            raise packets
        for packet in packets:
            yield "data: " + json.dumps(packet)
            yield ""


def make_store(tmp_path: Path) -> ApiAccount:
    return ApiAccount(models_file=tmp_path / "models.json", sidecar=tmp_path / "providers.json")


@pytest.fixture(autouse=True)
def fake_protection(monkeypatch):
    # This file exercises the persistence contract on every platform; the Electron scenario uses real Windows DPAPI.
    def crypt(data, *, decrypt=False, entropy=None):
        assert entropy == grok._ENTROPY
        return bytes(byte ^ 0xA9 for byte in data)

    monkeypatch.setattr(grok.secret_protection, "crypt", crypt)


@pytest.fixture(autouse=True)
def no_poll_delay(monkeypatch):
    delays = []

    async def sleep(delay):
        delays.append(delay)
        await asyncio.sleep(0)

    monkeypatch.setattr(auth, "sleep", sleep)
    return delays


async def sign_in(sub):
    sub.login()
    assert sub.snapshot()["auth"] == "signing-in"
    await sub.sign_in.result()


def test_subscription_contracts_publish_only_the_current_catalog_and_allow_relogin(tmp_path):
    from core.harness.errors import WittyHarnessError
    from core.provider.contracts import Account, Models, SignIn, Transport
    from desktop.setting.grok_panel import GrokPanel

    async def go():
        http = FakeGrok()
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda _: None, http=http
        )
        assert isinstance(sub, Account) and isinstance(sub.sign_in, SignIn)
        assert isinstance(sub.directory, Models) and isinstance(GrokTransport(sub), Transport)
        updates = []
        sub.add_listener(updates.append)
        http.poll.insert(0, reply(400, error="expired_token", error_description=DEVICE))
        with pytest.raises(WittyHarnessError) as expired:
            await sign_in(sub)
        assert expired.value.code == 408 and expired.value.sent == "no"
        page = await GrokPanel(sub).account({})
        assert page["error"]["ErrorCode"] == 408 and "已过期" in page["error"]["ErrorMsg"]
        assert page["error"]["ErrorDetail"] == expired.value.to_payload()["ErrorDetail"]
        assert DEVICE not in str(page)
        assert not sub.path.exists() and not await sub.directory.list_models()
        await sign_in(sub)
        assert [state["auth"] for state in updates] == ["signed-in"]
        assert not updates[0]["code"] and not updates[0]["error"]
        sub.directory.invalidate()
        assert sub.directory.model_window(MODEL) == 420_000
        http.rows = reply(200, data=[{"id": "grok-4.3"}])
        (info,) = await sub.directory.list_models(refresh=True)
        assert info.id == GROK_PREFIX + "grok-4.3" and sub.directory.model_info(MODEL) is None
        assert sub.directory.model_window(info.id) == 1_000_000
        sub.remove_listener(updates.append)
        assert (await sub.sign_out())["auth"] == "signed-out"
        assert not await sub.directory.list_models(refresh=True) and len(updates) == 1

    asyncio.run(go())


def test_subscription_echo_never_exposes_credentials_or_reports_an_api_key(tmp_path):
    async def go():
        http = FakeGrok()
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda _: None, http=http
        )
        await sign_in(sub)
        http.responses = [say(ACCESS)]
        with pytest.raises(GrokPlanError, match="grok.plan.echo") as caught:
            _ = [e async for e in GrokTransport(sub).stream({"model": MODEL})]
        payload = caught.value.to_payload()
        assert ACCESS not in str(payload) and "API Key" not in str(payload)
        assert caught.value.sent != "no" and len(http.inference) == 1

    asyncio.run(go())


def test_missing_subscription_cannot_route_a_saved_model_to_plan_or_console(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from core.harness.checkpoint import TurnDispatch

    async def go():
        api = Mock()
        backend = make_engine(tmp_path, None, signed_in=False, api=api)
        backend.plan_transport.stream = Mock()
        assert backend.model_info(MODEL) is None and backend.model_window(MODEL) is None
        discarded, published = [], Mock()
        receipt = TurnDispatch(
            SimpleNamespace(id="first", origin={}),
            Mock(written=False),
            current=lambda: True,
            discard_first=discarded.append,
            publish=published,
        )
        with pytest.raises(GrokPlanError, match="grok.auth.required") as caught:
            _ = [
                e
                async for e in receipt.stream(
                    {"model": MODEL},
                    open_stream=backend.stream,
                    before_send=lambda: None,
                    refused=request_refused,
                )
            ]
        assert discarded == ["first"] and not receipt.retained and not receipt.attempted
        published.assert_not_called()
        assert caught.value.sent == "no" and not api.mock_calls
        backend.plan_transport.stream.assert_not_called()
        await backend.close_all()

    asyncio.run(go())


def test_a_waiting_route_cannot_borrow_a_replacement_subscriptions_token(tmp_path, no_poll_delay):
    async def go():
        http = FakeGrok()
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda _: None, http=http
        )
        from types import SimpleNamespace

        from core.harness import title

        await sign_in(sub)
        manager = make_engine(tmp_path, None, signed_in=False, grok=GrokTransport(sub))
        controller = SimpleNamespace(manager=manager)
        first = title.source(controller, MODEL)
        assert first is not None
        async with sub._refresh_lock:
            waiting = asyncio.create_task(sub.authorize(MODEL))
            await asyncio.sleep(0)
            assert not waiting.done()
            await sub.sign_out()
            http.poll.append(token_reply(ACCESS + "-other", REFRESH + "-other"))
            await sign_in(sub)
        with pytest.raises(GrokPlanError, match="grok.auth.changed"):
            await waiting
        assert not http.inference
        assert (await sub.authorize(MODEL))[1] == ACCESS + "-other"
        assert title.source(controller, MODEL) != first
        await manager.close_all()

    asyncio.run(go())


def test_device_login_discovers_the_account_models_and_keeps_tokens_out_of_page_and_provider_files(
    tmp_path, no_poll_delay
):
    async def go():
        http, pages = FakeGrok(), []
        http.poll[:0] = [reply(400, error="authorization_pending"), reply(400, error="slow_down")]
        store = make_store(tmp_path)
        sub = grok.GrokAccount(tmp_path / "subscription.bin", open_browser=pages.append, http=http)
        await sign_in(sub)
        assert pages == [VERIFY] and no_poll_delay == [1, 1, 6]
        assert sub.snapshot() == {"auth": "signed-in", "code": "", "canOpen": False, "error": ""}
        assert http.requests[0][:3] == (
            "POST",
            auth.DEVICE_URL,
            {"client_id": auth.CLIENT_ID, "scope": auth.SCOPE},
        )
        assert http.requests[1][2] == {
            "grant_type": auth.DEVICE_GRANT,
            "client_id": auth.CLIENT_ID,
            "device_code": DEVICE,
        }
        assert http.requests[-1] == (
            "GET",
            grok.SUBSCRIPTION_URL + "/models",
            None,
            {"Accept": "application/json", "Authorization": "Bearer " + ACCESS},
        )
        assert (
            ACCESS.encode() not in sub.path.read_bytes()
            and REFRESH.encode() not in sub.path.read_bytes()
        )
        assert not store.models_file.exists() and not store.sidecar.exists()

        sub = grok.GrokAccount(sub.path, open_browser=pages.append, http=http)
        (model,) = list(sub.directory.available.values())
        assert (model.id, model.context_window, model.supports_images) == (MODEL, 420_000, True)
        assert ApiTransport(store, http).spec(MODEL) is None
        events = [
            e
            async for e in GrokTransport(sub).stream(
                {
                    "model": MODEL,
                    "input": [],
                    "stream": True,
                    "store": False,
                    "service_tier": "priority",
                    "base_url": "https://example.invalid",
                    "headers": {"Authorization": "wrong"},
                }
            )
        ]
        assert any(isinstance(e, TextDone) and e.text == "A subscription answer." for e in events)
        ((method, url, headers, body),) = http.inference
        assert (method, url, headers["Authorization"]) == (
            "POST",
            grok.SUBSCRIPTION_URL + "/responses",
            "Bearer " + ACCESS,
        )
        assert headers["X-XAI-Token-Auth"] == "xai-grok-cli"
        assert headers["x-grok-model-override"] == model.display_name
        assert headers["x-grok-client-version"] == transport._PROXY_CLIENT_VERSION
        assert body == {"model": "grok-4.7", "input": [], "stream": True, "store": False}
        await sub.sign_out()
        assert (
            sub.snapshot()["auth"] == "signed-out"
            and not sub.path.exists()
            and sub.directory.model_info(MODEL) is None
        )
        with pytest.raises(GrokPlanError):
            _ = [e async for e in GrokTransport(sub).stream({"model": MODEL})]
        assert len(http.inference) == 1

    asyncio.run(go())


def test_expiring_token_refreshes_once_for_concurrent_turns_and_rotation_is_persistent(tmp_path):
    async def go():
        http = FakeGrok()
        http.poll = [token_reply(expires=15)]
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda url: None, http=http
        )
        await sign_in(sub)
        assert (
            await asyncio.gather(sub.access_token(), sub.access_token())
            == [ACCESS + "-rotated"] * 2
        )
        refreshes = [r for r in http.requests if r[2] and r[2].get("grant_type") == "refresh_token"]
        assert [r[2]["refresh_token"] for r in refreshes] == [REFRESH]
        restored = grok.GrokAccount(sub.path, open_browser=lambda url: None, http=http)
        assert await restored.access_token() == ACCESS + "-rotated"
        assert restored._tokens.refresh == REFRESH + "-rotated"
        restored._tokens = replace(restored._tokens, expires=0)
        http.refresh = reply(400, error="invalid_grant", error_description=REFRESH)
        with pytest.raises(GrokPlanError, match="grok.auth.invalid"):
            await restored.access_token()
        assert not restored.path.exists() and not restored.directory.available
        assert REFRESH not in str(restored.snapshot())

    asyncio.run(go())


@pytest.mark.parametrize("status", [401, 403, 426, 429])
def test_rejected_subscription_never_sends_the_turn_to_an_api_key_route(tmp_path, status):
    async def go():
        http = FakeGrok()
        http.responses = [response_failure(ACCESS, status=status)]
        store = make_store(tmp_path)
        store.models_file.write_text(
            json.dumps(
                {
                    "customModels": [
                        {
                            "model": "grok-4.7",
                            "baseUrl": "https://api.x.ai/v1",
                            "provider": "openai",
                            "maxContextLimit": 500_000,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda url: None, http=http
        )
        await sign_in(sub)
        api = ApiTransport(store, http)
        backend = make_engine(tmp_path, None, signed_in=False, api=api, grok=GrokTransport(sub))
        (custom,) = api.specs()
        assert backend.model_info(MODEL) == sub.directory.model_info(MODEL)
        assert backend.model_window(MODEL) == 420_000
        assert backend.model_info(custom.id).context_window == 500_000
        custom_route = await api.route(custom)
        assert custom_route.url == "https://api.x.ai/v1/responses"
        assert not set(transport.inference_headers(custom.native)) & custom_route.headers.keys()
        with pytest.raises(GrokPlanError) as caught:
            _ = [e async for e in backend.stream({"model": MODEL})]
        error = caught.value
        assert error.sent == "yes" and error.backend == "grok"
        assert error.detail == {"status": status} and error.code == (
            502 if status == 426 else status
        )
        assert (
            error.reason
            == {
                401: "grok.plan.rejected",
                403: "grok.plan.denied",
                426: "grok.plan.update",
                429: "grok.plan.limit",
            }[status]
        )
        assert ACCESS not in str(error.to_payload()) and REFRESH not in str(error.to_payload())
        assert [r[1] for r in http.inference] == [grok.SUBSCRIPTION_URL + "/responses"]

    asyncio.run(go())


def test_subscription_cancellation_closes_its_own_stream_without_api_or_plan(tmp_path):
    async def scenario():
        opened, closed = asyncio.Event(), asyncio.Event()

        class WaitingPeer(FakeGrok):
            async def stream_lines(self, method, url, **kwargs):
                assert url == grok.SUBSCRIPTION_URL + "/responses"
                try:
                    opened.set()
                    yield 'data: {"type":"response.created","response":{"id":"live"}}'
                    yield ""
                    await asyncio.Event().wait()
                finally:
                    closed.set()

        peer = WaitingPeer()
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda _: None, http=peer
        )
        await sign_in(sub)
        engine = make_engine(tmp_path, None, signed_in=False, grok=GrokTransport(sub))

        async def consume():
            return [event async for event in engine.stream({"model": MODEL})]

        task = asyncio.create_task(consume())
        try:
            await asyncio.wait_for(opened.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert closed.is_set()
            assert engine.model_info(MODEL) == sub.directory.model_info(MODEL)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await engine.close_all()

    asyncio.run(scenario())


def test_reasoning_catalog_merges_documented_defaults_and_exact_account_capabilities(tmp_path):
    http = FakeGrok()
    # A pre-upgrade encrypted profile gets the documented levels without signing in again.
    path = tmp_path / "subscription.bin"
    before = {
        "tokens": {"access": ACCESS, "refresh": REFRESH, "expires": 2_000_000_000},
        "models": [{"id": "grok-4.7", "window": 500_000, "images": True}],
    }
    path.write_bytes(
        grok.secret_protection.crypt(json.dumps(before).encode(), entropy=grok._ENTROPY)
    )
    sub = grok.GrokAccount(path, open_browser=lambda url: None, http=http)
    offered = build_catalog(grok_models=list(sub.directory.available.values())).find(MODEL)
    assert (
        offered["efforts"] == ["low", "medium", "high", "xhigh"]
        and offered["defaultEffort"] == "high"
    )
    (info,) = list(sub.directory.available.values())
    assert info.efforts == tuple(offered["efforts"]) and info.default_effort == "high"

    base = {"api_backend": "responses", "context_window": 200_000}
    rows = [
        base | values
        for values in (
            {
                "id": "grok-4.7-latest",
                "reasoning_efforts": ["xhigh", "medium", "max", "none", "medium", 42],
                "default_reasoning_effort": "medium",
            },
            {"id": "grok-4.7", "supports_reasoning_effort": False},
            {"id": "grok-4.3"},
            {"id": "grok-4.5"},
            {"id": "grok-4.6"},
            {"id": "other"},
        )
    ]
    models = [model.info() for model in catalog._models({"data": rows}, ACCESS)]
    assert {model.display_name: (model.efforts, model.default_effort) for model in models} == {
        "grok-4.7-latest": (("medium", "xhigh"), "medium"),
        "grok-4.7": ((), ""),
        "grok-4.3": (("off", "low", "medium"), "low"),
        "grok-4.5": (("low", "medium", "high"), "high"),
        "grok-4.6": (("low", "medium", "high", "xhigh"), "high"),
        "other": ((), ""),
    }


def test_reasoning_catalog_reads_described_levels_and_their_default():
    def level(value, default=False):
        return {"id": value, "value": value, "label": value.title(), "default": default}

    base = {
        "api_backend": "responses",
        "context_window": 256_000,
        "supports_reasoning_effort": True,
    }
    rows = [
        base
        | {
            "id": "grok-4.8",
            "reasoning_effort": "medium",
            "reasoning_efforts": [
                level("xhigh"),
                level("high", True),
                level("medium"),
                level("low"),
            ],
        },
        base | {"id": "grok-4.9", "reasoning_efforts": [level("high", True), level("low")]},
        base | {"id": "grok-4.7", "reasoning_effort": "high", "reasoning_efforts": [level("low")]},
    ]
    models = [model.info() for model in catalog._models({"data": rows}, ACCESS)]
    assert {model.display_name: (model.efforts, model.default_effort) for model in models} == {
        "grok-4.8": (("low", "medium", "high", "xhigh"), "high"),
        "grok-4.9": (("low", "high"), "high"),
        "grok-4.7": (("low",), "low"),
    }


def test_harness_effort_is_sent_unchanged_except_xai_none_and_never_sent_for_invalid_level(
    tmp_path,
):
    async def go():
        http = FakeGrok()
        http.rows = reply(200, data=[{"id": "grok-4.7"}, {"id": "grok-4.3"}])
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda url: None, http=http
        )
        await sign_in(sub)
        backend = make_engine(tmp_path, None, signed_in=False, grok=GrokTransport(sub))
        http.responses = [say("OK")] * 5
        for model, levels in (
            (MODEL, ("low", "medium", "high", "xhigh")),
            (GROK_PREFIX + "grok-4.3", ("off",)),
        ):
            for effort in levels:
                request = build_request(
                    model=model,
                    instructions="",
                    items=[],
                    tools=[],
                    reasoning=effort,
                    shape=Shape(),
                )
                _ = [event async for event in backend.stream(request)]
                _, _, headers, body = http.inference[-1]
                assert (
                    headers["x-grok-model-override"]
                    == body["model"]
                    == model.removeprefix(GROK_PREFIX)
                )
                assert "wc_reasoning_effort" not in body
                if effort == "off":
                    assert body["reasoning"] == {"effort": "none"} and "include" not in body
                else:
                    assert body["reasoning"] == {"effort": effort, "summary": "auto"}
        for effort in ("max", "off"):
            request = build_request(
                model=MODEL, instructions="", items=[], tools=[], reasoning=effort, shape=Shape()
            )
            with pytest.raises(GrokPlanError, match="grok.model.effort"):
                _ = [event async for event in backend.stream(request)]
        assert len(http.inference) == 5

    asyncio.run(go())


def test_device_grant_without_subscription_model_access_is_not_saved(tmp_path):
    async def go():
        http = FakeGrok()
        http.rows = reply(403, error_description=ACCESS)
        sub = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda url: None, http=http
        )
        with pytest.raises(GrokPlanError, match="grok.plan.denied"):
            await sign_in(sub)
        assert sub.snapshot()["auth"] == "signed-out" and sub.sign_in.error.detail == {
            "status": 403
        }
        assert (
            ACCESS not in sub.snapshot()["error"]
            and not sub.path.exists()
            and not list(sub.directory.available.values())
        )

    asyncio.run(go())


def test_cancelled_or_untrusted_device_login_writes_no_credentials(tmp_path):
    async def go():
        http, pages = FakeGrok(), []
        http.auth.clear()
        sub = grok.GrokAccount(tmp_path / "subscription.bin", open_browser=pages.append, http=http)
        sub.login()
        await asyncio.sleep(0)
        assert sub.snapshot()["code"] == "DEMO-2048" and DEVICE not in str(sub.snapshot())
        sub.login()  # two clicks are one device grant
        await sub.cancel_login()
        assert (
            pages == [VERIFY] and not sub.path.exists() and sub.snapshot()["auth"] == "signed-out"
        )
        assert [r[1] for r in http.requests] == [auth.DEVICE_URL]

        http.device = reply(
            200,
            device_code=DEVICE,
            user_code="DEMO-2048",
            verification_uri="https://accounts.x.ai@untrusted.example/activate",
        )
        with pytest.raises(GrokPlanError, match="grok.auth.failed"):
            await sign_in(sub)
        assert (
            pages == [VERIFY]
            and not sub.path.exists()
            and sub.snapshot()["error"] == "grok.auth.failed"
        )

    asyncio.run(go())
