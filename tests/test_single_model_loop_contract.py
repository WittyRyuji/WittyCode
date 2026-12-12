# --------------------------------------------------------------------------
# Info      :   Exercise ordinary model turns through every API codec and both subscription routes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Use protocol fixtures and a run-owned profile; never configure a real account or model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager
import json
import urllib.request

import pytest

from core.harness.runtime import AgentLoop
from core.provider.grok import account as grok
from core.provider.grok.transport import GrokTransport
from core.provider.api.transport import ApiTransport
from core.provider.api.models import KINDS
from core.provider.common.http import HttpClient
from core.session.binding.identity import row_id
from core.session.state import SessionState
from core.session.turn.record import TurnStatus
from tests.app_support import MODEL, ready_core
from tests.chatgpt_support import make_engine
from tests.fake_responses import FakeResponses, call, say
from tests.fakes import until
from tests.llm_support import FakeApi, event_frame, event_stream
from tests.test_app_api import chunk, says
from tests.test_grok_subscription import FakeGrok, sign_in
from tests.test_llm_anthropic import block, delta, end, start, stop
from tests.test_llm_bedrock_backend import answer, entry, store_for, write_settings


def text_packet(route, text):
    if route in {"openai", "plan", "grok"}:
        return say(text)
    if route == "generic-chat-completion-api":
        return says(text)
    if route == "anthropic":
        return [
            start(),
            block(0, {"type": "text", "text": ""}),
            delta(0, type="text_delta", text=text),
            stop(0),
            *end(),
        ]
    if route == "bedrock-converse":
        return answer(text)
    pytest.fail(f"No wire fixture for registered API codec {route}")


def tool_packet(route, name, args, ident):
    if route in {"openai", "plan", "grok"}:
        return call(name, args, call_id=ident)
    raw = json.dumps(args)
    if route == "generic-chat-completion-api":
        return [
            chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": ident,
                            "type": "function",
                            "function": {"name": name, "arguments": raw},
                        }
                    ]
                },
                finish="tool_calls",
            ),
            "[DONE]",
        ]
    if route == "anthropic":
        return [
            start(),
            block(0, {"type": "tool_use", "id": ident, "name": name, "input": {}}),
            delta(0, type="input_json_delta", partial_json=raw),
            stop(0),
            *end("tool_use"),
        ]
    assert route == "bedrock-converse"
    return event_stream(
        event_frame("messageStart", {"role": "assistant"}),
        event_frame(
            "contentBlockStart",
            {"contentBlockIndex": 0, "start": {"toolUse": {"toolUseId": ident, "name": name}}},
        ),
        event_frame(
            "contentBlockDelta", {"contentBlockIndex": 0, "delta": {"toolUse": {"input": raw}}}
        ),
        event_frame("contentBlockStop", {"contentBlockIndex": 0}),
        event_frame("messageStop", {"stopReason": "tool_use"}),
        event_frame("metadata", {"usage": {"inputTokens": 12, "outputTokens": 3}}),
    )


@asynccontextmanager
async def ordinary_peer(root, route, packets):
    with ExitStack() as stack:
        providers = store_for(root / "models.json", environ={})
        if route == "plan":
            plan = stack.enter_context(FakeResponses())
            engine = make_engine(root, plan)
            model = MODEL
            plan.script(*packets)

            def requests():
                return plan.requests
        elif route == "grok":
            http = FakeGrok()
            # This peer receives the title on the same endpoint before the user's requests.
            http.responses = [say("Inventory"), *packets]
            sub = grok.GrokAccount(root / "fixture.bin", open_browser=lambda _: None, http=http)
            await sign_in(sub)
            (info,) = await sub.directory.list_models()
            engine, model = (
                make_engine(root, None, signed_in=False, grok=GrokTransport(sub)),
                info.id,
            )

            def requests():
                return [body for _, _, _, body in http.inference if body.get("tools")]
        else:
            api = stack.enter_context(FakeApi())
            config = (
                entry(base=api.base_url)
                if route == "bedrock-converse"
                else {
                    "model": "sample",
                    "displayName": "Sample",
                    "baseUrl": api.base_url,
                    "apiKey": "${FIXTURE_KEY}",
                    "provider": route,
                    "maxContextLimit": 64000,
                }
            )
            # store_for supplies the fixture's own AWS credentials when environ is None.
            environ = None if route == "bedrock-converse" else {"FIXTURE_KEY": "fixture-only"}
            providers = store_for(write_settings(root, config), environ=environ)
            (spec,) = providers.api_models()
            http = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))
            engine = make_engine(root, None, signed_in=False, api=ApiTransport(providers, http))
            model = spec.id
            api.title_turn = text_packet(route, "Inventory")
            api.script(*packets)

            def requests():
                return [body for _, _, body in api.posts]

        core, *_ = await ready_core(root, chatgpt_engine=engine, providers=providers)
        try:
            yield core, model, requests
        finally:
            await core.shutdown()


