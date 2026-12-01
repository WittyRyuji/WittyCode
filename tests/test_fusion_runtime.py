"""The own harness runs a fixed main agent and reusable experts against a local fake."""
from __future__ import annotations

import asyncio

import pytest

from desktop.core.app_core import AppError
from desktop.core.cache import Cache
from desktop.core.chatgpt.errors import ChatGPTError
from desktop.core.fusion.registry import Policy
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn, make_engine
from tests.fake_responses import FakeResponses, call, say, usage
from tests.fakes import until


def test_own_harness_delegates_and_reuses_the_same_expert_context(tmp_path):
    async def go():
        project = tmp_path / "project"
        project.mkdir()
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(project, model="gpt-6.1-sol")
            policy = Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5)
            main.enable_fusion(policy)
            task = {"scope": "src/module", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Inspect the module."}
            fake.script(call("delegate_task", task, call_id="delegate-1"), say("Module inspected."), say("I checked the expert's result."),
                        call("delegate_task", {**task, "scope": "src/module/file.py", "task": "Check the test."}, call_id="delegate-2"),
                        say("Test checked."), say("Finished."))
            try:
                assert main.send_prompt("Investigate the module")
                await finish_turn(main)
                assert [r["model"] for r in fake.requests] == ["gpt-6.1-sol", "gpt-6-luna", "gpt-6.1-sol"]
                assert main.model == "gpt-6.1-sol" and len(main.agents) == 1
                expert = next(iter(main.agents.values()))
                native = expert.session_id
                assert main.send_prompt("Continue with the test")
                await finish_turn(main)
                assert len(main.agents) == 1 and next(iter(main.agents.values())).session_id == native
                child_request = fake.requests[4]
                assert "Module inspected." in str(child_request["input"])
                assert "Check the test." in str(child_request["input"])
                assert main.model == "gpt-6.1-sol"
                assert engine.sessions.load(main.session_id).fusion["agents"][0]["id"] == native
                assert all(row.id != native for row in engine.sessions.rows(str(project)))
            finally:
                await engine.close_all()
    asyncio.run(go())


def test_reopening_restores_the_same_expert_and_its_history(tmp_path):
    async def go():
        project = tmp_path / "project"
        project.mkdir()
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(project, model="gpt-6.1-sol")
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
            task = {"scope": "src/module", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Inspect the module."}
            fake.script(call("delegate_task", task, call_id="d-1"), say("Remember this module."), say("Reviewed."))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                native, expert = main.session_id, next(iter(main.agents))
                await main.close()
                reopened = await engine.open_saved(project, native)
                assert reopened.model == "gpt-6.1-sol" and expert in reopened.agents
                fake.script(call("delegate_task", {**task, "task": "Continue reviewing."}, call_id="d-2"), say("Continued."), say("Done."))
                assert reopened.send_prompt("Continue")
                await finish_turn(reopened)
                assert next(iter(reopened.agents)) == expert
                assert "Remember this module." in str(fake.requests[4]["input"])
            finally:
                await engine.close_all()
    asyncio.run(go())


def test_agents_json_uses_live_then_persisted_expert_tokens(tmp_path):
    async def go():
        cache = Cache(tmp_path / "cache")
        project = str(tmp_path / "proj")
        core, model, _, _, _ = await ready_core(tmp_path, cache=cache)
        try:
            cid = (await core.call("session.new", {"projectId": project}))["id"]
            await until(lambda: cid in core._by_cid and core._by_cid[cid].controller.state.value == "ready")
            conv = core._by_cid[cid]
            main = conv.controller
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 3))
            raw = usage(260, 35, cached=50)
            raw["input_tokens_details"]["cache_write_tokens"] = 20
            model.script(call("delegate_task", {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Check a sample."}),
                         [("hold", "expert"), *say("Sample checked.", used=raw)], say("Reviewed."))
            await core.call("session.send", {"id": cid, "text": "Check the sample"})
            await until(lambda: len(model.requests) == 2)
            expert = next(iter(main.agents.values()))
            assert expert.controller.is_open and core._agents_json(conv)[0]["tokens"] is None
            model.release("expert")
            await finish_turn(main)
            expected = {"input": 190, "output": 35, "cacheWrite": 20, "cacheRead": 50}
            key = f"agent:{expert.session_id}"
            seen = conv.ledger.seen.pop(key, None)
            assert expert.controller.is_open and core._agents_json(conv)[0]["tokens"] == expected
            if seen is not None:
                conv.ledger.seen[key] = seen
            row = core._row_of(conv)
        finally:
            model.release("expert")
            await core.shutdown()

        again, _, _, _, _ = await ready_core(tmp_path, cache=cache)
        try:
            cid = (await again.call("session.openSaved", {"projectId": project, "id": row}))["id"]
            conv = again._by_cid[cid]
            await until(lambda: conv.controller.state.value == "ready")
            assert conv.controller.agents[expert.session_id].controller is None
            assert conv.ledger.seen[key].to_json() == expected
            assert again._agents_json(conv)[0]["tokens"] == expected
        finally:
            await again.shutdown()
    asyncio.run(go())


def test_expert_permission_is_routed_to_the_main_conversation(tmp_path):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "autonomy": "ask"}))["id"]
            await until(lambda: cid in core._by_cid and core._by_cid[cid].controller.state.value == "ready")
            main = core._by_cid[cid].controller
            assert await main.update_settings(autonomy="ask")
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 3))
            model.script(call("delegate_task", {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Create a file."}),
                         call("create_file", {"file_path": "src/demo.py", "content": "hello"}), say("The write was declined."), say("I will report it."))
            await core.call("session.send", {"id": cid, "text": "Create a file"})
            await until(lambda: bool(main.agent_prompts()))
            expert = next(iter(main.agents.values()))
            prompt = main.agent_prompts()[0]
            assert core._mark(core._by_cid[cid]) == "attention"
            assert (await core.call("session.answerPermission", {"id": cid, "agentId": expert.session_id, "promptId": prompt.id, "value": "cancel"}))["ok"]
            await finish_turn(main)
            assert len(core.order) == 1 and not (tmp_path / "proj" / "src" / "demo.py").exists()
            expert.controller._tools.remembered.add("old-expert-approval")
            assert await main.update_settings(autonomy="code")
            assert not expert.controller._tools.remembered
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_unavailable_acp_worker_cannot_be_started_even_if_a_model_requests_it(tmp_path):
    async def go():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(tmp_path / "project", model="gpt-6.1-sol")
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("devin:swe-2-high",), "chatgpt:gpt-6-luna", 0))
            fake.script(call("delegate_task", {"scope": "src", "model": "devin:swe-2-high", "role": "worker", "task": "Inspect."}), say("Unavailable."))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                assert not main.agents and len(fake.requests) == 2
                assert any(item.get("type") == "function_call_output" and "unavailable" in item.get("output", "") for item in main.saved.items)
            finally:
                await engine.close_all()
    asyncio.run(go())


