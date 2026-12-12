# --------------------------------------------------------------------------
# Info      :   Verify candidate identity, write lifetime and publication without opening an engine.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Cancelling an in-flight write stops the next step, not the writer already holding the record.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.session.conversation_history import ConversationHistory, HistoryUnavailable
from core.session.binding.registry import SessionRegistry
from core.session.binding.replacement import Replacement
from core.session.state import SessionState
from core.session.view.transcript import Transcript
from core.session.meter.token_count import UsageLedger


def fixture(tmp_path, stored):
    source = SimpleNamespace(
        engine="devin", session_id="first", transcript=Transcript(), project=tmp_path, active_at=7
    )
    candidate = SimpleNamespace(
        engine="chatgpt",
        session_id="second",
        transcript=source.transcript.binding_draft(),
        project=tmp_path,
        state=SessionState.READY,
        model="demo",
    )
    sessions = SessionRegistry()
    session = SimpleNamespace(
        cid="tab",
        project=str(tmp_path),
        controller=source,
        in_history=stored,
        history=None,
        created_at=1,
        queue=Mock(),
        selection=Mock(),
        ledger=UsageLedger(),
    )
    sessions.register(session)
    history = ConversationHistory(tmp_path / "history")
    save = AsyncMock()
    replacement = Replacement(
        sessions,
        session,
        history,
        engine="chatgpt",
        model="demo",
        old_row="dv:first",
        title="test",
        prior=(),
        retained=None,
        identity=lambda *_: nullcontext(),
        save_candidate=save,
    )
    return replacement, session, candidate, history, save


@pytest.mark.parametrize("stored", [False, True])
def test_publish_only_the_checked_candidate_and_ledger(tmp_path, stored):
    async def go():
        edit, session, candidate, history, save = fixture(tmp_path, stored)
        source, ledger, enter = session.controller, UsageLedger(), Mock()
        with pytest.raises(HistoryUnavailable):
            edit.publish(candidate, ledger, enter)
        record = await edit.checkpoint(candidate, ledger, None, None)
        assert history.load("cg:second") == (record if stored else None)
        assert session.selection.stage.call_count == save.await_count == int(stored)
        for key, wrong in (
            ("engine", "devin"),
            ("model", "fallback"),
            ("project", tmp_path.parent),
            ("session_id", "third"),
            ("state", SessionState.DEAD),
        ):
            previous = getattr(candidate, key)
            setattr(candidate, key, wrong)
            with pytest.raises(HistoryUnavailable):
                edit.publish(candidate, ledger, enter)
            setattr(candidate, key, previous)
        with pytest.raises(HistoryUnavailable):
            edit.publish(candidate, UsageLedger(), enter)
        assert edit.current() is source and session.controller is source and session.history is None
        enter.assert_not_called()
        edit.publish(candidate, ledger, enter)
        assert (
            session.controller is candidate
            and candidate.transcript is source.transcript
            and session.ledger is ledger
        )
        assert edit.current() is None and session.history is (record if stored else None)
        enter.assert_called_once()
        session.queue.retire.assert_called_once_with(source)

    asyncio.run(go())


@pytest.mark.parametrize("blocked", ["intent", "history", "candidate"])
def test_cancel_drains_just_the_started_write_then_stops(tmp_path, monkeypatch, blocked):
    async def go():
        edit, session, candidate, history, save = fixture(tmp_path, True)
        started, release, done = threading.Event(), threading.Event(), threading.Event()
        writer = history.save

        def barrier(*args):
            started.set()
            if not release.wait(5):
                raise TimeoutError("write barrier not released")
            if blocked == "history":
                writer(*args)
            done.set()

        if blocked == "intent":
            session.selection.stage.side_effect = barrier
        elif blocked == "history":
            monkeypatch.setattr(history, "save", barrier)
        else:

            async def persist(_):
                await asyncio.to_thread(barrier)

            save.side_effect = persist
        ledger = UsageLedger()
        work = asyncio.create_task(edit.checkpoint(candidate, ledger, None, None))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            for _ in range(2):
                work.cancel()
                await asyncio.sleep(0)
                assert not work.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await work
        assert done.is_set() and save.await_count == int(blocked == "candidate")
        assert (history.load("cg:second") is None) == (blocked == "intent")
        with pytest.raises(HistoryUnavailable):
            edit.publish(candidate, ledger, Mock())
        assert edit.current() is session.controller

    asyncio.run(go())
