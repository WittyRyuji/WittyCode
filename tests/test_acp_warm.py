# --------------------------------------------------------------------------
# Info      :   The warm timer owns a transport, not a conversation or expert.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-23
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The warm timer owns a transport, not a conversation or expert."""

from __future__ import annotations

import asyncio


from core.provider.acp import connection as acp_connection
from core.session.state import SessionState
from tests.app_support import ready_core
from tests.chatgpt_support import finish_turn as finish_own_turn
from tests.devin_support import finish_turn, make_engine, until
from tests.fake_responses import call


def test_shared_devin_wakes_the_same_native_session_after_idle(tmp_path, monkeypatch):
    monkeypatch.setattr(acp_connection, "ACP_WARM_SECONDS", 0.12)

    async def go():
        harness = make_engine(tmp_path)
        try:
            first = await harness.engine.open_new(tmp_path)
            second = await harness.engine.open_new(tmp_path)
            assert (await finish_turn(first, "First message")).status.value == "done"
            initial = harness.clients[-1]
            first_id = first.session_id
            await until(lambda: first.transport.parked and first.transport.client is None)
            assert (
                first.state is SessionState.READY
                and second.transport.client is initial
                and initial.running
            )
            assert (await finish_turn(first, "Second message")).status.value == "done"
            assert (
                first.session_id == first_id
                and first.transport.client is initial
                and len(first.transcript.turns) == 2
            )
            await second.close()
            await until(lambda: not initial.running)
            assert (await finish_turn(first, "Third message")).status.value == "done"
            assert (
                first.session_id == first_id
                and first.transport.client is not initial
                and len(first.transcript.turns) == 3
            )
            loads = harness.requests("session/load")
            assert [item["sessionId"] for item in loads] == [first_id, first_id]
        finally:
            await harness.engine.close_all()

    asyncio.run(go())


def test_failed_native_load_returns_new_message_without_dispatch(tmp_path, monkeypatch):
    from core.provider.acp.errors import ACPError

    monkeypatch.setattr(acp_connection, "ACP_WARM_SECONDS", 0.1)

    async def go():
        harness = make_engine(tmp_path)
        core, _, events, _, _ = await ready_core(tmp_path, devin_engine=harness.engine)
        try:
            model = "devin:swe-2-high"
            await until(lambda: core.catalog.find(model))
            cid = (
                await core.call(
                    "session.new", {"projectId": str(tmp_path / "proj"), "modelId": model}
                )
            )["id"]
            ctl = core.sessions[cid].controller
            await core.call("session.send", {"id": cid, "text": "First message"})
            await finish_own_turn(ctl)
            await until(lambda: ctl.transport.parked and ctl.transport.client is None)
            count = len(harness.requests("session/prompt"))

            async def missing(*_args, **_kwargs):
                raise ACPError("acp.session.load_unavailable", backend="devin", sent="no")

            monkeypatch.setattr(ctl.lifecycle, "load", missing)
            await core.call("session.send", {"id": cid, "text": "Keep this draft"})
            await until(lambda: bool(events.of("restore")))
            assert events.last("restore")["text"] == "Keep this draft"
            assert len(harness.requests("session/prompt")) == count
            assert ctl.transport.parked and ctl.state is SessionState.READY
        finally:
            await core.shutdown()

    asyncio.run(go())
