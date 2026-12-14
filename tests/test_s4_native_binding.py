# --------------------------------------------------------------------------
# Info      :   Verify native execution handles and guarded advisory scoring.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Use synthetic peers and event barriers; never open a real seat.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Native acknowledgements, terminal facts and ratings have different lifetimes."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import pytest

from core.harness.rating import text_of
from core.provider.inference import Finished, TextDone
from core.session.state import SessionState
from core.session.turn.record import NoticeBlock, Turn, TurnStatus
from tests.devin_support import make_engine
from tests.fakes import until
from tests.fusion_acp_support import make_guarded_engine
from tests.test_factory import engine_for


def _notes(turn: Turn) -> list[str]:
    """Read only a turn's notices rather than a later turn's state."""

    return [block.text for block in turn.blocks if isinstance(block, NoticeBlock)]


def test_factory_handle_does_not_settle_on_submission_receipt(tmp_path) -> None:
    """An acknowledged hold remains active until the native stop replies."""

    async def scenario() -> None:
        """Cancel once and verify the native terminal is delivered to the original handle."""

        engine, _, project = engine_for(tmp_path)
        session = await engine.open_new(project, model="demo-model")
        try:
            assert session.send_prompt("[hold] check inventory")
            handle, turn = session.execution, session.transcript.active_turn
            assert handle is not None and turn is not None
            await until(lambda: session.history_ready)
            assert not handle.done()
            assert handle.cancel() and not handle.cancel()
            assert await asyncio.wait_for(handle.wait(), 5) == (2, "interrupted")
            events = [event.kind async for event in handle.events()]
            assert events[-1] == "terminal" and events.count("terminal") == 1
            assert session.state is SessionState.READY
            assert session.send_prompt("No network retry")
            assert session.execution is not handle
            assert await session.execution.wait() == (0, "done")
            assert await handle.wait() == (2, "interrupted")
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_devin_rating_uses_a_separate_guarded_process_with_no_tools(
    desktop_language, tmp_path
) -> None:
    """Run through the actual ACP client with a tool-free local synthetic peer."""

    async def scenario() -> None:
        """Confirm rating did not run as a second prompt in the writable native session."""

        from functools import partial
        from core.harness.native_summary import native_advisory

        rig = make_guarded_engine(tmp_path)
        engine = rig.engine
        engine.rating_stream = partial(native_advisory, engine)
        session = await engine.open_new(tmp_path, model="swe-2-high")
        try:
            assert session.send_prompt("Rate this inventory response.")
            assert await session.execution.wait() == (0, "done")
            turn = session.transcript.turns[-1]
            await until(
                lambda: any("参考评分：目标完成 8/10" in note for note in _notes(turn)), timeout=12
            )
            assert len(rig.requests("session/prompt")) == 1
            assert len(rig.clients) == 2 and not rig.clients[-1].running
            assert text_of(turn).startswith("echo:") and turn.status is TurnStatus.DONE
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_factory_rating_uses_a_separate_acp_process_with_no_tools(
    desktop_language, tmp_path, monkeypatch
):
    from functools import partial
    from types import SimpleNamespace
    from core.harness.native_summary import native_advisory
    from tests.fusion_backend_support import factory_peer, factory_turns

    async def scenario():
        engine = factory_peer(tmp_path, monkeypatch)
        engine.settings = SimpleNamespace(factory_enabled=True, factory_path="")
        engine.rating_stream = partial(native_advisory, engine)
        project = tmp_path / "proj"
        project.mkdir()
        session = await engine.open_new(project, model="demo-wire")
        try:
            assert session.send_prompt("Rate this inventory response.")
            assert await session.execution.wait() == (0, "done")
            turn = session.transcript.turns[-1]
            await until(
                lambda: any("参考评分：目标完成 8/10" in note for note in _notes(turn)), timeout=12
            )
            records = factory_turns(tmp_path)
            advisory = next(row for row in records if row["action"] == "advisory")
            primary = next(row for row in records if row["action"] != "advisory")
            assert advisory["tools"] == []
            assert advisory["pid"] != primary["pid"] and advisory["session"] != primary["session"]
            assert advisory["model"] == "demo-wire" and len(session.transcript.turns) == 1
        finally:
            await engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize("tool_attempt", [False, True])
