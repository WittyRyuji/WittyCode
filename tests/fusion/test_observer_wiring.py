# --------------------------------------------------------------------------
# Info      :   Expert loop stops, retained findings and explicit changes of approach.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Use local scripted responders and the real work-order protocol.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Observe committed expert tool calls on both sides of the transport boundary."""

import asyncio
import json

import pytest

from core.fusion.budget.watch import ExpertWatch, Watch
from core.fusion.team.expert import Expert
from core.fusion.tool.work_order import dispatch
from core.harness.command_call import Call, Outcome
from tests.fake_responses import call, calls, say, usage
from tests.fusion_backend_support import configure, factory_turns, peers
from tests.test_fusion_identity_runtime import LIGHT, WORKER, _fusion, _gates
from tests.test_fusion_order_strategies import _order, _result


def _reads():
    return [call("list_dir", {"directory_path": "."}, call_id=f"list-{i}") for i in range(3)]


async def _finding(main, api, task, kind):
    result = await _result(api, task)
    assert result["outcome"] == "paused", result
    assert result["reason"] == f"fusion.observer.{kind}"
    session = result["checkpoint"]["session"]
    saved = main.manager.sessions.load(session)
    assert saved.turns[-1].status == "interrupted"
    assert saved.turns[-1].note.startswith("Observer: " + result["reason"])
    pointer = result["watch_report"]
    evidence = await main.active_team.drive_io.read(pointer)
    assert not evidence.is_error and result["reason"] in evidence.output
    with api.store.transaction() as db:
        assert tuple(db.execute("SELECT task,run_turn,kind,ref FROM watch_reports").fetchone()) == (
            task,
            0,
            kind,
            pointer,
        )
        raw = json.loads(db.execute("SELECT facts FROM results").fetchone()[0])
        assert "watch_report" not in raw and raw["reason"] == result["reason"]
        assert db.execute("SELECT COUNT(*) FROM dispatch").fetchone()[0] == 1
    assert await api.next_notice() is None
    assert api.task_get_result(task, 0) == [0, result]
    return session


async def _continue(api, task, session):
    assert api.task_budget(task, 0, api.task_get_result(task, 0)[1])[0] == 0
    assert (
        await dispatch(
            api, "resume", {"typeid": 1, "id": task, "approach": "Use the retained count instead"}
        )
        == 0
    )
    assert (await _result(api, task, run=1))["outcome"] == "completed"
    with api.store.transaction() as db:
        bindings = [
            tuple(row) for row in db.execute("SELECT professor,session FROM delivery_bindings")
        ]
        assert len(bindings) == 2 and bindings[0] == bindings[1] and bindings[0][1] == session


def test_repeat_stops_host_loop_and_continues_the_archived_expert(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("observer", "drive")) as (main, fake):
            api, task, _ = await _order(main, fake)
            fake.script(*_reads())
            assert await api.task_push(task) == 0
            session = await _finding(main, api, task, "repeat")
            assert len(fake.requests) == 4
            await main.manager.owned.find(session).close()
            assert (await api.resume(1, task))[0] == 400
            assert api.task_join(task)[0] == 409
            assert len(fake.requests) == 4
            fake.script(say("Four."))
            await _continue(api, task, session)
            assert "Use the retained count instead" in json.dumps(fake.requests[-1]["input"])
            assert len(fake.requests) == 5

    asyncio.run(run())


def test_same_step_repeat_preserves_receipts_and_skips_the_following_write(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("observer",)) as (main, fake):
            api, task, _ = await _order(main, fake, paths=("extra.txt",))
            batch = [
                ("list_dir", '{"directory_path":"."}', f"list{i}", f"item{i}") for i in range(3)
            ]
            batch.append(
                ("create_file", '{"file_path":"extra.txt","content":"not run"}', "write", "next")
            )
            fake.script(calls(batch))
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["reason"] == "fusion.observer.repeat" and result["usage"]["steps"] == 1
            assert "watch_report" not in result
            saved = main.manager.sessions.load(result["checkpoint"]["session"])
            assert [saved.tools[f"list{i}"]["status"] for i in range(3)] == ["done"] * 3
            assert saved.tools["write"]["status"] == "cancelled"
            assert not (main.project / "extra.txt").exists() and len(fake.requests) == 2

    asyncio.run(run())


def test_disabled_observer_never_allocates_a_watch(tmp_path, monkeypatch):
    async def run():
        async with _fusion(tmp_path, active=()) as (main, fake):
            main.manager.settings.fusion_observer_judgement = True
            monkeypatch.setattr(Watch, "__init__", lambda self: pytest.fail("disabled Watch"))
            api, task, _ = await _order(main, fake)
            fake.script(*_reads(), say("Four."))
            assert await api.task_push(task) == 0
            assert (await _result(api, task))["outcome"] == "completed"
            assert len(fake.requests) == 5

    asyncio.run(run())


