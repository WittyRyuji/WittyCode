# --------------------------------------------------------------------------
# Info      :   Check the pre-send campaign fence with disposable ledgers and synthetic peers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   No real profile, generation or external network is used.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import json
import sqlite3
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest

from core.provider.openai.http import HttpClient
from evals.inventory_resume_case.plan_meter import MeterBlocked, OFFICIAL_MODELS, OFFICIAL_RESPONSES
from evals.live_work_order import __main__ as live
from evals.live_work_order.budget import CampaignBudget, LIMIT, RESERVE, initialize
from evals.live_work_order.wire import MODEL, WorkOrderWire
from tests.chatgpt_support import sign_in
from tests.fake_responses import DEFAULT_MODELS, FakeResponses, call, say
from tests.test_fusion_v12_main_e2e import _task


def test_only_one_process_can_claim_remaining_budget_and_reopen_never_resets_it(tmp_path):
    path = tmp_path / "campaign.db"
    with pytest.raises(MeterBlocked):
        CampaignBudget(path, LIMIT)
    assert not path.exists()
    with pytest.raises(MeterBlocked):
        initialize(path, 0)
    initialize(path, LIMIT - RESERVE)
    with pytest.raises(FileExistsError):
        initialize(path, 330_000)
    ledgers = [CampaignBudget(path, LIMIT) for _ in range(2)]

    def begin(ledger):
        try:
            return ledger.begin(MODEL, "low")
        except MeterBlocked:
            return None

    with ThreadPoolExecutor(2) as pool:
        claims = list(pool.map(begin, ledgers))
    assert sorted(n for n in claims if n is not None) == [1]
    with pytest.raises(MeterBlocked):
        CampaignBudget(path, LIMIT)  # An unresolved generation blocks both scenarios.
    winner = ledgers[claims.index(1)]
    winner.settle(1, used=25)
    assert winner.totals()["charged"] == LIMIT - RESERVE + 25
    with pytest.raises(MeterBlocked):
        CampaignBudget(
            path, LIMIT
        )  # No room for the worst case, even though the last call was small.


def test_trial_limit_is_checked_before_post_even_with_room_in_the_campaign(tmp_path):
    path = tmp_path / "budget.db"
    initialize(path, 400_000)
    ledger = CampaignBudget(path, RESERVE)
    ledger.settle(ledger.begin(MODEL, "low"), used=1)
    with pytest.raises(MeterBlocked):
        ledger.begin(MODEL, "low")
    assert ledger.totals()["requests"] == 1
    assert CampaignBudget(path, RESERVE).totals()["charged"] == 400_001


def test_missing_budget_does_not_even_open_the_sign_in(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "LEDGER", tmp_path / "missing.db")
    monkeypatch.setattr(live, "ActiveSignIn", lambda *_: pytest.fail("Opened an account"))
    row = asyncio.run(live.trial(tmp_path / "profile", tmp_path / "work", MODEL, LIMIT, "explicit"))
    assert row["status"] == "not_verified" and "sign-in not accessed" in row["error"]
    assert not (tmp_path / "work").exists()


def test_unverified_window_raw_body_and_unknown_usage_never_release_another_post(tmp_path):
    from tests.test_inventory_plan_meter import _FakeInner, _FakeResponse

    path = tmp_path / "campaign.db"
    initialize(path, 500_000)
    ledger = CampaignBudget(path, RESERVE)
    inner = _FakeInner(
        lines=["data: [DONE]", ""], response=_FakeResponse({"models": DEFAULT_MODELS})
    )
    wire = WorkOrderWire(inner, ledger)
    body = {"model": MODEL, "reasoning": {"effort": "low"}}

    async def post(**extra):
        return [
            line
            async for line in wire.stream_lines("POST", OFFICIAL_RESPONSES, json_body=body, **extra)
        ]

    async def scenario():
        with pytest.raises(MeterBlocked):
            await wire.request("GET", OFFICIAL_MODELS)
        with pytest.raises(MeterBlocked):
            await post()
        inner.response = _FakeResponse(
            {"models": [{**DEFAULT_MODELS[1], "context_window": RESERVE}]}
        )
        await wire.request("GET", OFFICIAL_MODELS)
        with pytest.raises(MeterBlocked):
            await post(body=b"unexpected")
        with pytest.raises(MeterBlocked):
            await wire.request("POST", OFFICIAL_RESPONSES)
        assert not [r for r in inner.calls if r[0] == "POST"]
        await post()
        with pytest.raises(MeterBlocked):
            await post()
        assert [r for r in inner.calls if r[0] == "POST"] == [("POST", OFFICIAL_RESPONSES)]
        assert ledger.totals()["pending"] == 1

    asyncio.run(scenario())


