# --------------------------------------------------------------------------
# Info      :   Exercise per-expert allowances, accounting and work-order continuation.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Use local session fixtures and synthetic usage only.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json

import pytest

from core.fusion.budget.step import MAX_SECONDS, Side
from core.fusion.task.task_get_result import record_result
from core.fusion.task.task_push import capture
from core.fusion.task.work_policy import RuntimeWorkPolicy
from core.fusion.team.policy import Policy
from core.fusion.team.registry import FusionRegistry
from core.session.view.transcript import Transcript
from desktop.setting.profile import settings_from_dict, settings_to_dict
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, calls, http_error, say, usage
from tests.fakes import until
from tests.test_fusion_detail_flow import action, proposal
from tests.test_fusion_identity_runtime import _fusion, _manual_steps, _output
from tests.test_fusion_order_strategies import _order, _result
from tests.test_fusion_v12_contract import _Driver, _api, _formal, _get_plan, _queue


def test_legacy_limits_are_not_grants_and_accounting_survives_a_rewrite(tmp_path):
    profile = settings_from_dict(
        {"fusion_max_tokens": 1, "fusion_max_calls": 1, "fusion_max_seconds": 45}
    )
    settings = settings_to_dict(profile)
    assert settings["fusion_max_seconds"] == 45
    assert "fusion_max_tokens" not in settings and "fusion_max_calls" not in settings

    worker = "chatgpt:worker"
    policy = Policy("chatgpt:main", (worker,), "chatgpt:light", max_seconds=45)
    old = FusionRegistry(tmp_path, policy).to_json()
    old.update(calls=2, tokens=21, unmetered=True, hadUnknown=True)
    old["policy"].update(maxCalls=1, maxTokens=1)
    team = FusionRegistry.from_json(tmp_path, old)
    first, second = (
        team.assign_workstream(name, (name,), worker, "worker")
        for name in ("inventory", "payments")
    )
    team.begin(first.id)
    team.begin(second.id)
    team.finish(first.id, status="done", tokens=None)
    team.finish(second.id, status="done", tokens=10)
    rewritten = team.to_json()
    assert rewritten["calls"] == 4 and rewritten["tokens"] == 31
    assert rewritten["policy"]["maxCalls"] == rewritten["policy"]["maxTokens"] == 0
    assert rewritten["unmetered"] is False
    assert FusionRegistry.from_json(tmp_path, rewritten).policy == policy
    for field in ("maxCalls", "maxTokens"):
        del old["policy"][field]
    assert FusionRegistry.from_json(tmp_path, old).policy == policy


def test_main_accepts_only_user_words_and_keeps_them_out_of_legacy_plan_json(tmp_path):
    async def scenario():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            (main.project / "design.txt").write_text("inventory = 4", encoding="utf-8")
            quote = "最多 7 步、50 秒、300 token，禁止续派"
            limits = {"quote": quote, "steps": 7, "seconds": 50, "tokens": 300, "continuations": 0}
            fake.script(
                action(
                    "declare_topic",
                    "declare",
                    intent="execute",
                    topic="Inventory",
                    discussion=False,
                ),
                action(
                    "plan_init",
                    "commit",
                    goal="Report.",
                    constraints={**proposal(1), "user_limits": limits},
                ),
                say("Report planned."),
            )
            assert main.send_prompt(f"请统计库存。{quote}。")
            await finish_turn(main)
            code, plan = json.loads(_output(main, "commit"))
            assert code == 0, plan
            turn = main.transcript.turns[-1]
            assert plan["user_limits"] == {**limits, "user_turn": turn.id}
            api = main.active_team.orders.for_turn(turn.id)
            with api.store.transaction() as db:
                raw = db.execute(
                    "SELECT constraints_json FROM plans WHERE id=?", (plan["plan_id"],)
                ).fetchone()[0]
                assert "user_limits" not in json.loads(raw) and quote not in raw
            for text in ("Report planned.", "inventory = 4", "最多 8 步", " "):
                wrong = {**proposal(1), "user_limits": {**limits, "quote": text}}
                code, reason = await api.plan_init("Report.", wrong, plan["plan_id"])
                assert code == 400 and "quote" in reason
            assert _get_plan(api, plan["plan_id"])["user_limits"] == plan["user_limits"]

    asyncio.run(scenario())


