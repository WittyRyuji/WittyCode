# --------------------------------------------------------------------------
# Info      :   Compare V1.2 work-order policies against the fixed baseline with synthetic peers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   The production driver runs every task; only model responses and profiles are synthetic.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from core.fusion import profiles
from core.fusion.task_get_result import total_usage
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, http_error, say, usage
from tests.fakes import until
from tests.test_fusion_identity_runtime import LIGHT, WORKER, _fusion


async def _order(main, fake, *, paths=()):
    api = main.active_team.orders.for_turn("first")
    fake.script(
        say(
            json.dumps(
                {
                    "tasks": [
                        {
                            "id": "stock",
                            "goal": "Count stock",
                            "acceptance": "State the count",
                            "paths": list(paths),
                        }
                    ]
                }
            )
        )
    )
    code, plan = await api.plan_init("Count stock")
    assert code == 0, plan
    task = plan["tasks"][0]["task_id"]
    assert api.task_join(task) == 0
    code, budget = api.task_budget(task, 1)
    assert code == 0, budget
    return api, task, budget


async def _result(api, task, run=0):
    note = await asyncio.wait_for(api.next_notice(), 8)
    assert (note["event"], note["task_id"], note["run_turn"]) == ("turn_ended", task, run)
    code, result = api.task_get_result(task, run)
    assert code == 0, result
    assert note["status"] == result["outcome"], (
        "the notice says the outcome before the result is read"
    )
    return result


def _change_policy(main, **updates):
    runtime = main.active_team
    target = replace(runtime.registry.policy, **updates)
    runtime.settings.apply(runtime.settings.prepare(target), None)


@pytest.mark.parametrize(
    ("enabled", "preference", "selected", "tokens", "why"),
    [
        (False, 0, WORKER, 33, "fixed configured order"),
        (True, 0, LIGHT, 14, "preference 0: utility"),
        (True, 100, WORKER, 33, "preference 100: utility"),
        (True, 50, WORKER, 33, "configured-order fallback"),
    ],
)
def test_cost_quality_changes_only_the_frozen_candidate(
    tmp_path, enabled, preference, selected, tokens, why
):
    async def scenario():
        async with _fusion(tmp_path, active=("order_selection",) if enabled else ()) as (
            main,
            fake,
        ):
            _change_policy(main, workers=(WORKER, LIGHT), preference=preference)
            if preference != 50:
                folder = main.manager.profile_root / profiles.FOLDER
                folder.mkdir(parents=True, exist_ok=True)
                (folder / profiles.FILE).write_text(
                    json.dumps(
                        {
                            "models": {
                                WORKER: {"score": 80, "cost": 20},
                                LIGHT: {"score": 50, "cost": 1},
                            }
                        }
                    ),
                    encoding="utf-8",
                )
            api, task, budget = await _order(main, fake)
            assert budget == {"tokens": 0, "steps": 24, "seconds": 30}
            with api.store.transaction() as db:
                row = db.execute(
                    "SELECT seat,model,reason FROM order_seats JOIN order_choices USING(task)"
                ).fetchone()
                assert (row["seat"], row["model"]) == ("L2", selected) and why in row["reason"]

            def respond(body):
                assert body["model"] == selected.split(":", 1)[1]
                return say("Four.", used=usage(tokens - 4, 4))

            fake.script(respond)
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["outcome"] == "completed" and not result["remaining"]
            assert result["usage"]["tokens"] == tokens and result["usage"]["seconds"] > 0
            assert await api.task_push(task) == 0
            assert len(fake.requests) == 2  # one planner call, one expert generation, no replay

    asyncio.run(scenario())


def test_fallback_is_only_before_plan_freeze(tmp_path, monkeypatch):
    async def scenario():
        async with _fusion(tmp_path, active=("order_selection",)) as (main, fake):
            _change_policy(main, workers=(LIGHT,), lights=(WORKER,))
            info = main.manager.model_info
            disabled = {LIGHT.split(":", 1)[1]}
            monkeypatch.setattr(
                main.manager, "model_info", lambda m: None if m in disabled else info(m)
            )
            api, task, _ = await _order(main, fake)
            with api.store.transaction() as db:
                frozen = db.execute(
                    "SELECT seat,model,reason FROM order_seats JOIN order_choices USING(task)"
                ).fetchone()
                assert tuple(frozen)[:2] == ("L3", WORKER)
                assert frozen["reason"].startswith("L2 has no eligible candidate")
            disabled.clear()
            disabled.add(WORKER.split(":", 1)[1])
            assert (await api.task_push(task))[0] == 409
            assert not main.agents and len(fake.requests) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("review", [False, True])
