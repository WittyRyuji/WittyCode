# --------------------------------------------------------------------------
# Info      :   The own harness runs a fixed main agent and reusable experts against a local fake.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The own harness runs a fixed main agent and reusable experts against a local fake."""

from __future__ import annotations

import asyncio

import pytest

from desktop.app_core import AppError
from desktop.core.fusion.registry import Policy
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn, make_engine
from tests.fake_responses import FakeResponses, call, say, usage
from tests.fakes import until


def test_app_settings_start_fusion_explicitly_and_pin_the_main(tmp_path):
    async def go():
        core, fake, events, _, _ = await ready_core(tmp_path)
        try:
            values = {
                "fusionMain": "chatgpt:gpt-6.1-sol",
                "fusionWorkers": ["chatgpt:gpt-6-luna"],
                "fusionLight": "chatgpt:gpt-6-luna",
                "fusionMaxCalls": 3,
                "fusionMaxTokens": 50_000,
                "fusionMaxSeconds": 60,
            }
            for key, value in values.items():
                await core.call("settings.set", {"key": key, "value": value})
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core._by_cid[cid].controller
            assert (
                main.model == "gpt-6.1-sol"
                and core._session_meta(core._by_cid[cid])["fusion"] is True
            )
            assert (
                core.settings.fusion_max_calls == 3
                and main._fusion.registry.policy.max_seconds == 60
            )
            assert not await main.update_settings(model="gpt-6-luna")
            assert main.model == "gpt-6.1-sol"
            assert (
                await core.call(
                    "session.choose", {"id": cid, "field": "model", "value": "chatgpt:gpt-6-luna"}
                )
            )["ok"]
            assert not fake.requests
            fake.script(say("Continue without Fusion."))
            await core.call("session.send", {"id": cid, "text": "Continue"})
            await finish_turn(main)
            assert main._fusion is None and main._paused_fusion is not None
            assert (
                await core.call("session.choose", {"id": cid, "field": "model", "value": "fusion"})
            )["ok"]
            assert main._fusion is None and core._session_meta(core._by_cid[cid])["fusion"]
            fake.script(say("SUMMARY: continued without Fusion."), say("Fusion resumed."))
            await core.call("session.send", {"id": cid, "text": "Resume Fusion"})
            await finish_turn(main)
            assert main.model == "gpt-6.1-sol" and main._fusion is not None
            from desktop.setting.profile import settings_from_dict, settings_to_dict

            restored = settings_from_dict(settings_to_dict(core.settings))
            assert (
                restored.fusion_workers == ["chatgpt:gpt-6-luna"]
                and restored.fusion_max_tokens == 50_000
            )
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_fusion_injects_changed_project_rules_before_the_next_request(tmp_path, monkeypatch):
    async def go():
        from desktop.core.harness.toolset import HarnessTools

        project = tmp_path / "project"
        project.mkdir()
        (project / "AGENTS.md").write_text("Initial rule.", encoding="utf-8")
        (project / "readme.txt").write_text("hello", encoding="utf-8")
        original = HarnessTools._run

        async def change_rules(tools, tool_call):
            if tool_call.name == "read_file":
                (project / "AGENTS.md").write_text("Urgent updated rule.", encoding="utf-8")
            return await original(tools, tool_call)

        monkeypatch.setattr(HarnessTools, "_run", change_rules)
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(project, model="gpt-6.1-sol")
            main.enable_fusion(
                Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5)
            )
            fake.script(call("read_file", {"file_path": "readme.txt"}), say("Finished."))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                assert "Initial rule." in fake.requests[0]["instructions"]
                assert "Urgent updated rule." in str(fake.requests[1]["input"])
            finally:
                await engine.close_all()

    asyncio.run(go())


