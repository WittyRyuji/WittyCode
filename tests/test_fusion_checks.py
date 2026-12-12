# --------------------------------------------------------------------------
# Info      :   Runner and QualitySampler checks: who checks, when they start, and what they report.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Runner and QualitySampler checks: who checks (never the author's model, another vendor first, not one far weaker),
when they start (by WittyCode, once the task they check completes; Main cannot start one), and the fixed review they
report (a passed or failed status, with the reviewer's and the author's model and index)."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.fusion import SeatAffinity
from core.fusion.reference import profiles
from core.fusion.check import verdict as check_verdict
from core.fusion.routing import review_seat
from core.fusion.check.checks import Checks
from core.fusion.routing.review_seat import Candidate
from tests.fake_responses import call, say, usage
from tests.test_fusion_identity_runtime import LIGHT, WORKER, _fusion
from tests.test_fusion_order_strategies import _change_policy


def test_the_vendor_of_a_model_comes_from_its_route_or_its_name():
    assert review_seat.vendor("chatgpt:gpt-6-astra") == "OpenAI"
    assert review_seat.vendor("api:grok-subscription:grok-4.7") == "xAI"
    assert review_seat.vendor("api:deepseek:deepseek-flash") == "DeepSeek"
    assert review_seat.vendor("api:gateway:m1", "claude-opus-5-5") == "Anthropic"
    assert review_seat.vendor("devin:swe-2-1-medium") == "Cognition"
    assert review_seat.vendor("factory:gemini-3-pro") == "Google"
    assert review_seat.vendor("api:local:my-model") == ""


def test_the_reviewer_is_never_the_author_and_another_vendor_comes_first():
    sol = Candidate("chatgpt:gpt-6.1-sol", "L2", 60, 2.0)
    pool = [
        sol,
        Candidate("chatgpt:gpt-6.1-terra", "L2", 62, 1.0),
        Candidate("api:a:claude-opus-5-5", "L2", 56, 3.0),
        Candidate("api:a:deepseek-flash", "L3", 40, 0.1),
    ]
    choice = review_seat.choose(sol, pool, 50)
    assert choice.candidate.model == "api:a:claude-opus-5-5" and not choice.weaker, (
        "within five points, another vendor wins over a stronger model of the author's"
    )
    weaker = [sol, Candidate("api:a:claude-opus-5-5", "L2", 54, 3.0), pool[1]]
    assert review_seat.choose(sol, weaker, 50).candidate.model == "chatgpt:gpt-6.1-terra"
    assert review_seat.choose(sol, [sol], 50) is None, "no other model: no independent check"


def test_with_one_vendor_the_slider_picks_l1_or_l3_and_a_far_weaker_one_still_checks():
    author = Candidate("chatgpt:gpt-6.1-sol", "L2", 60)
    pool = [
        author,
        Candidate("chatgpt:gpt-6-astra", "L1", 64, 5.0),
        Candidate("chatgpt:gpt-6.1-terra", "L3", 58, 1.0),
    ]
    assert review_seat.choose(author, pool, 90).candidate.seat == "L1"
    assert review_seat.choose(author, pool, 10).candidate.seat == "L3"
    low = [author, Candidate("chatgpt:gpt-6-luna", "L3", 30)]
    choice = review_seat.choose(author, low, 50)
    assert choice.candidate.model == "chatgpt:gpt-6-luna" and choice.weaker


def test_a_verdict_is_passed_or_failed_and_nothing_else():
    assert check_verdict.verdict('Checked.\n{"status": "failed", "result": "wrong count"}') == {
        "status": "failed",
        "result": "wrong count",
    }
    assert check_verdict.verdict('{"status": "unsure", "result": "maybe"}') is None
    assert check_verdict.verdict("Looks fine to me.") is None
    long = check_verdict.review(
        "qs", {"status": "passed", "result": "x " * 5000}, model="a:m", author="b:n", root=None
    )
    assert check_verdict.estimate_text(long["result"]) <= check_verdict.RESULT_TOKENS
    assert (long["model"], long["author_model"], long["iindex"]) == ("m", "n", None)


def test_writing_tasks_get_the_checks_they_need_as_tasks_of_their_own():
    tasks = [
        {"id": "a", "goal": "Write a", "paths": ["a.txt"], "deps": [], "acceptance": "ok"},
        {"id": "b", "goal": "Read b", "paths": [], "deps": []},
    ]
    desk = Checks(lambda: None, None)
    desk.kinds = lambda task: ["runner", "qs"] if task["paths"] else []
    out = desk.expand(tasks)
    assert [t["id"] for t in out] == ["a", "a~runner", "a~qs", "b"]
    assert out[2]["deps"] == ["a"] and out[2]["paths"] == [] and out[2]["check"] == "qs"


