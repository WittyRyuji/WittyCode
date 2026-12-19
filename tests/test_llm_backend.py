# --------------------------------------------------------------------------
# Info      :   ``ApiTransport`` against servers on this machine: the models of the providers in…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""``ApiTransport`` against servers on this machine: the models of the providers in settings.json, a request to each kind of API with its
key and headers, the events that come back, and what the user is told when it fails."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest

from core.harness.errors import WittyHarnessError
from desktop.localization.messages import message as localized
from core.provider.inference import Finished, ItemDone, TextDone
from core.provider.common.responses import build_request
from core.prompt.input import user_message
from core.provider.api.transport import ApiTransport, route_of
from core.provider.api.errors import classify
from core.provider.api import is_api_model
from core.provider.common.route import ANTHROPIC, CHAT, RESPONSES
from core.provider.api.models import ApiModelSpec, ProviderError, _Key
from core.provider.api.account import ApiAccount
from tests.fake_responses import say
from tests.llm_support import FakeApi, http_error, lines_of


def settings_with(tmp_path: Path, base_url: str, **entry: Any) -> Path:
    """A settings.json with one custom model; a key in ``entry`` set to ``None`` is left out."""
    path = tmp_path / "factory.json"
    base = {
        "model": "m-1",
        "displayName": "Model One",
        "baseUrl": base_url,
        "apiKey": "${TEST_API_KEY}",
        "provider": "generic-chat-completion-api",
        "maxContextLimit": 64_000,
    }
    merged = {**base, **entry}
    path.write_text(
        json.dumps(
            {"customModels": [{k: v for k, v in merged.items() if v is not None}], "other": 1}
        ),
        encoding="utf-8",
    )
    return path


def store_for(
    path: Path, environ: dict[str, str] | None = None, registry: dict[str, str] | None = None
) -> ApiAccount:
    return ApiAccount(
        models_file=path,
        sidecar=path.with_name("providers.json"),
        environ={"TEST_API_KEY": "sk-test-1"} if environ is None else environ,
        registry_env=lambda: registry or {},
    )


def request_for(model_id: str, reasoning: str | None = None) -> dict:
    return build_request(
        model=model_id,
        instructions="be brief",
        items=[user_message("hi")],
        tools=[],
        reasoning=reasoning,
    )


async def ask(backend: ApiTransport, request: dict) -> list:
    return [event async for event in backend.stream(request)]


def model_id_of(store: ApiAccount) -> str:
    (spec,) = store.api_models()
    return spec.id


def spec_of(kind: str, **over: Any) -> ApiModelSpec:
    base: dict[str, Any] = dict(
        id="api:p:custom:m-0",
        native="m",
        display="M",
        provider_id="p",
        provider_name="P",
        kind=kind,
        base_url="https://x.example/v1/",
        window=None,
        max_output=None,
        reasoning="",
        images=True,
        bearer=False,
        headers=(),
        extra_args={},
        key=_Key("env", "${K}"),
    )
    return ApiModelSpec(**{**base, **over})


# ------------------------------------------------------------------------------------------------ the models


def test_the_providers_entries_are_the_models_with_the_window_the_room_and_the_level_the_user_gave(
    tmp_path,
):
    path = settings_with(
        tmp_path,
        "https://api.example.com/v1",
        maxContextLimit=1_024_000,
        maxOutputTokens=128_000,
        reasoningEffort="high",
        noImageSupport=False,
    )
    backend = ApiTransport(store_for(path))
    (model,) = backend.models()
    assert (
        is_api_model(model.id)
        and model.id.startswith("api:")
        and model.id.endswith(":custom:Model-One-0")
    )
    assert (
        model.display_name,
        model.context_window,
        model.default_effort,
        model.efforts,
        model.supports_images,
    ) == (
        "Model One",
        1_024_000,
        "high",
        ("off", "minimal", "low", "medium", "high", "xhigh", "max"),
        True,
    )
    spec = backend.spec(model.id)
    assert (
        spec is not None
        and spec.native == "m-1"
        and spec.max_output == 128_000
        and spec.kind == "generic-chat-completion-api"
    )