def test_rule_change_stops_remaining_tools_before_injecting_the_new_rule(tmp_path, monkeypatch):
    async def go():
        from desktop.core.harness.toolset import HarnessTools

        project = tmp_path / "project"
        project.mkdir()
        (project / "AGENTS.md").write_text("Initial rule.", encoding="utf-8")
        (project / "one.txt").write_text("first", encoding="utf-8")
        (project / "two.txt").write_text("MUST_NOT_READ", encoding="utf-8")
        original = HarnessTools._run

        async def change_rules(tools, tool_call):
            if tool_call.name == "read_file" and tool_call.args.get("file_path") == "one.txt":
                (project / "AGENTS.md").write_text("Stop and reconsider.", encoding="utf-8")
            return await original(tools, tool_call)

        monkeypatch.setattr(HarnessTools, "_run", change_rules)
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(project, model="gpt-6.1-sol")
            main.enable_fusion(
                Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5)
            )
            batch = [
                *call("read_file", {"file_path": "one.txt"}, call_id="one", item_id="one-item")[
                    :-1
                ],
                *call("read_file", {"file_path": "two.txt"}, call_id="two", item_id="two-item"),
            ]
            fake.script(batch, say("Reconsidered."))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                outputs = {
                    item.get("call_id"): item.get("output", "")
                    for item in main.saved.items
                    if item.get("type") == "function_call_output"
                }
                assert "MUST_NOT_READ" not in outputs["two"] and "not run" in outputs["two"].lower()
                assert "Stop and reconsider." in str(fake.requests[1]["input"])
            finally:
                await engine.close_all()

    asyncio.run(go())


def test_incomplete_model_response_never_starts_an_expert(tmp_path):
    async def go():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(tmp_path / "project", model="gpt-6.1-sol")
            main.enable_fusion(
                Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5)
            )
            events = call(
                "delegate_task",
                {
                    "scope": "src",
                    "model": "chatgpt:gpt-6-luna",
                    "role": "worker",
                    "task": "Write code.",
                },
            )
            events[-1] = {
                "type": "response.incomplete",
                "response": {
                    "id": "demo",
                    "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"},
                },
            }
            fake.script(events, say("must not be requested"))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                assert not main.agents and len(fake.requests) == 1
                assert main.saved.turns[-1].status == "incomplete"
                assert any(
                    item.get("type") == "function_call_output"
                    and "not run" in item.get("output", "").lower()
                    for item in main.saved.items
                )
            finally:
                await engine.close_all()

    asyncio.run(go())


@pytest.mark.fusion_gates
def test_compaction_keeps_main_plan_out_of_expert_model_inputs(tmp_path):
    from tests.test_fusion_debate_runtime import _declare
    from tests.test_fusion_identity_runtime import _fusion, _turn
    from tests.test_fusion_route_runtime import _report

    async def go():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            marker = "Unrelated approved UI redesign."
            main.saved.plan = {"id": "ui-approval", "status": "approved", "text": marker}
            await _turn(
                main,
                fake,
                _declare("simple", "execute"),
                call(
                    "delegate_task",
                    {"task": "Count stock.", "acceptance": "Confirmed count.", "paths": []},
                ),
                _report("blocked", evidence=["Waiting for input."]),
                say("Waiting."),
            )
            (author,) = main.agents.values()
            child = author.controller

            def child_inputs():
                return [r["input"] for r in fake.requests if r["model"] == child.model]

            assert child_inputs() and marker not in str(child_inputs())
            fake.script(say("Stock count is pending."))
            assert child.start_compaction() is None
            await finish_turn(child)
            assert (
                marker not in child.saved.compaction["continuity"]
                and author.record.id in child.saved.compaction["continuity"]
            )
            fake.script(
                call("delegate_task", {"unit": "task", "resume": True}),
                _report(evidence=["Four rows."]),
                _report(evidence=["Confirmed."]),
                say("Done."),
            )
            assert main.send_prompt("继续")
            await finish_turn(main)
            case = next(iter(main._fusion.registry.plans.values()))["cases"]["task"]
            assert case["next"] == "done" and marker not in str(child_inputs())
            fake.script(say("The inventory work is complete."))
            assert main.start_compaction() is None
            await finish_turn(main)
            assert marker in main.saved.compaction["continuity"]

    asyncio.run(go())


def test_unknown_main_usage_blocks_automatic_delegation_and_further_requests(tmp_path):
    async def go():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(tmp_path / "project", model="gpt-6.1-sol")
            main.enable_fusion(
                Policy(
                    "chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 3, 50_000
                )
            )
            event = call(
                "delegate_task",
                {
                    "scope": "src",
                    "model": "chatgpt:gpt-6-luna",
                    "role": "worker",
                    "task": "Inspect.",
                },
            )
            event[-1]["response"]["usage"] = None
            fake.script(event, say("must not be sent"))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                assert len(fake.requests) == 1 and not main.agents
                assert main._fusion.registry.unmetered and main.saved.turns[-1].status == "failed"
            finally:
                await engine.close_all()

    asyncio.run(go())