async def _plan(api, tasks):
    code, plan = await api.plan_init("Count stock", {"tasks": tasks})
    assert code == 0, plan
    return {task["name"] if "name" in task else task["goal"]: task for task in plan["tasks"]}, plan


@pytest.mark.parametrize("seat_name", ["L3", "L2"])
def test_a_qs_check_starts_by_itself_on_another_model_and_reports_a_fixed_review(
    tmp_path, seat_name
):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            if seat_name == "L2":
                _change_policy(
                    main,
                    workers=(WORKER, LIGHT),
                    affinities={LIGHT: SeatAffinity("QualitySampler", True)},
                )
            folder = main.manager.profile_root / profiles.FOLDER
            folder.mkdir(parents=True, exist_ok=True)
            (folder / profiles.FILE).write_text(
                json.dumps(
                    {"models": {WORKER: {"score": 80, "cost": 10}, LIGHT: {"score": 50, "cost": 1}}}
                ),
                encoding="utf-8",
            )
            api = main.active_team.orders.for_turn("first")
            code, plan = await api.plan_init(
                "Count stock",
                {
                    "tasks": [
                        {
                            "id": "stock",
                            "goal": "Count stock",
                            "acceptance": "stock.txt holds the count",
                            "paths": ["stock.txt"],
                            "risk": 80,
                            "checks": ["qs"],
                        }
                    ]
                },
            )
            assert code == 0, plan
            writer = next(t for t in plan["tasks"] if not t.get("check"))
            check = next(t for t in plan["tasks"] if t.get("check"))
            assert check["check"] == "qs" and check["target"] == writer["task_id"]
            assert (writer["identity"], check["identity"]) == ("Coder", "QualitySampler")
            with api.store.transaction() as db:
                seat = db.execute(
                    "SELECT seat,model FROM check_seats WHERE task=?", (check["task_id"],)
                ).fetchone()
            assert seat["seat"] == seat_name
            assert seat["model"] == LIGHT and seat["model"] != WORKER, "never the author's model"
            assert api.task_join(check["task_id"])[0] == 403, "Main cannot start a check"
            assert api.task_join(writer["task_id"]) == 0
            assert api.task_budget(writer["task_id"], 1)[0] == 0
            fake.script(
                call("create_file", {"file_path": "stock.txt", "content": "4\n"}),
                say("Wrote stock.txt.", used=usage(10, 4)),
                say(
                    'The count matches.\n{"status": "passed", "result": "stock.txt holds 4."}',
                    used=usage(10, 4),
                ),
            )
            assert await api.task_push(writer["task_id"]) == 0
            first = await asyncio.wait_for(api.next_notice(), 8)
            assert (first["task_id"], first["status"]) == (writer["task_id"], "completed")
            second = await asyncio.wait_for(api.next_notice(), 8)
            assert (second["task_id"], second["status"]) == (check["task_id"], "completed")
            code, result = api.task_get_result(check["task_id"], 0)
            assert code == 0, result
            review = result["review"]
            assert (review["kind"], review["status"], review["result"]) == (
                "qs",
                "passed",
                "stock.txt holds 4.",
            )
            assert review["model"] == LIGHT.rsplit(":", 1)[-1]
            assert review["author_model"] == WORKER.rsplit(":", 1)[-1]
            assert (review["iindex"], review["author_iindex"]) == (50, 80)
            assert set(review) == {
                "kind",
                "status",
                "model",
                "iindex",
                "author_model",
                "author_iindex",
                "result",
            }
            assert await asyncio.wait_for(api.next_notice(), 2) is None

    asyncio.run(scenario())