def test_without_a_level_there_is_no_reasoning_menu_and_a_chat_model_takes_no_pictures_unless_told(
    tmp_path,
):
    (chat,) = ApiTransport(
        store_for(settings_with(tmp_path, "https://a.example/v1", maxContextLimit=None))
    ).models()
    assert (chat.efforts, chat.default_effort, chat.context_window, chat.supports_images) == (
        (),
        "",
        None,
        False,
    )
    claude = ApiTransport(
        store_for(settings_with(tmp_path, "https://a.example", provider="anthropic"))
    ).models()[0]
    assert claude.supports_images is True


def test_a_bedrock_model_is_one_of_the_own_loop_and_a_model_that_is_gone_is_unknown(tmp_path):
    path = tmp_path / "f.json"
    entry = {
        "model": "b",
        "baseUrl": "https://bedrock-runtime.us-west-2.amazonaws.com",
        "provider": "bedrock-converse",
        "bedrock": {"awsRegion": "us-west-2"},
    }
    path.write_text(json.dumps({"customModels": [entry]}), encoding="utf-8")
    backend = ApiTransport(store_for(path))
    (model,) = backend.models()
    assert (
        model.display_name == "b"
        and model.description == "AWS Bedrock · us-west-2 · b"
        and backend.spec(model.id) is not None
    )
    assert backend.spec("api:x:custom:b-0") is None and backend.spec("gpt-6.1-sol") is None


def test_the_models_are_read_again_when_the_file_changes_and_not_before(tmp_path):
    path = settings_with(tmp_path, "https://a.example/v1")
    backend = ApiTransport(store_for(path))
    first = backend.specs()
    assert backend.specs() is first, (
        "nothing changed: the loop asks many times a turn, the file is read once"
    )
    path.write_text(json.dumps({"customModels": []}), encoding="utf-8")
    os.utime(path, ns=(1, path.stat().st_mtime_ns + 5_000_000))
    assert backend.models() == []


# ------------------------------------------------------------------------------------------------ the routes


def test_each_kind_signs_its_request_its_own_way_and_the_users_headers_win():
    chat = route_of(spec_of("generic-chat-completion-api"), "k1", {"X-Team": "core"})
    assert (chat.kind, chat.url) == (CHAT, "https://x.example/v1/chat/completions")
    assert chat.headers == {
        "Accept": "text/event-stream",
        "Authorization": "Bearer k1",
        "X-Team": "core",
    }
    claude = route_of(spec_of("anthropic", base_url="https://api.anthropic.com"), "k2", {})
    assert (claude.kind, claude.url) == (ANTHROPIC, "https://api.anthropic.com/v1/messages")
    assert (
        claude.headers["x-api-key"] == "k2"
        and claude.headers["anthropic-version"] == "2023-06-01"
        and "Authorization" not in claude.headers
    )
    assert (
        route_of(spec_of("anthropic", base_url="https://gw.example/v1"), "k", {}).url
        == "https://gw.example/v1/messages"
    )
    bearer = route_of(spec_of("anthropic", bearer=True), "k3", {"AUTHORIZATION": "Bearer mine"})
    assert (
        bearer.headers["AUTHORIZATION"] == "Bearer mine"
        and "Authorization" not in bearer.headers
        and "x-api-key" not in bearer.headers
    )
    plain = route_of(spec_of("openai"), None, {})
    assert (plain.kind, plain.url) == (
        RESPONSES,
        "https://x.example/v1/responses",
    ) and "Authorization" not in plain.headers


# ------------------------------------------------------------------------------------------------ a request, end to end


def test_a_chat_model_is_asked_at_its_own_server_with_its_key_and_its_headers(tmp_path):
    async def go() -> None:
        with FakeApi() as api:
            api.script(
                [
                    {
                        "id": "c1",
                        "choices": [
                            {"index": 0, "delta": {"content": "Hi there."}, "finish_reason": "stop"}
                        ],
                    },
                    {
                        "id": "c1",
                        "choices": [],
                        "usage": {"prompt_tokens": 30, "completion_tokens": 4},
                    },
                    "[DONE]",
                ]
            )
            store = store_for(
                settings_with(
                    tmp_path,
                    api.base_url,
                    extraHeaders={"X-Team": "core"},
                    extraArgs={"temperature": 0},
                )
            )
            events = await ask(
                ApiTransport(store), request_for(model_id_of(store), reasoning="off")
            )
            ((path, headers, body),) = api.posts
            assert (
                path == "/v1/chat/completions"
                and headers["authorization"] == "Bearer sk-test-1"
                and headers["x-team"] == "core"
            )
            assert (
                body["model"] == "m-1"
                and body["temperature"] == 0
                and body["messages"][0] == {"role": "system", "content": "be brief"}
            )
            assert "reasoning_effort" not in body, (
                "off is the menu's word, not a level the API knows"
            )
            assert [e for e in events if isinstance(e, TextDone)] == [
                TextDone("msg_0", "Hi there.")
            ]
            done = events[-1]
            assert (
                isinstance(done, Finished) and done.usage is not None and done.usage.context == 34
            )

    asyncio.run(go())