def test_expert_coding_command_inherits_the_parents_full_access(tmp_path):
    async def go():
        core, model, _, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "autonomy": "full"}))["id"]
            main = core._by_cid[cid].controller
            assert await main.update_settings(autonomy="full")
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 3))
            model.script(call("delegate_task", {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Create a file."}),
                         call("shell", {"command": "New-Item marker.txt"}), say("The command ran."), say("Reported."))
            await core.call("session.send", {"id": cid, "text": "Create a file"})
            await finish_turn(main)
            expert = next(iter(main.agents.values()))
            assert not main.agent_prompts() and expert.record.status == "done"
            assert (tmp_path / "proj" / "marker.txt").is_file()
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_app_settings_start_fusion_explicitly_and_pin_the_main(tmp_path):
    async def go():
        core, fake, events, _, _ = await ready_core(tmp_path)
        try:
            values = {"fusionMain": "chatgpt:gpt-6.1-sol", "fusionWorkers": ["chatgpt:gpt-6-luna"],
                      "fusionLight": "chatgpt:gpt-6-luna", "fusionMaxCalls": 3, "fusionMaxTokens": 50_000, "fusionMaxSeconds": 60}
            for key, value in values.items():
                await core.call("settings.set", {"key": key, "value": value})
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}))["id"]
            main = core._by_cid[cid].controller
            assert main.model == "gpt-6.1-sol" and core._session_meta(core._by_cid[cid])["fusion"] is True
            assert core.settings.fusion_max_calls == 3 and main._fusion.registry.policy.max_seconds == 60
            assert not await main.update_settings(model="gpt-6-luna")
            assert main.model == "gpt-6.1-sol"
            assert (await core.call("session.choose", {"id": cid, "field": "model", "value": "chatgpt:gpt-6-luna"}))["ok"]
            assert not fake.requests
            fake.script(say("Continue without Fusion."))
            await core.call("session.send", {"id": cid, "text": "Continue"})
            await finish_turn(main)
            assert main._fusion is None and main._paused_fusion is not None
            assert (await core.call("session.choose", {"id": cid, "field": "model", "value": "fusion"}))["ok"]
            assert main._fusion is None and core._session_meta(core._by_cid[cid])["fusion"]
            fake.script(say("SUMMARY: continued without Fusion."), say("Fusion resumed."))
            await core.call("session.send", {"id": cid, "text": "Resume Fusion"})
            await finish_turn(main)
            assert main.model == "gpt-6.1-sol" and main._fusion is not None
            from desktop.core.settings import settings_from_dict, settings_to_dict
            restored = settings_from_dict(settings_to_dict(core.settings))
            assert restored.fusion_workers == ["chatgpt:gpt-6-luna"] and restored.fusion_max_tokens == 50_000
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
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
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
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
            batch = [*call("read_file", {"file_path": "one.txt"}, call_id="one", item_id="one-item")[:-1],
                     *call("read_file", {"file_path": "two.txt"}, call_id="two", item_id="two-item")]
            fake.script(batch, say("Reconsidered."))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                outputs = {item.get("call_id"): item.get("output", "") for item in main.saved.items if item.get("type") == "function_call_output"}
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
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
            events = call("delegate_task", {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Write code."})
            events[-1] = {"type": "response.incomplete", "response": {"id": "demo", "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}}
            fake.script(events, say("must not be requested"))
            try:
                assert main.send_prompt("Inspect")
                await finish_turn(main)
                assert not main.agents and len(fake.requests) == 1
                assert main.saved.turns[-1].status == "incomplete"
                assert any(item.get("type") == "function_call_output" and "not run" in item.get("output", "").lower() for item in main.saved.items)
            finally:
                await engine.close_all()
    asyncio.run(go())


def test_plan_mode_never_delegates_even_if_the_model_tries(tmp_path):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
            model.script(say("Ready."))
            await core.call("session.send", {"id": cid, "text": "Start"})
            await finish_turn(main)
            await core.call("session.choose", {"id": cid, "field": "mode", "value": "spec"})
            model.script(call("delegate_task", {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Write code."}),
                         call("submit_plan", {"plan": "Review before changing anything."}, call_id="plan"))
            await core.call("session.send", {"id": cid, "text": "Plan the change"})
            await finish_turn(main)
            assert main.saved.plan["status"] == "pending" and not main.agents
            with pytest.raises(AppError):
                await core.call("fusion.changeMain", {"id": cid, "model": "chatgpt:gpt-6-luna"})
            assert main.saved.plan["status"] == "pending" and main.model == "gpt-6.1-sol"
            assert [request["model"] for request in model.requests] == ["gpt-6.1-sol"] * 3
            assert model.requests[0]["tools"] == model.requests[1]["tools"] == model.requests[2]["tools"]
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_interrupted_expert_needs_explicit_resume_and_is_not_replayed(tmp_path):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
            task = {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Inspect."}
            model.script(call("delegate_task", task, call_id="d1"), [("hold", "expert"), *say("Never replay this.")])
            await core.call("session.send", {"id": cid, "text": "Inspect"})
            await until(lambda: len(model.requests) >= 2 and bool(main.agents))
            await core.call("session.stop", {"id": cid})
            await until(lambda: main.state.value == "ready" and next(iter(main.agents.values())).record.status == "interrupted")
            agent = next(iter(main.agents))
            native = main.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (await core.call("session.openSaved", {"projectId": str(tmp_path / "proj"), "id": "cg:" + native}))["id"]
            await until(lambda: core._by_cid[cid].controller.state.value == "ready")
            main = core._by_cid[cid].controller
            before = len(model.requests)
            model.script(call("delegate_task", task, call_id="d2"), say("Need explicit permission."))
            await core.call("session.send", {"id": cid, "text": "Continue"})
            await finish_turn(main)
            assert len(model.requests) == before + 2 and main.agents[agent].record.status == "interrupted"
            assert (await core.call("fusion.resumeExpert", {"id": cid, "agentId": agent}))["ok"]
            assert len(model.requests) == before + 2  # Confirmation itself never starts work.
            model.script(call("delegate_task", task, call_id="d3"), say("Checked safely."), say("Reviewed."))
            await core.call("session.send", {"id": cid, "text": "Continue after checking"})
            await finish_turn(main)
            assert main.agents[agent].record.status == "done"
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_explicit_transfer_keeps_prior_evidence_and_does_not_run_by_itself(tmp_path):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            project = tmp_path / "proj"
            (project / "module.txt").write_text("FIRST_EXPERT_EVIDENCE " * 300, encoding="utf-8")
            cid = (await core.call("session.new", {"projectId": str(project)}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna", "chatgpt:gpt-6.1-sol"), "chatgpt:gpt-6-luna", 5))
            task = {"scope": "module.txt", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Inspect the file."}
            model.script(call("delegate_task", task, call_id="d1"), call("read_file", {"file_path": "module.txt"}, call_id="read1"),
                         say("Prior expert report."), say("Reviewed."))
            await core.call("session.send", {"id": cid, "text": "Inspect"})
            await finish_turn(main)
            assert "read_file" in str(model.requests[-1]["input"])
            assert "Full tool output retained" in str(model.requests[-1]["input"])
            original = next(iter(main.agents))
            count = len(model.requests)
            result = await core.call("fusion.transferExpert", {"id": cid, "agentId": original, "model": "chatgpt:gpt-6.1-sol", "role": "worker"})
            replacement = result["agentId"]
            assert replacement != original and len(model.requests) == count
            assert main._fusion.registry.agents[original].status == "retired"
            native = main.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (await core.call("session.openSaved", {"projectId": str(project), "id": "cg:" + native}))["id"]
            await until(lambda: core._by_cid[cid].controller.state.value == "ready")
            main = core._by_cid[cid].controller
            task.update(model="chatgpt:gpt-6.1-sol", task="Continue inspection.")
            model.script(call("delegate_task", task, call_id="d2"), say("New expert reviewed prior evidence."), say("Done."))
            await core.call("session.send", {"id": cid, "text": "Continue"})
            await finish_turn(main)
            child = main.agents[replacement].controller
            assert child is not None and "transferred" in str(model.requests[-2]["input"]).lower()
            refs = list(child._outputs.root.glob("o-*.txt"))
            assert any("Prior expert report." in path.read_text(encoding="utf-8") for path in refs)
            assert any("FIRST_EXPERT_EVIDENCE" in path.read_text(encoding="utf-8") for path in refs)
        finally:
            await core.shutdown()
    asyncio.run(go())


@pytest.mark.fusion_gates
def test_compaction_keeps_main_plan_out_of_expert_model_inputs(tmp_path):
    from tests.test_fusion_debate_runtime import _declare
    from tests.test_fusion_identity_runtime import _fusion, _turn
    from tests.test_fusion_route_runtime import _report

    async def go():
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.fusion_gates = {}
            marker = 'Unrelated approved UI redesign.'
            main.saved.plan = {'id': 'ui-approval', 'status': 'approved', 'text': marker}
            await _turn(main, fake, _declare('simple', 'execute'),
                        call('delegate_task', {'task': 'Count stock.', 'acceptance': 'Confirmed count.', 'paths': []}),
                        _report('blocked', evidence=['Waiting for input.']), say('Waiting.'))
            author, = main.agents.values()
            child = author.controller
            def child_inputs():
                return [r['input'] for r in fake.requests if r['model'] == child.model]
            assert child_inputs() and marker not in str(child_inputs())
            fake.script(say('Stock count is pending.'))
            assert child.start_compaction() is None
            await finish_turn(child)
            assert marker not in child.saved.compaction['continuity'] and author.record.id in child.saved.compaction['continuity']
            fake.script(call('delegate_task', {'unit': 'task', 'resume': True}),
                        _report(evidence=['Four rows.']), _report(evidence=['Confirmed.']), say('Done.'))
            assert main.send_prompt('继续')
            await finish_turn(main)
            case = next(iter(main._fusion.registry.plans.values()))['cases']['task']
            assert case['next'] == 'done' and marker not in str(child_inputs())
            fake.script(say('The inventory work is complete.'))
            assert main.start_compaction() is None
            await finish_turn(main)
            assert marker in main.saved.compaction['continuity']
    asyncio.run(go())


def test_unknown_main_usage_blocks_automatic_delegation_and_further_requests(tmp_path):
    async def go():
        with FakeResponses() as fake:
            engine = make_engine(tmp_path, fake)
            main = await engine.open_new(tmp_path / "project", model="gpt-6.1-sol")
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 3, 50_000))
            event = call("delegate_task", {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Inspect."})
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
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
            model.script(say("Ready."))
            await core.call("session.send", {"id": cid, "text": "Start"})
            await finish_turn(main)
            count = len(model.requests)
            native = main.session_id
            assert not await main.update_settings(model="gpt-6-luna")
            assert (await core.call("fusion.changeMain", {"id": cid, "model": "chatgpt:gpt-6-luna"}))["ok"]
            assert len(model.requests) == count + 1 and main.session_id == native
            assert model.requests[-1]["model"] == "gpt-6.1-sol", "the old main produces the handoff first"
            assert main.model == "gpt-6-luna" and main._fusion.registry.policy.main == "chatgpt:gpt-6-luna"
            with pytest.raises(AppError):
                await core.call("fusion.changeMain", {"id": cid, "model": "chatgpt:missing"})
            assert main.model == "gpt-6-luna"
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (await core.call("session.openSaved", {"projectId": str(tmp_path / "proj"), "id": "cg:" + native}))["id"]
            main = core._by_cid[cid].controller
            await until(lambda: main.state.value == "ready")
            assert main.model == "gpt-6-luna" and main._fusion.registry.policy.main == "chatgpt:gpt-6-luna"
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
            assert main.model == "gpt-6-luna" and main._fusion.registry.policy.main == "chatgpt:gpt-6-luna"
            monkeypatch.setattr(main.manager.sessions, "save", save)
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_outside_pool_requires_explicit_session_only_authorization(tmp_path):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 5))
            task = {"scope": "src", "model": "chatgpt:gpt-6.1-sol", "role": "worker", "task": "Inspect."}
            model.script(call("delegate_task", task, call_id="d1"), say("I need authorization."))
            await core.call("session.send", {"id": cid, "text": "Inspect"})
            await finish_turn(main)
            assert not main.agents and len(model.requests) == 2
            assert (await core.call("fusion.authorizeModel", {"id": cid, "model": "chatgpt:gpt-6.1-sol"}))["ok"]
            assert core.settings.fusion_workers == [] and len(model.requests) == 2
            model.script(call("delegate_task", task, call_id="d2"), say("Expert inspected."), say("Reviewed."))
            await core.call("session.send", {"id": cid, "text": "Proceed with the authorized model"})
            await finish_turn(main)
            assert len(main.agents) == 1 and len(model.requests) == 5
        finally:
            await core.shutdown()
    asyncio.run(go())


def test_budget_extension_requires_explicit_acknowledgement_of_unknown_usage(tmp_path):
    async def go():
        core, model, events, _, _ = await ready_core(tmp_path)
        try:
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj")}))["id"]
            main = core._by_cid[cid].controller
            main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 2, 50_000))
            events = call("delegate_task", {"scope": "src", "model": "chatgpt:gpt-6-luna", "role": "worker", "task": "Inspect."})
            events[-1]["response"]["usage"] = None
            model.script(events)
            await core.call("session.send", {"id": cid, "text": "Inspect"})
            await finish_turn(main)
            from desktop.core.app_core import AppError
            with pytest.raises(AppError):
                await core.call("fusion.updateBudget", {"id": cid, "maxCalls": 3, "maxTokens": 100_000, "acceptUnknown": False})
            assert main._fusion.registry.unmetered and len(model.requests) == 1
            assert (await core.call("fusion.updateBudget", {"id": cid, "maxCalls": 3, "maxTokens": 100_000, "acceptUnknown": True}))["ok"]
            assert not main._fusion.registry.unmetered and main._fusion.registry.had_unknown
            assert len(model.requests) == 1
            native = main.session_id
            await core.call("session.close", {"id": cid})
            await until(lambda: main.state.value == "closed")
            cid = (await core.call("session.openSaved", {"projectId": str(tmp_path / "proj"), "id": "cg:" + native}))["id"]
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
                main.enable_fusion(Policy("chatgpt:gpt-6.1-sol", ("chatgpt:gpt-6-luna",), "chatgpt:gpt-6-luna", 2))
                assert not await main.update_settings(model="gpt-6-luna")
                assert main.model == "gpt-6.1-sol"
            finally:
                await engine.close_all()
    asyncio.run(go())