def test_native_summary_decodes_its_configured_statistics_without_vendor_defaults(
    tmp_path, tool_attempt
):
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from core.harness.native_summary import native_advisory
    from core.provider.devin.guarded import DevinGuardedProfile
    from core.provider.devin.session import DevinSessionProfile
    from tests.acp_extension_support import EXTENSIONS, STATS

    async def scenario():
        session = replace(DevinSessionProfile(), extensions=EXTENSIONS)
        engine = SimpleNamespace(
            root=tmp_path,
            enabled=True,
            session_profile=session,
            account_service=SimpleNamespace(snapshot=lambda: {}),
            cli=SimpleNamespace(env={}),
        )
        profile = engine.guarded_profile = DevinGuardedProfile(engine)
        peer = SimpleNamespace(
            start=AsyncMock(), running=True, notify=AsyncMock(), close=AsyncMock()
        )

        async def request(method, params, **_options):
            if method == "session/new":
                assert params["mcpServers"] == []
                return {"sessionId": "native-session"}
            if method == "session/set_config_option":
                return {
                    "configOptions": [{"id": params["configId"], "currentValue": params["value"]}]
                }
            if method == "session/prompt":
                handlers = profile.create_client.call_args.kwargs
                notify = handlers["on_notification"]
                notify(EXTENSIONS.stats_method, {"sessionId": "native-session", **STATS})
                if tool_attempt:
                    from core.provider.acp.values import CANCELLED

                    target = {"sessionId": "native-session"}
                    reply = await handlers["on_request"]("session/request_permission", target, 1)
                    assert reply == CANCELLED
                    notify("session/update", {**target, "update": {"sessionUpdate": "tool_call"}})
                    await asyncio.sleep(0)
                    peer.notify.assert_awaited_once_with("session/cancel", target)
                notify(
                    "_cognition.ai/turn_stats",
                    {
                        "sessionId": "native-session",
                        "turnClientMessageId": "unrelated",
                        "responseDimensions": [{"uid": "output_tokens", "kind": {"value": 99}}],
                    },
                )
                notify(
                    "session/update",
                    {
                        "sessionId": "native-session",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"text": "result"},
                        },
                    },
                )
                return {"stopReason": "end_turn"}
            return {}

        peer.request = request
        profile.create_client = AsyncMock(return_value=peer)
        stream = native_advisory(engine, tmp_path, {"model": "native-model"})
        if tool_attempt:
            from core.provider.acp.errors import ACPError

            with pytest.raises(ACPError, match="acp.summary.tool_requested") as failure:
                async for event in stream:
                    assert not isinstance(event, (TextDone, Finished))
            assert failure.value.sent == "yes"
            peer.close.assert_awaited_once()
            return
        events = [event async for event in stream]
        assert [event.text for event in events if isinstance(event, TextDone)] == ["result"]
        assert isinstance(events[-1], Finished)
        assert events[-1].usage.tokens().to_json() == {
            "input": 90,
            "output": 8,
            "cacheWrite": None,
            "cacheRead": 30,
        }
        peer.close.assert_awaited_once()

    asyncio.run(scenario())


def test_v2_guarded_summary_keeps_only_the_latest_native_snapshots(tmp_path):
    from core.harness.native_summary import native_advisory
    from tests.test_factory import peer_requests

    async def scenario():
        engine, _, project = engine_for(tmp_path, peer="fake_factory_v2.py")
        try:
            events = [
                event
                async for event in native_advisory(
                    engine,
                    project,
                    {"model": "demo-model", "instructions": "Synthetic advisory", "input": []},
                )
            ]
            assert [event.text for event in events if isinstance(event, TextDone)] == [
                "Factory v2 answer"
            ]
            calls = peer_requests(tmp_path / "peer")
            assert any(row.get("method") == "session/close" for row in calls)
        finally:
            await engine.close_all()

    asyncio.run(scenario())


@pytest.mark.parametrize("backend", ["devin", "factory"])
@pytest.mark.parametrize("approved", [False, True])
def test_native_rating_runs_after_delivery_without_occupying_the_live_session(
    desktop_language,
    tmp_path,
    monkeypatch,
    backend: str,
    *,
    approved: bool,
) -> None:
    """Cover explicit scoring and design confirmation on both native backends."""

    async def scenario() -> None:
        """Hold the advisory while the same native session finishes a later request."""

        entered, release = asyncio.Event(), asyncio.Event()
        payloads: list[str] = []
        expected = "Check inventory before saving the report."
        result = (
            '{"goal":8,"evidence":0,"citations":[],"reason":"No recorded check."}'
            if approved
            else "malformed score"
        )
        expected_note = "参考评分：目标完成 8/10" if approved else "参考评分未生成"
        if backend == "devin":
            rig = make_engine(tmp_path)
            engine = rig.engine
            session = await engine.open_new(tmp_path, model="swe-2-high")

        else:
            engine, _, project = engine_for(tmp_path)
            session = await engine.open_new(project, model="demo-model")

        async def stream(project, request):
            assert request["model"] == ("swe-2-high" if backend == "devin" else "demo-model")
            assert not request.get("tools")
            payloads.append(str(request["input"]))
            entered.set()
            await release.wait()
            yield TextDone("score", result)
            yield Finished(None)

        monkeypatch.setattr(engine, "rating_stream", stream)
        try:
            assert session.state is SessionState.READY
            if approved:
                assert session.send_prompt("[design] Propose inventory checks.")
                assert await session.execution.wait() == (0, "done")
                if backend == "devin":
                    turn = session.transcript.turns[-1]
                    session.transcript.set_plan(turn, [{"content": expected, "status": "pending"}])
                assert not entered.is_set()
            msg = "I approve the design." if approved else "Rate this inventory deliverable."
            assert session.send_prompt(msg)
            handle = session.execution
            assert await asyncio.wait_for(handle.wait(), 5) == (0, "done")
            original = session.transcript.turns[-1]
            answer = text_of(original)
            assert answer and original.status is TurnStatus.DONE
            await asyncio.wait_for(entered.wait(), 5)
            assert len(payloads) == 1
            assert (expected if approved else msg) in payloads[0]
            assert session.send_prompt("Another inventory question.")
            assert await asyncio.wait_for(session.execution.wait(), 5) == (0, "done")
            later = session.transcript.turns[-1]
            release.set()
            await until(lambda: any(expected_note in note for note in _notes(original)))
            assert text_of(original) == answer and original.status is TurnStatus.DONE
            assert not any("参考评分" in note for note in _notes(later))
        finally:
            release.set()
            await engine.close_all()

    asyncio.run(scenario())
