# --------------------------------------------------------------------------
# Info      :   Independent one-backend lifecycles: naming, work, reopening and tool-free source…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-25
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Independent one-backend lifecycles: naming, work, reopening and tool-free source handoff."""

import asyncio
from collections import Counter
import json

import pytest

from core.fusion import factory_guard
from desktop.ui.platform import AppError
from tests.chatgpt_support import finish_turn, until
from tests.fake_responses import say
from tests.fusion_backend_support import PROFILES, RUNNERS, configure, factory_turns, peers
from tests.test_app_api import says


@pytest.mark.parametrize("runner", [name for name in RUNNERS if name != "plan"])
def test_registered_backend_can_become_main_without_a_second_engine_whitelist(
    tmp_path, monkeypatch, runner
):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            await configure(core, models, "plan", runner, "api")
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            native = main.session_id
            assert (await core.call("fusion.changeMain", {"id": cid, "model": models[runner]}))[
                "ok"
            ]
            assert (
                main.session_id == native
                and main.active_team.registry.policy.main == models[runner]
            )
            if runner == "api":
                api.script(says("Answer from the selected source."))
            assert (
                await core.call("session.send", {"id": cid, "text": "Inspect the switched source"})
            )["ok"]
            await finish_turn(main)
            assert main.saved.turns[-1].status == "done"
            if runner == "factory":
                assert any("switched source" in turn["prompt"] for turn in factory_turns(tmp_path))

    asyncio.run(scenario())


@pytest.mark.parametrize("runner", RUNNERS)
def test_single_backend_lifecycle(tmp_path, monkeypatch, runner):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            await configure(core, models, runner, runner, runner)
            project = str(tmp_path / "proj")
            cid = (await core.call("session.new", {"projectId": project, "fusion": True}))["id"]
            if runner == "plan":
                plan.script(
                    say("First local answer."),
                    say("Second local answer."),
                    say("Plan source summary."),
                )
            if runner == "api":
                api.script(
                    says("First local answer."),
                    says("Second local answer."),
                    says("API source summary."),
                )
            main = core.sessions[cid].controller
            assert (
                await core.call("session.send", {"id": cid, "text": "Inspect the first sample"})
            )["ok"]
            await finish_turn(main)
            titles = {
                "plan": plan.title_answer,
                "api": "Demo title",
                "devin": "库存事务与去重",
                "factory": "线协议验收",
            }
            assert (
                main.title == titles[runner]
                and len(main.saved.turns) == 1
                and main.saved.turns[0].status == "done"
            )
            row = "cg:" + main.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (await core.call("session.openSaved", {"projectId": project, "id": row}))["id"]
            assert not core.chatgpt.controllers
            assert (
                await core.call("session.send", {"id": cid, "text": "Inspect the second sample"})
            )["ok"]
            reopened = core.sessions[cid].controller
            assert (
                reopened is not main and reopened.active_team.registry.policy.main == models[runner]
            )
            assert reopened.title == titles[runner]
            await finish_turn(reopened)
            assert [turn.status for turn in reopened.saved.turns] == ["done", "done"]
            summary = await reopened.compact_for_switch(64000)
            assert summary.startswith(
                {
                    "plan": "Plan source summary",
                    "api": "API source summary",
                    "devin": "ACP summary",
                    "factory": "Factory handoff summary",
                }[runner]
            )
            assert reopened.saved.compaction["summary"] == summary
            native, effort = PROFILES[runner]
            plan_calls = [*plan.title_requests, *plan.requests]
            api_calls = [body for _, _, body in [*api.title_posts, *api.posts]]
            assert [(r["model"], r["reasoning"]["effort"]) for r in plan_calls] == [
                (native, effort)
            ] * (4 if runner == "plan" else 0)
            assert [(r["model"], r["reasoning_effort"]) for r in api_calls] == [
                (native, effort)
            ] * (4 if runner == "api" else 0)
            devin_calls = [
                json.loads(line)
                for path in (tmp_path / "guarded").rglob("received.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()
            ]
            assert sum(m.get("method") == "session/prompt" for m in devin_calls) == (
                4 if runner == "devin" else 0
            )
            if runner == "devin":
                assert any(m.get("method") == "session/load" for m in devin_calls)
                options = Counter(
                    (m["params"]["configId"], m["params"]["value"])
                    for m in devin_calls
                    if m.get("method") == "session/set_config_option"
                )
                assert options == {("model", native): 4, ("thought_level", effort): 4}
            turns = factory_turns(tmp_path)
            assert len(turns) == (4 if runner == "factory" else 0)
            if turns:
                assert Counter(t["action"] for t in turns) == {
                    "answer": 2,
                    "summary": 1,
                    "title": 1,
                }
                assert all(
                    (t["model"], t["effort"]) == (native, effort)
                    and bool(t["tools"]) == (t["action"] == "answer")
                    for t in turns
                )
                (second,) = [
                    t for t in turns if t["action"] == "answer" and "second sample" in t["prompt"]
                ]
                assert (
                    "first sample" in second["prompt"]
                    and "Factory local answer." in second["prompt"]
                )

    asyncio.run(scenario())


@pytest.mark.fusion_gates("v3")
def test_working_factory_debate_seat_uses_its_own_tool_free_connection(tmp_path, monkeypatch):
    from tests.test_fusion_debate_runtime import _declare, _output

    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            await configure(core, models, "plan", "factory", "api")
            await core.call("settings.set", {"key": "fusionPreference", "value": 75})
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            plan.script(
                _declare("complex", "discussion", "Assess local evidence"),
                say('{"hypothesis":"The file may be incomplete.","open_issue":""}'),
                say("Review complete."),
            )
            assert (await core.call("session.send", {"id": cid, "text": "Discuss the evidence"}))[
                "ok"
            ]
            await finish_turn(main)
            assert "Unverified hypothesis: The file may be incomplete." in _output(main, "declare")
            (debate,) = factory_turns(tmp_path)
            assert (debate["action"], debate["tools"], debate["model"], debate["effort"]) == (
                "debate",
                [],
                *PROFILES["factory"],
            )
            assert len(plan.requests) == 3 and "The local evidence is incomplete." in str(
                plan.requests[1]["input"]
            )
            assert not api.posts

    asyncio.run(scenario())


def test_factory_disconnect_is_not_a_local_refusal_or_replay(tmp_path, monkeypatch):
    from desktop.setting.catalog import Catalog

    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            folder = str(tmp_path / "proj")
            await configure(core, models, "factory", "factory", "factory")
            cid = (await core.call("session.new", {"projectId": folder, "fusion": True}))["id"]
            main = core.sessions[cid].controller
            assert (await core.call("session.send", {"id": cid, "text": "First delivery"}))["ok"]
            await finish_turn(main)
            with monkeypatch.context() as denied:
                denied.delenv("FACTORY_API_KEY")
                assert (await core.call("session.send", {"id": cid, "text": "Unsent question"}))[
                    "ok"
                ]
                await finish_turn(main)
            assert [t.status for t in main.saved.turns] == [
                "done"
            ] and "Unsent question" not in str(main.saved.items)
            assert not main.archive_mirror.broken and len(factory_turns(tmp_path)) == 2
            assert (await core.call("session.send", {"id": cid, "text": "[drop-wire]"}))["ok"]
            await finish_turn(main)
            assert [t.status for t in main.saved.turns] == [
                "done",
                "failed",
            ] and "[drop-wire]" in str(main.saved.items)
            assert not main.archive_mirror.broken and main.active_team.registry.had_unknown
            row = "cg:" + main.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            # A native-only installation still lists the host-owned Fusion record, without a Plan login or API models.
            core.settings.chatgpt_enabled = core.settings.devin_enabled = False
            core.catalog.replace(
                Catalog.from_items([r for r in core.catalog.models if r["source"] == "factory"])
            )
            await core.listings.reload(folder)
            assert any(r.id == row and r.fusion for r in core.sidebar.saved_for(folder))
            cid = (await core.call("session.openSaved", {"projectId": folder, "id": row}))["id"]
            assert not core.chatgpt.controllers
            await core.tabs.activate(
                core.sessions[cid]
            )  # explicit execution restore; reading did not do this
            reopened = core.sessions[cid].controller
            assert reopened.model == models["factory"] and [
                t.status for t in reopened.saved.turns
            ] == ["done", "failed"]
            assert not reopened.archive_mirror.broken and not (
                api.posts or plan.requests or core.factory.controllers
            )
            assert Counter(t["action"] for t in factory_turns(tmp_path)) == {
                "answer": 1,
                "disconnect": 1,
                "title": 1,
            }

    asyncio.run(scenario())


@pytest.mark.parametrize("missing", ["policy", "auth"])
def test_factory_guard_refuses_title_without_dispatch_or_fallback(tmp_path, monkeypatch, missing):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            await configure(core, models, "factory", "factory", "factory")
            if missing == "policy":
                monkeypatch.setattr(factory_guard, "_SYSTEM_POLICY", tmp_path / "absent.json")
            else:
                monkeypatch.delenv("FACTORY_API_KEY")
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            with pytest.raises(
                AppError, match="机器托管策略" if missing == "policy" else "FACTORY_API_KEY"
            ):
                await core.call("session.send", {"id": cid, "text": "Never dispatch"})
            main = core.sessions[cid].controller
            assert (
                main.active_team.registry.policy.main == models["factory"] and not main.saved.turns
            )
            assert not (
                factory_turns(tmp_path)
                or api.posts
                or api.title_posts
                or plan.requests
                or plan.title_requests
                or core.factory.controllers
            )
            assert not list((tmp_path / "guarded").rglob("received.jsonl"))

    asyncio.run(scenario())