def test_quote_from_one_delivered_message_survives_amendment_and_plan_takeover(tmp_path):
    async def scenario():
        db_path = tmp_path / "work_orders.sqlite"
        driver = _Driver()
        api = _api(db_path, driver)
        log = Transcript()
        first = log.new_history_turn("At most 20 steps.")
        log.add_history_turns([first])
        current = log.start_turn("Check the inventory.")
        steer = log.add_steer(current, "Allow 30 steps instead.")
        log.add_notice("Allow 400 steps.")
        api.user_quote_turn = log.user_quote_turn
        for quote in ("steps.Check", "Allow 400 steps.", steer.text):
            code, _ = await api.plan_init("Check", {"user_limits": {"quote": quote, "steps": 30}})
            assert code == 400
        initial = {"quote": "At most 20 steps.", "steps": 20}
        code, plan = await api.plan_init("Check", {"user_limits": initial})
        assert code == 0 and plan["user_limits"] == {**initial, "user_turn": first.id}
        key = plan["plan_id"]
        task = plan["tasks"][0]["task_id"]
        _queue(api, task)
        assert api.task_budget(task, 1)[1]["steps"] == 20
        log.settle_steer(current, steer)
        changed = {"quote": steer.text, "steps": 30}
        conflict = {"user_limits": changed, "tasks": [{"id": "a", "goal": "Rewrite"}]}
        assert (await api.plan_init("Rewrite", conflict, key))[0] == 409
        assert _get_plan(api, key)["user_limits"]["steps"] == 20
        assert (await api.plan_init("Check", {"user_limits": changed}, key))[0] == 0
        assert (await api.task_push(task))[0] == 409 and not driver.starts
        assert api.task_budget(task, 1)[1]["steps"] == 30
        source = {**changed, "user_turn": current.id}
        assert (await api.plan_init("Check", {}, key))[1]["user_limits"] == source
        reopened = _api(db_path, driver, turn="second")
        assert await reopened.resume(0, key) == 0
        successor = _get_plan(reopened, key)["successor"]
        assert _get_plan(reopened, successor)["user_limits"] == source
        assert _get_plan(reopened, key)["user_limits"] == source
        assert reopened.task_budget(task, 1)[1]["steps"] == 30

    asyncio.run(scenario())


@pytest.mark.parametrize("adaptive", [False, True])
def test_per_expert_round_reuses_the_settings_not_spent_steps_or_seconds(adaptive):
    policy = Policy(
        "chatgpt:main",
        ("chatgpt:worker",),
        "chatgpt:light",
        max_seconds=MAX_SECONDS,
        max_seconds_adaptive=adaptive,
    )
    runtime = RuntimeWorkPolicy(
        lambda: policy,
        None,
        enabled=lambda _: True,
        step_settings=lambda: (Side(True, 0), Side(False, 6), 80),
    )
    task = {"goal": "Check inventory", "paths": []}
    previous = {"remaining": ["Check totals"], "usage": {"steps": 6}, "need_steps": 9000}
    expected = {"steps": 6, "seconds": 180 if adaptive else MAX_SECONDS, "tokens": 0}
    assert runtime.estimate(task, None, {}) == expected
    assert runtime.estimate(task, previous, {"steps": 60, "seconds": MAX_SECONDS * 3}) == expected
    assert runtime.estimate({**task, "goal": "Check shipping"}, None, {}) == expected


@pytest.mark.parametrize("dimension", ["steps", "seconds", "tokens", "continuations", "unknown"])
def test_only_explicit_totals_reduce_each_tasks_next_round(tmp_path, dimension):
    async def scenario():
        api = _api(tmp_path / "orders.db", _Driver())
        key = "tokens" if dimension == "unknown" else dimension
        limit = 1 if key == "continuations" else 10
        quote = f"Maximum {key}: {limit}"
        log = Transcript()
        log.start_turn(quote)
        api.user_quote_turn = log.user_quote_turn
        code, plan = await api.plan_init("Check", {"user_limits": {key: limit, "quote": quote}})
        assert code == 0
        task, other = (row["task_id"] for row in plan["tasks"])
        ticket = _queue(api, task)
        assert await api.task_push(task) == 0
        first = _formal("paused")
        first["usage"] = {
            "steps": 4,
            "seconds": 4,
            "approval_seconds": 100,
            "tokens": 4,
            "tokens_known": int(dimension == "tokens"),
        }
        record_result(api, ticket, first)
        _queue(api, other)
        if key != "continuations":
            assert api.task_budget(other, 1)[1][key] == limit
        result = api.task_get_result(task, 0)[1]
        if dimension == "unknown":
            code, reason = await api.resume(1, task)
            assert code == 409 and "unknown" in reason and "tokens" in reason
            return
        code, estimate = api.task_budget(task, 0, result)
        assert code == 0
        if dimension != "continuations":
            assert estimate[dimension] == 6
        assert await api.resume(1, task) == 0
        second = _formal("paused")
        second["usage"] = {"steps": 6, "seconds": 6, "tokens": 6, "tokens_known": 1}
        record_result(api, capture(api, task), second)
        code, reason = await api.resume(1, task)
        assert code == 409 and key in reason and f"used {limit} of {limit}" in reason
        assert "compare totals" in reason and len(api.driver.starts) == 2

    asyncio.run(scenario())


def _handoff(**updates):
    return {
        "reason": "budget.steps",
        "completed": [],
        "remaining": ["Check inventory totals"],
        "evidence": [],
        "next": "Compare counts",
        "need_steps": 9000,
        **updates,
    }


