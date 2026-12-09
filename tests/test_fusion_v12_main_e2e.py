# --------------------------------------------------------------------------
# Info      :   Observe the V1.2 work-order protocol at the production Main boundary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Send normal desktop commands; only the remote provider is scripted.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The model must discover actual Main operations, not a separately created test protocol."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from tests.app_support import MODEL, OTHER_MODEL, ready_core
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say
from tests.fakes import until

_OPS = {"plan_init", "task_join", "task_budget", "task_push", "resume", "task_get_result"}
_RETIRED = {
    "delegate_task",
    "delegate_tasks",
    "submit_route",
    "submit_report",
    "submit_work_plan",
    "plan_join",
}


def _names(request: dict[str, Any]) -> set[str]:
    """Inspect both supported wire formats without consulting the local registry."""

    return {item["name"] for outer in request["tools"] for item in outer.get("tools", [outer])}


@pytest.mark.parametrize("fusion", [True, False], ids=["main", "ordinary"])
def test_work_order_operations_cross_the_model_wire_only_for_main(
    tmp_path: Path,
    *,
    fusion: bool,
) -> None:
    async def scenario() -> None:
        core, model, _, _, _ = await ready_core(tmp_path)
        try:
            core.settings.fusion_main = MODEL
            core.settings.fusion_workers = [OTHER_MODEL]
            core.settings.fusion_light = OTHER_MODEL
            core.settings.fusion_preference = 25
            cid = (
                await core.call(
                    "session.new",
                    {
                        "projectId": str(tmp_path / "proj"),
                        "fusion": fusion,
                    },
                )
            )["id"]
            main = core.sessions[cid].controller
            await until(lambda: main.state.value == "ready")
            declare = {"kind": "simple", "intent": "execute", "topic": "Inspect inventory"}
            if fusion:
                model.script(call("declare_topic", declare, call_id="declare"))
            model.script(
                call("delegate_task", {"unit": "obsolete"}, call_id="retired"),
                call("task_get_result", {"task_id": "X" * 16, "run_turn": 0}, call_id="fetch"),
                say("No result."),
            )
            await core.call("session.send", {"id": cid, "text": "Look up the inventory result."})
            await finish_turn(main)
            names = _names(model.requests[-1])
            rejected = next(
                i["output"]
                for i in model.requests[-1]["input"]
                if i.get("call_id") == "retired" and i["type"] == "function_call_output"
            )
            assert "no tool named 'delegate_task'" in rejected
            assert not main.agents
            assert {r["model"] for r in model.requests} == {MODEL.split(":")[1]}
            if fusion:
                assert _OPS <= names, f"Missing work-order operations: {sorted(_OPS - names)}"
                assert not names.intersection(_RETIRED)
                output = next(
                    i["output"]
                    for i in model.requests[-1]["input"]
                    if i.get("call_id") == "fetch" and i["type"] == "function_call_output"
                )
                code, reason = json.loads(output)
                assert code == 404 and reason
            else:
                assert not names.intersection(_OPS | _RETIRED)
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def _receipt(body: dict[str, Any], call_id: str) -> Any:
    """The JSON receipt Main received for one of its earlier calls."""

    return json.loads(
        next(
            i["output"]
            for i in body["input"]
            if i.get("type") == "function_call_output" and i.get("call_id") == call_id
        )
    )


def _task(body: dict[str, Any]) -> str:
    code, plan = _receipt(body, "plan")
    assert code == 0
    return plan["tasks"][0]["task_id"]


