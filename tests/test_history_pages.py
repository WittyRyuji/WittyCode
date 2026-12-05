# --------------------------------------------------------------------------
# Info      :   Verify bounded local reading and the explicit history import boundary.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   No application, model, provider account or native controller is needed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.session.conversation_history import ConversationHistory
from desktop.core.cache import Cache
from desktop.ui.browse_session import BrowseSession
from desktop.ui.display_cache import DisplayCache
from desktop.ui.history_pages import HistoryPages
from desktop.ui.platform import AppError


def pages_for(root):
    cache = Cache(root / "cache")
    display = DisplayCache(cache, cache, linked=lambda _: False)
    pages = HistoryPages(
        display,
        ConversationHistory(root / "history"),
        None,
        registry=None,
        thumbnail=None,
        linked=lambda _: False,
    )
    return pages, cache


def test_local_read_is_five_turns_and_foreign_reindex_leaves_both_files_unchanged(tmp_path):
    async def scenario():
        pages, cache = pages_for(tmp_path)
        row, project = "dv:record", str(tmp_path / "owner")
        cache.save_session(row, {"project": project, "turns": [{"id": str(i)} for i in range(12)]})
        path = cache.session_path(row)
        index = cache._page_index(path)
        before = path.read_bytes(), index.read_bytes()
        tail = await pages.read(row, project)
        assert [turn["id"] for turn in tail.page.turns] == list(map(str, range(7, 12)))
        other = BrowseSession(str(tmp_path / "other"), "devin", "record", "Record", 1)
        assert await pages.read(row, other.project) is None
        inspect = Mock(side_effect=AssertionError("foreign session must not connect"))
        with pytest.raises(AppError, match="不属于当前项目"):
            await pages.prepare(
                row, other, meta={}, current=lambda: True, encode=Mock(), inspect=inspect
            )
        inspect.assert_not_called()
        assert (path.read_bytes(), index.read_bytes()) == before

    asyncio.run(scenario())


@pytest.mark.parametrize("revoked", [True, False])
def test_explicit_import_publishes_only_after_reader_closes_and_view_is_current(tmp_path, revoked):
    async def scenario():
        pages, cache = pages_for(tmp_path)
        row = "fy:record"
        view = BrowseSession(str(tmp_path), "factory", "record", "Record", 1)
        closed = False

        @asynccontextmanager
        async def inspect():
            nonlocal closed
            yield SimpleNamespace(turns=["first", "second"])
            assert cache.load_session(row) is None
            closed = True

        assert await pages.read(row, view.project) is None
        result = await pages.prepare(
            row,
            view,
            meta={},
            current=lambda: not (revoked and closed),
            encode=lambda turn: {"id": turn},
            inspect=inspect,
        )
        assert closed
        if revoked:
            assert result is None and cache.load_session(row) is None
        else:
            assert result.page.turns == [{"id": "first"}, {"id": "second"}]

    asyncio.run(scenario())