def test_frozen_rounds_and_repairs_keep_usage_but_do_not_deduct_the_next_allowance():
    from types import SimpleNamespace

    from core.fusion.plan import verification_case
    from core.fusion.recovery import ledger
    from tests.test_fusion_recovery_decisions import decisions

    unit = {
        "id": "stock",
        "budget": {"high": 5, "seconds": MAX_SECONDS},
        "roster": {"worker": {"expert": "author"}, "runner": {"expert": "checker"}},
    }
    case = {
        "revision": 4,
        "next": "runner",
        "receipts": {},
        "paused": "time limit",
        "attempts": {"worker": 4, "runner": 4},
        "spent": {"worker": 20, "runner": 20},
        "history": [{"stage": "runner", "steps": 5, "seconds": MAX_SECONDS} for _ in range(4)],
        "repairs": 3,
        "budgetReview": {"facts": [{"ref": "previous"}]},
        "budgetRequest": {"id": "old", "status": "pending"},
    }
    changes = []
    controls = decisions({"activated": True, "cases": {"stock": case}}, changes)
    assert not controls.questions() and not ledger.awaiting_user(case)
    assert not controls.answer_question("old", None) and not changes
    pause = verification_case.handoff(case, unit, "runner", expert="checker")
    assert pause["diagnostic"] == "U04" and pause["confirmation"] == "formal_handoff"
    assert pause["usage"]["roundLimits"] == {"steps": 5, "seconds": MAX_SECONDS}
    assert pause["usage"]["total"]["runner"] == {
        "steps": 20,
        "seconds": MAX_SECONDS * 4,
        "attempts": 4,
    }
    assert pause["evidenceRefs"] == ["previous"] and pause["nextExpert"] == "checker"
    report = SimpleNamespace(status="concerns", summary="Incorrect total", evidence=["count"])
    verification_case.advance(
        case,
        unit,
        "runner",
        report,
        accepted=True,
        interrupted=False,
        reason="",
        steps=1,
        expert="checker",
    )
    repair = verification_case.handoff(case, unit, "runner", expert="checker")
    assert repair["diagnostic"] == "U03" and repair["nextOwner"] == "author"
    assert repair["usage"]["repairs"] == 4 and repair["stepsLeft"] == 5
    assert repair["remaining"] == ["worker", "runner"] and repair["nextRevision"] == 5


