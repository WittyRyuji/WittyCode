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

from core.provider.inference import Finished, ItemDone, Started, TextDelta, Usage
from core.harness.side_stream import request as side_request
from core.harness.errors import WittyHarnessError
from core.provider.common.http import response_failure
from core.provider.errors import request_refused
from core.session.turn import lifetime as turn_lifetime
from tests.chatgpt_support import finish_turn, make_engine
from tests.fake_responses import FakeResponses, http_error


@pytest.mark.parametrize(
    ("error", "refused"),
    [
        (WittyHarnessError("api.setup.config", sent="no"), True),
        (response_failure("could not decode reply", code="api"), False),
        (ValueError("malformed response"), False),
        (
            response_failure(
                "account lookup unavailable", code="subscription_sharing_user_unavailable"
            ),
            False,
        ),
        (response_failure("gateway timed out", status=504), False),
        (WittyHarnessError("harness.request.invalid", detail={"status": 400}), False),
        (response_failure("invalid", code="invalid_request_error"), True),
        (response_failure("foreign", code="subscription_sharing_invalid_user"), False),
    ],
)
def test_only_proven_rejection_allows_draft_rollback(error, refused):
    assert request_refused(error, started=False) is refused


@pytest.mark.parametrize(
    "events,sent", [([], "unknown"), ([Started()], "yes"), ([Finished(None)], "yes")]
)
def test_incomplete_side_request_reports_only_observed_delivery(events, sent):
    async def stream(body):
        for event in events:
            yield event

    body = {"tool_choice": {"type": "function", "name": "summary"}}
    with pytest.raises(WittyHarnessError) as caught:
        asyncio.run(side_request(stream, body))
    assert caught.value.sent == sent and caught.value.reason == "harness.request.failed"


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


@pytest.mark.parametrize(
    "error,reason",
    [(RuntimeError, "harness.loop.internal"), (ValueError, "harness.stream.delivery")],
)
def test_unexpected_decoder_failure_keeps_the_receipt_without_exposing_wire_data(
    tmp_path, error, reason
):
    from desktop.localization.messages import message

    requests = []

    async def stream(request):
        requests.append(request)
        yield Started()
        raise error("private reply fragment")

    async def run():
        engine = make_engine(tmp_path, None)
        engine.stream = stream
        session = await engine.open_new(tmp_path / "project", model="gpt-6-luna")
        try:
            assert session.send_prompt("submitted")
            await finish_turn(session)
            stored = engine.sessions.load(session.session_id)
            assert len(requests) == 1
            assert stored.turns[-1].error == message(f"error.{reason}")
            assert "private reply fragment" not in str(session.transcript.turns) + str(stored)
        finally:
            await engine.close_all()

    asyncio.run(run())


def test_local_binding_veto_never_marks_the_first_message_as_submitted(tmp_path, monkeypatch):
    async def run():
        with FakeResponses() as peer:
            engine = make_engine(tmp_path, peer)
            session = await engine.open_new(tmp_path / "project", model="gpt-6-luna")

            def veto():
                raise ValueError("binding changed before submission")

            monkeypatch.setattr(session, "check_fusion_title_source", veto)
            try:
                assert session.send_prompt("inspect the sample")
                await finish_turn(session)
                assert not peer.requests and engine.sessions.load(session.session_id) is None
            finally:
                await engine.close_all()

    asyncio.run(run())


def test_late_speed_lookup_cannot_clear_the_next_turn_choice(tmp_path, monkeypatch):
    async def run():
        entered, resume = asyncio.Event(), asyncio.Event()

        async def late_lookup(*args):
            entered.set()
            try:
                await resume.wait()
            except asyncio.CancelledError:
                await resume.wait()
            return None

        engine = make_engine(tmp_path, None)
        session = await engine.open_new(tmp_path / "project", model="gpt-6-luna")
        monkeypatch.setattr(turn_lifetime, "INTERRUPT_GRACE_SECONDS", 0.02)
        monkeypatch.setattr(engine.plan_directory, "turn_service_tier", late_lookup)
        try:
            choice = ("demo-scope", "priority")
            session.speed = choice
            assert session.send_prompt("first")
            await asyncio.wait_for(entered.wait(), 3)
            old = session.execution
            await session.interrupt()
            resume.set()
            await asyncio.wait_for(old.wait(), 3)
            assert session.speed == choice and not session.history_ready
        finally:
            resume.set()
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
