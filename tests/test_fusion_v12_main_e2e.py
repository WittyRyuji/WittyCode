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
            notices = [
                i
                for i in last["input"]
                if i.get("role") == "developer" and "work-order notification" in json.dumps(i)
            ]
            assert len(notices) == 1 and '"event": "turn_ended"' in notices[0]["content"][0]["text"]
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
        finally:
            await core.shutdown()

    asyncio.run(scenario())


def test_plans_are_drafted_by_the_first_directly_callable_seat() -> None:
    """Devin and Factory run their own loop, so a guarded L1 hands drafting to L2; two guarded seats refuse."""

    from types import SimpleNamespace

    from desktop.core.fusion.job_store import DomainError
    from desktop.core.fusion.registry import Policy
    from desktop.core.fusion.work_policy import RuntimeWorkPolicy

    def planner(main: str, worker: str) -> str:
        policy = Policy(main, (worker,), "chatgpt:light", 0)
        return RuntimeWorkPolicy(SimpleNamespace(registry=SimpleNamespace(policy=policy))).planner()

    assert planner("chatgpt:main", "devin:worker") == "chatgpt:main"
    assert planner("devin:main", "chatgpt:worker") == "chatgpt:worker"
    assert planner("factory:main", "api:worker") == "api:worker"
    with pytest.raises(DomainError) as refused:
        planner("devin:main", "factory:worker")
    assert refused.value.code == 409


def test_main_does_not_wait_for_a_task_that_already_announced_its_end(monkeypatch) -> None:
    """A settling task stays live while it retains its record; an announced or silently ended one is not awaited."""

    from functools import partial
    from types import SimpleNamespace

    from desktop.core.fusion.job_store import Ticket
    from desktop.core.session import conversation
    from desktop.core.session.conversation import HarnessSession

    async def scenario() -> None:
        monkeypatch.setattr(conversation, "WORK_ORDER_POLL", 0.05)
        driver = SimpleNamespace(_live={Ticket("A" * 16, 1): object()})
        main = SimpleNamespace(_work_orders=(None, "t1", driver, None))
        main._work_order_queue = partial(HarnessSession._work_order_queue, main)
        main._work_order_ended = partial(HarnessSession._work_order_ended, main)
        wait = partial(HarnessSession._await_work_orders, main)

        waiting = asyncio.create_task(wait())
        await asyncio.sleep(0.12)
        assert not waiting.done()  # running and not announced: Main waits
        notice = {"event": "turn_ended", "plan_id": "P" * 16, "task_id": "A" * 16, "run_turn": 0}
        HarnessSession._work_order_notice(main, notice)
        assert await asyncio.wait_for(waiting, 1) == notice
        # Still live while it retains its record, but announced: the final answer must not hang.
        assert await asyncio.wait_for(wait(), 1) is None

        driver._live = {Ticket("B" * 16, 1): object()}
        silent = asyncio.create_task(wait())
        await asyncio.sleep(0.12)
        driver._live = {}  # it ended without a notice (could not settle)
        assert await asyncio.wait_for(silent, 1) is None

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
            await core.call("session.send", {"id": cid, "text": "Write the note with an expert."})
            await finish_turn(main, timeout=30)
            code, result = _receipt(model.requests[-1], "result")
            assert code == 0 and result["reason"] == "Wrote the note."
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
                assert len(result["remaining"]) == 1
                assert result["remaining"][0].startswith("Refused create_file: Refused")
        finally:
            await core.shutdown()

    asyncio.run(scenario())
