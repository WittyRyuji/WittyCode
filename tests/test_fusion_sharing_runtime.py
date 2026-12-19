# --------------------------------------------------------------------------
# Info      :   Tests of fusion sharing runtime.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

import pytest

from core.fusion.drive.store import Drive
from core.session.turn.record import NoticeBlock
from tests.fake_responses import call, say
from tests.fakes import until
from tests.test_fusion_identity_runtime import _brief, _fusion, _output, _turn

_ACTIVE = ("drive", "brief", "report")
pytestmark = pytest.mark.fusion_gates(*_ACTIVE)


def _peer(main, session="other-session", **kwargs):
    return Drive(main.manager.root.parent / "fusion-drive", main.project, session, **kwargs)


def _read(record, call_id):
    return call("read_record", {"pointer": record.pointers[0]}, call_id=call_id)


@pytest.mark.parametrize("shared", [False, True])
def test_pointer_sharing_only_allows_facts_and_always_allows_own_and_map(tmp_path, shared):
    async def go():
        async with _fusion(tmp_path, active=_ACTIVE) as (main, fake):
            main.manager.settings.fusion_drive_shared = shared
            peer = _peer(main)
            own = main.active_team.drive.put(
                "report", "own", "Own report.", body="Own stock report."
            )
            run = peer.put(
                "run",
                "run",
                "Stored check.",
                body="Historical stock check.",
                fingerprint="outdated",
            )
            report = peer.put("report", "report", "Peer report.", body="Private stock report.")
            map_entry = peer.put("map", "map:stock", "Stock module.", body="Stock map details.")
            await _turn(
                main,
                fake,
                _read(own, "own"),
                _read(run, "run"),
                _read(report, "report"),
                _read(map_entry, "map"),
                say("Reviewed."),
            )
            assert "Own stock report." in _output(main, "own") and "Stock map details." in _output(
                main, "map"
            )
            result = _output(main, "run")
            assert ("Historical stock check." in result) == shared
            if not shared:
                assert "belongs to another conversation" in result and "sharing is off" in result
            assert "belongs to another conversation" in _output(main, "report")
            assert "Private stock report." not in _output(main, "report")

    asyncio.run(go())


def _delegate(call_id="delegate", **kwargs):
    return call("delegate_task", _brief(**kwargs), call_id=call_id)


def _full_notices(main):
    return [
        block.text
        for turn in main.transcript.turns
        for block in turn.blocks
        if isinstance(block, NoticeBlock) and "Fusion Drive 已满" in block.text
    ]


async def _quota_prompt(main):
    await until(lambda: main.transcript.pending_prompts())
    (prompt,) = main.transcript.pending_prompts()
    (question,) = prompt.questions
    assert prompt.tool_call_id == "delegate" and "已达到容量上限" in question.question
    assert question.options == ("清理列出的会话", "保留全部记录")
    return prompt, question