def test_a_claude_model_is_asked_with_the_x_api_key_and_a_responses_model_with_a_bearer(tmp_path):
    async def go() -> None:
        with FakeApi() as api:
            api.script(
                [
                    (
                        "message_start",
                        {
                            "type": "message_start",
                            "message": {"id": "m1", "usage": {"input_tokens": 5}},
                        },
                    ),
                    (
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": 0,
                            "content_block": {"type": "text", "text": ""},
                        },
                    ),
                    (
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "text_delta", "text": "Yes."},
                        },
                    ),
                    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                    (
                        "message_delta",
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": "end_turn"},
                            "usage": {"output_tokens": 2},
                        },
                    ),
                    ("message_stop", {"type": "message_stop"}),
                ],
                list(say("Sure.")),
            )
            claude = store_for(
                settings_with(tmp_path, api.base_url, provider="anthropic", maxOutputTokens=4000)
            )
            events = await ask(ApiTransport(claude), request_for(model_id_of(claude)))
            path, headers, body = api.posts[0]
            assert (
                path == "/v1/messages"
                and headers["x-api-key"] == "sk-test-1"
                and headers["anthropic-version"] == "2023-06-01"
            )
            assert (
                body["max_tokens"] == 4000
                and [e for e in events if isinstance(e, TextDone)][0].text == "Yes."
            )

            openai = store_for(
                settings_with(tmp_path, api.base_url, provider="openai", maxOutputTokens=500)
            )
            events = await ask(ApiTransport(openai), request_for(model_id_of(openai)))
            path, headers, body = api.posts[1]
            assert path == "/v1/responses" and headers["authorization"] == "Bearer sk-test-1"
            assert (
                body["model"] == "m-1"
                and body["max_output_tokens"] == 500
                and "reasoning" not in body
                and "include" not in body
            ), "no level: no reasoning fields"
            assert [e for e in events if isinstance(e, ItemDone)][0].item["type"] == "message"

    asyncio.run(go())


def test_a_responses_model_with_a_level_asks_for_reasoning_and_its_encrypted_content_back(tmp_path):
    async def go() -> None:
        with FakeApi() as api:
            api.script(list(say("ok")))
            store = store_for(
                settings_with(tmp_path, api.base_url, provider="openai", reasoningEffort="medium")
            )
            await ask(ApiTransport(store), request_for(model_id_of(store), reasoning="medium"))
            body = api.posts[0][2]
            assert body["reasoning"]["effort"] == "medium" and body["include"] == [
                "reasoning.encrypted_content"
            ]
            assert body["store"] is False and body["stream"] is True

    asyncio.run(go())


class WireTap:
    """The ``HttpClient`` a wire-level test needs: keeps what would be POSTed and answers a canned event stream."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict[str, str], Any]] = []

    async def stream_lines(
        self,
        method: str,
        url: str,
        *,
        headers=None,
        json_body=None,
        body=None,
        timeout=0.0,
        group=None,
    ):
        self.sent.append(
            (method, url, dict(headers or {}), json_body if json_body is not None else body)
        )
        async for line in lines_of(say("ok")):
            yield line


def test_the_official_responses_route_sends_instructions_as_the_first_developer_message(tmp_path):
    """``POST https://api.openai.com/v1/responses`` with a GPT-6.2+ slug bills top-level instructions uncached."""

    async def go() -> None:
        tap = WireTap()
        store = store_for(
            settings_with(
                tmp_path, "https://api.openai.com/v1", provider="openai", model="gpt-6.2-sol"
            )
        )
        request = request_for(model_id_of(store))
        events = await ask(ApiTransport(store, http=tap), request)
        assert isinstance(events[-1], Finished)
        ((method, url, _headers, body),) = tap.sent
        assert (method, url) == ("POST", "https://api.openai.com/v1/responses")
        assert "instructions" not in body
        assert body["input"] == [
            {
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": "be brief"}],
            },
            user_message("hi"),
        ]
        assert request["instructions"] == "be brief" and request["input"] == [user_message("hi")], (
            "the loop's request is not changed"
        )

    asyncio.run(go())


