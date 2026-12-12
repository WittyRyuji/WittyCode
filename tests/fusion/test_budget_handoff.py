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
from tests.fake_responses import say
from tests.test_fusion_detail_flow import action, proposal
from tests.test_fusion_identity_runtime import _fusion, _output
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