def test_explicit_main_model_change_preserves_session_and_never_falls_back(tmp_path, monkeypatch):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(
                Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5)
            )
            model.script(say("Ready."))
            await core.call("session.send", {"id": cid, "text": "Start"})
            await finish_turn(main)
            count = len(model.requests)
            native = main.session_id
            assert not await main.update_settings(model="gpt-6-luna")
            assert (
                await core.call("fusion.changeMain", {"id": cid, "model": "chatgpt:gpt-6-luna"})
            )["ok"]
            assert len(model.requests) == count + 1 and main.session_id == native
            assert model.requests[-1]["model"] == "gpt-6.1-sol", (
                "the old main produces the handoff first"
            )
            assert (
                main.model == "gpt-6-luna"
                and main._fusion.registry.policy.main == "chatgpt:gpt-6-luna"
            )
            with pytest.raises(AppError):
                await core.call("fusion.changeMain", {"id": cid, "model": "chatgpt:missing"})
            assert main.model == "gpt-6-luna"
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (
                await core.call(
                    "session.openSaved", {"projectId": str(tmp_path / "proj"), "id": "cg:" + native}
                )
            )["id"]
            main = core._by_cid[cid].controller
            await until(lambda: main.state.value == "ready")
            assert (
                main.model == "gpt-6-luna"
                and main._fusion.registry.policy.main == "chatgpt:gpt-6-luna"
            )
            model.script(say("Continued on the chosen model."))
            await core.call("session.send", {"id": cid, "text": "Continue"})
            await finish_turn(main)
            assert model.requests[-1]["model"] == "gpt-6-luna"
            save = main.manager.sessions.save

            def fail_save(_saved):
                raise OSError("simulated disk failure")

            monkeypatch.setattr(main.manager.sessions, "save", fail_save)
            with pytest.raises(AppError, match="仍使用原模型"):
                await core.call("fusion.changeMain", {"id": cid, "model": "chatgpt:gpt-6.1-sol"})
            assert (
                main.model == "gpt-6-luna"
                and main._fusion.registry.policy.main == "chatgpt:gpt-6-luna"
            )
            monkeypatch.setattr(main.manager.sessions, "save", save)
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_budget_extension_requires_explicit_acknowledgement_of_unknown_usage(tmp_path):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(
                Policy(
                    "chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 2, 50_000
                )
            )
            events = call(
                "delegate_task",
                {
                    "scope": "src",
                    "model": "chatgpt:gpt-6-luna",
                    "role": "worker",
                    "task": "Inspect.",
                },
            )
            events[-1]["response"]["usage"] = None
            model.script(events)
            await core.call("session.send", {"id": cid, "text": "Inspect"})
            await finish_turn(main)
            from desktop.app_core import AppError

            with pytest.raises(AppError):
                await core.call(
                    "fusion.updateBudget",
                    {"id": cid, "maxCalls": 3, "maxTokens": 100_000, "acceptUnknown": False},
                )
            assert main._fusion.registry.unmetered and len(model.requests) == 1
            assert (
                await core.call(
                    "fusion.updateBudget",
                    {"id": cid, "maxCalls": 3, "maxTokens": 100_000, "acceptUnknown": True},
                )
            )["ok"]
            assert not main._fusion.registry.unmetered and main._fusion.registry.had_unknown
            assert len(model.requests) == 1
            native = main.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (
                await core.call(
                    "session.openSaved", {"projectId": str(tmp_path / "proj"), "id": "cg:" + native}
                )
            )["id"]
            await until(lambda: core._by_cid[cid].controller.state.value == "ready")
            restored = core._by_cid[cid].controller
            assert restored._fusion.registry.had_unknown and not restored._fusion.registry.unmetered
            assert restored._fusion.registry.policy.max_calls == 3
        finally:
            await core.shutdown()

    asyncio.run(go())


def test_fixed_main_model_cannot_be_changed_without_leaving_fusion(tmp_path):
    async def go():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(tmp_path / "project", model="gpt-6.1-sol")
            try:
                main.enable_fusion(
                    Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 2)
                )
                assert not await main.update_settings(model="gpt-6-luna")
                assert main.model == "gpt-6.1-sol"
            finally:
                await engine.close_all()

    asyncio.run(go())