def test_a_compatible_gateway_model_keeps_top_level_instructions_on_the_wire(tmp_path):
    async def go() -> None:
        with FakeApi() as api:
            api.script(list(say("ok")))
            store = store_for(
                settings_with(tmp_path, api.base_url, provider="openai", model="gpt-6.2-sol")
            )
            events = await ask(ApiTransport(store), request_for(model_id_of(store)))
            assert isinstance(events[-1], Finished)
            ((path, headers, body),) = api.posts
            assert path == "/v1/responses" and body["model"] == "gpt-6.2-sol"
            assert body["instructions"] == "be brief" and body["input"] == [user_message("hi")]

    asyncio.run(go())


def test_the_thoughts_another_api_wrote_are_not_sent_to_a_responses_endpoint_but_openais_own_are(
    tmp_path,
):
    from core.provider.common.responses import for_responses

    foreign = {
        "type": "reasoning",
        "summary": [{"type": "summary_text", "text": "x"}],
        "wc_reasoning": "x",
        "wc_origin": "api.deepseek.com",
    }
    own = {"type": "reasoning", "summary": [], "encrypted_content": "gAAA"}
    message = {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "hi"}],
        "wc_origin": "stray",
    }
    assert for_responses([user_message("go"), foreign, own, message]) == [
        user_message("go"),
        own,
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "hi"}],
        },
    ]

    async def go() -> None:
        with FakeApi() as api:
            api.script(list(say("ok")))
            store = store_for(settings_with(tmp_path, api.base_url, provider="openai"))
            request = build_request(
                model=model_id_of(store),
                instructions="",
                items=[
                    user_message("go"),
                    foreign,
                    own,
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "hi"}],
                    },
                ],
                tools=[],
                reasoning=None,
            )
            assert foreign in request["input"], (
                "the request the loop builds keeps them: the adapters of the other APIs read them from it"
            )
            await ask(ApiTransport(store), request)
            assert api.posts[0][2]["input"] == [
                user_message("go"),
                own,
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "hi"}],
                },
            ]

    asyncio.run(go())


# ------------------------------------------------------------------------------------------------ the engine in front of it


@pytest.mark.parametrize(
    "provider, endpoint, turn",
    [
        ("openai", "/v1/responses", say("ok")),
        (
            "generic-chat-completion-api",
            "/v1/chat/completions",
            [
                {
                    "id": "c1",
                    "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}],
                },
                "[DONE]",
            ],
        ),
    ],
)
def test_api_providers_do_not_receive_plan_session_routing(tmp_path, provider, endpoint, turn):
    from tests.chatgpt_support import make_engine

    async def go():
        with FakeApi() as api:
            api.script(turn)
            store = store_for(settings_with(tmp_path, api.base_url, provider=provider))
            engine = make_engine(tmp_path, None, signed_in=False, api=ApiTransport(store))
            session_id = "a" * 32
            request = build_request(
                model=model_id_of(store),
                instructions="Be brief.",
                items=[user_message("hi")],
                tools=[],
                reasoning="off",
                conversation=session_id,
            )
            assert request["wc_session"] == session_id
            events = [event async for event in engine.stream(request)]
            assert isinstance(events[-1], Finished)
            ((path, headers, body),) = api.posts
            assert path == endpoint
            assert "session_id" not in headers
            assert not any(key.startswith("wc_") for key in body)

    asyncio.run(go())


def test_the_engine_knows_an_api_models_name_window_and_pictures_and_nothing_of_one_that_is_gone(
    tmp_path,
):
    from tests.chatgpt_support import make_engine

    path = settings_with(
        tmp_path, "https://api.example.com/v1", maxContextLimit=64_000, noImageSupport=True
    )
    store = store_for(path)
    engine = make_engine(tmp_path, None, signed_in=False, api=ApiTransport(store))
    model_id = model_id_of(store)
    info = engine.model_info(model_id)
    assert info is not None and info.display_name == "Model One" and info.supports_images is False
    assert engine.model_window(model_id) == 64_000
    assert (
        engine.model_info("api:gone:custom:x-0") is None
        and engine.model_window("api:gone:custom:x-0") is None
    )
    assert engine.model_info("gpt-6.1-sol") is not None, "the plan's own models are still listed"
    assert engine.model_window(model_id.replace("api:", "plan:", 1)) is None


