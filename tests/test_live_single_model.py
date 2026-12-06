# --------------------------------------------------------------------------
# Info      :   The live single-model check's ledger wire and verdict, without any provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Synthetic streams only; the live run itself is opt-in and budgeted.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The live single-model check's ledger wire and verdict, without any provider."""

from __future__ import annotations

import asyncio
import json

import pytest

from evals.inventory_resume_case.plan_meter import MeterBlocked
from evals.live_single_model.__main__ import passed, reads_file
from evals.live_single_model.wire import MeteredWire, UsageTally
from evals.live_work_order.budget import CampaignBudget, initialize


def data(value) -> str:
    return "data: " + json.dumps(value)


RESP = "response.completed"
DONE_CHUNK = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}


def start_message(**usage):
    return data({"type": "message_start", "message": {"id": "msg_1", "usage": usage}})


@pytest.mark.parametrize(
    ("lines", "used"),
    [
        # Responses: only the terminal event, with both counts; total may be larger.
        (
            [
                data(
                    {
                        "type": RESP,
                        "response": {"usage": {"input_tokens": 800, "output_tokens": 100}},
                    }
                )
            ],
            900,
        ),
        (
            [
                data(
                    {
                        "type": "response.incomplete",
                        "response": {"usage": {"input_tokens": 9, "output_tokens": 0}},
                    }
                )
            ],
            9,
        ),
        ([data({"type": RESP, "response": {"usage": {"total_tokens": 900}}})], 0),  # partial
        ([data({"type": RESP, "response": {"usage": None}})], 0),
        ([data({"type": RESP, "response": {"usage": {}}})], 0),
        (
            [
                data(
                    {
                        "type": RESP,
                        "response": {"usage": {"input_tokens": True, "output_tokens": 1}},
                    }
                )
            ],
            0,
        ),
        (
            [data({"response": {"usage": {"input_tokens": 5, "output_tokens": 5}}})],
            0,
        ),  # not terminal
        # Chat Completions: the final chunk may carry the last choice and the usage together.
        ([data({**DONE_CHUNK, "usage": {"prompt_tokens": 700, "completion_tokens": 40}})], 740),
        ([data({"choices": [], "usage": {"prompt_tokens": 700, "completion_tokens": 0}})], 700),
        ([data({"choices": [], "usage": {"prompt_tokens": 700}})], 0),  # partial
        ([data({"choices": [], "usage": None}), "data: [DONE]"], 0),
        (
            [
                data(
                    {
                        "choices": [],
                        "usage": {"prompt_tokens": 7, "completion_tokens": 1, "total_tokens": None},
                    }
                )
            ],
            8,
        ),
        # Messages: the start's input (and cache) plus the delta's final output count.
        ([start_message(input_tokens=50, cache_read_input_tokens=600, output_tokens=1)], 0),  # cut
        (
            [
                start_message(input_tokens=50, cache_read_input_tokens=600, output_tokens=1),
                data({"type": "message_delta", "usage": {"output_tokens": 30}}),
            ],
            680,
        ),
        (
            [
                start_message(input_tokens=50),
                data({"type": "message_delta", "usage": {"output_tokens": 0}}),
            ],
            50,
        ),
        ([start_message(), data({"type": "message_delta", "usage": {"output_tokens": 3}})], 0),
        # A work order's own figures are not provider usage, whatever they are called.
        ([data({"outcome": "completed", "usage": {"tokens": 13, "steps": 1}})], 0),
    ],
)
def test_usage_comes_only_from_a_complete_terminal_receipt(lines, used):
    tally = UsageTally()
    for line in lines:
        tally.feed(line)
    assert tally.used() == used


def test_a_receipt_of_zero_is_complete_but_cannot_settle_and_keeps_the_ids():
    tally = UsageTally()
    tally.feed(
        data(
            {
                "id": "chatcmpl-9",
                "choices": [],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            }
        )
    )
    assert tally.complete and tally.used() == 0 and tally.response_id == "chatcmpl-9"


class Peer:
    def __init__(self, *streams):
        self.streams, self.calls = list(streams), []

    async def request(self, method, url, **options):
        self.calls.append((method, url))
        return "listed"

    async def stream_lines(self, method, url, **options):
        self.calls.append((method, url))
        for line in self.streams.pop(0):
            yield line


def drain(wire, url="https://api.example.invalid/v1/chat"):
    async def go():
        return [line async for line in wire.stream_lines("POST", url, json_body={})]

    return asyncio.run(go())


