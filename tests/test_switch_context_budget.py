# --------------------------------------------------------------------------
# Info      :   Switching model or backend refreshes the shown and the enforced context budget.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Synthetic providers with different windows; a long history is compacted, never cut silently.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Switching model or backend refreshes the shown and the enforced context budget."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from core.provider.api.transport import ApiTransport
from core.provider.api.store import ProviderStore
from core.provider.common.http import HttpClient
from tests.app_support import ready_core
from tests.chatgpt_support import make_engine
from tests.fakes import until
from tests.llm_support import FakeApi
from tests.test_app_api import meta, run, says

WIDE, NARROW = 64_000, 16_000


async def two_windows(tmp_path: Path, api: FakeApi):
    path = tmp_path / "factory.json"
    entries = [
        {
            "model": name,
            "displayName": name,
            "baseUrl": api.base_url,
            "apiKey": "${TEST_API_KEY}",
            "provider": "generic-chat-completion-api",
            "maxContextLimit": window,
        }
        for name, window in (("wide-chat", WIDE), ("narrow-chat", NARROW))
    ]
    path.write_text(json.dumps({"customModels": entries}), encoding="utf-8")
    store = ProviderStore(
        models_file=path,
        sidecar=tmp_path / "providers.json",
        environ={"TEST_API_KEY": "sk-" + "test-1"},
        registry_env=lambda: {},
    )
    no_proxy = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    engine = make_engine(tmp_path, None, signed_in=False, api=ApiTransport(store, http=no_proxy))
    core, _, events, _, _ = await ready_core(tmp_path, chatgpt_engine=engine, providers=store)
    engine.settings = core.settings
    models = {
        m["label"] if "label" in m else m["id"]: m["id"]
        for m in events.last("models")["models"]
        if m["source"].startswith("api:")
    }
    ids = sorted(models.values())
    wide = next(i for i in ids if "wide" in i.lower())
    narrow = next(i for i in ids if "narrow" in i.lower())
    return core, events, engine, wide, narrow


def window_shown(events, cid):
    return (meta(events, cid).get("context") or {}).get("window")


def test_switching_to_a_smaller_model_of_the_same_backend_refreshes_shown_and_enforced_window(
    tmp_path,
):
    async def scenario():
        with FakeApi() as api:
            api.script(
                says("First.", used=(1_000, 20)),
                says(
                    "We said hello.", used=(1_100, 30)
                ),  # the source model's summary for the switch
                says("Second.", used=(1_200, 20)),
            )
            core, events, engine, wide, narrow = await two_windows(tmp_path, api)
            (tmp_path / "proj").mkdir(exist_ok=True)
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "modelId": wide}
                )
            )["id"]
            await until(lambda: meta(events, cid).get("mark") == "ready")
            await core.call("session.send", {"id": cid, "text": "hello"})
            await until(lambda: len(api.posts) == 1 and meta(events, cid).get("mark") == "ready")
            assert window_shown(events, cid) == WIDE
            await core.call("session.choose", {"id": cid, "field": "model", "value": narrow})
            await until(lambda: window_shown(events, cid) == NARROW)  # Shown before the next send.
            await core.call("session.send", {"id": cid, "text": "again"})
            await until(lambda: len(api.posts) == 3 and meta(events, cid).get("mark") == "ready")
            controller = core.sessions[cid].controller
            assert [post[2]["model"] for post in api.posts] == [
                "wide-chat",
                "wide-chat",
                "narrow-chat",
            ]
            assert engine.model_window(controller.running_model) == NARROW
            assert controller.context.window == NARROW and window_shown(events, cid) == NARROW
            await core.shutdown()

    run(scenario())


