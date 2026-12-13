# --------------------------------------------------------------------------
# Info      :   The ChatGPT Plan engine inside the application: the account, the models, the…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The ChatGPT Plan engine inside the application: the account, the models, the sessions, the sidebar, settings, an engine
change. The engine is the real one (real agent loop, real tools) talking to the loopback fake of OpenAI's Responses API."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace

import pytest

from desktop.ui.service.platform import AppError
from core.provider.chatgpt.errors import GPTPlanError
from desktop.ui.service.errors import error_payload
from desktop.ui.page.cache import Cache
from desktop.setting.catalog import Catalog
from core.provider.chatgpt.models import MODELS_FRESH_SECONDS
from core.session.state import SessionState
from tests.app_support import make_core, ready_core
from tests.chatgpt_support import ACCESS_TOKEN, make_engine, record
from tests.fake_responses import DEFAULT_MODELS, FakeResponses, call, say, usage
from tests.fakes import until


def run(coro):
    return asyncio.run(coro)


async def chatgpt_core(tmp_path, fake, **options):
    engine_options = options.pop("engine", {})
    engine = make_engine(tmp_path, fake, **engine_options)
    core, factory, events, platform, _ = await ready_core(
        tmp_path, chatgpt_engine=engine, **options
    )
    engine.settings = core.settings  # (one settings object in the application)
    return core, factory, events, engine


def sessions_of(events):
    merged: dict[str, dict] = {}
    for payload in events.of("session"):
        merged.setdefault(payload["id"], {}).update(payload["patch"])
    return merged


def meta(events, cid):
    return sessions_of(events).get(cid, {})


async def new_chatgpt(core, events, tmp_path, model="chatgpt:gpt-6.1-sol", **more):
    cid = (
        await core.call(
            "session.new", {"projectId": str(tmp_path / "proj"), "modelId": model, **more}
        )
    )["id"]
    await until(lambda: meta(events, cid).get("mark") == "ready")
    return cid


def last_turn_blocks(events, cid):
    turns = events.visible_turns(cid)
    return turns[-1]["blocks"] if turns else []


def answer_of(events, cid):
    return "".join(
        b.get("markdown", "") for b in last_turn_blocks(events, cid) if b["kind"] == "text"
    )


def chatgpt_models(events):
    return [m for m in events.last("models")["models"] if m["source"] == "chatgpt"]


# ---------------------------------------------------------------------------------------------- models and account