def test_review_withholds_a_refused_delivery_without_retry(tmp_path, review):
    async def scenario():
        async with _fusion(tmp_path, active=("order_review",) if review else ()) as (main, fake):
            main.autonomy = "ask"
            api, task, _ = await _order(main, fake, paths=("stock.txt",))
            fake.script(
                call("create_file", {"file_path": "stock.txt", "content": "4\n"}),
                say("The file was written.", used=usage(10, 4)),
            )
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["outcome"] == ("failed" if review else "completed")
            assert not result["completed"]
            # (a completed result does not report its refused steps; a failed one says what was refused)
            assert (
                result["refused"][0].startswith("Refused create_file")
                if review
                else "refused" not in result
            )
            assert not (main.project / "stock.txt").exists()
            if review:  # The refused write left nothing delivered: the result, not the step, fails.
                assert "refused step left no confirmed write" in result["reason"]
                assert (await api.resume(1, task))[0] == 409
            assert await api.task_push(task) == 0
            assert len(fake.requests) == 3

    asyncio.run(scenario())


@pytest.mark.parametrize("variant", ["adaptive", "manual", "stale"])
def test_adaptive_resumes_one_archived_boundary_without_resetting_usage(tmp_path, variant):
    manual = variant == "manual"

    async def scenario():
        async with _fusion(tmp_path, active=("order_adaptive",)) as (main, fake):
            settings = main.manager.settings
            settings.max_steps = 4
            settings.fusion_steps_min = settings.fusion_steps_max = 1
            settings.fusion_steps_min_adaptive = False
            settings.fusion_steps_max_adaptive = not manual
            _change_policy(main, max_seconds_adaptive=True)
            api, task, initial = await _order(main, fake)
            assert initial == {"steps": 1, "seconds": 60, "tokens": 0}
            fake.script(
                call("list_dir", {"directory_path": "."}, call_id="first-step", used=usage(10, 3))
            )
            assert await api.task_push(task) == 0
            first = await _result(api, task)
            assert first["outcome"] == "paused", first
            assert first["usage"]["steps"] == 1 and first["usage"]["tokens"] == 13
            worker = main.manager.owned.find(first["checkpoint"]["session"])
            await worker.close()
            assert main.manager.owned.find(worker.session_id) is None
            assert api.task_budget(task, 0, {**first, "run_turn": 1})[0] == 409
            code, repeat = api.task_budget(task, 0, first)
            assert code == 0 and repeat["steps"] == (0 if manual else 2)
            if manual:
                # Turning the strategy off cannot clear a fixed allowance already spent.
                settings.fusion_gates["order_adaptive"] = False
                assert (await api.resume(1, task))[0] == 409
                assert len(fake.requests) == 2
            elif variant == "stale":
                store = main.manager.sessions
                archived = store.load(worker.session_id)
                archived.turns[-1].at += 1
                store.save(archived)
                assert (await api.resume(1, task))[0] == 409
                assert api.task_get_result(task, 0) == [0, first]
                assert len(fake.requests) == 2
            else:

                def continue_from_boundary(body):
                    text = json.dumps(body["input"])
                    assert "first-step" in text and "Do not repeat settled actions" in text
                    return say("Four.", used=usage(17, 4))

                fake.script(continue_from_boundary)
                assert await api.resume(1, task) == 0
                second = await _result(api, task, run=1)
                assert second["outcome"] == "completed" and second["usage"]["tokens"] == 21
                assert api.task_get_result(task, 0) == [0, first]
                with api.store.transaction() as db:
                    summed = total_usage(db, task)
                    assert summed == {
                        "tokens": 34,
                        "steps": 2,
                        "seconds": first["usage"]["seconds"] + second["usage"]["seconds"],
                    }
                    assert (
                        db.execute(
                            "SELECT COUNT(DISTINCT session) FROM delivery_bindings"
                        ).fetchone()[0]
                        == 1
                    )
                assert len(fake.requests) == 3
            ordinary = await main.manager.open_new(main.project, model="gpt-6.1-sol")
            fake.script(call("list_dir", {"directory_path": "."}, call_id="ordinary"), say("Four."))
            assert ordinary.send_prompt("Count stock")
            await finish_turn(ordinary)
            assert ordinary.last_turn_end.reason == "done" and ordinary.last_turn_end.steps == 2
            assert ordinary.execution.step_ceiling is None

    asyncio.run(scenario())


