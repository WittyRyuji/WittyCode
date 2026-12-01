from __future__ import annotations

import asyncio
import json

import pytest

from desktop.core.fusion.acp import AcpRun
from desktop.core.fusion.acp_server import PREFIX
from desktop.core.fusion.drive.retention import Retention
from desktop.core.fusion.protocol import REPORT_DECLARATION, REPORT_TOKENS, parse_report
from tests.app_support import ready_core
from tests.fake_responses import call, calls, fail, say
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import (
    DEVIN, LIGHT, MAIN, WORKER, _fusion, _gates, _identity_folder, _manual_steps, _output, _turn,
)
from tests.test_fusion_route_runtime import UNIT_GATES, _report

_ACTIVE = (*UNIT_GATES, "drive")
pytestmark = pytest.mark.fusion_gates(*_ACTIVE)

_REPORT = {"status": "done", "summary": "Verified the stock totals.", "evidence": ["inventory.txt: counts match"],
           "notes": ["Keep counts in one place."]}


def _delegate(**overrides):
    args = {"task": "Check stock totals.", "paths": [], "acceptance": "Totals match.", **overrides}
    return call("delegate_task", args, call_id="delegate")


def _submit(data=None, *, call_id="report", text=None):
    return call("submit_report", _REPORT if data is None else data, call_id=call_id, text=text)


def _check():
    return _report(evidence=["Independent count matches."], call_id="check")


def _todos(*steps, call_id="todo"):
    return call("todo_write", {"todos": [{"content": text, "status": status} for text, status in steps]}, call_id=call_id)


def _kept(drive, kind):
    return [item.record for item in drive.candidates(shared=False, retention=Retention()) if item.record.kind == kind]


def _prompt(request):
    message = next(item for item in reversed(request["input"]) if item.get("role") == "user")
    return "\n".join(part["text"] for part in message["content"] if part["type"] == "input_text")


def _assert_order(text, *parts):
    offsets = [text.index(part) for part in parts]
    assert offsets == sorted(offsets) and len(set(offsets)) == len(parts)


def _case(main):
    plan, = main._fusion.registry.plans.values()
    return plan["cases"]["task"]


def _author(main, attempt=0):
    rows = [row for row in _case(main)["history"] if row["stage"] == "worker"]
    row = rows[attempt]
    return row, main.agents[row["expert"]].controller


def _detail(main, row):
    return main._outputs.read(row["detail"])