@pytest.mark.parametrize("enabled", [False, True])
def test_four_failed_calls_judged_only_by_two_independent_observers(tmp_path, enabled):
    async def run():
        async with _fusion(tmp_path, active=("observer", "drive")) as (main, fake):
            assert main.manager.settings.fusion_observer_judgement is False
            main.manager.settings.fusion_observer_judgement = enabled
            api, task, _ = await _order(main, fake)
            failures = [
                call("read_file", {"file_path": "missing.txt", "offset": i}, call_id=f"read-{i}")
                for i in range(1, 5)
            ]
            verdict = '{"stuck":true,"confidence":0.92}'
            before = main.usage.total
            replies = [say(verdict, used=usage(90, 10)), say(verdict, used=usage(85, 5))]
            fake.script(*failures, *(replies if enabled else [say("Found a different way.")]))
            assert await api.task_push(task) == 0
            if enabled:
                await _finding(main, api, task, "stuck")
                assert main.usage.total - before == 190
                replies = fake.requests[5:]
                assert len(replies) == 2
                assert {body["model"] for body in replies} == {
                    m.split(":")[1] for m in (WORKER, LIGHT)
                }
                profile = await main.active_team.experts.current_profile("Observer")
                for body in replies:
                    assert profile.instructions in body["instructions"]
                    assert not body.get("tools")
                    assert "Count stock" in json.dumps(body["input"])
            else:
                assert (await _result(api, task))["outcome"] == "completed"
                assert len(fake.requests) == 6

    asyncio.run(run())


def test_observer_profile_failure_skips_judgement_without_logging_archive_text(
    tmp_path, monkeypatch, caplog
):
    from core.fusion.errors import WittyFusionError

    async def run():
        async with _fusion(tmp_path, active=("observer",)) as (main, fake):
            main.manager.settings.fusion_observer_judgement = True
            team = main.active_team
            watch = ExpertWatch(team, Expert("worker1", "stock", WORKER, "worker"))
            for i in range(4):
                watch.completed(
                    Call(str(i), str(i), "read_file", "{}", {"offset": i}),
                    Outcome("missing", True),
                    "read",
                )

            def unavailable():
                raise OSError("private archive content")

            monkeypatch.setattr(main.manager.professors, "open", unavailable)
            with pytest.raises(WittyFusionError) as caught:
                await team.experts.current_profile("Observer")
            assert caught.value.reason == "fusion.identity.load"
            assert "private archive content" not in str(caught.value.to_payload())
            await watch.assess()
            assert not fake.requests and not watch.watch.report
            assert (
                "fusion.identity.load" in caplog.text
                and "private archive content" not in caplog.text
            )

    asyncio.run(run())


def test_model_aliases_do_not_supply_two_votes_and_new_progress_voids_a_late_vote(
    tmp_path, monkeypatch
):
    async def run():
        async with _fusion(tmp_path, active=("observer",)) as (main, fake):
            main.manager.settings.fusion_observer_judgement = True
            team = main.active_team
            watch = ExpertWatch(team, Expert("worker1", "stock", WORKER, "worker"))

            def failure(i):
                watch.completed(
                    Call(str(i), str(i), "read_file", "{}", {"offset": i}),
                    Outcome("missing", True),
                    "read",
                )

            with monkeypatch.context() as alias:
                alias.setattr(
                    team.orders, "offer", lambda page, role: {"actual_model": "one-model"}
                )
                for i in range(4):
                    failure(i)
                await watch.assess()
                assert not fake.requests and not watch.watch.report
            votes = []

            async def answer(model, *args):
                votes.append(model)
                if len(votes) == 2:
                    watch.completed(
                        Call("next", "next", "edit_file", "{}"),
                        Outcome("ok", write_receipt=("a", "before", "after")),
                        "edit",
                    )
                return '{"stuck":true,"confidence":1}'

            monkeypatch.setattr(watch, "_ask", answer)
            failure(4)
            await watch.assess()
            assert len(set(votes)) == 2 and not watch.watch.report and not watch.pending

    asyncio.run(run())