def test_deadline_cancels_only_the_owned_work_order(tmp_path):
    async def scenario():
        async with _fusion(tmp_path, active=("order_adaptive",), max_seconds=1) as (main, fake):
            api, task, budget = await _order(main, fake)
            assert budget["seconds"] == 1
            first, *rest = say("must not complete")
            fake.script([first, ("hold", "deadline"), *rest])
            try:
                assert await api.task_push(task) == 0
                await until(lambda: fake.requests and len(fake.requests) == 2)
                result = await _result(api, task)
                assert result["outcome"] == "cancelled" and "time allowance" in result["reason"]
                assert result["usage"]["seconds"] >= 1 and "checkpoint" not in result
                assert (await api.resume(1, task))[0] == 409 and len(fake.requests) == 2
            finally:
                fake.release("deadline")

    asyncio.run(scenario())


def test_an_overlapping_second_push_is_refused_and_the_task_runs_once_the_first_ends(
    tmp_path, caplog
):
    """What a live Main did: push L2 and L3 back to back while their write scopes overlap.

    The refusal used to leave a read open, so the rollback kept the ledger locked: the push got
    a storage error after the lock timeout and the L3 expert stayed "running", which refused every
    later enqueue of the task."""

    async def scenario():
        async with _fusion(tmp_path, active=("order_selection",)) as (main, fake):
            _change_policy(main, workers=(LIGHT,), lights=(WORKER,))
            api = main.active_team.orders.for_turn("first")
            # Two leased paths for L2, so the overlap is found while the read still has a row.
            l2 = {"id": "l2", "goal": "Write l2", "acceptance": "l2", "paths": ["notes", "a.txt"]}
            l3 = {"id": "l3", "goal": "Write l3", "acceptance": "l3", "paths": ["notes/l3.txt"]}
            fake.script(say(json.dumps({"tasks": [l2, l3]})))
            code, plan = await api.plan_init("Write both")
            assert code == 0, plan
            first, second = (t["task_id"] for t in plan["tasks"])
            for task in (first, second):
                assert api.task_join(task) == 0 and api.task_budget(task, 1)[0] == 0
            held = say("Done.", used=usage(10, 4))
            fake.script([held[0], ("hold", "l2"), *held[1:]])
            assert await api.task_push(first) == 0
            refused = await asyncio.wait_for(api.task_push(second), 5)
            assert refused[0] == 409
            assert refused[1] == (
                f"Write path notes/l3.txt overlaps notes of task {first}, which is still running; "
                "nothing was sent. Wait for that task's work-order notification, then task_join, "
                "task_budget and task_push this task again"
            )
            fake.release("l2")
            assert (await _result(api, first))["outcome"] == "completed"
            assert api.task_join(second) == 0 and api.task_budget(second, 1)[0] == 0
            fake.script(say("Done.", used=usage(10, 4)))
            assert await api.task_push(second) == 0
            assert (await _result(api, second))["outcome"] == "completed"
            with api.store.transaction() as db:
                phases = db.execute(
                    "SELECT phase FROM dispatch WHERE task=? ORDER BY generation", (second,)
                ).fetchall()
            assert [row[0] for row in phases] == ["void", "ended"]
            experts = [e for e in main.active_team.registry.agents.values() if e.seat == "L3"]
            assert len(experts) == 1 and experts[0].status == "done"
            assert len(fake.requests) == 3  # the planner and one generation per task

    asyncio.run(scenario())
    assert not [r for r in caplog.records if r.name.startswith("core.fusion")]