def test_each_generation_is_reserved_first_and_unknown_usage_blocks_the_next(tmp_path):
    ledger = tmp_path / "budget.sqlite"
    initialize(ledger, 500_000)
    campaign = CampaignBudget(ledger, 2_000_000)
    peer = Peer(
        [data({"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 200}})],
        ["data: [DONE]"],
        ["never sent"],
    )
    wire = MeteredWire(peer, campaign, hosts={"api.example.invalid"})
    with pytest.raises(MeterBlocked):
        asyncio.run(wire.request("GET", "https://elsewhere.invalid/models"))
    assert asyncio.run(wire.request("GET", "https://api.example.invalid/v1/models")) == "listed"
    drain(wire)
    assert campaign.totals()["charged"] == 501_200 and wire.used == 1200
    drain(wire)  # No measured receipt: the reservation stays pending.
    totals = campaign.totals()
    assert totals["pending"] == 1 and totals["charged"] == 1_001_200 and wire.unknown == 1
    from evals.live_work_order.budget import report

    (note,) = [row for row in report(ledger)["audit"] if row[1] == "pending-without-receipt"]
    detail = json.loads(note[4])
    assert note[0] == 2 and detail["host"] == "api.example.invalid" and detail["path"] == "/v1/chat"
    assert detail["reason"] == "no terminal receipt" and detail["started"].endswith("Z")
    with pytest.raises(MeterBlocked):
        drain(wire)
    assert peer.streams == [["never sent"]]


def test_a_pending_reservation_is_cleared_only_by_a_measured_receipt_with_its_audit(tmp_path):
    import sqlite3

    from evals.live_work_order.budget import reconcile, report, restore_unmeasured

    ledger = tmp_path / "budget.sqlite"
    initialize(ledger, 500_000)
    with sqlite3.connect(ledger) as db:
        db.execute("INSERT INTO posts(trial, used) VALUES('old', 700)")
        db.execute(
            "INSERT INTO posts(trial, used) VALUES('cut-off', 500000)"
        )  # charged, no receipt
    restore_unmeasured(ledger, 2, "charged in full without a receipt earlier")
    with pytest.raises(MeterBlocked):
        restore_unmeasured(ledger, 1, "a measured post is not a reservation")
    seen = report(ledger)
    assert (seen["measured"], seen["reserved_without_receipt"], seen["pending_posts"]) == (
        700,
        500_000,
        [2],
    )
    assert seen["charged"] == 500_000 + 700 + 500_000, "nothing is refunded or reset"
    with pytest.raises(MeterBlocked):
        CampaignBudget(ledger, 1_000_000)  # The pending reservation blocks every new trial.
    for measured, source in ((0, "x"), (600_000, "x"), (1234, " ")):
        with pytest.raises(MeterBlocked):
            reconcile(ledger, 2, measured, source)
    reconcile(ledger, 2, 1234, "provider usage record for the request")
    with pytest.raises(MeterBlocked):
        reconcile(ledger, 2, 99, "a settled post cannot be reconciled twice")
    seen = report(ledger)
    assert seen["pending_posts"] == [] and seen["measured"] == 700 + 1234
    assert [row[1] for row in seen["audit"]] == [
        "charged-in-full-without-receipt",
        "restored-to-pending",
        "reconciled-with-receipt",
    ]
    assert CampaignBudget(ledger, 1_000_000).totals()["pending"] == 0


def test_the_request_cap_and_destination_hold_before_anything_is_reserved(tmp_path):
    ledger = tmp_path / "budget.sqlite"
    initialize(ledger, 500_000)
    campaign = CampaignBudget(ledger, 1_000_000)
    wire = MeteredWire(Peer(), campaign, hosts={"api.example.invalid"}, cap=0)
    with pytest.raises(MeterBlocked):
        drain(wire)
    with pytest.raises(MeterBlocked):
        drain(wire, "https://elsewhere.invalid/v1/chat")
    assert campaign.totals()["requests"] == 0


def test_the_verdict_needs_a_real_read_a_reopen_and_a_tool_free_recall():
    totals = {"pending": 0, "invalid": 0}
    row = {
        "turn1": {"status": "done", "tools": ["read_file"], "code_word": True},
        "turn2": {"status": "done", "tools": [], "code_word": True},
        "reopened": True,
        "model_kept": True,
    }
    assert passed(row, totals, False)
    assert not passed({**row, "turn2": {**row["turn2"], "tools": ["read_file"]}}, totals, False)
    assert not passed({**row, "turn1": {**row["turn1"], "tools": ["todo_write"]}}, totals, False)
    assert not passed({**row, "reopened": False}, totals, False)
    assert not passed(row, {**totals, "pending": 1}, False)
    assert not passed(row, totals, True)
    assert reads_file(["Read"]) and not reads_file(["Execute"])
