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
from tests.fake_responses import call, say
from tests.fusion_backend_support import RUNNERS, api_call, configure, peers
from tests.test_app_api import says

EVIDENCE = "Matrix evidence from the worktree."
GOAL = "Confirm the worktree evidence."
PROPOSAL = {
    "tasks": [
        {"id": "matrix", "goal": GOAL, "paths": [], "acceptance": "Report the evidence exactly."}
    ]
}
LOCAL = (
    "plan",
    "api",
)  # Backends this session requests directly; Devin and Factory run their own loop.
pytestmark = pytest.mark.fusion_gates


def _task(body):
    """The task id from Main's plan_init receipt, in either wire format."""
    for item in body.get("input") or []:
        if item.get("type") == "function_call_output" and item.get("call_id") == "plan":
            return json.loads(item["output"])[1]["tasks"][0]["task_id"]
    for message in body.get("messages") or []:
        if message.get("role") == "tool" and message.get("tool_call_id") == "plan":
            return json.loads(message["content"])[1]["tasks"][0]["task_id"]
    raise AssertionError("Main has no plan receipt")


@pytest.mark.parametrize("main_runner", RUNNERS)
@pytest.mark.parametrize("worker_runner", RUNNERS)
def test_v12_work_order_across_backends(tmp_path, monkeypatch, main_runner, worker_runner):
    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan, api):
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text(EVIDENCE, encoding="utf-8")
            backends = {"plan": plan, "api": api}

            def text(runner, value):
                backends[runner].script(say(value) if runner == "plan" else says(value))

            def tool(runner, name, args, call_id):
                return (
                    call(name, args, call_id=call_id, item_id=f"fc-{call_id}")
                    if runner == "plan"
                    else api_call(args, name, call_id)
                )

            cid = (
                await core.call(
                    "session.new", {"projectId": str(project), "modelId": models["plan"]}
                )
            )["id"]
            main = core.sessions[cid].controller
            await configure(core, models, main_runner, worker_runner, worker_runner)
            assert (
                await core.call("session.choose", {"id": cid, "field": "model", "value": "fusion"})
            )["ok"]

            planner = (
                main_runner
                if main_runner in LOCAL
                else worker_runner
                if worker_runner in LOCAL
                else ""
            )
            if main_runner in LOCAL:
                backends[main_runner].script(
                    tool(
                        main_runner,
                        "declare_topic",
                        {"kind": "simple", "intent": "execute", "topic": GOAL},
                        "declare",
                    ),
                    tool(main_runner, "plan_init", {"goal": GOAL}, "plan"),
                )
            if planner:
                text(planner, json.dumps(PROPOSAL))
            if main_runner in LOCAL:
                backends[main_runner].script(
                    lambda body: tool(main_runner, "task_join", {"task_id": _task(body)}, "join"),
                    lambda body: tool(
                        main_runner,
                        "task_budget",
                        {"task_id": _task(body), "is_newrun": 1},
                        "budget",
                    ),
                    lambda body: tool(main_runner, "task_push", {"task_id": _task(body)}, "push"),
                )
            if planner and worker_runner in LOCAL:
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
            if not planner:
                assert not experts and "409" in str(main.saved.items[-3:])
                return
            with sqlite3.connect(ledger) as db:
                assert [row[0] for row in db.execute("SELECT state FROM tasks")] == ["completed"]
            (expert,) = experts
            assert expert.model in (
                models[worker_runner],
                models[worker_runner].removeprefix("chatgpt:"),
            )
            assert EVIDENCE in str(expert.saved.items)
            drafts = [
                r
                for r in (plan.requests if planner == "plan" else [b for _, _, b in api.posts])
                if "Answer with one JSON object" in json.dumps(r)
            ]
            assert len(drafts) == 1

    asyncio.run(scenario())