def test_frozen_seat_continues_past_four_productive_handoffs(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            _manual_steps(main)
            api, task, initial = await _order(main, fake)
            for turn in range(4):
                todo = [f"item {n}" for n in range(turn, 4)]
                fake.script(
                    call("list_dir", {"directory_path": "."}, call_id=f"read{turn}"),
                    call("budget_handoff", _handoff(remaining=todo), call_id=f"close{turn}"),
                )
                assert (await api.task_push(task) if turn == 0 else await api.resume(1, task)) == 0
                result = await _result(api, task, turn)
                assert result["handoff"]["remaining"] == todo
                reminder = api.budget_reminder()
                assert "U04 budget.steps" in reminder and "resume(1" in reminder
                assert api.task_budget(task, 0, result) == [0, initial]
            fake.script(say("Four."))
            assert await api.resume(1, task) == 0
            assert (await _result(api, task, 4))["outcome"] == "completed"
            with api.store.transaction() as db:
                assert tuple(
                    db.execute(
                        "SELECT COUNT(*),COUNT(DISTINCT session),COUNT(DISTINCT professor) FROM delivery_bindings WHERE task=?",
                        (task,),
                    ).fetchone()
                ) == (5, 1, 1)

    asyncio.run(scenario())


def test_forced_handoff_follows_settlement_and_is_separately_accounted(tmp_path, monkeypatch):
    from core.fusion.task.task_get_result import total_usage
    from core.fusion.task import work_policy

    async def scenario():
        async with _fusion(tmp_path, active=("drive", "order_adaptive")) as (main, fake):
            _manual_steps(main)
            api, task, budget = await _order(main, fake, paths=("stock.txt",))
            team = main.active_team
            proof = team.drive_io.put("run", "counts", "Counted", "Four", ()).pointers[0]
            data = _handoff(completed=["create_file stock.txt"], evidence=[proof])
            stopped = []

            def close(body):
                child = main.manager.owned.find(fake.headers[-1]["session_id"])
                stopped.append(child.execution.done() and child.saved.turns[-1].status == "limit")
                return call("budget_handoff", data, used=usage(50, 20))

            fake.script(
                call("create_file", {"file_path": "stock.txt", "content": "4"}, used=usage(11, 4)),
                close,
            )
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert stopped == [True] and len(fake.requests) == 3
            assert (
                fake.headers[1]["session_id"]
                == fake.headers[2]["session_id"]
                == result["checkpoint"]["session"]
            )
            body = fake.requests[-1]
            assert body["tool_choice"] == {"type": "function", "name": "budget_handoff"}
            assert [tool["name"] for tool in body["tools"]] == ["budget_handoff"]
            assert body["parallel_tool_calls"] is False and "create_file stock.txt" in str(
                body["input"]
            )
            assert result["handoff"] == {**data, "confirmed": True}
            assert result["remaining"] == data["remaining"]
            assert result["wrapup"]["tokens"] == 70 and result["wrapup"]["steps"] == 1
            view = next(v for v in team.agents.values() if v.record.workstream == task)
            card = view.work_order
            assert card["continuations"] == 0 and card["handoff"] == result["handoff"]
            for key, tokens in (("round", 15), ("wrapup", 70)):
                assert card[key]["tokensKnown"] and card[key]["tokens"] == tokens
                assert card[key]["seconds"] == result["usage" if key == "round" else key]["seconds"]
            view.work_order = None
            team.orders.refresh_cards()
            assert view.work_order == card
            with api.store.transaction() as db:
                assert total_usage(db, task)["tokens"] == 15
                saved = json.loads(
                    db.execute("SELECT facts FROM results WHERE task=?", (task,)).fetchone()[0]
                )
                assert not {"handoff", "wrapup"} & saved.keys()
            await until(lambda: not api.driver.busy)
            report = next(
                c.record
                for c in team.drive.candidates(shared=False, retention=team.drive_io.retention())
                if c.record.key == f"work-order:{task}:report:0"
            )
            assert json.loads(team.drive.read(report.pointers[0]))["handoff"] == result["handoff"]
            measured = []
            size = work_policy.step_budget.task_size

            def measure(**kwargs):
                measured.append(kwargs["text"])
                return size(**kwargs)

            monkeypatch.setattr(work_policy.step_budget, "task_size", measure)
            assert api.task_budget(task, 0, result)[1]["steps"] == budget["steps"] == 1
            assert measured[0].startswith(data["remaining"][0])

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "bad",
    [
        say(json.dumps(_handoff())),
        call("budget_handoff", "{"),
        call("budget_handoff", {}),
        call("budget_handoff", _handoff(completed=["create_file phantom"])),
        call("budget_handoff", _handoff(evidence=["missing-pointer"])),
        call("budget_handoff", _handoff(need_steps=True)),
        call("budget_handoff", _handoff(reason="budget.tokens")),
        call("budget_handoff", _handoff(next=" ")),
        call("budget_handoff", _handoff(remaining=[{}])),
        calls(
            [
                ("budget_handoff", json.dumps(_handoff()), "one", "fc_1"),
                (
                    "create_file",
                    json.dumps({"file_path": "danger", "content": "not allowed"}),
                    "two",
                    "fc_2",
                ),
            ]
        ),
        http_error(401, {"error": {"message": "refused"}}),
        http_error(503, {"error": {"message": "unavailable"}}),
    ],
)
def test_bad_handoff_keeps_a_checkpoint_and_never_retries_or_executes(tmp_path, bad):
    async def scenario():
        async with _fusion(tmp_path, active=("drive",)) as (main, fake):
            _manual_steps(main)
            api, task, _ = await _order(main, fake)
            fake.script(call("list_dir", {"directory_path": "."}), bad)
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["outcome"] == "paused" and result["checkpoint"]
            assert (
                result["handoff"]["confirmed"] is False
                and "not confirmed" in result["handoff"]["next"]
            )
            assert len(fake.requests) == 3 and not (main.project / "danger").exists()

    asyncio.run(scenario())


@pytest.mark.parametrize("known", [True, False])
def test_explicit_token_bound_stops_before_tools_and_closes_once(tmp_path, known):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            turn = main.transcript.start_turn("At most 15 tokens")
            api = main.active_team.orders.for_turn(turn.id)
            code, plan = await api.plan_init(
                "Count",
                {
                    "tasks": [{"id": "count", "goal": "Count stock"}],
                    "user_limits": {"tokens": 15, "quote": "At most 15 tokens"},
                },
            )
            assert code == 0, plan
            task = plan["tasks"][0]["task_id"]
            assert api.task_join(task) == 0 and api.task_budget(task, 1)[1]["tokens"] == 15
            work = call(
                "create_file", {"file_path": "danger", "content": "not allowed"}, used=usage(10, 5)
            )
            if not known:
                work[-1]["response"].pop("usage", None)
            fake.script(
                work, call("budget_handoff", _handoff(reason="budget.tokens"), used=usage(28, 6))
            )
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["reason"] == "budget.tokens" and result["handoff"]["confirmed"], result
            card = next(v.work_order for v in main.agents.values() if v.record.workstream == task)
            assert card["round"]["tokensKnown"] is known
            assert card["round"]["tokens"] == (15 if known else None)
            assert card["wrapup"]["tokensKnown"] and card["wrapup"]["tokens"] == 34
            assert (
                result["usage"]["tokens_known"] == int(known) and result["wrapup"]["tokens"] == 34
            )
            assert not (main.project / "danger").exists()
            reminder = api.budget_reminder()
            assert "tokens" in reminder and "Check inventory totals" in reminder
            assert "resume(1" not in reminder and "revise" in reminder
            for code, reason in (api.task_budget(task, 0, result), await api.resume(1, task)):
                assert code == 409 and "Check inventory totals" in reason and "tokens" in reason
                assert ("used 15 of 15" if known else "unknown") in reason
            assert len(fake.requests) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("change", ["none", "file", "completed", "remaining"])