def test_switching_backend_refreshes_shown_and_enforced_window_to_the_target_model(tmp_path):
    from tests.fake_responses import FakeResponses, say

    async def scenario():
        with FakeApi() as api, FakeResponses() as plan:
            plan.script(say("From the plan."), say("We talked on the plan."))
            api.script(says("From the API.", used=(900, 20)))
            path = tmp_path / "factory.json"
            entry = {
                "model": "narrow-chat",
                "displayName": "narrow-chat",
                "baseUrl": api.base_url,
                "apiKey": "${TEST_API_KEY}",
                "provider": "generic-chat-completion-api",
                "maxContextLimit": NARROW,
            }
            path.write_text(json.dumps({"customModels": [entry]}), encoding="utf-8")
            store = ProviderStore(
                models_file=path,
                sidecar=tmp_path / "providers.json",
                environ={"TEST_API_KEY": "sk-" + "test-1"},
                registry_env=lambda: {},
            )
            no_proxy = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))
            engine = make_engine(tmp_path, plan, api=ApiTransport(store, http=no_proxy))
            core, _, events, _, _ = await ready_core(
                tmp_path, chatgpt_engine=engine, providers=store
            )
            engine.settings = core.settings
            narrow = next(
                m["id"] for m in events.last("models")["models"] if m["source"].startswith("api:")
            )
            (tmp_path / "proj").mkdir(exist_ok=True)
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            await until(lambda: meta(events, cid).get("mark") == "ready")
            await core.call("session.send", {"id": cid, "text": "hello"})
            await until(
                lambda: len(plan.requests) == 1 and meta(events, cid).get("mark") == "ready"
            )
            plan_window = engine.model_window(core.sessions[cid].controller.running_model)
            assert (
                plan_window and plan_window != NARROW and window_shown(events, cid) == plan_window
            )
            await core.call("session.choose", {"id": cid, "field": "model", "value": narrow})
            await until(lambda: window_shown(events, cid) == NARROW)
            await core.call("session.send", {"id": cid, "text": "again"})
            await until(lambda: len(api.posts) == 1 and meta(events, cid).get("mark") == "ready")
            controller = core.sessions[cid].controller
            assert engine.model_window(controller.running_model) == NARROW
            assert controller.context.window == NARROW and window_shown(events, cid) == NARROW
            await core.shutdown()

    run(scenario())


def test_a_long_history_switched_to_a_smaller_window_is_compacted_not_cut(tmp_path):
    async def scenario():
        with FakeApi() as api:
            api.script(
                says("Read all of it.", used=(40_000, 50)),
                says("Part one: the user pasted a long build log.", used=(30_000, 60)),
                says("Summary: the user pasted a long log about the build.", used=(12_000, 60)),
                says("Fits now.", used=(2_000, 20)),
            )
            core, events, engine, wide, narrow = await two_windows(tmp_path, api)
            (tmp_path / "proj").mkdir(exist_ok=True)
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "modelId": wide}
                )
            )["id"]
            await until(lambda: meta(events, cid).get("mark") == "ready")
            long_log = "build line with a detail\n" * 3_000
            await core.call("session.send", {"id": cid, "text": long_log})
            await until(lambda: len(api.posts) == 1 and meta(events, cid).get("mark") == "ready")
            controller = core.sessions[cid].controller
            assert controller.context.used > NARROW
            await core.call("session.choose", {"id": cid, "field": "model", "value": narrow})
            await until(lambda: window_shown(events, cid) == NARROW)  # 40K used against 16K shown
            await core.call("session.send", {"id": cid, "text": "what was it about?"})
            await until(lambda: len(api.posts) == 4 and meta(events, cid).get("mark") == "ready")
            # The source model summarizes in parts that fit; then the target gets the summary.
            assert [post[2]["model"] for post in api.posts] == [
                "wide-chat",
                "wide-chat",
                "wide-chat",
                "narrow-chat",
            ]
            sent = json.dumps(api.posts[3][2]["messages"], ensure_ascii=False)
            assert "the user pasted a long log" in sent, "the target model reads the summary"
            escaped = json.dumps(long_log.strip(), ensure_ascii=False)[1:-1]
            assert escaped not in sent, "the long history is not sent past the target window"
            items = json.dumps(controller.saved.items, ensure_ascii=False)
            assert escaped in items, "the archive keeps the whole history: nothing is cut"
            assert controller.context.window == NARROW and window_shown(events, cid) == NARROW
            await core.shutdown()

    run(scenario())