@pytest.mark.parametrize("autonomy", ["code", "ask"])
def test_main_runs_one_work_order_through_the_v12_operations(tmp_path: Path, autonomy: str) -> None:
    """Plan, queue, estimate and push from the Main loop; the turn waits for the task and reads its result.

    The expert may write the task's planned paths only when Main itself edits without asking."""

    async def scenario() -> None:
        core, model, _, _, _ = await ready_core(tmp_path)
        try:
            core.settings.fusion_main = MODEL
            core.settings.fusion_workers = [OTHER_MODEL]
            core.settings.fusion_light = OTHER_MODEL
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            await until(lambda: main.state.value == "ready")
            main.autonomy = autonomy
            (tmp_path / "proj" / "notes").mkdir(parents=True, exist_ok=True)
            proposal = {
                "tasks": [
                    {
                        "id": "count",
                        "goal": "Count the parts",
                        "paths": ["notes"],
                        "acceptance": "State the count",
                    }
                ]
            }
            model.script(
                call(
                    "declare_topic",
                    {"kind": "simple", "intent": "execute", "topic": "Count parts"},
                    call_id="declare",
                ),
                call("plan_init", {"goal": "Count the parts"}, call_id="plan"),
                say(json.dumps(proposal)),  # the plan draft request
                lambda body: call("task_join", {"task_id": _task(body)}, call_id="join"),
                lambda body: call(
                    "task_budget", {"task_id": _task(body), "is_newrun": 1}, call_id="budget"
                ),
                lambda body: call("task_push", {"task_id": _task(body)}, call_id="push"),
                say("There are 4 parts."),  # the expert's answer
                say("The task is running."),
                lambda body: call(
                    "task_get_result", {"task_id": _task(body), "run_turn": 0}, call_id="result"
                ),
                say("The expert counted 4 parts."),
            )
            await core.call("session.send", {"id": cid, "text": "Count the parts with an expert."})
            await finish_turn(main, timeout=30)
            last = model.requests[-1]
            assert _receipt(last, "join") == 0 and _receipt(last, "push") == 0
            code, estimated = _receipt(last, "budget")
            assert code == 0 and estimated["seconds"] > 0
            # The notification is a tool result, so it does not open a new message in Main's turn.
            notices = [
                i
                for i in last["input"]
                if i.get("type") == "function_call_output"
                and "work-order notification" in str(i.get("output"))
            ]
            assert len(notices) == 1 and '"event": "turn_ended"' in notices[0]["output"]
            assert not any(
                i.get("role") == "developer" and "work-order notification" in json.dumps(i)
                for i in last["input"]
            )
            code, result = _receipt(last, "result")
            assert code == 0 and result["outcome"] == "completed", result
            assert [str(getattr(t.status, "value", t.status)) for t in main.saved.turns] == ["done"]
            draft = next(r for r in model.requests if not r.get("tools"))
            assert "Count the parts" in json.dumps(draft["input"])
            expert = next(
                c for c in main.manager.controllers if c.saved.origin.get("app") == "fusion"
            )
            assert expert._tools.frozen_paths == (("notes",) if autonomy == "code" else ())
            # The expert's tool checks defer to Main's live permissions, including approvals Main grants later.
            assert expert._tools.permission_parent is main._tools
            assert expert.usage.total > 0 and main.active_team.registry.tokens == expert.usage.total
            assert (
                main.manager.sessions.load(main.session_id).fusion["tokens"] == expert.usage.total
            )
        finally:
            await core.shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("acknowledged", [True, False])
def test_stop_while_waiting_cancels_the_expert_and_accepts_the_next_message(tmp_path, acknowledged):
    async def scenario():
        core, model, _, _, _ = await ready_core(tmp_path)
        try:
            core.settings.fusion_main = MODEL
            core.settings.fusion_workers = [OTHER_MODEL]
            core.settings.fusion_light = OTHER_MODEL
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            await until(lambda: main.state.value == "ready")
            proposal = {"tasks": [{"id": "a", "goal": "Count parts", "paths": []}]}
            first, *rest = say("Two parts")
            model.script(
                call("plan_init", {"goal": "Count", "constraints": proposal}, call_id="plan"),
                lambda body: call("task_join", {"task_id": _task(body)}, call_id="join"),
                lambda body: call(
                    "task_budget", {"task_id": _task(body), "is_newrun": 1}, call_id="budget"
                ),
                lambda body: call("task_push", {"task_id": _task(body)}, call_id="push"),
                [first, ("hold", "expert"), *rest]
                if acknowledged
                else [("hold", "expert"), first, *rest],
            )
            if acknowledged:
                model.script(call("work_order_notice", {}, call_id="waiting"))
            await core.call("session.send", {"id": cid, "text": "Count the parts"})
            requests = 6 if acknowledged else 5
            await until(lambda: len(model.requests) == requests)
            api = main.active_team.orders.for_turn(main.slot.turn.id)
            task = _task(model.requests[3])
            await core.call("session.stop", {"id": cid})
            await until(lambda: main.state.value == "ready" and not api.driver.busy, timeout=5)
            assert api.task_get_result(task, 0)[1]["outcome"] == "cancelled"
            assert [view.status for view in main.active_team.agents.values()] == ["stopped"]
            assert await asyncio.wait_for(api.next_notice(), 1) is None
            model.script(say("Fresh answer."))
            await core.call("session.send", {"id": cid, "text": "New question"})
            await finish_turn(main)
            assert len(model.requests) == requests + 1 and main.saved.turns[-1].status == "done"
        finally:
            model.release("expert")
            await core.shutdown()

    asyncio.run(scenario())


def test_plans_are_drafted_by_the_first_directly_callable_seat() -> None:
    """Devin and Factory run their own loop, so a guarded L1 hands drafting to L2; two guarded seats refuse."""

    from types import SimpleNamespace

    from core.fusion.job_store import DomainError
    from core.fusion.policy import Policy
    from core.fusion.work_policy import RuntimeWorkPolicy

    def planner(main: str, worker: str) -> str:
        policy = Policy(main, (worker,), "chatgpt:light", 0)
        return RuntimeWorkPolicy(lambda: policy, None).planner()

    assert planner("chatgpt:main", "devin:worker") == "chatgpt:main"
    assert planner("devin:main", "chatgpt:worker") == "chatgpt:worker"
    assert planner("factory:main", "api:worker") == "api:worker"
    with pytest.raises(DomainError) as refused:
        planner("devin:main", "factory:worker")
    assert refused.value.code == 409


