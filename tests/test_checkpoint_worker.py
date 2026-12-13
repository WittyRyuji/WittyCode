# --------------------------------------------------------------------------
# Info      :   Worker I/O never mutates live state, overtakes an earlier write, or weakens a…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-28
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Worker I/O never mutates live state, overtakes an earlier write, or weakens a required checkpoint."""

import asyncio
from threading import Event, get_ident
from types import SimpleNamespace

import pytest

from core.provider.common.responses import user_item
from core.session.conversation import HarnessSession
from core.harness.errors import WittyHarnessError
from core.session.record.saved import SavedTurn
from core.session.record.store import SessionStore
from core.session.state import SessionState


def controller(tmp_path):
    manager = SimpleNamespace(
        sessions=SessionStore(tmp_path / "archive"),
        notify_session=lambda *_: None,
        failure_message=lambda error: error.to_payload()["ErrorMsg"],
    )
    ctl = HarnessSession(manager, tmp_path / "project", state=SessionState.READY, session_id="demo")
    ctl.saved.turns = [SavedTurn(start=0, at=1, finished=2)]
    ctl.saved.items = [user_item("before", ())]
    ctl.checkpoints.written = True
    return ctl


def test_checkpoint_io_is_off_loop_and_two_writes_keep_a_detached_order(tmp_path, monkeypatch):
    ctl = controller(tmp_path)
    store = ctl.manager.sessions
    written = store.save
    main = get_ident()
    entered, release = Event(), Event()
    seen = []

    def save(snapshot):
        assert get_ident() != main
        if not seen:
            entered.set()
            assert release.wait(5)
        seen.append(snapshot.items[0]["content"][0]["text"])
        written(snapshot)

    monkeypatch.setattr(store, "save", save)

    async def run():
        first = asyncio.create_task(ctl.checkpoints.durable(required=True))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            ctl.saved.items[0]["content"][0]["text"] = "after"
            second = asyncio.create_task(ctl.checkpoints.durable(required=True))
            await asyncio.sleep(0.02)
            assert not first.done() and not second.done(), (
                "the loop was responsive while I/O was held"
            )
        finally:
            release.set()
        assert await first and await second

    asyncio.run(run())
    assert seen == ["before", "after"]
    assert store.load("demo").items[0]["content"][0]["text"] == "after"


@pytest.mark.parametrize("cancellations", [1, 2])
def test_cancelled_checkpoint_does_not_overtake_inflight_io(tmp_path, monkeypatch, cancellations):
    ctl = controller(tmp_path)
    store = ctl.manager.sessions
    written = store.save
    entered, release = Event(), Event()

    def save(snapshot):
        entered.set()
        assert release.wait(5)
        written(snapshot)

    monkeypatch.setattr(store, "save", save)

    async def run():
        task = asyncio.create_task(ctl.checkpoints.durable(required=True))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            for _ in range(cancellations):
                task.cancel()
                await asyncio.sleep(0)
                assert not task.done() and ctl.checkpoints.writing
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not ctl.checkpoints.writing and store.load("demo") is not None

    asyncio.run(run())


def test_required_worker_checkpoint_reports_disk_failure_to_caller(tmp_path, monkeypatch):
    ctl = controller(tmp_path)
    monkeypatch.setattr(
        ctl.manager.sessions,
        "save",
        lambda _: (_ for _ in ()).throw(OSError("synthetic disk failure")),
    )
    with pytest.raises(WittyHarnessError) as caught:
        asyncio.run(ctl.checkpoints.durable(required=True))
    assert caught.value.reason == "harness.checkpoint.write_failed" and ctl.checkpoints.failed
    assert not ctl.checkpoints.writing