@pytest.mark.parametrize("route", ("plan", "grok", *KINDS))
def test_ordinary_model_reads_reopens_continues_and_cancels(tmp_path, monkeypatch, route):
    loops = []
    original = AgentLoop.run

    async def observe(loop, *args, **kwargs):
        loops.append(loop)
        return await original(loop, *args, **kwargs)

    monkeypatch.setattr(AgentLoop, "run", observe)

    async def scenario():
        packets = [
            tool_packet(route, "read_file", {"file_path": "sample.txt"}, "read"),
            text_packet(route, "First answer."),
            text_packet(route, "Second answer."),
            tool_packet(
                route,
                "ask_user",
                {
                    "questions": [
                        {
                            "header": "Layout",
                            "question": "Select a layout",
                            "options": ["Compact", "Wide"],
                        }
                    ]
                },
                "ask",
            ),
        ]
        async with ordinary_peer(tmp_path, route, packets) as (core, model, requests):
            project = tmp_path / "proj"
            evidence = "Distinct inventory evidence."
            (project / "sample.txt").write_text(evidence, encoding="utf-8")
            await until(lambda: core.catalog.find(model))
            cid = (
                await core.call(
                    "session.new", {"projectId": str(project), "modelId": model, "fusion": False}
                )
            )["id"]

            async def send(text):
                assert (await core.call("session.send", {"id": cid, "text": text}))["ok"]
                return core.sessions[cid].controller

            first = await send("Inspect the sample")
            await until(lambda: first.state is SessionState.READY)
            assert [t.status for t in first.saved.turns] == ["done"]
            used = sum(v.total for v in first.usage_series().values())
            assert used > 0 and len(requests()) == 2
            assert evidence in json.dumps(requests()[-1])
            await core.call("session.close", {"id": cid})
            await until(lambda: first.state is SessionState.CLOSED)
            cid = (
                await core.call(
                    "session.openSaved",
                    {"projectId": str(project), "id": row_id("chatgpt", first.session_id)},
                )
            )["id"]
            assert not core.chatgpt.controllers and len(requests()) == 2
            second = await send("Continue the sample")
            await until(lambda: second.state is SessionState.READY)
            assert second is not first and second.session_id == first.session_id
            assert [t.status for t in second.saved.turns] == ["done", "done"]
            assert sum(v.total for v in second.usage_series().values()) > used
            history = json.dumps(requests()[-1])
            assert all(
                part in history
                for part in ("Inspect the sample", evidence, "First answer.", "Continue the sample")
            )
            await send("Wait for my selection")
            await until(lambda: second.transcript.pending_prompts())
            await core.call("session.stop", {"id": cid})
            await until(lambda: second.state is SessionState.READY)
            assert second.transcript.turns[-1].status is TurnStatus.INTERRUPTED
            assert not second.transcript.pending_prompts()
            assert len(requests()) == 4 and len(set(loops)) == len(loops) == 3
            for body in requests():
                declared = json.dumps(body.get("tools") or body.get("toolConfig"))
                assert '"read_file"' in declared and '"plan_init"' not in declared

    asyncio.run(scenario())