def test_both_trial_prompts_charge_every_synthetic_generation_before_the_wire(
    tmp_path, monkeypatch
):
    path = tmp_path / "budget.db"
    monkeypatch.setattr(live, "LEDGER", path)
    initialize(path, 500_000)
    profile = tmp_path / "profile"
    sign_in(profile / "chatgpt")
    with FakeResponses(models=[{**DEFAULT_MODELS[1], "context_window": 200_000}]) as peer:
        local = HttpClient(urllib.request.build_opener(urllib.request.ProxyHandler({})))

        class LocalOnly:
            async def request(self, method, url, **options):
                assert (method, url) == ("GET", OFFICIAL_MODELS)
                return await local.request(method, peer.base_url + "/models", **options)

            def stream_lines(self, method, url, **options):
                assert (method, url) == ("POST", OFFICIAL_RESPONSES)
                with sqlite3.connect(path) as db:
                    assert db.execute(
                        "SELECT count(*) FROM posts WHERE used IS NULL"
                    ).fetchone() == (1,)
                return local.stream_lines(method, peer.base_url + "/responses", **options)

        monkeypatch.setattr(live, "HttpClient", LocalOnly)

        def answer(body):
            items = body["input"]
            if "Work order task." in json.dumps(items):
                if not any(i.get("call_id") == "write" for i in items):
                    return call(
                        "create_file",
                        {"file_path": "notes/status.txt", "content": "READY"},
                        call_id="write",
                    )
                return say("File written.")
            if "work-order notification" not in json.dumps(items):
                return say("Waiting.")
            if not any(i.get("call_id") == "result" for i in items):
                return call(
                    "task_get_result", {"task_id": _task(body), "run_turn": 0}, call_id="result"
                )
            return say("Verified.")

        charged = 500_000
        for scenario, policies in (("explicit", False), ("natural", False), ("explicit", True)):
            before = len(peer.requests) + len(peer.title_requests)
            peer.script(
                call("plan_init", {"goal": "Write the status"}, call_id="plan"),
                say(
                    json.dumps(
                        {"tasks": [{"id": "write", "goal": "Write status", "paths": ["notes"]}]}
                    )
                ),
                lambda b: call("task_join", {"task_id": _task(b)}, call_id="join"),
                lambda b: call(
                    "task_budget", {"task_id": _task(b), "is_newrun": 1}, call_id="budget"
                ),
                lambda b: call("task_push", {"task_id": _task(b)}, call_id="push"),
                *[answer] * 5,
            )
            work = tmp_path / (scenario + ("-policies" if policies else ""))
            row = asyncio.run(live.trial(profile, work, MODEL, 1_000_000, scenario, policies))
            assert row["status"] == "passed" and row["policies"] is policies, row
            assert row["expert_starts"] == 1 and row["delivery_verified_original"]
            totals = row["campaign"]
            assert totals["requests"] == len(peer.requests) + len(peer.title_requests) - before
            assert totals["requests"] >= 9 and totals["pending"] == 0
            assert (
                totals["trial_charge"] > 0 and totals["charged"] == charged + totals["trial_charge"]
            )
            charged = totals["charged"]