def test_accepted_report_ends_turn_and_retains_the_report_and_final_text(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _turn(main, fake, _declare(), _delegate(), _submit(text="Inspection complete."), _check(), say("Reviewed."))
            row, child = _author(main)
            assert {item["name"] for item in fake.requests[0]["tools"]}.isdisjoint({"submit_report"})
            manifest = next(item for item in fake.requests[2]["tools"] if item["name"] == "submit_report")
            assert all(manifest[key] == value for key, value in REPORT_DECLARATION.items())
            assert len(fake.requests) == 5 and len(child.saved.turns) == 1
            assert child.last_turn_end.reason == "report" and not child.saved.plan
            assert "accepted" in _output(child, "report")
            assert "next=done" in _output(main, "delegate") and _case(main)["next"] == "done"
            assert row["report"] == "done" and _case(main)["receipts"]["worker"]["expert"] == row["expert"]
            _assert_order(_detail(main, row), _REPORT["summary"], _REPORT["evidence"][0], _REPORT["notes"][0], "Tool-result previews")
            drive = main._fusion.drive
            record, = [r for r in await asyncio.to_thread(_kept, drive, "report") if r.summary.endswith(_REPORT["summary"])]
            assert record.summary.startswith("Coder-task [done]: ")
            body = await asyncio.to_thread(drive.read, record.pointers[0])
            _assert_order(body, _REPORT["summary"], _REPORT["evidence"][0], _REPORT["notes"][0], "Ratings:", "Expert final text:\nInspection complete.")
            assert not main._fusion.report_runs
    asyncio.run(go())


@pytest.mark.parametrize("over_limit", [False, True])
def test_invalid_report_returns_parser_problems_then_accepts_a_correction_in_the_same_turn(tmp_path, over_limit):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            if over_limit:
                bad = {**_REPORT, "summary": "Stock totals. " * REPORT_TOKENS}
            else:
                bad = {**_REPORT, "status": "complete"}
            await _turn(main, fake, _declare(), _delegate(), _submit(bad, call_id="bad"), _submit(), _check(), say("Reviewed."))
            row, child = _author(main)
            problems = parse_report(bad, ())[1]
            assert problems and all(problem in _output(child, "bad") for problem in problems)
            assert child.saved.tools["bad"]["status"] == "done"  # a pending report is not a tool failure
            assert len(child.saved.turns) == 1 and "accepted" in _output(child, "report")
            assert row["report"] == "done" and _case(main)["next"] == "done"
    asyncio.run(go())


def test_text_only_gets_one_report_follow_up_but_never_counts_as_evidence(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _turn(main, fake, _declare(), _delegate(), say("One line: checked and clean."), say("Still only text."),
                        say("Not verified."), say("No report available."))
            row, child = _author(main)
            case = _case(main)
            assert len(child.saved.turns) == 2 and case["attempts"] == {"worker": 1}
            assert all(item.get("name") != "submit_report" for item in child.saved.items
                       if item.get("type") == "function_call")
            assert case["next"] == "worker" and case["paused"] == "missing evidence" and not case["receipts"]
            result = _detail(main, row)
            assert "reported:\nOne line: checked and clean." in result
            assert "[concerns]" not in result and "unaccepted" not in result
            record, = await asyncio.to_thread(_kept, main._fusion.drive, "report")
            assert "Coder-task [done]: One line: checked and clean." in record.summary
            assert main.saved.turns[-1].fusion_outcome == "unverified"
    asyncio.run(go())


def test_refused_report_gets_one_follow_up_then_the_draft_settles_marked(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _turn(main, fake, _declare(), _delegate(), _submit({**_REPORT, "status": "later"}, call_id="bad"),
                        say("Not ready."), say("Still nothing."), say("Not verified."), say("No report available."))
            row, child = _author(main)
            assert len(child.saved.turns) == 2 and _case(main)["attempts"] == {"worker": 1}
            follow_up = _prompt(fake.requests[4])
            assert "Do not redo the task" in follow_up and "status of done" in follow_up
            result = _detail(main, row)
            assert "Coder-task [concerns]:\nStill nothing." in result and "never accepted" in result
            record, = await asyncio.to_thread(_kept, main._fusion.drive, "report")
            assert "[concerns, unaccepted]" in record.summary
            assert not _case(main)["receipts"] and main.saved.turns[-1].fusion_outcome == "unverified"
    asyncio.run(go())


def test_open_checklist_refuses_done_until_the_steps_are_finished(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _turn(main, fake, _declare(), _delegate(),
                        _todos(("Count stock.", "in_progress"), ("Write totals.", "pending")),
                        _submit(call_id="early"),
                        _todos(("Count stock.", "completed"), ("Write totals.", "completed"), call_id="todo-2"),
                        _submit(call_id="report"), _check(), say("Reviewed."))
            _, child = _author(main)
            early = _output(child, "early")
            assert "unfinished steps" in early and "Count stock." in early and "Write totals." in early
            assert "accepted" in _output(child, "report")
            assert len(child.saved.turns) == 1  # the refusal stayed recoverable inside the same turn
            assert "next=done" in _output(main, "delegate")
    asyncio.run(go())


@pytest.mark.parametrize("status", ["blocked", "needs_context", "concerns"])
def test_non_done_status_is_accepted_despite_open_steps(tmp_path, status):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            report = {**_REPORT, "status": status}
            await _turn(main, fake, _declare(), _delegate(), _todos(("Count stock.", "pending")),
                        _submit(report), say("Not verified."), say("No further progress."))
            row, child = _author(main)
            assert "accepted" in _output(child, "report") and row["report"] == status
            assert f"Coder-task [{status}]" in _detail(main, row)
            case = _case(main)
            assert case["next"] == "worker" and case["attempts"] == {"worker": 1} and not case["receipts"]
    asyncio.run(go())


def test_report_bundled_with_other_calls_is_refused_and_the_other_work_runs(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            bundled = calls([("list_dir", json.dumps({"directory_path": "."}), "read", "i1"),
                             ("submit_report", json.dumps(_REPORT), "bundled", "i2")])
            await _turn(main, fake, _declare(), _delegate(), bundled, _submit(), _check(), say("Reviewed."))
            row, child = _author(main)
            assert "only call of its step" in _output(child, "bundled")
            assert row["journal"]["calls"]["read"]["status"] == "done"
            assert "accepted" in _output(child, "report") and len(child.saved.turns) == 1
            assert _case(main)["next"] == "done"
    asyncio.run(go())


def test_resumed_author_does_not_inherit_report_or_open_steps(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            retry = call("delegate_task", {"unit": "task", "resume": True}, call_id="resume")
            report = {**_REPORT, "summary": "Verified stock on attempt 2."}
            await _turn(main, fake, _declare(), _delegate(), _todos(("Count stock.", "pending")), _submit(call_id="early"),
                        say("Ran out of time."), say("Left it there."), retry, _submit(report, call_id="report-2"),
                        _check(), say("Reviewed."))
            row, child = _author(main)
            resumed, reused = _author(main, 1)
            early = _output(child, "early")
            assert "unfinished steps" in early and "Count stock." in early
            assert "never accepted" in _detail(main, row) and row["report"] is None
            assert _case(main)["attempts"] == {"worker": 2, "runner": 1}
            assert resumed["expert"] == row["expert"] and reused is child
            assert "accepted" in _output(reused, "report-2")
            assert report["summary"] == _case(main)["receipts"]["worker"]["summary"]
            assert "next=done" in _output(main, "resume")
    asyncio.run(go())


@pytest.mark.parametrize("score", [-1, 1])
def test_frozen_expert_cannot_read_or_rate_unbound_drive_records(tmp_path, score):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            drive = main._fusion.drive
            source = await asyncio.to_thread(drive.put, "artifact", "inventory", "Inventory sample", body="There are 4 parts.")
            legacy = {"record": source.id, "score": score, "reason": "A forged claim about an unread record."}
            read = call("read_record", {"pointer": source.pointers[0]}, call_id="read")
            await _turn(main, fake, _declare(), _delegate(), read, _submit({**_REPORT, "ratings": [legacy]}),
                        _check(), say("Reviewed."))
            row, child = _author(main)
            tools = {item["name"] for item in fake.requests[2]["tools"]}
            assert "read_output" in tools and "read_record" not in tools
            denied = _output(child, "read")
            assert "no tool named 'read_record'" in denied and "There are 4 parts." not in denied
            assert _case(main)["next"] == "done" and row["report"] == "done"
            stats = await asyncio.to_thread(drive.stats, Retention())
            stored = await asyncio.to_thread(drive.get, source.id)
            assert stats["unrated"] == 0 and stats["ratings"] == {-1: 0, 0: 0, 1: 0} and stored.q == 0
    asyncio.run(go())


def test_frozen_first_packet_requires_a_report_with_evidence(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            await _turn(main, fake, _declare(), _delegate(), _submit(), _check(), say("Reviewed."))
            request = fake.requests[2]
            prompt = _prompt(request)
            assert prompt.startswith("@@FPACK v1") and prompt.endswith("@@END")
            assert "Finish with submit_report including actual evidence." in prompt
            assert "a plain message is also fine" not in prompt
            manifest = next(item for item in request["tools"] if item["name"] == "submit_report")
            assert manifest["parameters"] == REPORT_DECLARATION["parameters"]
            assert _case(main)["next"] == "done"
    asyncio.run(go())


def test_report_gate_off_refuses_dispatch_instead_of_using_plain_text(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            main.manager.settings.fusion_gates["report"] = False
            await _turn(main, fake, _declare(), _delegate(), say("No dispatch."))
            for request in fake.requests:
                assert {item["name"] for item in request["tools"]}.isdisjoint({"submit_report", "delegate_task"})
            assert "Frozen execution is unavailable" in fake.requests[0]["instructions"]
            assert not main.agents and not main._fusion.registry.plans
    asyncio.run(go())


def test_unbound_legacy_expert_cannot_bypass_the_report_requirement(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            legacy = call("delegate_task", {"scope": "inventory.txt", "model": WORKER, "role": "worker",
                                          "task": "Read totals."}, call_id="legacy")
            await _turn(main, fake, _declare(), legacy, say("No dispatch."))
            assert "Legacy briefs cannot execute" in _output(main, "legacy")
            assert not main.agents and not main._fusion.registry.plans and main._fusion.registry.calls == 0
    asyncio.run(go())


@pytest.mark.parametrize("step_limit", [False, True])
def test_failed_or_over_budget_expert_returns_no_report_and_is_not_retried(tmp_path, step_limit):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            if step_limit:
                _manual_steps(main)
            worker = call("list_dir", {"directory_path": "."}, call_id="read") if step_limit else fail("bad_request")
            await _turn(main, fake, _declare(), _delegate(), worker, say("Reviewed."), say("Not verified."))
            row, _ = _author(main)
            expert = main.agents[row["expert"]]
            assert expert.record.status == ("interrupted" if step_limit else "failed")
            case = _case(main)
            assert case["attempts"] == {"worker": 1} and not case["receipts"] and row["report"] is None
            assert "Fusion Drive report" not in _output(main, "delegate")
            drive = main._fusion.drive
            assert not await asyncio.to_thread(_kept, drive, "report")
            brief, = await asyncio.to_thread(_kept, drive, "brief")
            assert not brief.open
    asyncio.run(go())


def test_devin_report_has_its_own_early_end_reason(tmp_path, monkeypatch):
    original = AcpRun.dispatch
    delivered = []

    async def report_from_fake(self, method, params):
        # The fake process has a scripted read, not a report action. Reuse its real MCP envelope.
        if method == "tools/call" and params.get("name") == "read_file":
            manifest = (await original(self, "tools/list", {}))["tools"]
            schema = next(item["inputSchema"] for item in manifest if item["name"] == "submit_report")
            assert schema == REPORT_DECLARATION["parameters"] and self._allows_tool(PREFIX + "submit_report", _REPORT)
            result = await original(self, method, {**params, "name": "submit_report", "arguments": _REPORT})
            delivered.append(result)
            return result
        return await original(self, method, params)

    monkeypatch.setattr(AcpRun, "dispatch", report_from_fake)

    async def go():
        _identity_folder()
        harness = make_guarded_engine(tmp_path)
        core, model, _, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            await until(lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20)
            core.settings.fusion_gates = _gates(*_ACTIVE)
            core.settings.fusion_main = MAIN
            core.settings.fusion_workers = [DEVIN]
            core.settings.fusion_light = LIGHT
            cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}))["id"]
            main = core._by_cid[cid].controller
            await _turn(main, model, _declare(), _delegate(task="[fusion-read] Check stock."), _check(), say("Reviewed."))
            row, child = _author(main)
            assert row["model"] == DEVIN and len(delivered) == 1 and "accepted" in delivered[0]["content"][0]["text"]
            assert child.last_turn_end.reason == "report" and not child.saved.plan and child.mode == "auto"
            assert "next=done" in _output(main, "delegate") and len(child.saved.turns) == 1
        finally:
            await core.shutdown()
    asyncio.run(go())