def test_what_another_api_wrote_does_not_reach_openai_through_the_plan(tmp_path):
    from tests.chatgpt_support import make_engine
    from tests.fake_responses import FakeResponses
    from tests.chatgpt_support import ACCESS_TOKEN

    foreign = {
        "type": "reasoning",
        "summary": [{"type": "summary_text", "text": "x"}],
        "wc_reasoning": "x",
        "wc_origin": "api.deepseek.com",
    }
    own = {"type": "reasoning", "summary": [], "encrypted_content": "gAAA"}

    async def go() -> None:
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script(say("ok"))
            engine = make_engine(tmp_path, fake)
            request = build_request(
                model="gpt-6.1-sol",
                instructions="",
                items=[
                    user_message("go"),
                    foreign,
                    own,
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "hi"}],
                    },
                ],
                tools=[],
                reasoning=None,
            )
            await ask(engine, request)
            assert fake.requests[0]["input"] == [
                user_message("go"),
                own,
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "hi"}],
                },
            ]
            await engine.close_all()

    asyncio.run(go())


# ------------------------------------------------------------------------------------------------ keys


def test_a_key_set_after_the_application_started_works_at_once_and_a_missing_one_says_which(
    tmp_path,
):
    path = settings_with(tmp_path, "https://a.example/v1")
    spec = store_for(path, environ={}, registry={"TEST_API_KEY": "from-registry"}).api_models()[0]
    assert (
        store_for(path, environ={}, registry={"TEST_API_KEY": "from-registry"}).api_key(spec)
        == "from-registry"
    )
    with pytest.raises(ProviderError, match="api.setup.variable") as unset:
        store_for(path, environ={}).api_key(spec)
    assert unset.value.params == {"name": "TEST_API_KEY"} and unset.value.sent == "no"


def test_a_provider_that_needs_no_key_sends_none(tmp_path):
    store = store_for(settings_with(tmp_path, "http://localhost:11434/v1", apiKey=None))
    assert store.api_key(store.api_models()[0]) is None


# ------------------------------------------------------------------------------------------------ failures


@pytest.mark.parametrize(
    ("status", "message", "headline"),
    [
        (401, "Incorrect API key", "没有接受这个密钥"),
        (403, "Forbidden", "没有接受这个密钥"),
        (404, "model not found", "找不到这个接口或模型「m-1」"),
        (429, "slow down", "请求太频繁或额度用完了"),
        (503, "overloaded", "暂时出错了"),
    ],
)
def test_what_the_user_is_told_names_the_provider_and_what_to_check(
    tmp_path, status, message, headline
):
    async def go() -> None:
        with FakeApi() as api:
            store = store_for(settings_with(tmp_path, api.base_url))
            api.script(http_error(status, {"error": {"message": message}}))
            with pytest.raises(WittyHarnessError) as raised:
                await ask(ApiTransport(store), request_for(model_id_of(store)))
            text = raised.value.to_payload(localized)["ErrorMsg"]
            provider = store.api_models()[0].provider_name
            assert headline in text and message not in text and provider in text
            assert (raised.value.status, raised.value.backend) == (status, "api")

    asyncio.run(go())


def test_a_refusal_about_the_request_itself_keeps_its_code_without_exposing_the_response(tmp_path):
    async def go() -> None:
        with FakeApi() as api:
            store = store_for(settings_with(tmp_path, api.base_url))
            api.script(
                http_error(
                    400,
                    {
                        "error": {
                            "message": "maximum context length is 8192 tokens",
                            "code": "context_length_exceeded",
                        }
                    },
                )
            )
            with pytest.raises(WittyHarnessError) as raised:
                await ask(ApiTransport(store), request_for(model_id_of(store)))
            assert (
                raised.value.provider_code == "context_length_exceeded"
                and "maximum context length" not in str(raised.value.to_payload())
            )

    asyncio.run(go())


