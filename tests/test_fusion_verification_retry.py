"""A failed check recovers inside its original tool call, never by asking the main model to replay the batch."""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, calls, fail, say
from tests.fakes import until
from tests.test_fusion_acceptance_runtime import GATES, _continuations, _declare_rename, _delegate, _l3_rename_route, _verdict
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _manual_steps, _output, _turn
from tests.test_fusion_observer_runtime import _records
from tests.test_fusion_route_runtime import UNIT_GATES, _report, _route, _unit

pytestmark = pytest.mark.fusion_gates(*GATES)


def _evidence():
    return call("submit_report", {"status": "done", "summary": "Inventory check complete.",
                                  "evidence": ["Listed the delivery directory: inventory.txt exists."]})


@pytest.mark.parametrize(("identity", "reason"), [("Runner", "timeout"), ("QualitySampler", "step limit")])
def test_only_failed_seat_recovers_in_its_original_delegation(tmp_path, identity, reason):
    async def go():
        async with _fusion(tmp_path, active=(*GATES, "v3"), max_seconds=1) as (main, fake):
            rt = main._fusion
            rt.registry.policy = replace(rt.registry.policy, max_seconds_adaptive=True)
            _manual_steps(main, 1, 5)
            second_seat = identity == "QualitySampler"
            ls = call("list_dir", {"directory_path": "."}, call_id="inspect")
            before = [_delegate("Runner", call_id="runner", budget={"steps": 2}), ls, _evidence()] if second_seat else []
            check = _delegate(identity, call_id="check", budget={"steps": 1 if second_seat else 2, "seconds": 20 if second_seat else 1})
            write = call("create_file", {"file_path": "inventory.txt", "content": "Counted."})
            # The recovered Runner takes longer than its first deadline; the recovered QS has a second step.
            first = [("hold", "lost"), *say("Late.")] if not second_seat else ls
            read = call("read_file", {"file_path": "inventory.txt"}, call_id="inspect-file")
            recovered = [[("sleep", 1.2), *ls], _evidence()] if not second_seat else [read, _evidence()]
            try:
                await _turn(main, fake, _declare_rename(), _l3_rename_route("runner_and_sampler" if second_seat else "runner", "route"),
                            _delegate(), write, _report(), *before, check, first, *recovered, say("Finished."))
            finally:
                fake.release("lost")
            assert len(main.saved.turns) == 1 and not _continuations(main)
            assert (main.project / "inventory.txt").read_text(encoding="utf-8") == "Counted."
            assert rt.registry.calls == 3 + int(second_seat)
            checker, = [a for a in main.agents.values() if a.record.identity == identity]
            assert len(checker.controller.saved.turns) == 2 and not checker.record.paths
            assert checker.record.seat == ("L2" if second_seat else "L3")
            assert ("2 steps, 20 seconds" if second_seat else "2 steps, 2 seconds") in checker.record.task
            assert "inventory.txt" in _output(checker.controller, "inspect")
            if second_seat:
                assert "Counted." in _output(checker.controller, "inspect-file")
            assert f"Check attempt 1: {reason}" in _output(main, "check")
            runs = rt.route_turn.delegations
            assert [(r.identity, r.status) for r in runs] == [("Coder", "done"), *([("Runner", "done")] if second_seat else []),
                                                             (identity, "interrupted"), (identity, "done")]
            assert not runs[-2].has_evidence and runs[-1].has_evidence and runs[-1].started > runs[0].finished
            verdict = _verdict(main)
            assert verdict["status"] == "verified"
            assert rt.registry.task_metrics[-1]["runner_first_pass"] is second_seat
            if (folder := os.environ.get("WITTYCODE_TEST_EVIDENCE")) and os.environ.get("WITTYCODE_FUSION_RETRY_EVIDENCE") == "1":
                proof = {"transport": "local fake Responses", "failure": reason, "user_turns": len(main.saved.turns),
                         "delegations": [(r.identity, r.seat, r.status, r.has_evidence) for r in runs],
                         "budgets": _output(main, "check").splitlines()[:2], "checks": verdict["checks"], "status": verdict["status"]}
                (Path(folder) / f"verification-{identity}.json").write_text(json.dumps(proof, indent=2), encoding="utf-8")
    asyncio.run(go())