def test_finding_survives_drive_failure_without_a_fake_pointer_or_invalid_resume(
    tmp_path, monkeypatch
):
    async def run():
        async with _fusion(tmp_path, active=("observer", "drive")) as (main, fake):
            api, task, _ = await _order(main, fake)

            def unavailable(*args):
                raise OSError("Drive unavailable")

            monkeypatch.setattr(main.active_team.drive_io, "put", unavailable)
            fake.script(*_reads())
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["reason"] == "fusion.observer.repeat" and "watch_report" not in result
            assert api.driver.checkpoint_valid(result)
            from core.fusion.task import order_checkpoint

            child = main.manager.owned.find(result["checkpoint"]["session"])
            expert = main.active_team.registry.agents[child.saved.origin["expert"]]
            with monkeypatch.context() as fault:
                fault.setattr(child.checkpoints, "failed", True)
                assert order_checkpoint.capture(main, expert, child) is None
            saved = main.manager.sessions.load(child.session_id)
            saved.turns[-1].note = ""
            assert not order_checkpoint.matches(main, expert, saved, result["checkpoint"])
            assert len(fake.requests) == 4

    asyncio.run(run())


def test_frozen_expert_finding_uses_existing_u08_handoff(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("observer", "drive")) as (main, fake):
            team = main.active_team
            expert = Expert(
                "worker1",
                "stock",
                WORKER,
                "worker",
                workstream="stock",
                plan="p",
                stage="worker",
                revision=1,
            )
            case = {
                "revision": 1,
                "paused": "",
                "next": "worker",
                "spent": {},
                "attempts": {},
                "repairs": 0,
                "receipts": {},
            }
            unit = {
                "id": "stock",
                "roster": {"worker": {"expert": "worker1"}},
                "budget": {"high": 9, "seconds": 30},
            }
            team.registry.plans["p"] = {
                "spec": {"units": {"stock": unit}},
                "cases": {"stock": case},
            }
            try:
                watch = ExpertWatch(team, expert)
                for i in range(3):
                    watch.completed(
                        Call(str(i), str(i), "read_file", "{}"), Outcome("unchanged"), "read"
                    )
                note = await watch.pause(lambda: None)
                assert note.startswith("Observer: ") and case["paused"] == note
                assert case["handoff"]["diagnostic"] == "U08"
                assert case["handoff"]["evidenceRefs"] and not fake.requests
            finally:
                team.registry.plans.pop("p")

    asyncio.run(run())


@pytest.mark.parametrize("backend", ["devin", "factory", "antigravity"])
def test_native_acp_completions_cancel_prompt_and_resume_the_same_session(
    tmp_path, monkeypatch, backend
):
    async def run():
        async with peers(tmp_path, monkeypatch) as (core, models, _plan, _api):
            await configure(core, models, backend, backend, backend)
            core.settings.fusion_gates = _gates("observer", "drive")
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text("Matrix evidence", encoding="utf-8")
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            api = main.active_team.orders.for_turn("first")
            code, plan = await api.plan_init(
                "Count stock", {"tasks": [{"id": "stock", "goal": "[fusion-observe] Count stock"}]}
            )
            assert code == 0, plan
            task = plan["tasks"][0]["task_id"]
            assert api.task_join(task) == 0
            assert api.task_budget(task, 1)[0] == 0
            assert await api.task_push(task) == 0
            session = await _finding(main, api, task, "repeat")
            saved = main.manager.sessions.load(session)
            assert len(saved.tools) == 3
            native = saved.origin["fusionAcp"]["session"]
            await _continue(api, task, session)
            assert main.manager.sessions.load(session).origin["fusionAcp"]["session"] == native

    asyncio.run(run())


def test_four_native_errors_use_tool_free_independent_observer_seats(tmp_path, monkeypatch):
    async def run():
        async with peers(tmp_path, monkeypatch) as (core, models, _plan, _api):
            await configure(core, models, "devin", "factory", "antigravity")
            core.settings.fusion_gates = _gates("observer", "drive")
            core.settings.fusion_observer_judgement = True
            project = tmp_path / "proj"
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            api = main.active_team.orders.for_turn("first")
            code, plan = await api.plan_init(
                "Inspect", {"tasks": [{"id": "inspect", "goal": "[fusion-stall] Inspect"}]}
            )
            assert code == 0, plan
            task = plan["tasks"][0]["task_id"]
            assert api.task_join(task) == 0
            assert api.task_budget(task, 1)[0] == 0
            assert await api.task_push(task) == 0
            session = await _finding(main, api, task, "stuck")
            assert len(main.manager.sessions.load(session).tools) == 4
            profile = await main.active_team.experts.current_profile("Observer")
            for backend in ("factory", "antigravity"):
                (turn,) = [
                    row for row in factory_turns(tmp_path, backend) if row["action"] == "observer"
                ]
                assert profile.instructions in turn["prompt"] and not turn["tools"]

    asyncio.run(run())
