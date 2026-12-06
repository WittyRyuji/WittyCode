# --------------------------------------------------------------------------
# Info      :   Check a real session's delivery boundary and late transport settlement with synthetic peers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Count HTTP submissions and inspect the persisted turn, not just the receipt callbacks.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio

import pytest

from core.provider.inference import Finished, ItemDone, TextDelta, Usage
from core.provider.openai.errors import ChatGPTError, RequestNotSent, request_refused
from desktop.core.session import turn_lifetime
from tests.chatgpt_support import finish_turn, make_engine
from tests.fake_responses import FakeResponses, http_error


@pytest.mark.parametrize(
    ("error", "refused"),
    [
        (RequestNotSent("could not construct request", code="api"), True),
        (ChatGPTError("could not decode reply", code="api"), False),
        (ValueError("malformed response"), False),
        (ChatGPTError("gateway timed out", status=504), False),
    ],
)
def test_only_proven_rejection_allows_draft_rollback(error, refused):
    assert request_refused(error, started=False) is refused


@pytest.mark.parametrize("refused", [False, True], ids=["silent-eof", "http-refusal"])
def test_single_submission_keeps_uncertainty_but_retracts_a_refused_first_prompt(tmp_path, refused):
    async def run():
        with FakeResponses() as peer:
            peer.script(http_error(400, {"error": {"message": "invalid input"}}) if refused else [])
            engine = make_engine(tmp_path, peer)
            session = await engine.open_new(tmp_path / "project", model="gpt-6-luna")
            try:
                assert session.send_prompt("inspect the sample")
                await finish_turn(session)
                assert len(peer.requests) == 1
                saved = engine.sessions.load(session.session_id)
                if refused:
                    assert saved is None and not session.history_ready
                else:
                    assert saved is not None and session.history_ready
                    assert [turn.status for turn in saved.turns] == ["failed"]
                    assert [item.get("role") for item in saved.items] == ["user"]
            finally:
                await engine.close_all()

    asyncio.run(run())


def test_old_response_after_replacement_settles_cannot_change_its_measurement(
    tmp_path, monkeypatch
):
    async def run():
        waiting, release = asyncio.Event(), asyncio.Event()
        calls = 0

        async def stream(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                waiting.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    await release.wait()
                yield TextDelta("old", "late output")
            else:
                yield TextDelta("new", "current answer")
                yield ItemDone(
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "current answer"}],
                    }
                )
            yield Finished(Usage(input_tokens=80, output_tokens=5))

        engine = make_engine(tmp_path, None)
        engine.stream = stream
        session = await engine.open_new(tmp_path / "project", model="gpt-6-luna")
        monkeypatch.setattr(turn_lifetime, "INTERRUPT_GRACE_SECONDS", 0.02)
        try:
            assert session.send_prompt("old")
            await asyncio.wait_for(waiting.wait(), 5)
            old = session.execution
            await session.interrupt()
            assert not old.done() and session.send_prompt("next")
            await finish_turn(session)
            measured = session.meter.measure
            assert measured is not None
            release.set()
            await asyncio.wait_for(old.wait(), 5)
            assert session.meter.measure == measured
            saved = engine.sessions.load(session.session_id)
            assert calls == 2 and [turn.status for turn in saved.turns] == ["interrupted", "done"]
            assert "late output" not in str(saved.items) and "current answer" in str(saved.items)
        finally:
            release.set()
            await engine.close_all()

    asyncio.run(run())
