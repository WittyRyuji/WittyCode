# --------------------------------------------------------------------------
# Info      :   The live campaign ledger and metered wire, without any provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Synthetic streams and ledgers only; the live runs themselves are opt-in.
# Version   :   0.2 dev
# Changelog :   0.2 parallel trials and post states; 0.1 first
# --------------------------------------------------------------------------
"""The live campaign ledger and metered wire, without any provider."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time

import pytest

from evals.live import ledger as live_ledger
from evals.live.ledger import CampaignBudget, MeterBlocked, initialize, reconcile, report
from evals.live.single import reads_file
from evals.live.wire import MeteredWire, UsageTally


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
        self.streams = list(streams)

    async def request(self, method, url, **options):
        return "listed"

    async def stream_lines(self, method, url, **options):
        for line in self.streams.pop(0):
            yield line


def drain(wire, url="https://api.example.invalid/v1/chat"):
    async def go():
        return [line async for line in wire.stream_lines("POST", url, json_body={"model": "m"})]

    return asyncio.run(go())


USAGE = data({"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 200}})


def test_each_generation_is_reserved_first_and_no_receipt_blocks_the_campaign(tmp_path):
    path = tmp_path / "budget.sqlite"
    initialize(path)
    campaign = CampaignBudget(path, 3_000_000)
    wire = MeteredWire(
        Peer([USAGE], ["data: [DONE]"], ["never sent"]), campaign, hosts={"api.example.invalid"}
    )
    with pytest.raises(MeterBlocked):
        asyncio.run(wire.request("GET", "https://elsewhere.invalid/models"))
    drain(wire)
    assert campaign.totals()["measured"] == 1200 and wire.used == 1200
    drain(wire)  # No receipt: the reservation is kept and blocks every later request.
    seen = report(path)
    assert seen["unreceipted_posts"] == [2] and seen["charged"] == 1200 + 500_000
    (note,) = [row for row in seen["audit"] if row[1] == "unreceipted"]
    detail = json.loads(note[2])
    assert detail["host"] == "api.example.invalid" and detail["model"] == "m"
    with pytest.raises(MeterBlocked):
        drain(wire)
    with pytest.raises(MeterBlocked):
        CampaignBudget(path, 3_000_000)


def test_parallel_trials_do_not_block_each_other_but_a_dead_ones_open_post_does(tmp_path):
    path = tmp_path / "budget.sqlite"
    initialize(path)
    first, second = CampaignBudget(path, 3_000_000), CampaignBudget(path, 3_000_000)
    open_post = first.begin()
    second.settle(second.begin(), 10)  # Another trial's request in flight does not block.
    first.settle(open_post, 20)
    stale = first.begin()
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE posts SET opened=? WHERE id=?", (time.time() - live_ledger.STALE - 1, stale)
        )
    with pytest.raises(MeterBlocked):
        second.begin()  # An open post older than STALE is treated as having no receipt.


def test_a_closed_trial_leaves_no_open_post_and_only_a_receipt_reconciles(tmp_path):
    path = tmp_path / "budget.sqlite"
    initialize(path)
    campaign = CampaignBudget(path, 3_000_000)
    post = campaign.begin()
    campaign.close()
    assert report(path)["unreceipted_posts"] == [post]
    for measured, source in ((0, "x"), (600_000, "x"), (1234, " ")):
        with pytest.raises(MeterBlocked):
            reconcile(path, post, measured, source)
    reconcile(path, post, 1234, "provider usage record")
    seen = report(path)
    assert seen["unreceipted_posts"] == [] and seen["measured"] == 1234
    assert [row[1] for row in seen["audit"]] == ["unreceipted", "reconciled-with-receipt"]
    with pytest.raises(MeterBlocked):
        reconcile(path, post, 99, "a settled post is not reconciled twice")
    with pytest.raises(FileExistsError):
        initialize(path)  # A ledger is never replaced.


def test_the_cap_and_the_trial_allowance_hold_before_anything_is_reserved(tmp_path, monkeypatch):
    path = tmp_path / "budget.sqlite"
    initialize(path, opening=99_600_000)
    with pytest.raises(MeterBlocked):
        CampaignBudget(path, 3_000_000)  # 99.6M + one 500k reservation exceeds the 100M cap.
    assert reads_file(["Read"]) and not reads_file(["Execute"])


class Refused(Exception):
    status, request_id = 429, "req_1"


class RefusingPeer(Peer):
    async def stream_lines(self, method, url, **options):
        raise Refused()
        yield  # pragma: no cover


def test_a_status_refusal_before_any_stream_is_rejected_not_blocking_and_waiver_keeps_cost(
    tmp_path,
):
    from evals.live.ledger import waive

    path = tmp_path / "budget.sqlite"
    initialize(path)
    campaign = CampaignBudget(path, 3_000_000)
    wire = MeteredWire(RefusingPeer(), campaign, hosts={"api.example.invalid"})
    with pytest.raises(Refused):
        drain(wire)  # The engine still sees the provider's refusal.
    seen = report(path)
    assert seen["unreceipted"] == 0 and seen["charged"] == 0
    assert seen["audit"][-1][1] == "rejected-by-provider"
    post = campaign.begin()
    campaign.unreceipted(post, {"reason": "cut off"})
    with pytest.raises(MeterBlocked):
        waive(path, post, " ")
    waive(path, post, "the user ignores unreceipted posts and reruns")
    seen = report(path)
    assert seen["unreceipted"] == 0 and seen["charged"] == 500_000, "the reservation still counts"
    CampaignBudget(path, 3_000_000).check()


@pytest.mark.parametrize("fault", ["missing", "duplicate", "malformed", "conflicting", "unpaired"])
def test_ambiguous_devin_usage_keeps_the_reservation(tmp_path, monkeypatch, fault):
    from core.provider.acp.ordered import OrderedRpcClient
    from evals.live.devin_meter import MeteredDevin
    from tests.devin_support import fake_binary

    async def respond(client, method, params, **options):
        dimensions = [
            {"uid": uid, "kind": {"value": value}}
            for uid, value in (
                ("input_tokens", 10),
                ("output_tokens", 5),
                ("cached_input_tokens", 2),
            )
        ]
        if fault == "missing":
            dimensions.pop()
        elif fault == "duplicate":
            dimensions.insert(0, {"uid": "input_tokens", "kind": {"value": -1}})
        elif fault == "malformed":
            dimensions = 42
        report = {"sessionId": "a", "turnClientMessageId": "m", "responseDimensions": dimensions}
        client.observe(client.extensions.stats_method, report)
        if fault == "conflicting":
            client.observe(client.extensions.stats_method, {**report, "responseDimensions": []})
        elif fault == "unpaired":
            client.observe(
                client.extensions.stats_method, {**report, "turnClientMessageId": "other"}
            )
        return {}

    monkeypatch.setattr(OrderedRpcClient, "request", respond)
    path = tmp_path / "budget.sqlite"
    initialize(path)
    campaign = CampaignBudget(path, 3_000_000)
    client = MeteredDevin(fake_binary(), campaign=campaign, receipts=[], backend="devin")
    asyncio.run(client.request("session/prompt", {"sessionId": "a"}))
    assert not client.receipts and campaign.totals()["measured"] == 0
    assert live_ledger.pending_posts(path)["unreceipted_posts"] == [1]
    assert campaign.totals()["charged"] == live_ledger.RESERVE


def test_live_devin_reserves_merged_prompts_before_send_and_never_rebooks_replay(tmp_path):
    from evals.live.devin_meter import MeteredDevin
    from tests.devin_support import fake_binary, fake_env, until

    async def run():
        path = tmp_path / "budget.sqlite"
        initialize(path)
        campaign = CampaignBudget(path, 3_000_000)
        receipts = []
        notified = []
        client = MeteredDevin(
            fake_binary(),
            campaign=campaign,
            receipts=receipts,
            on_notification=lambda method, params: notified.append(method),
            backend="devin",
            env=fake_env(tmp_path / "devin"),
            cwd=tmp_path,
        )
        await client.start()
        try:
            await client.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            config = {"cwd": str(tmp_path), "mcpServers": []}
            session = await client.request("session/new", config)
            sid = session["sessionId"]

            def prompt(text):
                return client.request(
                    "session/prompt",
                    {
                        "sessionId": sid,
                        "prompt": [{"type": "text", "text": text}],
                    },
                )

            first = asyncio.create_task(prompt("[slow] first"))
            await until(lambda: "session/update" in notified and sid in client.turns)
            assert live_ledger.pending_posts(path)["open_posts"] == [1]
            await asyncio.gather(first, prompt("follow-up"))
            assert [r["input"] + r["output"] for r in receipts] == [1010, 1325]
            assert [r["cached"] for r in receipts] == [100, 1000]
            assert all(r["window"] for r in receipts)
            assert campaign.totals()["measured"] == 2335
            await client.request("session/load", {**config, "sessionId": sid})
            assert notified.count("_cognition.ai/turn_stats") == 4
            assert campaign.totals()["trial_posts"] == 2 and len(receipts) == 2
            next_turn = asyncio.create_task(prompt("[slow] stopped"))
            await until(lambda: sid in client.turns and client.turns[sid].window)
            await client.notify("session/cancel", {"sessionId": sid})
            await next_turn
            assert live_ledger.pending_posts(path)["unreceipted_posts"] == [3]
            with pytest.raises(MeterBlocked):
                await prompt("not sent")
            assert campaign.totals()["charged"] == 2335 + live_ledger.RESERVE
        finally:
            await client.close()
            campaign.close()

    asyncio.run(run())