def test_only_the_owning_turn_waits_for_an_unannounced_attempt(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from core.fusion.job_store import JobStore
    from core.fusion.main_turn import MainTurnProtocol

    async def scenario() -> None:
        active = {}
        driver = SimpleNamespace(
            pending_results=lambda tasks: {
                active[t] for t in tasks if t in active and not active[t].done()
            }
        )
        store = JobStore(tmp_path / "orders.sqlite")
        first, later = [
            MainTurnProtocol(store, driver, "main", turn) for turn in ("first", "later")
        ]
        task = "A" * 16
        for number in range(2):
            result = active[(task, number)] = asyncio.get_running_loop().create_future()
            first._notice("turn_started", "plan", task, number)
            assert await later.next_notice() is None
            waiting = asyncio.create_task(first.next_notice())
            await asyncio.sleep(0)
            assert not waiting.done()
            first._notice("turn_ended", "plan", task, number)
            result.set_result(None)
            notice = await asyncio.wait_for(waiting, 1)
            assert (notice["task_id"], notice["run_turn"]) == (task, number)
            assert await first.next_notice() is None
        # A lost settlement cannot manufacture a receipt or keep Main waiting indefinitely.
        active[(task, 3)] = asyncio.get_running_loop().create_future()
        first._notice("turn_started", "plan", task, 2)
        assert await first.next_notice() is None and await later.next_notice() is None

    asyncio.run(scenario())


@pytest.mark.parametrize("autonomy", ["code", "ask"])
def test_the_formal_result_carries_the_expert_answer_writes_and_refusals(
    tmp_path: Path, autonomy: str
) -> None:
    """Main judges a delivery from evidence: a write that went through, or the action that was refused."""

    def respond(body: dict[str, Any]):
        """One turn for whoever asks: the expert writes then answers; Main waits, reads, answers."""
        text = json.dumps(body["input"])
        outputs = [i for i in body["input"] if i.get("type") == "function_call_output"]
        if "Work order task." in text:
            if not outputs:
                return call(
                    "create_file", {"file_path": "notes/a.txt", "content": "x"}, call_id="w"
                )
            return say("Wrote the note.")
        if "work-order notification" not in text:
            return say("The task is running.")
        if not any(i.get("call_id") == "result" for i in outputs):
            return call(
                "task_get_result", {"task_id": _task(body), "run_turn": 0}, call_id="result"
            )
        return say("Checked the result.")

    async def scenario() -> None:
        core, model, _, _, _ = await ready_core(tmp_path)
        try:
            core.settings.fusion_main = MODEL
            core.settings.fusion_workers = [OTHER_MODEL]
            core.settings.fusion_light = OTHER_MODEL
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}
                )
            )["id"]
            main = core.sessions[cid].controller
            await until(lambda: main.state.value == "ready")
            main.autonomy = autonomy
            (tmp_path / "proj" / "notes").mkdir(parents=True, exist_ok=True)
            proposal = {"tasks": [{"id": "n", "goal": "Write the note", "paths": ["notes"]}]}
            model.script(
                call("plan_init", {"goal": "Write the note"}, call_id="plan"),
                say(json.dumps(proposal)),
                lambda body: call("task_join", {"task_id": _task(body)}, call_id="join"),
                lambda body: call(
                    "task_budget", {"task_id": _task(body), "is_newrun": 1}, call_id="budget"
                ),
                lambda body: call("task_push", {"task_id": _task(body)}, call_id="push"),
                *[respond] * 6,
            )
            from evals.live.evidence import ExpertStarts, delivery_verified

            starts = ExpertStarts()
            main.manager.add_listener(starts.observe)
            await core.call("session.send", {"id": cid, "text": "Write the note with an expert."})
            await finish_turn(main, timeout=30)
            code, result = _receipt(model.requests[-1], "result")
            assert code == 0 and result["reason"] == "Wrote the note."
            experts = [c for c in main.manager.controllers if c.saved.origin.get("app") == "fusion"]
            ledger = (
                main.manager.sessions.outputs(main.session_id).root.parent / "work_orders.sqlite"
            )
            assert delivery_verified(main, experts, starts, ledger, "notes/a.txt") is (
                autonomy == "code"
            )
            if autonomy == "code":
                assert result["completed"] == ["create_file notes/a.txt"]
                assert (
                    result["remaining"] == [] and (tmp_path / "proj" / "notes" / "a.txt").is_file()
                )
            else:
                assert (
                    result["completed"] == []
                    and not (tmp_path / "proj" / "notes" / "a.txt").exists()
                )
                # (a completed result does not report its refused steps; a failed or paused one does)
                assert result["outcome"] != "completed" or "refused" not in result
                if result["outcome"] != "completed":
                    assert result["refused"][0].startswith("Refused create_file: Refused")
        finally:
            await core.shutdown()

    asyncio.run(scenario())
