"""All three Fusion positions accept every registered backend, through real transports to local test doubles."""
from __future__ import annotations

import asyncio
from collections import Counter
import json

import pytest

from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say
from tests.fusion_backend_support import PROFILES, RUNNERS, api_call, configure, factory_turns, peers
from tests.test_app_api import says


MATRIX_GOAL = "Matrix resolver goal: confirm the worktree evidence."
pytestmark = pytest.mark.fusion_gates


def _unit_facts():
    return {"units": [{"id": "matrix", "task": "Confirm the worktree evidence without changing files.",
                       "basis": "The project fixture contains evidence.txt with known contents.",
                       "acceptance": "The evidence text is reported exactly.", "paths": [],
                       "J": 4, "I": 4, "C": 4, "review_required": True}]}


def _activity(tmp_path, plan, api):
    devin_lines = sum(len(path.read_text(encoding="utf-8").splitlines())
                      for path in (tmp_path / "guarded").rglob("received.jsonl"))
    return len(plan.requests), len(api.posts), len(factory_turns(tmp_path)), devin_lines


def _assert_unit_binding(key, frozen, models, worker_runner, light_runner, review_runner):
    assert len(key) == 64 and not frozen["activated"]
    unit = frozen["spec"]["units"]["matrix"]
    assert frozen["spec"]["goal"] == "", "a preview outside a turn must not inherit the session goal"
    assert unit["facts"] == {"N": 50, "J": 4, "I": 4, "C": 4,
                             "review_required": True, "risk": False, "force_lead": False}
    assert unit["derived"]["worker_seat"] == "L2"
    worker, runner, review = (unit["roster"][stage] for stage in ("worker", "runner", "review"))
    assert (worker["seat"], worker["identity"], worker["expert"], worker["role"]) == ("L2", "Coder", "Coder", "worker")
    assert (runner["seat"], runner["identity"], runner["expert"], runner["role"]) == ("L3", "Runner", "Runner", "light")
    assert (review["identity"], review["expert"], review["role"]) == ("QualitySampler", "QualitySampler", "worker")
    assert review["seat"] == ("L3" if review_runner == light_runner else "L1")
    assert worker["model"] == models[worker_runner] and worker["actual_model"] == PROFILES[worker_runner][0]
    assert runner["model"] == models[light_runner] and runner["actual_model"] == PROFILES[light_runner][0]
    assert review["model"] == models[review_runner] and review["actual_model"] == PROFILES[review_runner][0]
    assert review["actual_model"].casefold() != worker["actual_model"].casefold()
    assert unit["author"]["actual_model"] == worker["actual_model"]