def test_the_chatgpt_plan_models_are_in_the_catalog_under_their_own_prefix(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, _ = await chatgpt_core(tmp_path, fake)
            models = {m["id"]: m for m in chatgpt_models(events)}
            assert list(models) == ["chatgpt:gpt-6.1-sol", "chatgpt:gpt-6-luna"]
            sol = models["chatgpt:gpt-6.1-sol"]
            assert (sol["label"], sol["efforts"], sol["defaultEffort"], sol["window"]) == (
                "GPT-6.1-Sol",
                ["low", "medium", "high"],
                "medium",
                400000,
            )
            target = core.catalog.target("chatgpt:gpt-6-luna")
            assert (target.engine, target.model) == ("wittyharness", "gpt-6-luna")
            assert (
                core.catalog.engine_of("chatgpt:gpt-6-luna") == "wittyharness"
                and core.catalog.source_of("chatgpt:gpt-6-luna") == "chatgpt"
            )
            await core.shutdown()

    run(scenario())


def speed_options(events):
    return {
        choice["label"]: choice["id"]
        for choice in chatgpt_models(events)[0].get("speedChoices", ())
    }


def test_plan_speed_changes_apply_only_to_the_next_turn_and_not_the_title(tmp_path):
    async def scenario():
        sol, luna, _ = DEFAULT_MODELS
        models = [
            {**sol, "service_tiers": [{"id": "priority"}, {"id": "ultrafast"}, {"id": "other"}]},
            luna,
        ]
        with FakeResponses(models=models, token=ACCESS_TOKEN) as fake:
            fake.script(
                [("hold", "tool"), *call("read_file", {"file_path": "sample.txt"})],
                say("Read the file."),
                say("Faster."),
                say("Ordinary."),
            )
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            try:
                fast, ultra = (speed_options(events)[label] for label in ("Fast", "UltraFast"))
                assert set(speed_options(events)) == {"Fast", "UltraFast"}
                assert core.catalog.find(ultra)["label"] == f"{sol['display_name']} UltraFast"
                assert "speedChoices" not in chatgpt_models(events)[1]
                cached = core.catalog.cache_items()
                assert all("speedChoices" not in row for row in cached)
                assert Catalog.from_items(chatgpt_models(events)).target(fast).speed is None
                with pytest.raises(AppError, match="不能保存为默认模型"):
                    await core.call("session.choose", {"field": "model", "value": fast})

                (tmp_path / "proj" / "sample.txt").write_text("Sample contents.", encoding="utf-8")
                cid = await new_chatgpt(
                    core, events, tmp_path, fast, settings={"reasoning": "high"}
                )
                conv = core.sessions[cid]
                controller = conv.controller
                native = controller.session_id
                assert meta(events, cid)["settings"]["model"] == fast
                assert (await core.call("session.send", {"id": cid, "text": "Read the sample."}))[
                    "ok"
                ]
                await until(lambda: bool(fake.requests))
                assert (
                    await core.call("session.choose", {"id": cid, "field": "model", "value": ultra})
                )["ok"]
                await until(lambda: meta(events, cid)["settings"]["model"] == ultra)
                assert conv.selection.target is None and controller.state is SessionState.RUNNING
                fake.release("tool")
                await until(
                    lambda: len(fake.requests) == 2 and controller.state is SessionState.READY
                )
                assert "Sample contents." in fake.requests[1]["input"][-1]["output"]
                assert (await core.call("session.send", {"id": cid, "text": "Run faster."}))["ok"]
                await until(
                    lambda: len(fake.requests) == 3 and controller.state is SessionState.READY
                )
                assert (
                    await core.call(
                        "session.choose",
                        {"id": cid, "field": "model", "value": "chatgpt:" + sol["slug"]},
                    )
                )["ok"]
                assert (
                    await core.call("session.send", {"id": cid, "text": "Use ordinary speed."})
                )["ok"]
                await until(
                    lambda: len(fake.requests) == 4 and controller.state is SessionState.READY
                )
                assert [r.get("service_tier") for r in fake.requests] == [
                    "priority",
                    "priority",
                    "ultrafast",
                    None,
                ]
                assert "service_tier" not in fake.requests[-1]
                assert {r["model"] for r in fake.requests} == {sol["slug"]}
                assert {r["reasoning"]["effort"] for r in fake.requests} == {"high"}
                assert {h["session_id"] for h in fake.headers} == {native}
                assert (
                    len(controller.saved.turns) == 3
                    and not controller.saved.compaction
                    and controller.handoff is None
                )
                assert controller.saved.model == sol["slug"]
                await until(lambda: bool(fake.title_requests))
                assert all("service_tier" not in r for r in fake.title_requests)
            finally:
                fake.release("tool")
                await core.shutdown()

    run(scenario())


def test_plan_speed_scope_cannot_move_to_another_account_even_during_a_turn(tmp_path):
    async def scenario():
        sol = DEFAULT_MODELS[0]
        with FakeResponses(models=[{**sol, "service_tiers": ["priority", "ultrafast"]}]) as fake:
            fake.script(
                [("hold", "tool"), *call("read_file", {"file_path": "sample.txt"})],
                say("Done."),
                say("Ordinary."),
            )
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            try:
                old = speed_options(events)
                cid = await new_chatgpt(core, events, tmp_path, old["UltraFast"])
                controller = core.sessions[cid].controller
                second = replace(record(client_id="oaiapp_demo2"), access_token="access-token-2")
                engine.accounts.save(second)
                assert (await core.call("session.send", {"id": cid, "text": "Read the sample."}))[
                    "ok"
                ]
                await until(lambda: bool(fake.requests))
                fake.models = [{**sol, "service_tiers": ["priority"]}]
                await core.call("chatgpt.use", {"clientId": second.client_id})
                await until(lambda: set(speed_options(events)) == {"Fast"})
                assert speed_options(events)["Fast"] != old["Fast"]
                with pytest.raises(AppError, match="速度档已不可用"):
                    await core.call(
                        "session.choose", {"id": cid, "field": "model", "value": old["Fast"]}
                    )
                with pytest.raises(AppError, match="速度档已不可用"):
                    await new_chatgpt(core, events, tmp_path, old["UltraFast"])
                fake.release("tool")
                await until(
                    lambda: len(fake.requests) == 2 and controller.state is SessionState.READY
                )
                assert (
                    await core.call(
                        "session.send", {"id": cid, "text": "Continue on the new account."}
                    )
                )["ok"]
                await until(
                    lambda: len(fake.requests) == 3 and controller.state is SessionState.READY
                )
                assert [r.get("service_tier") for r in fake.requests] == [
                    "ultrafast",
                    "ultrafast",
                    None,
                ]
                assert [h["authorization"] for h in fake.headers] == [
                    f"Bearer {ACCESS_TOKEN}"
                ] * 2 + [f"Bearer {second.access_token}"]
            finally:
                fake.release("tool")
                await core.shutdown()

    run(scenario())


def test_expired_plan_directory_cannot_authorize_a_new_speed_choice(tmp_path):
    async def scenario():
        now = time.time()
        elapsed = 0
        sol = DEFAULT_MODELS[0]
        with FakeResponses(
            models=[{**sol, "service_tiers": ["priority"]}], token=ACCESS_TOKEN
        ) as fake:
            core, _, events, _ = await chatgpt_core(
                tmp_path, fake, engine={"clock": lambda: now + elapsed}
            )
            try:
                fast = speed_options(events)["Fast"]
                cid = await new_chatgpt(core, events, tmp_path)
                elapsed = MODELS_FRESH_SECONDS + 1
                fake.models_status = 503  # The body still advertises priority, but is not an authoritative directory.
                with pytest.raises(AppError, match="速度档已不可用"):
                    await core.call("session.choose", {"id": cid, "field": "model", "value": fast})
                assert fake.model_requests == 2 and not speed_options(events)
                assert (
                    await core.call(
                        "session.send", {"id": cid, "text": "Still use ordinary speed."}
                    )
                )["ok"]
                await until(lambda: bool(fake.requests))
                assert "service_tier" not in fake.requests[0]
            finally:
                await core.shutdown()

    run(scenario())


def test_the_account_is_told_at_init_with_no_waiting_and_what_it_may_do(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            engine = make_engine(tmp_path, fake)
            core, _, events, _, _ = make_core(tmp_path, chatgpt_engine=engine)
            init = await core.call("app.init")
            account = init["chatgpt"]
            assert (
                account["auth"],
                account["email"],
                account["planEnabled"],
                account["available"],
                account["enabled"],
                account["welcomed"],
            ) == ("signed-in", "me@example.com", True, True, True, False)
            assert account["accounts"][0]["active"] is True
            await core.shutdown()

    run(scenario())


def test_without_the_engine_the_account_is_unavailable_and_nothing_else_changes(tmp_path):
    async def scenario():
        core, _, events, _, _ = await ready_core(tmp_path, plan=False)
        init = await core.call("app.init")
        assert init["chatgpt"]["available"] is False and init["chatgpt"]["auth"] == "signed-out"
        assert not chatgpt_models(events)
        try:
            await core.call("chatgpt.login")
        except Exception as error:
            assert "不可用" in str(error)
        else:
            raise AssertionError("signing in without the engine must say so")
        await core.shutdown()

    run(scenario())


def test_signed_out_or_without_the_plan_there_are_no_models_to_offer(tmp_path):
    async def scenario():
        for options in ({"signed_in": False}, {"plan": False}):
            with FakeResponses(token=ACCESS_TOKEN) as fake:
                folder = tmp_path / ("a" if "plan" in options else "b")
                folder.mkdir()
                core, _, events, _ = await chatgpt_core(folder, fake, engine=options)
                assert not chatgpt_models(events), options
                await core.shutdown()

    run(scenario())


def test_signing_out_takes_the_models_away_and_hiding_them_with_the_switch_too(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, _ = await chatgpt_core(tmp_path, fake)
            assert chatgpt_models(events)
            account = await core.call("chatgpt.setEnabled", {"on": False})
            assert account["enabled"] is False and account["auth"] == "signed-in"
            await until(lambda: not chatgpt_models(events))
            await core.call("chatgpt.setEnabled", {"on": True})
            await until(lambda: chatgpt_models(events))
            account = await core.call("chatgpt.logout", {})
            assert account["auth"] == "signed-out"
            assert any(
                p.get("chatgpt", {}).get("auth") == "signed-out" for p in events.of("accounts")
            )
            await until(lambda: not chatgpt_models(events))
            await core.shutdown()

    run(scenario())


def test_the_one_time_note_is_remembered(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, _ = await chatgpt_core(tmp_path, fake)
            assert (await core.call("chatgpt.account"))["welcomed"] is False
            account = await core.call("chatgpt.welcomed", {})
            assert account["welcomed"] is True and core.settings.chatgpt_welcomed is True
            assert (await core.call("app.init"))["chatgpt"]["welcomed"] is True
            await core.shutdown()

    run(scenario())


def test_a_slow_account_refresh_does_not_bring_back_what_the_user_just_did(tmp_path):
    """The accounts are refreshed a few seconds after start (``devin auth status`` and the like): the one-time note dismissed
    and the switch turned off in that time must not be undone by the refresh that was already on its way."""

    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, _ = await chatgpt_core(tmp_path, fake)
            gate = asyncio.Event()
            real = core.devin_panel.account

            async def slow(params):
                await gate.wait()
                return await real(params)

            core.devin_panel.account = slow
            refresh = asyncio.ensure_future(core.menu.refresh(startup=True))
            await asyncio.sleep(0.1)
            await core.call("chatgpt.welcomed", {})
            await core.call("chatgpt.setEnabled", {"on": False})
            gate.set()
            await refresh
            last = [p["chatgpt"] for p in events.of("accounts") if "chatgpt" in p][-1]
            assert last["welcomed"] is True and last["enabled"] is False
            await core.shutdown()

    run(scenario())


def test_a_sign_in_that_fails_is_a_sentence_for_the_user_not_a_crash(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, engine = await chatgpt_core(tmp_path, fake)

            async def refused(**kwargs):
                raise GPTPlanError("gpt.auth.access_denied")

            engine.subscription.login = refused
            try:
                await core.call("chatgpt.login", {})
            except GPTPlanError as error:
                assert "拒绝了授权" in error_payload(error)["ErrorMsg"] and error.code == 403
            else:
                raise AssertionError("a refused sign-in must reach the user")
            await core.shutdown()

    run(scenario())


# ---------------------------------------------------------------------------------------------- sessions


def test_a_chatgpt_plan_session_opens_runs_and_reports_its_settings_and_total(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script(say("Hi from the plan.", used=usage(900, 12, cached=300)))
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            conv = core.sessions[cid]
            assert conv.engine == "wittyharness" and meta(events, cid)["engine"] == "wittyharness"
            patch = meta(events, cid)
            assert (
                patch["settings"]["model"] == "chatgpt:gpt-6.1-sol"
                and patch["settings"]["autonomy"] == "code"
            )
            assert (await core.call("session.send", {"id": cid, "text": "hello"}))["ok"]
            await until(
                lambda: meta(events, cid).get("mark") == "ready"
                and answer_of(events, cid) == "Hi from the plan."
            )
            await until(lambda: (meta(events, cid).get("usage") or {}).get("input") == 600)
            assert meta(events, cid)["usage"] == {
                "input": 600,
                "output": 12,
                "cacheWrite": None,
                "cacheRead": 300,
            }
            assert (
                meta(events, cid)["context"]["used"] == 912
                and meta(events, cid)["context"]["window"] == 400000
            )
            await until(lambda: meta(events, cid)["title"] == fake.title_answer)
            await core.shutdown()

    run(scenario())


def test_a_new_session_starts_with_the_default_permission_of_this_engine_and_remembers_the_one_chosen(
    tmp_path,
):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            assert await core.call(
                "session.choose", {"id": cid, "field": "autonomy", "value": "full"}
            ) == {"ok": True}
            await until(lambda: meta(events, cid)["settings"]["autonomy"] == "full")
            assert (
                core.settings.chatgpt_autonomy == "code" and core.settings.devin_autonomy == "code"
            ), "session choices do not overwrite saved permissions"
            cid2 = await new_chatgpt(core, events, tmp_path)
            assert meta(events, cid2)["settings"]["autonomy"] == "code"
            # a level of another engine's scale is not a level of this one
            assert (
                core.menu.open_settings(
                    "chatgpt:gpt-6.1-sol", {"autonomy": "readonly", "reasoning": "high"}
                )["autonomy"]
                == "code"
            )
            await core.shutdown()

    run(scenario())


def test_the_model_and_the_reasoning_level_are_changed_in_the_open_session(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            result = await core.call(
                "session.choose", {"id": cid, "field": "model", "value": "chatgpt:gpt-6-luna"}
            )
            assert result["ok"] is True and not result.get("switched")
            await until(lambda: meta(events, cid)["settings"]["model"] == "chatgpt:gpt-6-luna")
            assert meta(events, cid)["settings"]["reasoning"] == "low", (
                "the new model has no 'medium': it falls back to its own"
            )
            controller = core.sessions[cid].controller
            assert controller.model == "gpt-6-luna"
            await core.shutdown()

    run(scenario())


def test_saved_chatgpt_sessions_are_in_the_sidebar_and_open_from_there(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script(say("first answer"))
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            await core.call("session.send", {"id": cid, "text": "first question"})
            await until(lambda: meta(events, cid).get("mark") == "ready" and answer_of(events, cid))
            session_id = core.sessions[cid].controller.session_id
            await core.call("session.close", {"id": cid})
            await core.call("project.refresh", {"id": str(tmp_path / "proj")})
            await until(lambda: ("cg:" + session_id) in events.last("sidebar")["sessions"])
            await until(
                lambda: events.last("sidebar")["sessions"]["cg:" + session_id]["title"]
                == fake.title_answer
            )
            row = events.last("sidebar")["sessions"]["cg:" + session_id]
            assert row["title"] == fake.title_answer and row["engine"] == "wittyharness"
            again = (
                await core.call(
                    "session.openSaved",
                    {
                        "id": "cg:" + session_id,
                        "projectId": str(tmp_path / "proj"),
                        "title": "first question",
                    },
                )
            )["id"]
            await until(lambda: meta(events, again).get("mark") == "ready")
            assert (
                meta(events, again)["engine"] == "wittyharness"
                and meta(events, again)["nativeId"] == session_id
            )
            page = next(p for p in reversed(events.of("turns")) if p["id"] == again)
            assert [
                b["text"] for t in page["turns"] for b in t["blocks"] if b["kind"] == "user"
            ] == ["first question"]
            await core.call("project.refresh", {"id": str(tmp_path / "proj")})
            await asyncio.sleep(0.5)
            (project,) = events.last("sidebar")["projects"]
            assert project["sessionIds"] == [again], (
                "the open session is the conversation's row, not a saved one as well"
            )
            await core.shutdown()

    run(scenario())


def test_the_saved_sessions_of_the_plan_are_not_listed_while_its_switch_is_off(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script(say("first answer"))
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            await core.call("session.send", {"id": cid, "text": "first question"})
            await until(lambda: meta(events, cid).get("mark") == "ready" and answer_of(events, cid))
            row = "cg:" + core.sessions[cid].controller.session_id
            await core.call("session.close", {"id": cid})
            await core.call("project.refresh", {"id": str(tmp_path / "proj")})
            await until(lambda: row in events.last("sidebar")["sessions"])
            await core.call("chatgpt.setEnabled", {"on": False})
            await core.call("project.refresh", {"id": str(tmp_path / "proj")})
            await until(lambda: row not in events.last("sidebar")["sessions"])
            await core.call("chatgpt.setEnabled", {"on": True})
            await core.call("project.refresh", {"id": str(tmp_path / "proj")})
            await until(lambda: row in events.last("sidebar")["sessions"])
            await core.shutdown()

    run(scenario())


def test_closing_the_application_closes_the_plan_conversations(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            controller = core.sessions[cid].controller
            assert engine.controllers == [controller]
            await core.shutdown()
            assert controller.state is SessionState.CLOSED and engine.controllers == []

    run(scenario())


def test_the_speed_of_the_last_turn_is_in_the_session_and_comes_back_from_the_cache(tmp_path):
    async def scenario():
        cache = Cache(tmp_path / "cache")
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script(
                [
                    ("sleep", 0.8),
                    *say("An answer that is long enough to measure.", used=usage(500, 120)),
                ]
            )
            core, _, events, engine = await chatgpt_core(tmp_path, fake, cache=cache)
            cid = await new_chatgpt(core, events, tmp_path)
            assert meta(events, cid).get("speed") is None, "nothing measured yet"
            controller = core.sessions[cid].controller
            await core.call("session.send", {"id": cid, "text": "write"})
            await until(
                lambda: controller.state is SessionState.READY and controller.current_turn is None
            )
            await until(lambda: (meta(events, cid).get("speed") or {}).get("tokens") == 120)
            speed = meta(events, cid)["speed"]
            assert speed["tps"] > 0 and 0.8 <= speed["first"] < 5 and speed["seconds"] >= 0.8
            assert speed["genTps"] is None, (
                "the answer came at once after the wait: nothing left to divide by"
            )
            session_id = controller.session_id
            await core.call("session.close", {"id": cid})
            await until(
                lambda: ((cache.load_session("cg:" + session_id) or {}).get("meta") or {}).get(
                    "speed"
                )
                == speed,
                timeout=10,
            )
            await core.shutdown()

            again, _, events2, engine2 = await chatgpt_core(tmp_path, fake, cache=cache)
            cid2 = (
                await again.call(
                    "session.openSaved",
                    {"id": "cg:" + session_id, "projectId": str(tmp_path / "proj"), "title": "x"},
                )
            )["id"]
            await until(lambda: meta(events2, cid2).get("mark") == "ready")
            assert (
                again.sessions[cid2].controller.disk is not None and not again.chatgpt.controllers
            )
            assert meta(events2, cid2)["speed"] == speed, (
                "the last measurement stays until the next turn makes one"
            )
            await again.shutdown()

    run(scenario())


def test_the_total_goes_on_across_a_restart_and_nothing_is_counted_twice(tmp_path):
    async def scenario():
        cache = Cache(tmp_path / "cache")
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script(
                say("one", used=usage(1000, 10, cached=400)),
                say("two", used=usage(1200, 20, cached=600)),
            )
            core, _, events, engine = await chatgpt_core(tmp_path, fake, cache=cache)
            cid = await new_chatgpt(core, events, tmp_path)
            controller = core.sessions[cid].controller
            for text in ("a", "b"):
                await core.call("session.send", {"id": cid, "text": text})
                await until(
                    lambda: controller.state is SessionState.READY
                    and controller.current_turn is None
                )
            await until(lambda: (meta(events, cid).get("usage") or {}).get("input") == 1200)
            total = meta(events, cid)["usage"]
            assert total == {"input": 1200, "output": 30, "cacheWrite": None, "cacheRead": 1000}
            session_id = controller.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: cache.load_session("cg:" + session_id) is not None, timeout=10)
            await core.shutdown()

            fake.script(say("three", used=usage(500, 5, cached=100)))
            again, _, events2, engine2 = await chatgpt_core(tmp_path, fake, cache=cache)
            cid2 = (
                await again.call(
                    "session.openSaved",
                    {"id": "cg:" + session_id, "projectId": str(tmp_path / "proj"), "title": "x"},
                )
            )["id"]
            await until(lambda: meta(events2, cid2).get("mark") == "ready")
            assert meta(events2, cid2)["usage"] == total, "the same total, not twice it"
            await again.call("session.send", {"id": cid2, "text": "c"})
            await until(lambda: (meta(events2, cid2).get("usage") or {}).get("input") == 1600)
            assert meta(events2, cid2)["usage"] == {
                "input": 1600,
                "output": 35,
                "cacheWrite": None,
                "cacheRead": 1100,
            }
            await again.shutdown()

    run(scenario())


def test_a_session_without_a_signed_in_account_says_so_instead_of_opening(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            await core.call("chatgpt.logout", {})
            try:
                await core.call(
                    "session.new",
                    {"projectId": str(tmp_path / "proj"), "modelId": "chatgpt:gpt-6.1-sol"},
                )
            except GPTPlanError as error:
                assert error.reason == "gpt.auth.signed_out"
                assert "重新登录" in error_payload(error)["ErrorMsg"]
            else:
                raise AssertionError("a conversation must not open without a sign-in")
            assert not core.order
            await core.shutdown()

    run(scenario())


# ---------------------------------------------------------------------------------------------- engine changes


def test_a_chatgpt_plan_session_cannot_change_engine_while_it_runs(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            fake.script([("hold", "slow"), *say("late")])
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            await core.call("session.send", {"id": cid, "text": "wait"})
            await until(
                lambda: core.sessions[cid].controller.state is SessionState.RUNNING
                and fake.requests
            )
            try:
                await core.call(
                    "session.choose", {"id": cid, "field": "model", "value": "devin:swe-1-5"}
                )
            except Exception as error:
                assert "本轮还在运行" in str(error)
            else:
                raise AssertionError("an engine change while a turn runs must be refused")
            await core.call("session.stop", {"id": cid})
            fake.release("slow")
            await core.shutdown()

    run(scenario())


def test_the_shared_memory_reaches_a_chatgpt_plan_conversation_when_the_engine_is_switched_on(
    tmp_path,
):
    async def scenario():
        from core.memory.launch import MemoryLaunch

        memory = MemoryLaunch(
            tmp_path / "memory", enabled=lambda engine: engine in ("wittyharness",)
        )
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            args = {"title": "Release steps", "text": "Tag, then push.", "tags": ["release"]}
            fake.script(
                call("mcp__wittycode-memory__memory_write", args, call_id="c1"), say("noted")
            )
            core, _, events, engine = await chatgpt_core(tmp_path, fake, memory=memory)
            assert engine.memory is memory
            cid = await new_chatgpt(core, events, tmp_path)
            await core.call("session.send", {"id": cid, "text": "remember the release steps"})
            controller = core.sessions[cid].controller
            await until(
                lambda: controller.state is SessionState.READY
                and controller.current_turn is None
                and answer_of(events, cid) == "noted"
            )
            (note,) = memory.store.entries(project=None)
            assert note.title == "Release steps" and note.source["engine"] == "wittyharness"
            # the page learns whose note it is: this conversation
            state = await core.call("memory.list", {})
            entry = next(e for e in state["entries"] if e["title"] == "Release steps")
            assert (
                entry["source"]["kind"] == "agent" and entry["source"]["engine"] == "wittyharness"
            )
            await core.shutdown()

    run(scenario())


def pending_card(events, cid):
    for payload in reversed(events.of("turns")):
        if payload["id"] == cid and payload["turns"]:
            return next(
                (
                    p
                    for p in payload["turns"][-1].get("prompts", [])
                    if p["kind"] == "question" and p["status"] == "pending"
                ),
                None,
            )
    return None


def test_a_question_of_the_model_reaches_the_page_as_a_card_and_the_answer_goes_back(tmp_path):
    async def scenario():
        with FakeResponses(token=ACCESS_TOKEN) as fake:
            ask = {
                "questions": [
                    {
                        "question": "Which database?",
                        "header": "Storage",
                        "options": ["SQLite", "Postgres"],
                    }
                ]
            }
            fake.script(
                call("ask_user", ask, call_id="c1", text="One decision first."), say("SQLite then.")
            )
            core, _, events, engine = await chatgpt_core(tmp_path, fake)
            cid = await new_chatgpt(core, events, tmp_path)
            assert (await core.call("session.send", {"id": cid, "text": "set up storage"}))["ok"]
            await until(lambda: pending_card(events, cid) is not None)
            card = pending_card(events, cid)
            assert card["who"] == "ChatGPT Plan"
            assert card["questions"] == [
                {
                    "topic": "Storage",
                    "question": "Which database?",
                    "options": ["SQLite", "Postgres"],
                    "multiSelect": False,
                }
            ]
            assert meta(events, cid)["mark"] == "attention", (
                "the tab says the session is waiting for the user"
            )
            assert await core.call(
                "session.answerQuestion",
                {"id": cid, "promptId": card["id"], "answers": ["Postgres"]},
            ) == {"ok": True}
            assert await core.call(
                "session.answerQuestion", {"id": cid, "promptId": card["id"], "answers": ["SQLite"]}
            ) == {"ok": False}, "a card is answered once"
            await until(
                lambda: meta(events, cid).get("mark") == "ready"
                and answer_of(events, cid).endswith("SQLite then.")
            )
            assert "Answer: Postgres" in fake.requests[1]["input"][-1]["output"]
            await core.shutdown()

    run(scenario())
