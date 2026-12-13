# --------------------------------------------------------------------------
# Info      :   Checkpoint completion belongs to the physical write and its original archive.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Exercise storage without a desktop, model or provider connection.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from threading import Event
from unittest.mock import Mock

import pytest

from core.harness.errors import WittyHarnessError
from core.session.archive.mirror import ArchiveMirror
from core.session.checkpoint.writer import CheckpointWriter, WriteState
from core.session.record.saved import SavedSession
from core.session.record.store import SessionStore


def owners(tmp_path):
    saved = SavedSession("demo", "project", title="original")
    store = SessionStore(tmp_path)
    notice = Mock()
    view = WriteState(saved, False, False, False, False)
    mirror = ArchiveMirror(
        provisional=lambda: False,
        record=lambda: saved,
        create=Mock(),
        restore=Mock(),
        segment=lambda _: ("gpt", "gpt", "demo"),
        adopt_outputs=Mock(),
        notice=notice,
    )
    writer = CheckpointWriter(
        store,
        saved.id,
        view=lambda: view,
        snapshot=lambda: saved,
        archive=mirror,
        notice=notice,
        spawn=asyncio.create_task,
    )
    return saved, store, mirror, writer, notice


@pytest.mark.parametrize("replacement", [False, True])
def test_cancel_waits_for_disk_and_never_publishes_to_a_later_binding(
    tmp_path, monkeypatch, replacement
):
    saved, store, mirror, writer, notice = owners(tmp_path)
    before, after = Mock(), Mock()
    before.archive.sid, after.archive.sid = "first", "second"
    mirror.adopt(before)
    saved.items.append({"type": "message", "role": "user", "content": "original"})
    entered, release = Event(), Event()
    save = store.save

    def blocked(record):
        entered.set()
        assert release.wait(5)
        save(record)

    monkeypatch.setattr(store, "save", blocked)

    async def run():
        if not replacement:
            writer.written = True
        task = asyncio.create_task(
            writer.replacement() if replacement else writer.durable(required=True)
        )
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            mirror.adopt(after)
            saved.items[0]["content"] = "later"
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(0)
                assert writer.writing and not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not writer.writing and writer.written

    asyncio.run(run())
    durable = store.load(saved.id)
    assert durable.items[0]["content"] == "original" and durable.origin["sessionArchive"] == "first"
    after.sync.assert_not_called()
    if replacement:
        before.sync.assert_not_called()
    else:
        before.sync.assert_called_once_with(durable.items, durable.turns)
    notice.assert_not_called()


def test_failed_replacement_reports_failure_without_creating_or_publishing_an_archive(
    tmp_path, monkeypatch
):
    saved, store, mirror, writer, notice = owners(tmp_path)
    mirror.pending = True
    monkeypatch.setattr(store, "save", Mock(side_effect=OSError("disk unavailable")))
    with pytest.raises(WittyHarnessError, match="harness.checkpoint.write_failed"):
        asyncio.run(writer.replacement())
    assert writer.failed and not writer.written and not writer.writing
    assert store.load(saved.id) is None and mirror.pending and mirror.binding is None
    notice.assert_called_once()