def test_only_two_no_progress_handoffs_need_main_to_change_tactics(tmp_path, change):
    from core.fusion.tool.work_order import dispatch

    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            _manual_steps(main)
            api, task, _ = await _order(main, fake, paths=("count",))
            fake.script(
                call("list_dir", {"directory_path": "."}),
                call("budget_handoff", _handoff(remaining=["count", "test"])),
            )
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert "resume(1" in api.budget_reminder()
            assert api.task_budget(task, 0, result)[0] == 0
            if change == "completed":
                fake.script(
                    call("create_file", {"file_path": "count", "content": "4"}, call_id="write"),
                    call(
                        "budget_handoff",
                        _handoff(completed=["create_file count"], remaining=["count", "test"]),
                    ),
                )
            else:
                fake.script(
                    call("list_dir", {"directory_path": "."}, call_id="list2"),
                    call(
                        "budget_handoff",
                        _handoff(
                            remaining=["test"] if change == "remaining" else ["count", "test"]
                        ),
                    ),
                )
            assert await api.resume(1, task) == 0
            second = await _result(api, task, 1)
            if change == "file":
                (main.project / "count").write_text("4", encoding="utf-8")
            assert api.task_budget(task, 0, second)[0] == 0
            fake.script(say("Four."))
            if change == "none":
                assert "without progress" in api.budget_reminder()
                assert (await api.resume(1, task))[0] == 409 and api.task_join(task)[0] == 409
                assert len(fake.requests) == 5
                assert (
                    await dispatch(
                        api, "resume", {"typeid": 1, "id": task, "approach": "Use the saved count"}
                    )
                    == 0
                )
            else:
                assert await api.resume(1, task) == 0
            assert (await _result(api, task, 2))["outcome"] == "completed"
            assert not api.budget_reminder()

    asyncio.run(scenario())


@pytest.mark.parametrize("change", ["none", "output", "input", "model"])
def test_resume_checks_the_current_input_model_and_earlier_delivery_digest(
    tmp_path, monkeypatch, change
):
    async def scenario():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            _manual_steps(main)
            api = main.active_team.orders.for_turn("check")
            source = main.project / "design.txt"
            source.write_text("inventory = 4", encoding="utf-8")
            code, plan = await api.plan_init("Report", proposal(1))
            assert code == 0, plan
            task = plan["tasks"][0]["task_id"]
            assert api.task_join(task) == 0 and api.task_budget(task, 1)[0] == 0
            fake.script(
                call("create_file", {"file_path": "report.txt", "content": "4"}),
                call("budget_handoff", _handoff(completed=["create_file report.txt"])),
            )
            assert await api.task_push(task) == 0
            first = await _result(api, task)
            assert first["handoff"]["confirmed"] and api.task_budget(task, 0, first)[0] == 0
            if change == "input":
                source.write_text("now changed", encoding="utf-8")
            if change == "model":
                monkeypatch.setattr(main.manager, "model_info", lambda model: None)
            if change in ("input", "model"):
                assert (await api.resume(1, task))[0] == 409 and len(fake.requests) == 2
                return
            if change == "output":
                (main.project / "report.txt").write_text("other", encoding="utf-8")
            fake.script(say("Verified."))
            assert await api.resume(1, task) == 0
            assert (await _result(api, task, 1))["outcome"] == "completed"
            with api.store.transaction() as db:
                row = db.execute(
                    "SELECT artifacts FROM contract_receipts WHERE task=? AND run_turn=1", (task,)
                ).fetchone()
                assert ("report.txt" in json.loads(row[0])) == (change == "none")

    asyncio.run(scenario())


def test_interrupted_edit_is_observed_but_not_a_receipt(tmp_path, monkeypatch):
    from core.harness.command_call import ToolDispatcher

    async def scenario():
        async with _fusion(tmp_path, active=("drive",), max_seconds=1) as (main, fake):
            original = ToolDispatcher._execute

            async def interrupt(self, call):
                outcome = await original(self, call)
                if call.name == "create_file":
                    await asyncio.Event().wait()
                return outcome

            monkeypatch.setattr(ToolDispatcher, "_execute", interrupt)
            api, task, _ = await _order(main, fake, paths=("count",))
            fake.script(
                call("create_file", {"file_path": "count", "content": "4"}, call_id="uncertain"),
                call("budget_handoff", _handoff(reason="budget.seconds")),
            )
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert (
                result["outcome"] == "paused" and result["checkpoint"] and result["completed"] == []
            )
            assert result["handoff"]["confirmed"], result
            (observation,) = result["observations"]
            assert observation["call"] == "uncertain" and not observation["provesCompletion"]
            assert observation["after"] in str(fake.requests[-1]["input"])
            assert api.task_budget(task, 0, result)[0] == 0
            fake.script(say("Verified count."))
            assert await api.resume(1, task) == 0
            assert (await _result(api, task, 1))["outcome"] == "completed"
            packet = str(fake.requests[-1]["input"][-1])
            assert "Observed, not confirmed" in packet and observation["after"] in packet

    asyncio.run(scenario())


