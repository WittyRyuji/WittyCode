# --------------------------------------------------------------------------
# Info      :   The main agent rates the Fusion Drive records it read before its turn ends (design…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The main agent rates the Fusion Drive records it read before its turn ends (design 8.2, the Q rules)."""

from __future__ import annotations

import asyncio

import pytest

from desktop.core.fusion.drive.retention import Retention
from desktop.core.fusion.tool_contract import RATE_DECLARATION, parse_ratings
from tests.fake_responses import call, say
from tests.test_fusion_debate_runtime import _declare
from tests.test_fusion_identity_runtime import _fusion, _output, _turn
from tests.test_fusion_route_runtime import UNIT_GATES, _report

GATES = ("drive", "brief", "report", "inject")
pytestmark = pytest.mark.fusion_gates(*GATES)


async def _record(main):
    # No paths and another name: experts of the Inventory workstream are not given it.
    return await asyncio.to_thread(
        main._fusion.drive.put, "artifact", "notes", "Unrelated sample", body="There are 4 parts."
    )


def _read(source, call_id="read"):
    return call("read_record", {"pointer": source.pointers[0]}, call_id=call_id)


def _rate(source, score=1, reason="It answered the question.", call_id="rate"):
    return call(
        "rate_records",
        {"ratings": [{"record": source.id, "score": score, "reason": reason}]},
        call_id=call_id,
    )


def _asks(main):
    return [
        block["text"]
        for item in main.saved.items
        if item.get("role") == "developer" and isinstance(item.get("content"), list)
        for block in item["content"]
        if "Rate the Fusion Drive records" in block.get("text", "")
    ]


async def _stored(main, source):
    drive = main._fusion.drive
    return await asyncio.to_thread(drive.get, source.id), await asyncio.to_thread(
        drive.stats, Retention()
    )


def test_a_rating_in_the_turn_moves_the_quality_and_needs_no_reminder(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            source = await _record(main)
            await _turn(main, fake, _read(source), _rate(source), say("Answered."))
            manifest = next(
                item for item in fake.requests[0]["tools"] if item["name"] == "rate_records"
            )
            assert all(manifest[key] == value for key, value in RATE_DECLARATION.items())
            assert f"Fusion Drive record: {source.id}" in _output(main, "read")
            assert "Recorded 1 rating(s)." in _output(main, "rate")
            record, stats = await _stored(main, source)
            assert record.q == pytest.approx(0.1) and record.updated == source.updated
            assert stats["ratings"] == {-1: 0, 0: 0, 1: 1} and stats["unrated"] == 0
            assert not _asks(main) and len(fake.requests) == 3

    asyncio.run(go())


def test_explicit_negative_feedback_is_scoped_to_the_current_turn(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            source = await _record(main)
            await _turn(
                main,
                fake,
                _read(source),
                _rate(source, -1, "The count was wrong."),
                say("Final answer."),
            )
            assert not _asks(main) and len(main.saved.turns) == 1
            record, stats = await _stored(main, source)
            assert record.q == pytest.approx(-0.3) and stats["unrated"] == 0
            # The next turn starts clean: nothing is asked for a record that was already rated.
            await _turn(main, fake, say("Nothing read."))
            assert not _asks(main)

    asyncio.run(go())


def test_unrated_does_not_count_as_neutral_or_request_feedback(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            source = await _record(main)
            await _turn(main, fake, _read(source), say("Final answer."))
            assert not _asks(main) and len(fake.requests) == 2
            record, stats = await _stored(main, source)
            assert (
                record.q == 0 and stats["unrated"] == 1 and stats["ratings"] == {-1: 0, 0: 0, 1: 0}
            )

    asyncio.run(go())


def test_ratings_follow_the_rules_of_a_report(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=GATES) as (main, fake):
            source = await _record(main)
            other = await asyncio.to_thread(
                main._fusion.drive.put, "artifact", "other", "Never read", body="Other text."
            )
            await _turn(
                main,
                fake,
                _read(source),
                _rate(source, 1, "", call_id="no-reason"),
                _rate(other, 1, call_id="not-read"),
                _rate(source, 0, ""),
                _rate(source, 1, call_id="twice"),
                say("Answered."),
            )
            assert "needs a reason" in _output(main, "no-reason")
            not_read = _output(main, "not-read")
            assert (
                "Only records read in this turn can be rated." in not_read
                and other.id not in not_read
            )
            assert "Recorded 0 rating(s)." in not_read
            assert "Recorded 1 rating(s)." in _output(main, "rate")
            twice = _output(main, "twice")
            assert (
                "Only records read in this turn can be rated." in twice and source.id not in twice
            )
            assert "Recorded 0 rating(s)." in twice
            record, stats = await _stored(main, source)
            unread, _ = await _stored(main, other)
            assert record.q == 0 and unread.q == 0
            assert (
                stats["ratings"] == {-1: 0, 0: 1, 1: 0}
                and stats["unrated"] == 0
                and not _asks(main)
            )

    assert parse_ratings(None, ["r-1"]) == ({}, ("Provide the ratings as an object.",))
    asyncio.run(go())


def test_missing_verification_is_not_a_request_for_ratings(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=(*UNIT_GATES, "drive")) as (main, fake):
            source = await _record(main)
            await _turn(
                main,
                fake,
                _declare(),
                _read(source),
                call("delegate_task", {"task": "Count.", "paths": [], "acceptance": "Counted."}),
                _report("blocked"),
                say("First answer."),
                say("Final answer."),
            )
            assert main.saved.turns[-1].fusion_outcome == "unverified" and not _asks(main)
            _, stats = await _stored(main, source)
            assert stats["unrated"] == 1

    asyncio.run(go())


def test_without_the_inject_gate_the_main_agent_is_not_asked_to_rate(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=("drive", "brief", "report")) as (main, fake):
            source = await _record(main)
            await _turn(main, fake, _read(source), say("Answered."))
            assert "rate_records" not in {item["name"] for item in fake.requests[0]["tools"]}
            assert "Fusion Drive record ID" not in _output(
                main, "read"
            ) and "There are 4 parts." in _output(main, "read")
            assert not _asks(main) and len(fake.requests) == 2
            _, stats = await _stored(main, source)
            assert stats["unrated"] == 0 and stats["ratings"] == {-1: 0, 0: 0, 1: 0}

    asyncio.run(go())


def test_experts_never_get_the_main_agents_rating_tool(tmp_path):
    async def go():
        async with _fusion(tmp_path, active=(*UNIT_GATES, "drive")) as (main, fake):
            await _turn(
                main,
                fake,
                _declare(),
                call("delegate_task", {"task": "Count.", "paths": [], "acceptance": "Checked."}),
                _report(evidence=["count"]),
                _report(evidence=["checked"]),
                say("Reviewed."),
            )
            expert_tools = {item["name"] for item in fake.requests[2]["tools"]}
            assert "submit_report" in expert_tools and "rate_records" not in expert_tools

    asyncio.run(go())
