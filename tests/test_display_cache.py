# --------------------------------------------------------------------------
# Info      :   Exercise first-paint caching, ordered publication and close/reopen without an engine.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A blocked write is synthetic and every disk path belongs to the managed run.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import threading

import pytest

from desktop.ui.page.cache import Cache
from desktop.ui.page import display_cache
from desktop.ui.page.display_cache import DisplayCache


def test_exit_publishes_last_index_after_an_older_write_finishes(tmp_path, monkeypatch):
    async def scenario():
        store = Cache(tmp_path / "cache")
        cache = DisplayCache(store, store, linked=lambda _: False)
        entered, release = threading.Event(), threading.Event()
        save, seen = store.save_index, []

        def delayed(snapshot):
            if snapshot["devin"]["auth"] == "signed-in":
                entered.set()
                assert release.wait(5)
            seen.append(snapshot["devin"]["auth"])
            save(snapshot)

        monkeypatch.setattr(display_cache, "INDEX_SECONDS", 0)
        monkeypatch.setattr(store, "save_index", delayed)
        cache.index.remember_accounts({"devin": {"auth": "signed-in"}})
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            cache.index.remember_accounts({"devin": {"auth": "signed-out"}})
            closing = asyncio.create_task(cache.flush(close=True))
            await asyncio.sleep(0)
            assert not closing.done()
        finally:
            release.set()
        await closing
        assert seen == ["signed-in", "signed-out"]
        assert store.load_index()["devin"]["auth"] == "signed-out"

    asyncio.run(scenario())


def test_reopen_awaits_last_native_snapshot_even_when_another_reader_is_cancelled(
    tmp_path, monkeypatch
):
    async def scenario():
        store = Cache(tmp_path / "native")
        cache = DisplayCache(Cache(None), store, linked=lambda _: False)
        row, folder = "dv:demo", str(tmp_path)
        entered, release = threading.Event(), threading.Event()
        save = store.save_session

        def delayed(key, snapshot):
            if snapshot["title"] == "first":
                entered.set()
                assert release.wait(5)
            save(key, snapshot)

        def mark(title):
            data = {"project": folder, "title": title, "turns": [{"id": "t1", "text": title}]}
            cache.mark("tab", row, lambda: (row, data), ready=True)
            cache.release("tab")

        monkeypatch.setattr(store, "save_session", delayed)
        mark("first")
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            mark("last")
            reader = asyncio.create_task(cache.read(row, folder, pytest.fail))
            await asyncio.sleep(0)
            assert not reader.done()
            reader.cancel()
            with pytest.raises(asyncio.CancelledError):
                await reader
        finally:
            release.set()
        view = await cache.read(row, folder, pytest.fail)
        assert view.page.turns[0]["text"] == "last"
        await cache.flush(close=True)
        cache.mark("retired", row, pytest.fail, ready=True)
        assert not cache.dirty("retired")

    asyncio.run(scenario())