def test_a_check_without_a_verdict_fails(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            api = main.active_team.orders.for_turn("first")
            tasks = [
                {
                    "id": name,
                    "goal": f"Write {name}",
                    "acceptance": "written",
                    "paths": [f"{name}.txt"],
                    "checks": ["qs"],
                }
                for name in ("one",)
            ]
            code, plan = await api.plan_init("Write", {"tasks": tasks})
            assert code == 0, plan
            writer = next(t for t in plan["tasks"] if not t.get("check"))
            check = next(t for t in plan["tasks"] if t.get("check"))
            assert api.task_join(writer["task_id"]) == 0
            assert api.task_budget(writer["task_id"], 1)[0] == 0
            fake.script(
                call("create_file", {"file_path": "one.txt", "content": "1\n"}),
                say("Wrote one.txt.", used=usage(10, 4)),
                say("It looks fine to me.", used=usage(10, 4)),
            )
            assert await api.task_push(writer["task_id"]) == 0
            await asyncio.wait_for(api.next_notice(), 8)
            ended = await asyncio.wait_for(api.next_notice(), 8)
            assert (ended["task_id"], ended["status"]) == (check["task_id"], "failed")
            code, result = api.task_get_result(check["task_id"], 0)
            assert "review" not in result and "verdict" in result["reason"]

    asyncio.run(scenario())


def test_main_can_still_ask_for_a_runner_and_plan_read_only_research(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            api = main.active_team.orders.for_turn("first")
            code, plan = await api.plan_init(
                "Look and fix",
                {
                    "tasks": [
                        {"id": "look", "goal": "Find the cause", "paths": []},
                        {
                            "id": "fix",
                            "goal": "Fix it",
                            "paths": ["fix.txt"],
                            "acceptance": "run the tests",
                            "checks": ["runner"],
                            "deps": ["look"],
                        },
                    ]
                },
            )
            assert code == 0, plan
            names = sorted(json.dumps(t.get("check")) for t in plan["tasks"])
            assert names == ['"runner"', "null", "null"], "no check for the read-only task"
            assert [t["identity"] for t in plan["tasks"] if t.get("check")] == ["Runner"]
            assert (await api.plan_init("Bad", {"tasks": [{"id": "x", "goal": "g", "risk": 101}]}))[
                0
            ] == 400

    asyncio.run(scenario())


def test_mains_risk_of_a_task_raises_its_adaptive_step_allowance(tmp_path):
    async def scenario():
        async with _fusion(tmp_path, active=("order_adaptive",)) as (main, fake):
            policy = main.active_team.orders.driver._policy
            task = {"goal": "Fix the parser", "acceptance": "tests pass", "paths": ["src"]}
            plain = policy.estimate(task, None, {})
            risky = policy.estimate({**task, "risk": 80}, None, {})
            assert risky["steps"] > plain["steps"], (plain, risky)
            assert risky["steps"] <= plain["steps"] * 3 // 2 + 1, "at most half again"

    asyncio.run(scenario())


def test_main_asks_for_one_more_check_of_a_completed_task_and_wittycode_starts_it(tmp_path):
    async def scenario():
        async with _fusion(tmp_path) as (main, fake):
            api = main.active_team.orders.for_turn("first")
            desk = api.driver.checks
            code, plan = await api.plan_init(
                "Write",
                {"tasks": [{"id": "one", "goal": "Write one", "paths": ["one.txt"]}]},
            )
            assert code == 0 and len(plan["tasks"]) == 1, "nothing declared, nothing required"
            writer = plan["tasks"][0]["task_id"]
            assert (await desk.request(api, writer, "qs"))[0] == 409, "not completed yet"
            assert (await desk.request(api, writer, "audit"))[0] == 400
            assert api.task_join(writer) == 0 and api.task_budget(writer, 1)[0] == 0
            fake.script(
                call("create_file", {"file_path": "one.txt", "content": "1\n"}),
                say("Wrote one.txt.", used=usage(10, 4)),
                say('{"status": "failed", "result": "one.txt is not what was asked"}'),
            )
            assert await api.task_push(writer) == 0
            await asyncio.wait_for(api.next_notice(), 8)
            code, asked = await desk.request(api, writer, "qs")
            assert code == 0, asked
            ended = await asyncio.wait_for(api.next_notice(), 8)
            assert (ended["task_id"], ended["status"]) == (asked["task_id"], "completed")
            with api.store.transaction() as db:
                assert dict(db.execute("SELECT task,identity FROM task_identity")) == {
                    writer: "Coder",
                    asked["task_id"]: "QualitySampler",
                }
            assert {e.identity for e in main.active_team.registry.agents.values()} == {
                "Coder",
                "QualitySampler",
            }
            code, result = api.task_get_result(asked["task_id"], 0)
            assert result["review"]["status"] == "failed" and result["review"]["kind"] == "qs"
            assert (await desk.request(api, asked["task_id"], "qs"))[0] == 400, (
                "a check is not checked"
            )

    asyncio.run(scenario())
