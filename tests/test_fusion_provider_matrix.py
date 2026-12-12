# --------------------------------------------------------------------------
# Info      :   Every registered backend can be the Fusion Main or the expert of a V1.2 work…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Every registered backend can be the Fusion Main or the expert of a V1.2 work order, through real transports to local test doubles."""

from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from tests.chatgpt_support import finish_turn
from tests.fake_responses import FakeResponses, call, say
from tests.fusion_backend_support import RUNNERS, api_call, configure, peers
from tests.fusion_verified_support import detail_question, evidence_responses, read_constraints
from tests.test_app_api import says

EVIDENCE = "Matrix evidence from the worktree."
GOAL = "Confirm the worktree evidence."


def test_verified_matrix_fixture_describes_read_only_evidence(tmp_path):
    from core.fusion.plan.complexity import calculate
    from core.fusion.plan.graph import derive
    from tests.fusion_verified_support import detail_question, evidence_responses, read_constraints

    question = detail_question("L3")["questions"][0]
    read, receipt = evidence_responses(EVIDENCE)
    constraints = read_constraints(GOAL)
    assert question["deps"] == [] and question["level"] == "L3"
    assert read == {"read": "evidence.txt"}
    assert receipt == {
        "facts": [{"path": "evidence.txt", "line": 1, "fact": EVIDENCE}],
        "unknown": [],
    }
    (tmp_path / "evidence.txt").write_text(EVIDENCE, encoding="utf-8")
    tasks, edges = derive(constraints["tasks"], tmp_path)
    assert not edges and not tasks[0]["paths"] and not tasks[0]["outputs"]
    assert calculate(constraints["complexity_detail"], tasks, 0, tmp_path)["read_only"]


LOCAL = ("plan", "api", "grok")
pytestmark = pytest.mark.fusion_gates(
    "drive",
    "brief",
    "report",
    "route",
    "acceptance",
    "inject",
    "map",
    "observer",
    "v3",
    "unit_plan",
)


def _task(body):
    """The task id from Main's plan_init receipt, in either wire format."""
    for item in body.get("input") or []:
        if item.get("type") == "function_call_output" and item.get("call_id") == "plan":
            return json.loads(item["output"])[1]["tasks"][0]["task_id"]
    for message in body.get("messages") or []:
        if message.get("role") == "tool" and message.get("tool_call_id") == "plan":
            return json.loads(message["content"])[1]["tasks"][0]["task_id"]
    raise AssertionError("Main has no plan receipt")


@pytest.fixture
def grok_peer(tmp_path, monkeypatch, main_runner, worker_runner):
    if "grok" not in (main_runner, worker_runner):
        yield None, None
        return

    import urllib.request

    from core.provider.grok import account as grok
    from core.provider.grok.transport import GrokTransport
    from core.provider.common.http import HttpClient
    from tests.test_grok_subscription import ACCESS, FakeGrok

    with FakeResponses(token=ACCESS) as wire:
        monkeypatch.setattr(grok, "SUBSCRIPTION_URL", wire.base_url)
        http = FakeGrok()
        local = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))
        http.stream_lines = local.stream_lines
        subscription = grok.GrokAccount(
            tmp_path / "subscription.bin", open_browser=lambda _: None, http=http
        )
        yield wire, GrokTransport(subscription)


@pytest.mark.parametrize("main_runner", (*RUNNERS, "grok"))
@pytest.mark.parametrize("worker_runner", (*RUNNERS, "grok"))
def test_v12_work_order_across_backends(
    tmp_path, monkeypatch, main_runner, worker_runner, grok_peer
):
    async def scenario():
        wire, subscription = grok_peer
        if subscription is not None:
            from tests.test_grok_subscription import sign_in

            await sign_in(subscription.account)
        async with peers(tmp_path, monkeypatch, subscription=subscription) as (
            core,
            models,
            plan,
            api,
        ):
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text(EVIDENCE, encoding="utf-8")
            backends = {"plan": plan, "api": api, "grok": wire}
            if subscription is not None:
                (info,) = await subscription.directory.list_models()
                models["grok"] = info.id
                assert core.catalog.find(info.id)["fusionBackend"] == "api"

            def text(runner, value):
                backends[runner].script(says(value) if runner == "api" else say(value))

            def tool(runner, name, args, call_id):
                return (
                    call(name, args, call_id=call_id, item_id=f"fc-{call_id}")
                    if runner != "api"
                    else api_call(args, name, call_id)
                )

            cid = (
                await core.call(
                    "session.new", {"projectId": str(project), "modelId": models["plan"]}
                )
            )["id"]
            main = core.sessions[cid].controller
            evidence_runner = worker_runner if worker_runner in LOCAL else main_runner
            await configure(core, models, main_runner, worker_runner, evidence_runner)
            assert (
                await core.call("session.choose", {"id": cid, "field": "model", "value": "fusion"})
            )["ok"]

            has_evidence_seat = evidence_runner in LOCAL
            if main_runner in LOCAL:
                backends[main_runner].script(
                    tool(
                        main_runner,
                        "declare_topic",
                        {"kind": "simple", "intent": "execute", "topic": GOAL},
                        "declare",
                    ),
                    tool(main_runner, "get_detail", detail_question(), "detail"),
                )
            if has_evidence_seat:
                for response in evidence_responses(EVIDENCE):
                    text(evidence_runner, json.dumps(response))
            if main_runner in LOCAL:
                backends[main_runner].script(
                    tool(main_runner, "plan_init", {"goal": GOAL, "preview": True}, "preview"),
                    tool(
                        main_runner,
                        "plan_init",
                        {"goal": GOAL, "constraints": read_constraints(GOAL)},
                        "plan",
                    ),
                    lambda body: tool(main_runner, "task_join", {"task_id": _task(body)}, "join"),
                    lambda body: tool(
                        main_runner,
                        "task_budget",
                        {"task_id": _task(body), "is_newrun": 1},
                        "budget",
                    ),
                    lambda body: tool(main_runner, "task_push", {"task_id": _task(body)}, "push"),
                )
            if worker_runner in LOCAL:
                text(worker_runner, EVIDENCE)
            if main_runner in LOCAL:
                text(main_runner, "Pushed.")
                backends[main_runner].script(
                    lambda body: tool(
                        main_runner,
                        "task_get_result",
                        {"task_id": _task(body), "run_turn": 0},
                        "result",
                    )
                )
                text(main_runner, "Reviewed the expert result.")

            prompt = GOAL if main_runner in LOCAL else "[fusion-v12-matrix] " + GOAL
            assert (await core.call("session.send", {"id": cid, "text": prompt}))["ok"]
            await finish_turn(main, timeout=35)
            assert [t.status for t in main.saved.turns] == ["done"], [
                t.error for t in main.saved.turns
            ]
            experts = [c for c in main.manager.controllers if c.saved.origin.get("app") == "fusion"]
            ledger = (
                main.manager.sessions.outputs(main.session_id).root.parent / "work_orders.sqlite"
            )
            with sqlite3.connect(ledger) as db:
                assert [row[0] for row in db.execute("SELECT state FROM tasks")] == ["completed"]
            (expert,) = experts
            assert expert.model in (
                models[worker_runner],
                models[worker_runner].removeprefix("chatgpt:"),
            )
            assert EVIDENCE in str(expert.saved.items)
            requests = [*plan.requests, *(b for _, _, b in api.posts)]
            if wire is not None:
                assert wire.requests
                if "api" not in (main_runner, worker_runner):
                    assert not api.posts
                requests.extend(wire.requests)
            assert not any("Answer with one JSON object" in json.dumps(r) for r in requests)
            assert sum('"name": "detail_query"' in json.dumps(r) for r in requests) == (
                2 if has_evidence_seat else 0
            )

    asyncio.run(scenario())