def test_a_key_that_is_not_set_and_a_model_that_was_removed_are_told_to_the_user(tmp_path):
    async def go() -> None:
        store = store_for(settings_with(tmp_path, "http://127.0.0.1:9/v1"), environ={})
        backend = ApiTransport(store)
        with pytest.raises(WittyHarnessError, match="api.setup.variable") as unset:
            await ask(backend, request_for(model_id_of(store)))
        assert unset.value.sent == "no" and unset.value.backend == "api"
        assert unset.value.params == {"name": "TEST_API_KEY"}
        assert "TEST_API_KEY" in unset.value.to_payload(localized)["ErrorMsg"]
        with pytest.raises(WittyHarnessError, match="api.setup.removed") as gone:
            await ask(backend, request_for("api:p:custom:gone-0"))
        assert gone.value.sent == "no" and gone.value.backend == "api"

    asyncio.run(go())


def test_a_server_that_is_not_there_is_a_network_error_with_the_providers_name(tmp_path):
    async def go() -> None:
        store = store_for(settings_with(tmp_path, "http://127.0.0.1:9/v1"))
        with pytest.raises(WittyHarnessError) as raised:
            await ask(ApiTransport(store), request_for(model_id_of(store)))
        assert (
            raised.value.to_payload(localized)["ErrorMsg"].startswith("连不上 ")
            and store.api_models()[0].provider_name
            in raised.value.to_payload(localized)["ErrorMsg"]
        )

    asyncio.run(go())


@pytest.mark.parametrize("status", [408, 504])
def test_a_gateway_timeout_is_not_an_ordinary_api_failure(tmp_path, status):
    async def go() -> None:
        with FakeApi() as api:
            store = store_for(settings_with(tmp_path, api.base_url))
            api.script(http_error(status, {"error": {"code": "timeout", "message": "private"}}))
            with pytest.raises(WittyHarnessError) as raised:
                await ask(ApiTransport(store), request_for(model_id_of(store)))
            error = raised.value
            assert (error.code, error.status, error.backend, error.sent) == (
                504,
                status,
                "api",
                "yes",
            )
            assert error.reason == "harness.request.timeout" and len(api.posts) == 1
            assert "private" not in str(error.to_payload(localized))

    asyncio.run(go())


def test_a_failure_without_a_status_is_left_alone():
    cut = WittyHarnessError(
        "harness.stream.interrupted", provider_code="stream", sent="unknown", transient=None
    )
    assert classify(cut, spec_of("generic-chat-completion-api")) is cut


def test_a_responses_host_gets_its_own_items_back_and_another_hosts_without_their_ids():
    """What a live switch from DeepSeek's Responses API to the plan hit: DeepSeek's message ids
    (uuids) went to OpenAI, which refused them (HTTP 400, "expected an ID that begins with msg");
    and DeepSeek itself refuses a thinking turn whose reasoning text is missing."""
    import asyncio

    from core.provider.inference import ItemDone
    from core.provider.common.responses import for_responses, read_stream as responses_read_stream

    deepseek = "api.deepseek.com"
    thought = {
        "type": "reasoning",
        "id": "7549cc9f-9891-4240-be05-0a780226ae55",
        "summary": [],
        "content": [{"type": "reasoning_text", "text": "Read the file first."}],
    }
    answer = {
        "type": "message",
        "id": "d8bddef0-0988-47bd-bea3-2665fee45303",
        "status": "completed",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "Done."}],
    }

    async def stream():
        for item in (thought, answer):
            yield "data: " + json.dumps({"type": "response.output_item.done", "item": item})
            yield ""
        yield "data: " + json.dumps({"type": "response.completed", "response": {"usage": {}}})
        yield ""

    async def items():
        return [
            e.item
            async for e in responses_read_stream(stream(), deepseek)
            if isinstance(e, ItemDone)
        ]

    kept = asyncio.run(items())
    assert all(item["wc_origin"] == deepseek for item in kept)
    assert kept[0]["wc_reasoning"] == "Read the file first."
    history = [user_message("go"), *kept]
    # The same host: everything as it came, reasoning included, ids kept.
    assert for_responses(history, origin=deepseek) == [user_message("go"), thought, answer]
    # Another host: no foreign reasoning, no foreign ids or statuses.
    assert for_responses(history, origin="chatgpt.com") == [
        user_message("go"),
        {"type": "message", "role": "assistant", "content": answer["content"]},
    ]