def test_an_expert_refused_before_its_provider_accepted_ends_as_a_formal_failure(tmp_path):
    """The expert's first request was refused (HTTP 400) before any stream: it used to stay
    "running", the push answered 409 and the plan was held with nothing to reconcile."""

    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            api, task, _ = await _order(main, fake)
            fake.script(http_error(400, {"error": {"message": "The request was refused"}}))
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["outcome"] == "failed" and result["remaining"]
            assert "refused" in result["reason"], result["reason"]
            (expert,) = [e for e in main.active_team.registry.agents.values() if e.seat]
            assert expert.status == "failed" and expert.finished_at
            with api.store.transaction() as db:
                assert db.execute("SELECT held FROM plans").fetchone()[0] == 0
            assert await api.task_push(task) == 0  # the same receipt, nothing is sent again
            assert len(fake.requests) == 2  # the planner and the refused request

    asyncio.run(scenario())


def test_disjoint_writers_and_a_read_only_check_run_at_the_same_time(tmp_path):
    """L2 and L3 tasks that write different files, and a check that writes nothing, lease no
    common path: all three are pushed while the first two are still running."""

    async def scenario():
        async with _fusion(tmp_path, active=("order_selection",)) as (main, fake):
            _change_policy(main, workers=(LIGHT,), lights=(WORKER,))
            api = main.active_team.orders.for_turn("first")
            specs = [
                {"id": "a", "goal": "Write a", "acceptance": "a", "paths": ["notes/a.txt"]},
                {"id": "b", "goal": "Write b", "acceptance": "b", "paths": ["notes/b.txt"]},
                {"id": "check", "goal": "Check both", "acceptance": "ok", "paths": []},
            ]
            fake.script(say(json.dumps({"tasks": specs})))
            code, plan = await api.plan_init("Write and check")
            assert code == 0, plan
            tasks = [t["task_id"] for t in plan["tasks"]]
            for task in tasks:
                assert api.task_join(task) == 0 and api.task_budget(task, 1)[0] == 0
            one, two = say("Done.", used=usage(10, 4)), say("Done.", used=usage(10, 4))
            fake.script(
                [one[0], ("hold", "a"), *one[1:]],
                [two[0], ("hold", "b"), *two[1:]],
                say("Checked.", used=usage(10, 4)),
            )
            assert [await api.task_push(task) for task in tasks] == [0, 0, 0]
            with api.store.transaction() as db:
                seats = [r[0] for r in db.execute("SELECT seat FROM order_seats ORDER BY rowid")]
            assert seats == ["L2", "L3", "L2"]
            fake.release("a")
            fake.release("b")
            ended = set()
            for _ in tasks:
                note = await asyncio.wait_for(api.next_notice(), 8)
                ended.add(note["task_id"])
                assert api.task_get_result(note["task_id"], 0)[1]["outcome"] == "completed"
            assert ended == set(tasks)

    asyncio.run(scenario())


def test_a_refused_step_is_the_steps_failure_and_the_result_is_judged_by_its_delivery(tmp_path):
    """What a live DeepSeek expert did: a shell write refused as not read-only, then the file
    written with create_file. The refusal is listed; the delivered file decides the outcome."""

    async def scenario():
        async with _fusion(tmp_path, active=("order_review",)) as (main, fake):
            api, task, _ = await _order(main, fake, paths=("stock.txt",))
            fake.script(
                call("shell", {"command": "echo 4 > stock.txt"}, call_id="sh"),
                call("create_file", {"file_path": "stock.txt", "content": "4\n"}),
                say("Wrote stock.txt.", used=usage(10, 4)),
            )
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["outcome"] == "completed", result
            assert result["completed"] == ["create_file stock.txt"] and result["remaining"] == []
            assert "refused" not in result, "a completed result does not report the refused step"
            assert (main.project / "stock.txt").read_text(encoding="utf-8") == "4\n"

    asyncio.run(scenario())


def test_main_records_its_own_plan_and_no_planner_request_is_sent(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            api = main.active_team.orders.for_turn("first")
            own = {"tasks": [{"id": "a", "goal": "Count stock", "paths": [], "acceptance": "a"}]}
            code, plan = await api.plan_init("Count stock", own)
            assert code == 0, plan
            assert [t["goal"] for t in plan["tasks"]] == ["Count stock"]
            assert fake.requests == []  # the plan is Main's: nothing was drafted

    asyncio.run(scenario())