@pytest.mark.parametrize("failure", ["no report", "empty evidence", "terminal error", "negative report"])
def test_bounded_attempts_and_negative_or_permanent_results_never_pass(tmp_path, failure):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            check = _delegate("Runner", call_id="check", budget={"steps": 16, "seconds": 2})
            repeatable = failure in ("no report", "empty evidence")
            bad = {"no report": say("No report."), "empty evidence": _report(),
                   "terminal error": fail("invalid_api_key"), "negative report": _report("concerns")}[failure]
            await _turn(main, fake, _route(), _delegate(), _report(), check, *([bad] * (3 if repeatable else 1)),
                        say("Draft."), _route(verification="self_check", call_id="skip"), say("Stopped."))
            assert main._fusion.registry.calls == (4 if repeatable else 2)
            verdict = _verdict(main)
            assert verdict["status"] == "unverified" and verdict["missing"] == ["runner"]
            if repeatable:
                receipt = _output(main, "check")
                for limits in ("16 steps, 2 seconds", "32 steps, 4 seconds", "64 steps, 8 seconds"):
                    assert limits in receipt
    asyncio.run(go())


def test_transient_failure_after_output_recovers_within_call(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            broken = [*say("Partial check")[:-1], fail("server_error")[-1]]
            await _turn(main, fake, _route(), _delegate(), _report(), _delegate("Runner", call_id="check"),
                        broken, _evidence(), say("Finished."))
            assert _verdict(main)["status"] == "verified" and main._fusion.registry.calls == 3
            assert "Check attempt 1: incomplete run" in _output(main, "check")
    asyncio.run(go())


def test_retry_must_reserve_another_call_from_the_same_policy(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            rt = main._fusion
            rt.registry.policy = replace(rt.registry.policy, max_calls=2)
            await _turn(main, fake, _route(), _delegate(), _report(), _delegate("Runner", call_id="check"),
                        say("Incomplete."), say("Draft."), say("Stopped."))
            assert rt.registry.calls == 2 and _verdict(main)["status"] == "unverified"
            assert "budget is exhausted" in _output(main, "check")
    asyncio.run(go())


@pytest.mark.parametrize("cap", ["manual", "plan"])
def test_timeout_at_time_ceiling_stops_without_spending_on_identical_retry(tmp_path, monkeypatch, cap):
    async def go():
        async with _fusion(tmp_path, active=GATES, max_seconds=1) as (main, fake):
            rt = main._fusion
            if cap == "plan":
                rt.registry.policy = replace(rt.registry.policy, max_seconds_adaptive=True)
                monkeypatch.setattr(rt, "_plan_budget", lambda: {"seconds": 1, "turns": 16})
            try:
                await _turn(main, fake, _route(), _delegate(), _report(), _delegate("Runner", call_id="check", budget={"seconds": 12}),
                            [("hold", "lost"), *say("Late.")], say("Draft."), say("Stopped."))
            finally:
                fake.release("lost")
            assert rt.registry.calls == 2 and _verdict(main)["status"] == "unverified"
            receipt = _output(main, "check")
            assert "Check attempt 1: timeout" in receipt and "no room" in receipt
    asyncio.run(go())


@pytest.mark.parametrize("cap", ["manual", "plan"])
def test_step_retry_cannot_exceed_manual_or_planned_turns(tmp_path, monkeypatch, cap):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            rt = main._fusion
            _manual_steps(main, 1, 1 if cap == "manual" else 8)
            if cap == "plan":
                monkeypatch.setattr(rt, "_plan_budget", lambda: {"turns": 1})
            await _turn(main, fake, _route(), _delegate(), _report(), _delegate("Runner", call_id="check"),
                        call("list_dir", {"directory_path": "."}), say("Draft."), say("Stopped."))
            assert rt.registry.calls == 2 and _verdict(main)["status"] == "unverified"
            assert "no room" in _output(main, "check")
    asyncio.run(go())


def test_two_turns_with_the_same_check_name_recover_only_the_current_expert(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            await _turn(main, fake, _delegate("Runner", goal="Old delivery."), _evidence(), say("First."))
            old, = main.agents.values()
            await _turn(main, fake, _route(), _delegate(), _report(), _delegate("Runner", call_id="new", goal="New delivery."),
                        say("No report."), _evidence(), say("Second."))
            new, = [a for a in main.agents.values() if a.record.identity == "Runner" and a is not old]
            assert len(new.controller.saved.turns) == 2 and len(old.controller.saved.turns) == 1
            assert "Old delivery." not in str(fake.requests[-2]["input"])
            assert _verdict(main)["status"] == "verified"
    asyncio.run(go())


@pytest.mark.parametrize("stop", ["first", "retry"])
def test_cancel_does_not_start_another_attempt(tmp_path, stop):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            sequence = [say("No report.")] if stop == "retry" else []
            fake.script(_route(), _delegate(), _report(), _delegate("QualitySampler"), *sequence,
                        [("hold", "active"), *_evidence()])
            assert main.send_prompt("Check the delivery.")
            try:
                await until(lambda: len(fake.requests) >= 5 + len(sequence))
                await main.interrupt()
                await finish_turn(main)
            finally:
                fake.release("active")
            assert main._fusion.registry.calls == 2 + len(sequence)
            assert main.saved.turns[-1].status == "interrupted"
            assert not any(run.has_evidence for run in main._fusion.route_turn.delegations if run.identity == "QualitySampler")
    asyncio.run(go())


@pytest.mark.fusion_gates
def test_queued_observer_finding_beats_check_deadline(tmp_path, monkeypatch):
    """An Observer finding recorded before the deadline must pause the same frozen checker."""
    async def go():
        async with _fusion(tmp_path, active=(*UNIT_GATES, 'observer', 'drive'), max_seconds=2) as (main, fake):
            rt = main._fusion
            (main.project / "inventory.txt").write_text("Stock counted.", encoding="utf-8")
            stall, held = asyncio.Event(), False
            real_observe = rt._observe_tool

            async def gated(run, task, call, outcome, kind):
                nonlocal held
                await real_observe(run, task, call, outcome, kind)
                if run.report is not None and not held:
                    held = True
                    await stall.wait()  # the fact is logged while this call is still inside run()

            monkeypatch.setattr(rt, "_observe_tool", gated)
            read = '{"file_path":"inventory.txt"}'
            batch = calls([("read_file", read, "read-a", "item-a"), ("read_file", read, "read-b", "item-b"),
                           ("read_file", read, "read-c", "item-c")])
            check = call('delegate_task', {'task': 'Inspect the stock.', 'paths': [], 'acceptance': 'Stock checked.'}, call_id='check')
            try:
                await _turn(main, fake, _declare(), check, _evidence(), batch, say('Paused.'), say('Not verified.'))
            finally:
                stall.set()
            case = next(iter(rt.registry.plans.values()))['cases']['task']
            assert held and case['next'] == 'runner' and set(case['receipts']) == {'worker'}
            assert case['history'][-1]['stop_reason'] == 'Observer: repeat'
            assert 'Observer: repeat. [U08]' in _output(main, 'check')
            assert rt.registry.calls == 2
            checker, = [a for a in main.agents.values() if a.record.identity == 'Runner']
            assert [turn.status for turn in checker.controller.saved.turns] == ['interrupted']
            finding, = _records(main, 'finding')
            assert 'Observer [repeat]' in finding.summary
            assert rt.registry.task_metrics[-1]['observer_reports'] == 1
    asyncio.run(go())


@pytest.mark.fusion_gates
def test_check_budget_bounds_model_steps_not_tool_calls(tmp_path):
    """Three calls in one model step still leave the second step available for the report."""
    async def go():
        async with _fusion(tmp_path, active=(*UNIT_GATES, 'observer')) as (main, fake):
            rt = main._fusion
            _manual_steps(main, 2, 2)
            main.mode = 'spec'
            unit = _unit('stock', paths=['inventory.txt'], review_required=True)
            await _turn(main, fake, _declare('simple', 'plan'), call('submit_work_plan', {'data': {'units': [unit]}}),
                        call('submit_plan', {'plan': 'Count and verify the inventory.'}))
            write = call('create_file', {'file_path': 'inventory.txt', 'content': 'Counted.'}, call_id='write')
            batch = calls([('list_dir', '{"directory_path":"."}', 'scan-a', 'item-a'),
                           ('glob', '{"patterns":["*.txt"]}', 'scan-b', 'item-b'),
                           ('read_file', '{"file_path":"inventory.txt"}', 'scan-c', 'item-c')])
            fake.script(call('delegate_task', {'unit': 'stock'}, call_id='check'), write, _evidence(),
                        batch, _evidence(), _evidence(), say('Finished.'))
            assert main.approve_plan(main.saved.plan['id'])
            await finish_turn(main)
            case = next(iter(rt.registry.plans.values()))['cases']['stock']
            assert case['next'] == 'done', _output(main, 'check')
            assert [row['stage'] for row in case['history']] == ['worker', 'runner', 'review']
            _, check, _ = case['history']
            assert check['steps'] == check['applied_budget']['steps'] == 2
            assert all(check['journal']['calls'][cid]['status'] == 'done' for cid in ('scan-a', 'scan-b', 'scan-c', 'call_1'))
            checker = main.agents[check['expert']]
            assert checker.record.identity == 'Runner' and [t.status for t in checker.controller.saved.turns] == ['done']
            assert rt.registry.calls == 3 and main.saved.turns[-1].fusion_outcome == 'verified'
    asyncio.run(go())


@pytest.mark.fusion_gates(*GATES, "observer")
def test_check_step_limit_recovers_with_observer(tmp_path):
    """The delegation's own step limit still recovers a check when the observer is on: a step's batch
    finishes, the turn ends on the model-step count, and the retry resumes with doubled steps."""
    async def go():
        async with _fusion(tmp_path, active=(*GATES, "observer")) as (main, fake):
            rt = main._fusion
            _manual_steps(main, 1, 5)
            write = call("create_file", {"file_path": "inventory.txt", "content": "Counted."})
            batch = calls([("list_dir", '{"directory_path":"."}', "scan-a", "item-a"),
                           ("list_dir", '{"directory_path":".."}', "scan-b", "item-b"),
                           ("read_file", '{"file_path":"inventory.txt"}', "scan-c", "item-c")])
            check = _delegate("Runner", call_id="check", budget={"steps": 1})
            read = call("read_file", {"file_path": "inventory.txt"}, call_id="inspect-file")
            await _turn(main, fake, _route(verification="runner_and_sampler"), _delegate(), write, _report(), check, batch,
                        read, _evidence(), _delegate("QualitySampler", call_id="sample"), _evidence(), say("Finished."))
            checker, = [a for a in main.agents.values() if a.record.identity == "Runner"]
            assert len(checker.controller.saved.turns) == 2
            assert checker.controller.saved.turns[0].status == "limit"
            assert "Check attempt 1: step limit" in _output(main, "check")
            assert "2 steps" in checker.record.task
            assert rt.registry.calls == 4
            runs = rt.route_turn.delegations
            assert [(r.identity, r.status) for r in runs] == [("Coder", "done"), ("Runner", "interrupted"),
                                                             ("Runner", "done"), ("QualitySampler", "done")]
            assert not runs[1].has_evidence and runs[2].has_evidence
            assert rt.registry.task_metrics[-1]["observer_reports"] == 1
            assert _verdict(main)["status"] == "verified"
    asyncio.run(go())


@pytest.mark.fusion_gates(*GATES, "observer")
def test_check_timeout_recovers_with_observer(tmp_path):
    """A check whose own clock runs out still resumes with doubled seconds when the observer is on:
    the bare deadline fact is the budget, not an observer finding."""
    async def go():
        async with _fusion(tmp_path, active=(*GATES, "observer")) as (main, fake):
            rt = main._fusion
            _manual_steps(main, 1, 5)
            write = call("create_file", {"file_path": "inventory.txt", "content": "Counted."})
            check = _delegate("Runner", call_id="check", budget={"steps": 8, "seconds": 1})
            try:
                await _turn(main, fake, _route(verification="runner_and_sampler"), _delegate(), write, _report(), check,
                            [("hold", "lost"), *say("Late.")], _evidence(),
                            _delegate("QualitySampler", call_id="sample"), _evidence(), say("Finished."))
            finally:
                fake.release("lost")
            checker, = [a for a in main.agents.values() if a.record.identity == "Runner"]
            assert len(checker.controller.saved.turns) == 2
            assert "Check attempt 1: timeout" in _output(main, "check")
            assert "2 seconds" in checker.record.task
            assert rt.registry.calls == 4
            assert _verdict(main)["status"] == "verified"
    asyncio.run(go())