@pytest.mark.parametrize("main_runner", RUNNERS)
@pytest.mark.parametrize("worker_runner", RUNNERS)
@pytest.mark.parametrize("light_runner", RUNNERS)
def test_fusion_provider_matrix(tmp_path, monkeypatch, main_runner, worker_runner, light_runner):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            main_id, worker_id, light_id = (models[runner] for runner in (main_runner, worker_runner, light_runner))
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text("Matrix evidence from the worktree.", encoding="utf-8")
            source = "api" if main_runner == "plan" else "plan"
            source_reply = (lambda text: api.script(says(text))) if source == "api" else (lambda text: plan.script(say(text)))
            cid = (await core.call("session.new", {"projectId": str(project), "modelId": models[source],
                                                   "settings": {"reasoning": PROFILES[source][1]}}))["id"]
            main = core._by_cid[cid].controller
            source_reply("Original result from the source.")
            assert (await core.call("session.send", {"id": cid, "text": "Record a source turn"}))["ok"]
            await finish_turn(main)
            await configure(core, models, main_runner, worker_runner, light_runner)
            assert (await core.call("session.choose", {"id": cid, "field": "model", "value": "fusion"}))["ok"]

            arguments = {"task": "[fusion-matrix-evidence] Confirm the worktree evidence.", "paths": [],
                         "acceptance": "Report the file's evidence exactly."}
            source_reply("Source summary for the Fusion handoff.")
            run_count = Counter((worker_runner, light_runner))

            def script_tool(runner, name, args, call_id):
                if runner == "plan":
                    plan.script(call(name, args, call_id=call_id, item_id=f"fc-{call_id}"))
                elif runner == "api":
                    api.script(api_call(args, name, call_id))

            script_tool(main_runner, "declare_topic", {"kind": "simple", "intent": "execute", "topic": "Check matrix evidence."}, "declare")
            script_tool(main_runner, "delegate_task", arguments, "unit")
            evidence = "Matrix evidence from the worktree."
            for stage, backend in (("worker", worker_runner), ("runner", light_runner)):
                script_tool(backend, "read_file", {"file_path": "evidence.txt"}, f"read-{stage}")
                script_tool(backend, "submit_report", {"status": "done", "summary": "Matrix evidence checked.",
                                                       "evidence": [evidence]}, f"report-{stage}")
            if main_runner == "plan":
                plan.script(say("Reviewed both expert reports."))
            if main_runner == "api":
                api.script(says("Reviewed both expert reports."))

            prompt = "Review both expert reports"
            if main_runner in ("devin", "factory"):
                prompt = "[fusion-frozen-matrix] " + json.dumps(arguments)
            assert (await core.call("session.send", {"id": cid, "text": prompt}))["ok"]
            await finish_turn(main, timeout=35)
            assert len(main.transcript.turns) == 2 and [t.status for t in main.saved.turns] == ["done", "done"], [t.error for t in main.saved.turns]
            rt = main._fusion
            assert rt.registry.policy.main == main_id and main.saved.compaction["summary"].startswith("Source summary")
            assert len(rt.registry.plans) == 1, [item.get("output") for item in main.saved.items if item.get("type") == "function_call_output"]
            key, = rt.registry.plans
            assert rt.registry.plans[key]["spec"]["goal"] == prompt
            case = rt.registry.plans[key]["cases"]["task"]
            assert case["next"] == "done", main.saved.items[-5:]
            assert {view.record.role: view.record.model for view in main.agents.values()} == {"worker": worker_id, "light": light_id}
            assert set(case["receipts"]) == {"worker", "runner"}
            for expert in main.agents.values():
                controller = expert.controller
                assert expert.record.status == "done" and [t.status for t in controller.saved.turns] == ["done"]
                assert evidence in str(controller.saved.items)
                receipt = case["receipts"][expert.record.stage]
                assert receipt["expert"] == expert.record.id and receipt["evidence"] == [evidence]
                assert evidence in main._outputs.read(receipt["detail"])
            assert [r["model"] for r in plan.requests] == [PROFILES["plan"][0]] * (2 * (source == "plan") + 2 * run_count["plan"] + 3 * (main_runner == "plan"))
            assert [body["model"] for _, _, body in api.posts] == [PROFILES["api"][0]] * (2 * (source == "api") + 2 * run_count["api"] + 3 * (main_runner == "api"))
            assert all(r["reasoning"]["effort"] == PROFILES["plan"][1] for r in plan.requests)
            assert all(body["reasoning_effort"] == PROFILES["api"][1] for _, _, body in api.posts)
            turns = factory_turns(tmp_path)
            assert Counter(t["action"] for t in turns) == Counter({"delegate": int(main_runner == "factory"), "expert": run_count["factory"]})
            for t in turns:
                assert (t["model"], t["effort"]) == PROFILES["factory"]
                if t["action"] == "delegate":
                    assert "Source summary" in t["prompt"]
            logs = [tuple(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
                    for path in (tmp_path / "guarded").rglob("received.jsonl")]
            assert len(logs) == run_count["devin"] + (main_runner == "devin")
            for requests in logs:
                assert [r["params"]["value"] for r in requests if r.get("method") == "session/set_config_option"
                        and r["params"].get("configId") == "model"] == [PROFILES["devin"][0]]
                assert [r["params"]["value"] for r in requests if r.get("method") == "session/set_config_option"
                        and r["params"].get("configId") == "thought_level"] == [PROFILES["devin"][1]]
                assert sum(r.get("method") == "session/prompt" for r in requests) == 1

            before = _activity(tmp_path, plan, api)
            main.saved.goal = {"text": MATRIX_GOAL}
            reviewable = worker_runner != main_runner or worker_runner != light_runner
            if reviewable:
                preview_key, frozen = rt._resolve_units(_unit_facts())
                expected_review = light_runner if light_runner != worker_runner else main_runner
                _assert_unit_binding(preview_key, frozen, models, worker_runner, light_runner, expected_review)
            else:
                with pytest.raises(ValueError, match="no independent L1, L2 or L3 model"):
                    rt._resolve_units(_unit_facts())
            assert set(rt.registry.plans) == {key}, 'a dry resolver preview must not activate another plan'
            assert _activity(tmp_path, plan, api) == before
    asyncio.run(scenario())
