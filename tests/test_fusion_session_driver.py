# --------------------------------------------------------------------------
# Info      :   Exercise work-order deliveries through the real Session executor.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Use only the scripted loopback provider and a disposable ledger.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Prove that schedule, provider receipt and formal checkpoint are separate facts."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from core.fusion.agent_model_selection import change_main
from core.fusion.job_store import Binding, JobStore
from core.fusion.protocol import FusionProtocol
from core.fusion.session_driver import SessionDriver
from core.fusion.worker_order import PreparedOrder
from core.fusion.task_push import capture
from core.harness.attempt import Status
from core.session.conversation import HarnessSession
from core.harness.result import ExecutionFacts
from tests.fake_responses import call, cut, say, usage
from tests.fakes import until
from tests.test_fusion_identity_runtime import _fusion
from tests.test_fusion_v12_contract import _Driver, _error, _get_plan, _queue


def test_managed_plan_uses_the_actual_team_roster_and_quality_without_a_model_call(tmp_path):
    async def scenario():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            runtime = main.active_team
            api = runtime.orders.for_turn("first")
            policy = runtime.registry.policy
            assert api.plan_quality() == policy.preference
            code, preview = await api.plan_init("Inspect planning candidates", preview=True)
            assert code == 0
            assert [row["model_id"] for row in preview["candidates"]] == [
                policy.main,
                *policy.workers,
                *policy.lights,
            ]
            assert not fake.requests
            with api.store.transaction() as db:
                assert db.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 0

    asyncio.run(scenario())


def test_runtime_fences_rebinding_and_drains_its_accepted_attempt(tmp_path: Path) -> None:
    from core.fusion.policy import FusionError

    async def scenario() -> None:
        async with _fusion(tmp_path) as (main, fake):
            runtime = main.active_team
            prepared = runtime.settings.prepare(runtime.registry.policy)
            api = runtime.orders.for_turn("idle")
            proposal = {
                "tasks": [
                    {"id": "a", "goal": "Count parts", "acceptance": "State the count", "paths": []}
                ]
            }
            fake.script(say(json.dumps(proposal)))
            code, plan = await api.plan_init("Count parts")
            assert code == 0
            task = plan["tasks"][0]["task_id"]
            _queue(api, task)
            first, *rest = say("Two parts")
            fake.script([first, ("hold", "answer"), *rest])
            try:
                assert await api.task_push(task) == 0 and runtime.orders.driver.busy
                with pytest.raises(FusionError, match="idle"):
                    change_main(runtime, runtime.registry.policy.main)
                with pytest.raises(FusionError, match="current turn"):
                    runtime.settings.apply(prepared, None)
                with pytest.raises(FusionError, match="idle"):
                    main.team.disable(main.model, "")
                await asyncio.wait_for(main.close(), 5)
                assert not api.driver.busy
                code, result = api.task_get_result(task, 0)
                assert code == 0 and result["outcome"] == "cancelled"
                assert (await api.next_notice())["run_turn"] == 0
                assert await api.next_notice() is None
                _error(await api.plan_init("Stale turn"), 409)
                assert len(fake.requests) == 2
            finally:
                fake.release("answer")

    asyncio.run(scenario())