def test_one_v12_plan_runs_both_members_of_both_expert_pools(tmp_path, monkeypatch):
    from core.fusion.team.registry import FusionRegistry
    from evals.live.evidence import ExpertStarts

    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text(EVIDENCE, encoding="utf-8")
            await configure(core, models, "devin", "api", "plan")
            for key, value in {
                "fusionWorkers": [models["api"], models["factory"]],
                "fusionLights": [models["plan"], models["api"]],
                "fusionReasoning": {
                    f"main:{models['devin']}": "medium",
                    f"worker:{models['api']}": "low",
                    f"worker:{models['factory']}": "low",
                    f"light:{models['plan']}": "low",
                    f"light:{models['api']}": "medium",
                },
            }.items():
                await core.call("settings.set", {"key": key, "value": value})
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            starts = ExpertStarts()
            main.manager.add_listener(starts.observe)
            # Duplicate human labels are not an execution identity. The planner cannot pick a seat.
            proposal = read_constraints(GOAL)
            proposal["tasks"] = [{**proposal["tasks"][0], "id": name} for name in "abcd"]
            api.script(says("API first."), says("API last."))
            plan.script(
                *(say(json.dumps(r)) for r in evidence_responses(EVIDENCE)), say("Plan expert.")
            )
            prompt = "[fusion-v12-batch] " + GOAL + "\nMatrix constraints: " + json.dumps(proposal)
            assert (await core.call("session.send", {"id": cid, "text": prompt}))["ok"]
            await finish_turn(main, timeout=50)
            assert [turn.status for turn in main.saved.turns] == ["done"], [
                (i.get("call_id"), str(i.get("output", ""))[:130], str(i.get("output", ""))[-190:])
                for i in main.saved.items
                if i.get("type") == "function_call_output"
            ]
            registry = main.active_team.registry
            assert registry.policy.main == models["devin"]
            restored = FusionRegistry.from_json(project, registry.to_json())
            expected = [("L2", "api"), ("L3", "plan"), ("L2", "factory"), ("L3", "api")]
            path = main.manager.sessions.outputs(main.session_id).root.parent / "work_orders.sqlite"
            with sqlite3.connect(path) as db:
                rows = db.execute(
                    "SELECT t.id,s.seat,s.model,t.professor,t.session,d.run_turn,d.phase,r.facts "
                    "FROM tasks t JOIN order_seats s ON s.task=t.id JOIN dispatch d ON d.task=t.id "
                    "JOIN results r ON r.task=t.id AND r.run_turn=d.run_turn ORDER BY t.name"
                ).fetchall()
                assert db.execute("SELECT count(*) FROM dispatch").fetchone() == (4,)
            assert [(row[1], row[2]) for row in rows] == [
                (seat, models[key]) for seat, key in expected
            ]
            assert sorted(starts.submitted.values()) == sorted(row[4] for row in rows)
            for task, seat, model, professor, sid, run, phase, raw in rows:
                expert = restored.agents[professor]
                assert (expert.workstream, expert.seat, expert.model, expert.label) == (
                    task,
                    seat,
                    model,
                    GOAL,
                )
                child = main.manager.owned.find(sid)
                assert (
                    child.model == model.removeprefix("chatgpt:")
                    and child.saved.origin["expert"] == professor
                )
                assert [turn.status for turn in child.saved.turns] == ["done"]
                assert (run, phase, json.loads(raw)["outcome"]) == (0, "ended", "completed")

    asyncio.run(scenario())