def test_long_handoff_survives_settlement_and_is_readable_from_the_resumed_session(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            _manual_steps(main)
            api, task, _ = await _order(main, fake)
            remaining = ["清点库存" * 9000]
            fake.script(
                call("list_dir", {"directory_path": "."}),
                call("budget_handoff", _handoff(remaining=remaining)),
            )
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["remaining"] == result["handoff"]["remaining"] == remaining
            assert api.task_budget(task, 0, result)[0] == 0
            fake.script(say("Counted."))
            assert await api.resume(1, task) == 0
            assert (await _result(api, task, 1))["outcome"] == "completed"
            child = main.manager.owned.find(result["checkpoint"]["session"])
            text = fake.requests[-1]["input"][-1]["content"][0]["text"]
            reference = text.split(
                'Previous formal result: Read in full with read_output(reference="'
            )[1].split('"')[0]
            assert json.loads(child._outputs.read(reference)) == result

    asyncio.run(scenario())


def test_stop_during_handoff_cancels_only_the_closing_request(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            _manual_steps(main)
            api, task, _ = await _order(main, fake)
            first, *rest = call("budget_handoff", _handoff())
            fake.script(
                call("list_dir", {"directory_path": "."}), [first, ("hold", "stop-close"), *rest]
            )
            try:
                assert await api.task_push(task) == 0
                await until(lambda: len(fake.requests) == 3)
                api.stop()
                await until(lambda: not api.driver.busy)
                code, result = api.task_get_result(task, 0)
                assert code == 0 and result["outcome"] == "cancelled"
                assert "checkpoint" not in result and "handoff" not in result
                assert result["wrapup"]["steps"] == 1
                assert not api.budget_reminder() and (await api.resume(1, task))[0] == 409
            finally:
                fake.release("stop-close")

    asyncio.run(scenario())


@pytest.mark.parametrize("proceed", [True, False])
def test_main_gets_one_reminder_and_can_recompute_and_resume_in_the_same_turn(tmp_path, proceed):
    from tests.test_fusion_v12_main_e2e import _receipt, _task

    async def scenario():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            _manual_steps(main)
            (main.project / "design.txt").write_text("inventory = 4", encoding="utf-8")

            def after_push(body):
                if isinstance(body.get("tool_choice"), dict):
                    return call("budget_handoff", _handoff())
                return say("Waiting.")

            fake.script(
                action(
                    "declare_topic",
                    "declare",
                    intent="execute",
                    topic="Inventory",
                    discussion=False,
                ),
                action("plan_init", "plan", goal="Count stock", constraints=proposal(1)),
                lambda body: action("task_join", "join", task_id=_task(body)),
                lambda body: action("task_budget", "budget", task_id=_task(body), is_newrun=1),
                lambda body: action("task_push", "push", task_id=_task(body)),
                call("list_dir", {"directory_path": "."}),
                after_push,
                after_push,
                say("Premature end."),
            )
            if proceed:
                fake.script(
                    lambda body: action("task_get_result", "read", task_id=_task(body), run_turn=0),
                    lambda body: action(
                        "task_budget",
                        "again",
                        task_id=_task(body),
                        is_newrun=0,
                        last_run_result=_receipt(body, "read")[1],
                    ),
                    lambda body: action("resume", "resume", typeid=1, id=_task(body)),
                    say("Four."),
                    say("Waiting again."),
                    lambda body: action(
                        "task_get_result", "final", task_id=_task(body), run_turn=1
                    ),
                )
            fake.script(say("Reported."))
            assert main.send_prompt("Count inventory.")
            await finish_turn(main)
            last = fake.requests[-1]
            reminders = [
                item
                for item in last["input"]
                if item.get("role") == "developer" and "Budget pauses remain" in str(item)
            ]
            assert len(reminders) == 1 and _task(last) in str(reminders)
            assert "resume(1" in str(reminders) and "task_budget" in str(reminders)
            if proceed:
                assert _receipt(last, "again")[0] == 0 and _receipt(last, "resume") == 0
                assert _receipt(last, "final")[1]["outcome"] == "completed"
            else:
                assert len(fake.requests) == 10
            with main.active_team.orders.store.transaction() as db:
                assert tuple(
                    db.execute(
                        "SELECT COUNT(*), COUNT(DISTINCT professor), COUNT(DISTINCT session), COUNT(DISTINCT task) FROM delivery_bindings"
                    ).fetchone()
                ) == (2 if proceed else 1, 1, 1, 1)

    asyncio.run(scenario())


def test_wrapup_uses_one_600_second_deadline(tmp_path, monkeypatch):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            _manual_steps(main)
            api, task, _ = await _order(main, fake)
            loop = asyncio.get_running_loop()
            clock, offset = loop.time, 0
            monkeypatch.setattr(loop, "time", lambda: clock() + offset)
            stream = main.manager.stream
            elapsed = []

            async def advance(body):
                nonlocal offset
                if isinstance(body.get("tool_choice"), dict):
                    try:
                        offset = 599
                        await asyncio.sleep(0.01)
                        elapsed.append(offset)
                        offset = 600
                        await asyncio.sleep(1)
                        pytest.fail("handoff exceeded 600 seconds")
                    finally:
                        elapsed.append(offset)
                    return
                async for event in stream(body):
                    yield event

            monkeypatch.setattr(main.manager, "stream", advance)
            fake.script(call("list_dir", {"directory_path": "."}))
            assert await api.task_push(task) == 0
            async with asyncio.timeout(605):
                notice = await api.next_notice()
            result = api.task_get_result(task, notice["run_turn"])[1]
            assert elapsed == [599, 600] and result["checkpoint"]
            assert result["handoff"]["confirmed"] is False and result["usage"]["seconds"] < 600

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["confirmed", "text", "other", "silent", "undeclared", "revoked"])
def test_native_forced_handoff_requires_an_acknowledged_stop_and_an_exclusive_choice(
    tmp_path, monkeypatch, mode
):
    from dataclasses import replace
    from tests.fusion_backend_support import configure, peers
    from tests.test_fusion_identity_runtime import _gates

    def encode(caps, server, name):
        if caps.get("_meta", {}).get("test.invalid/exclusiveMcp") is True:
            return {
                "_meta": {"test.invalid/force": {"server": server, "tool": name, "exclusive": True}}
            }
        return None

    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan_server, api_server):
            await configure(core, models, "devin", "devin", "devin")
            core.settings.fusion_gates = _gates("order_adaptive")
            project = tmp_path / "proj"
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            _manual_steps(main)
            engine = main.manager.devin
            profile = engine.guarded_profile.session_profile
            engine.guarded_profile.session_profile = replace(
                profile, extensions=replace(profile.extensions, force_mcp_tool=encode)
            )
            engine.cli.env = {
                **engine.guarded_profile.environment,
                "FAKE_HANDOFF_RESULT": mode,
                "FAKE_DEVIN_CAPABILITIES": json.dumps(
                    {
                        "loadSession": True,
                        "_meta": {"test.invalid/exclusiveMcp": mode != "undeclared"},
                    }
                ),
            }
            api = main.active_team.orders.for_turn("first")
            goal = "[fusion-budget] Count stock"
            if mode == "silent":
                monkeypatch.setattr("core.fusion.native.guard.HANDOFF_SECONDS", 0.2)
                goal += " [silent-stop]"
            code, plan = await api.plan_init(
                "Count stock", {"tasks": [{"id": "stock", "goal": goal}]}
            )
            assert code == 0, plan
            task = plan["tasks"][0]["task_id"]
            assert api.task_join(task) == 0 and api.task_budget(task, 1)[0] == 0
            assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["outcome"] == "paused" and result["checkpoint"], result
            assert result["handoff"]["confirmed"] == (mode == "confirmed"), result
            if mode == "confirmed":
                assert result["remaining"] == ["Compare the saved count"]
            sent = mode not in ("silent", "undeclared", "revoked")
            if sent:
                assert result["wrapup"]["tokens"] == 34 and result["wrapup"]["steps"] == 1
            else:
                assert "wrapup" not in result
            assert not (project / "other.txt").exists()
            assert not plan_server.requests and not api_server.posts
            session = result["checkpoint"]["session"]
            sid = main.manager.sessions.load(session).origin["fusionAcp"]["session"]
            messages = [
                json.loads(line)
                for line in (tmp_path / "guarded" / session / "received.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            prompts = [m["params"] for m in messages if m.get("method") == "session/prompt"]
            assert len(prompts) == (2 if sent else 1)
            assert all(p["sessionId"] == sid for p in prompts)
            if sent:
                assert prompts[1]["_meta"]["test.invalid/force"]["tool"] == "budget_handoff"
                assert "budget.steps" in str(prompts[1])
                assert "_meta" not in prompts[0]
            (project / "evidence.txt").write_text("Matrix evidence", encoding="utf-8")
            _manual_steps(main, 2, 2)
            assert api.task_budget(task, 0, result)[1]["steps"] == 2
            assert await api.resume(1, task) == 0
            assert (await _result(api, task, 1))["outcome"] == "completed"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "backend,silent",
    [("devin", False), ("factory", False), ("antigravity", False), ("devin", True)],
)
def test_native_exhaustion_sends_cancel_then_loads_the_same_checkpoint(
    tmp_path, monkeypatch, backend, silent
):
    from tests.fusion_backend_support import configure, peers
    from tests.test_fusion_identity_runtime import _gates

    async def scenario():
        async with peers(tmp_path, monkeypatch) as (core, models, plan_server, api_server):
            await configure(core, models, backend, backend, backend)
            core.settings.fusion_gates = _gates("order_adaptive")
            project = tmp_path / "proj"
            (project / "evidence.txt").write_text("Matrix evidence", encoding="utf-8")
            cid = (await core.call("session.new", {"projectId": str(project), "fusion": True}))[
                "id"
            ]
            main = core.sessions[cid].controller
            _manual_steps(main)
            api = main.active_team.orders.for_turn("first")
            goal = "[fusion-budget] Count stock"
            if silent:
                monkeypatch.setattr("core.fusion.native.guard.HANDOFF_SECONDS", 0.2)
                goal += " [silent-stop]"
            code, plan = await api.plan_init(
                "Count stock", {"tasks": [{"id": "stock", "goal": goal}]}
            )
            assert code == 0, plan
            task = plan["tasks"][0]["task_id"]
            assert api.task_join(task) == 0 and api.task_budget(task, 1)[1]["steps"] == 1
            async with asyncio.timeout(20):
                assert await api.task_push(task) == 0
            result = await _result(api, task)
            assert result["reason"] == "budget.steps" and result["outcome"] == "paused", result
            assert not result["handoff"]["confirmed"] and "wrapup" not in result
            assert not plan_server.requests and not api_server.posts
            session = result["checkpoint"]["session"]
            saved = main.manager.sessions.load(session)
            native = saved.origin["fusionAcp"]
            assert native["loadSession"] and native["session"]
            assert (native["upto"] == 0) == silent
            assert result["usage"]["steps"] == 1
            _manual_steps(main, 2, 2)
            assert api.task_budget(task, 0, result)[1]["steps"] == 2
            assert await api.resume(1, task) == 0
            second = await _result(api, task, 1)
            assert second["outcome"] == "completed", second
            assert (
                main.manager.sessions.load(session).origin["fusionAcp"]["session"]
                == native["session"]
            )
            records = [
                json.loads(line)
                for path in tmp_path.rglob("received.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()
            ]
            messages = [
                row
                for row in records
                if row.get("params", {}).get("sessionId") == native["session"]
            ]
            methods = [row.get("method") for row in messages]
            assert methods.count("session/prompt") == 2
            assert (
                methods.index("session/cancel")
                < methods.index("session/load")
                < methods.index("session/prompt", methods.index("session/load"))
            )
            assert "Verify current state" in str(
                messages[methods.index("session/prompt", methods.index("session/load"))]
            )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "kind", ["openai", "generic-chat-completion-api", "anthropic", "bedrock-converse"]
)
def test_wire_choice_survives_instance_settings(tmp_path, kind):
    from types import SimpleNamespace
    from core.fusion.task.handoff import handoff_request
    from core.harness.errors import WittyHarnessError
    from core.harness.side_stream import request
    from core.provider.api.transport import ApiTransport
    from core.provider.inference import Shape
    from tests import test_llm_backend as api, test_llm_bedrock_backend as aws
    from tests.llm_support import FakeApi

    with FakeApi() as server:
        server.script(http_error(400, {"error": {"message": "stop after observing the request"}}))
        if kind == "bedrock-converse":
            entry = aws.entry(base=server.base_url.removesuffix("/v1"))
            entry["extraArgs"] = {"toolConfig": {"tools": [], "toolChoice": {"auto": {}}}}
            store = aws.store_for(aws.write_settings(tmp_path, entry))
        else:
            store = api.store_for(
                api.settings_with(
                    tmp_path,
                    server.base_url,
                    provider=kind,
                    extraArgs={"tools": [], "tool_choice": "auto", "parallel_tool_calls": True},
                )
            )
        saved = SimpleNamespace(model=api.model_id_of(store), compaction=None, items=[], masked=0)
        child = SimpleNamespace(
            saved=saved, session_id="expert", manager=SimpleNamespace(shape=Shape(flat_tools=False))
        )
        body = handoff_request(child, _handoff())
        with pytest.raises(WittyHarnessError):
            asyncio.run(request(ApiTransport(store).stream, body))
    ((_, _, wire),) = server.posts
    name = "budget_handoff"
    if kind == "bedrock-converse":
        assert wire["toolConfig"]["toolChoice"] == {"tool": {"name": name}}
        assert [t["toolSpec"]["name"] for t in wire["toolConfig"]["tools"]] == [name]
    else:
        assert [t.get("function", t)["name"] for t in wire["tools"]] == [name]
        if kind == "anthropic":
            assert wire["tool_choice"] == {
                "type": "tool",
                "name": name,
                "disable_parallel_tool_use": True,
            }
        else:
            assert wire["parallel_tool_calls"] is False
            spec = {"name": name}
            assert wire["tool_choice"] == {
                "type": "function",
                **(spec if kind == "openai" else {"function": spec}),
            }