def test_stopped_inbox_refuses_delayed_dispatch_without_retiring_the_team(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with _fusion(tmp_path) as (main, fake):
            orders = main.active_team.orders
            first = orders.for_turn("first")
            proposal = {"tasks": [{"id": "count", "goal": "Count", "paths": []}]}
            _, plan = await first.plan_init("Count", proposal)
            task = plan["tasks"][0]["task_id"]
            _queue(first, task)
            pending = first.task_push(task)
            orders.stop_turn("unrelated")
            assert not first.stopped
            orders.stop_turn("first")
            orders.stop_turn("first")
            _error(await pending, 409)
            first._notice("turn_ended", plan["plan_id"], task, 0, "completed")
            assert await first.next_notice() is None
            assert not fake.requests and not orders.driver.busy
            later = orders.for_turn("later")
            _, plan = await later.plan_init("Count again", proposal)
            task = plan["tasks"][0]["task_id"]
            _queue(later, task)
            fake.script(say("Two parts"))
            assert await later.task_push(task) == 0
            assert (await later.next_notice())["status"] == "completed"

    asyncio.run(scenario())


def test_work_order_accepts_and_commits_a_real_harness_attempt_through_the_ledger(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        async with _fusion(tmp_path) as (main, fake):
            professor = "synthetic-expert"
            child = HarnessSession(
                main.manager,
                main.project,
                requested_model="gpt-6.1-sol",
                _fusion_parent=main,
                _fusion_read_only=True,
            )
            child.saved.origin = {"app": "fusion", "parent": main.session_id, "expert": professor}
            main.manager.owned.register(child)
            await child.open_new()
            await child.checkpoints.durable(required=True)
            policy = _Driver()
            facts_seen: list[ExecutionFacts] = []
            notifications: list[dict[str, Any]] = []

            def formal(facts: ExecutionFacts, status: Status) -> Mapping[str, Any]:
                facts_seen.append(facts)
                assert facts.committed and status[0] == 0
                tokens = child.usage
                assert tokens is not None
                return {
                    "outcome": "completed",
                    "reason": "The expert checkpoint was committed",
                    "usage": {"tokens": tokens.total},
                    "completed": ["Expert answer retained"],
                    "remaining": ["Review acceptance criteria"],
                }

            async def prepare(
                task: Mapping[str, Any],
                previous: Mapping[str, Any] | None,
            ) -> PreparedOrder:
                assert previous is None
                return PreparedOrder(professor, child, task["goal"], formal)

            path = tmp_path / "jobs.sqlite"
            driver = SessionDriver(policy, prepare=prepare)
            api = FusionProtocol(
                JobStore(path),
                driver,
                owner=main.session_id,
                user_turn="first",
                notify=notifications.append,
            )
            code, proposal = await api.plan_init("Read the synthetic inventory")
            assert code == 0
            plan = proposal["plan_id"]
            task, independent = (item["task_id"] for item in proposal["tasks"])
            ticket = _queue(api, task)
            _queue(api, independent)
            policy.allowance = 0
            _error(await api.task_push(task), 409)
            assert not fake.requests and child.execution is None
            policy.allowance = 80

            start, *answer = say("The synthetic inventory has two items.", used=usage(10, 4))
            fake.script([("hold", "accept"), start, ("hold", "finish"), *answer])
            sending = asyncio.create_task(api.task_push(task))
            try:
                await until(lambda: len(fake.requests) == 1)
                assert not sending.done()
                _error(api.task_get_result(task, 0), 404)
                assert _get_plan(api, plan)["state"] == "planning"
                binding = Binding(professor, child.session_id)
                assert (await driver.observe(ticket, binding)).state == "unknown"

                fake.release("accept")
                assert await asyncio.wait_for(sending, 5) == 0
                _error(api.task_get_result(task, 0), 409)
                assert (await driver.observe(ticket, binding)).state == "running"
                _error(await api.task_push(independent), 409)
                assert len(fake.requests) == 1

                # A driver restarted without the original live handle cannot guess absence.
                reopened = FusionProtocol(
                    JobStore(path),
                    SessionDriver(policy, prepare=prepare),
                    owner=main.session_id,
                    user_turn="next",
                )
                _error(await reopened.resume(0, plan), 409)
                assert _get_plan(api, plan)["held"]
                assert child.execution is not None and not child.execution.cancellation_requested
                _error(await api.task_push(independent), 409)
                assert capture(api, task) == ticket
            finally:
                fake.release("accept")
                fake.release("finish")
                await asyncio.wait_for(sending, 5)

            await until(lambda: api.task_get_result(task, 0)[0] == 0)
            code, result = api.task_get_result(task, 0)
            assert code == 0 and result["usage"]["tokens"] == 14
            assert result["usage"]["seconds"] > 0
            assert result["task_id"] == task and result["run_turn"] == 0
            assert reopened.task_get_result(task, 0) == [0, result]
            assert len(facts_seen) == 1 and len(fake.requests) == 1
            assert [note["event"] for note in notifications].count("turn_started") == 1
            assert [note["event"] for note in notifications].count("turn_ended") == 1
            assert await reopened.resume(0, plan) == 0 and not _get_plan(api, plan)["held"]
            assert len(fake.requests) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("grant", [(), ("inventory",), ("other",), ("inventory/../other",)])
def test_work_order_uses_only_trusted_write_paths(tmp_path: Path, grant: tuple[str, ...]) -> None:
    async def scenario() -> None:
        async with _fusion(tmp_path) as (main, fake):
            professor = "synthetic-expert"
            child = HarnessSession(
                main.manager,
                main.project,
                requested_model="gpt-6.1-sol",
                _fusion_parent=main,
                autonomy="full",
            )
            child.saved.origin = {"app": "fusion", "parent": main.session_id, "expert": professor}
            main.manager.owned.register(child)
            await child.open_new()
            await child.checkpoints.durable(required=True)
            (main.project / "inventory").mkdir()
            (main.project / "other").mkdir()

            class Policy(_Driver):
                async def draft(self, goal: str, constraints: Any) -> object:
                    return {"tasks": [{"id": "a", "goal": goal, "paths": ["inventory"]}]}

            def formal(facts: ExecutionFacts, status: Status) -> Mapping[str, Any]:
                assert facts.committed and status[0] == 0
                return {
                    "outcome": "completed",
                    "reason": "The session settled",
                    "usage": {},
                    "completed": [],
                    "remaining": [],
                }

            async def prepare(
                task: Mapping[str, Any],
                previous: Mapping[str, Any] | None,
            ) -> PreparedOrder:
                return PreparedOrder(professor, child, task["goal"], formal, write_paths=grant)

            driver = SessionDriver(Policy(), prepare=prepare)
            api = FusionProtocol(
                JobStore(tmp_path / "jobs.sqlite"), driver, owner=main.session_id, user_turn="first"
            )
            code, proposal = await api.plan_init("Record inventory")
            assert code == 0
            task = proposal["tasks"][0]["task_id"]
            _queue(api, task)
            fake.script(
                call(
                    "create_file",
                    {"file_path": "other/sibling.txt", "content": "ungranted"},
                    call_id="outside",
                ),
                call(
                    "create_file",
                    {"file_path": "inventory/note.txt", "content": "recorded"},
                    call_id="inside",
                ),
                call(
                    "shell",
                    {"command": "Set-Content inventory/shell.txt 'not a scoped edit'"},
                    call_id="shell",
                ),
                say("Done."),
            )
            if grant and grant != ("inventory",):
                _error(await api.task_push(task), 409)
                assert not fake.requests and child.execution is None
                return
            assert await api.task_push(task) == 0
            await until(lambda: api.task_get_result(task, 0)[0] == 0)
            assert not (main.project / "other" / "sibling.txt").exists()
            assert (main.project / "inventory" / "note.txt").exists() is bool(grant)
            assert not (main.project / "inventory" / "shell.txt").exists()
            outputs = {
                item["call_id"]: item["output"]
                for item in child.saved.items
                if item.get("type") == "function_call_output"
            }
            assert "outside frozen" in outputs["outside"].lower()
            assert "read-only shell" in outputs["shell"].lower()
            assert ("create_file/edit_file" if grant else "No file writes") in outputs["shell"]
            assert len(fake.requests) == 4

    asyncio.run(scenario())


@pytest.mark.parametrize("unwritable", [False, True])
def test_work_order_packets_use_exact_drive_keys_and_project_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    unwritable: bool,
) -> None:
    async def scenario() -> None:
        async with _fusion(tmp_path, active=("brief", "drive")) as (main, fake):
            rt = main.active_team
            children: dict[str, HarnessSession] = {}
            if unwritable:
                put = rt.drive_io.put

                def refuse_report(kind: str, *args: Any) -> Any:
                    if kind == "report":
                        raise OSError("synthetic Drive outage")
                    return put(kind, *args)

                monkeypatch.setattr(rt.drive_io, "put", refuse_report)

            class Policy(_Driver):
                async def draft(self, goal: str, constraints: Any) -> object:
                    return {
                        "tasks": [
                            {"id": name, "goal": goal, "paths": [name]}
                            for name in ("left", "right")
                        ]
                    }

            def formal(facts: ExecutionFacts, status: Status) -> Mapping[str, Any]:
                assert facts.committed and status[0] == 0
                return {
                    "outcome": "completed",
                    "reason": "The inspection settled",
                    "usage": {"tokens": 150},
                    "checkpoint": "synthetic-checkpoint",
                    "completed": [],
                    "remaining": [],
                }

            async def prepare(
                task: Mapping[str, Any],
                previous: Mapping[str, Any] | None,
            ) -> PreparedOrder:
                professor = "expert-" + task["paths"][0]
                child = HarnessSession(
                    main.manager, main.project, requested_model="gpt-6.1-sol", _fusion_parent=main
                )
                child.saved.origin = {
                    "app": "fusion",
                    "parent": main.session_id,
                    "expert": professor,
                }
                main.manager.owned.register(child)
                await child.open_new()
                await child.checkpoints.durable(required=True)
                children[task["task_id"]] = child
                return PreparedOrder(professor, child, task["goal"], formal)

            api = FusionProtocol(
                JobStore(tmp_path / "jobs.sqlite"),
                SessionDriver(Policy(), prepare=prepare),
                owner=main.session_id,
                user_turn="first",
            )
            code, proposal = await api.plan_init("Inspect both sides")
            assert code == 0
            left, right = (task["task_id"] for task in proposal["tasks"])
            wanted: list[str] = []
            for task, lane in ((left, "left"), (right, "right")):
                stale = main.project / lane / "stale.txt"
                stale.parent.mkdir()
                stale.write_text("prior", encoding="utf-8")
                rt.drive_io.put(
                    "artifact",
                    f"work-order:{task}:stale",
                    "Outdated",
                    "Body",
                    (f"{lane}/stale.txt",),
                )
                stale.write_text("changed", encoding="utf-8")
                record = rt.drive_io.put(
                    "artifact",
                    f"work-order:{task}:artifact",
                    "Scoped evidence",
                    "Body",
                    (f"{lane}/item.txt",),
                )
                wanted.append(record.id)
                rt.drive_io.put(
                    "artifact",
                    f"work-order:{task}:outside",
                    "Wrong scope",
                    "Body",
                    ("common/item.txt",),
                )
                rt.drive_io.put(
                    "artifact",
                    f"note:{lane}",
                    f"work-order:{task}:spoof",
                    "Body",
                    (f"{lane}/item.txt",),
                )
                _queue(api, task)
                fake.script(say("Inspected."))
                assert await api.task_push(task) == 0
                await until(lambda: api.task_get_result(task, 0)[0] == 0)
                prompt = str(fake.requests[-1]["input"])
                match = re.search(r"o-[0-9a-f]{64}", prompt)
                assert match is not None
                evidence = json.loads(children[task]._outputs.read(match[0]))
                assert evidence == [{"id": record.id, "summary": "Scoped evidence"}]
            assert len(fake.requests) == len(set(wanted)) == 2

            def report_keys() -> set[str]:
                candidates = rt.drive.candidates(shared=False, retention=rt.drive_io.retention())
                return {entry.record.key for entry in candidates if entry.record.kind == "report"}

            if unwritable:
                await until(lambda: rt.drive_io._warned)
                assert not report_keys() and not _get_plan(api, proposal["plan_id"])["held"]
            else:
                await until(lambda: len(report_keys()) == 2)
                assert report_keys() == {
                    f"work-order:{left}:report:0",
                    f"work-order:{right}:report:0",
                }
                for entry in rt.drive.candidates(shared=False, retention=rt.drive_io.retention()):
                    if entry.record.kind == "report":
                        body = json.loads(rt.drive.read(entry.record.pointers[0]))
                        assert "checkpoint" not in body and "usage" not in body
            for task in (left, right):
                result = api.task_get_result(task, 0)[1]
                assert result["outcome"] == "completed"
                assert result["usage"]["tokens"] == 150 and result["usage"]["seconds"] > 0
                assert result["checkpoint"] == "synthetic-checkpoint"

    asyncio.run(scenario())


def test_resume_uses_a_real_checkpoint_and_keeps_both_results(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with _fusion(tmp_path) as (main, fake):
            professor = "synthetic-expert"
            child = HarnessSession(
                main.manager,
                main.project,
                requested_model="gpt-6.1-sol",
                _fusion_parent=main,
                _fusion_read_only=True,
            )
            child.saved.origin = {"app": "fusion", "parent": main.session_id, "expert": professor}
            main.manager.owned.register(child)
            await child.open_new()
            await child.checkpoints.durable(required=True)
            previous_inputs: list[Mapping[str, Any] | None] = []
            checkpoint = {"session": child.session_id, "start": 0}
            accounted = 0

            class Policy(_Driver):
                def checkpoint_valid(self, result: Mapping[str, Any]) -> bool:
                    archive = main.manager.sessions.load(child.session_id)
                    return bool(
                        result.get("checkpoint") == checkpoint
                        and archive is not None
                        and archive.turns
                        and archive.turns[-1].status == "incomplete"
                        and archive.turns[-1].start == checkpoint["start"]
                    )

            policy = Policy()

            def formal(facts: ExecutionFacts, status: Status) -> Mapping[str, Any]:
                nonlocal accounted
                assert status[0] == 0 and facts.end is not None
                assert child.usage is not None
                measure = {"tokens": child.usage.total - accounted}
                accounted = child.usage.total
                if facts.end.reason == "incomplete":
                    checkpoint["start"] = child.execution_log_start
                    return {
                        "outcome": "paused",
                        "reason": "The reply ended at its output ceiling",
                        "usage": measure,
                        "completed": ["First item inspected"],
                        "remaining": ["Inspect the second item"],
                        "checkpoint": checkpoint,
                    }
                assert facts.committed
                return {
                    "outcome": "completed",
                    "reason": "The second reply was retained",
                    "usage": measure,
                    "completed": ["Second item inspected"],
                    "remaining": [],
                }

            async def prepare(
                task: Mapping[str, Any],
                previous: Mapping[str, Any] | None,
            ) -> PreparedOrder:
                previous_inputs.append(previous)
                request = task["goal"] if previous is None else previous["remaining"][0]
                return PreparedOrder(professor, child, request, formal)

            driver = SessionDriver(policy, prepare=prepare)
            api = FusionProtocol(
                JobStore(tmp_path / "jobs.sqlite"), driver, owner=main.session_id, user_turn="first"
            )
            code, proposal = await api.plan_init("Inspect both inventory items")
            assert code == 0
            task = proposal["tasks"][0]["task_id"]
            _queue(api, task)
            fake.script(
                cut("Inspected the first item."), say("Second item inspected.", used=usage(10, 4))
            )
            assert await asyncio.wait_for(api.task_push(task), 5) == 0
            await until(lambda: api.task_get_result(task, 0)[0] == 0)
            original = api.task_get_result(task, 0)
            assert original[1]["outcome"] == "paused"
            assert await asyncio.wait_for(api.resume(1, task), 5) == 0
            await until(lambda: api.task_get_result(task, 1)[0] == 0)
            assert api.task_get_result(task, 1)[1]["outcome"] == "completed"
            assert api.task_get_result(task, 0) == original
            assert previous_inputs == [None, original[1]] and len(fake.requests) == 2
            assert "Inspect the second item" in str(fake.requests[1]["input"])
            assert policy.usages[-1]["tokens"] == 150 and policy.usages[-1]["seconds"] > 0

    asyncio.run(scenario())


def test_work_order_steps_bind_only_the_accepted_attempt(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with _fusion(tmp_path) as (main, fake):
            main.manager.settings.max_steps = 4
            professor = "inventory-expert"
            child = HarnessSession(
                main.manager, main.project, requested_model="gpt-6.1-sol", _fusion_parent=main
            )
            child.saved.origin = {"app": "fusion", "parent": main.session_id, "expert": professor}
            main.manager.owned.register(child)
            await child.open_new()
            await child.checkpoints.durable(required=True)
            settled = []

            class Policy(_Driver):
                def estimate(self, task, previous, used):
                    estimate = dict(super().estimate(task, previous, used))
                    return estimate if settled else {**estimate, "steps": 1}

            def formal(facts, status):
                settled.append(facts)
                return {
                    "outcome": "completed" if facts.committed else "failed",
                    "reason": facts.end.reason,
                    "usage": {"steps": facts.end.steps},
                    "completed": [],
                    "remaining": [],
                }

            async def prepare(task, previous):
                return PreparedOrder(professor, child, task["goal"], formal)

            api = FusionProtocol(
                JobStore(tmp_path / "jobs.sqlite"),
                SessionDriver(Policy(), prepare=prepare),
                owner=main.session_id,
                user_turn="first",
            )
            code, proposal = await api.plan_init("Inspect both inventory lists")
            assert code == 0
            first, second = (task["task_id"] for task in proposal["tasks"])
            _queue(api, first)
            fake.script(call("list_dir", {"directory_path": "."}))
            assert await api.task_push(first) == 0
            await until(lambda: api.task_get_result(first, 0)[0] == 0)
            original = child.execution
            assert settled[0].step_limit == 1 and settled[0].end.reason == "step_limit"
            assert not settled[0].committed and len(fake.requests) == 1
            assert "工单已用完授权的 1 步" in child.saved.turns[-1].note
            _queue(api, second)
            fake.script(
                call("list_dir", {"directory_path": "."}, call_id="second"), say("Inspected.")
            )
            assert await api.task_push(second) == 0
            await until(lambda: api.task_get_result(second, 0)[0] == 0)
            assert (
                settled[1].committed and settled[1].end.steps == 2 and settled[1].step_limit is None
            )
            assert original is not child.execution and original.step_ceiling == 1
            assert len(fake.requests) == 3

    asyncio.run(scenario())
