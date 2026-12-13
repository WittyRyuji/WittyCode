# --------------------------------------------------------------------------
# Info      :   Read a local history page or explicitly prepare a missing display index.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only explicit import receives a temporary native transcript reader.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial

from core.provider.sources import OWN_ENGINE
from core.session.record.history import ConversationHistory, prepend
from desktop.ui.page.cache import CacheProjectMismatch
from desktop.ui.page.turn_window import DiskView
from desktop.ui.session.browse import BrowseSession
from desktop.ui.history.projection import read_projected
from desktop.ui.page.display_cache import DisplayCache
from desktop.ui.service.platform import AppError


class HistoryPages:
    def __init__(
        self,
        display: DisplayCache,
        history: ConversationHistory,
        store,
        *,
        registry,
        thumbnail,
        linked,
    ) -> None:
        self._display, self._history, self._store = display, history, store
        self._registry, self._thumbnail, self._linked = registry, thumbnail, linked

    def reader(self, project: str, *, binding=None):
        read = getattr(self._store, "read_page", None)
        if read is None:
            return None
        return partial(
            read_projected,
            read,
            project=project,
            registry=self._registry,
            binding=binding,
            thumbnail=self._thumbnail,
        )

    async def read(self, row: str, project: str) -> DiskView | None:
        return await self._display.read(row, project, partial(self.reader, project))

    async def prepare_own(self, native: str, project: str, *, binding=None) -> bool:
        prepare = getattr(self._store, "prepare_pages", None)
        if prepare is None:
            return False
        return await asyncio.to_thread(prepare, native, project, binding=binding)

    async def _own_turns(self, view: BrowseSession, current: Callable[[], bool]):
        read = self.reader(view.project)
        if not read or not await self.prepare_own(view.session_id, view.project):
            return None
        chunks, cursor = [], None
        while current():
            page = await asyncio.to_thread(read, view.session_id, cursor)
            if page is None or (cursor is not None and page.cursor.end >= cursor.end):
                return None
            chunks.append(page.turns)
            cursor = page.cursor
            if not cursor.end:
                return [turn for chunk in reversed(chunks) for turn in chunk]
        return None

    async def prepare(
        self,
        row: str,
        view: BrowseSession,
        *,
        meta: dict,
        current: Callable[[], bool],
        encode,
        inspect,
    ) -> DiskView | None:
        """An explicit rebuild may import; a revoked page cannot request an import or publish it."""
        local = view.engine == OWN_ENGINE and not self._linked(row)
        if not local or not await self.prepare_own(view.session_id, view.project):
            try:
                await asyncio.to_thread(
                    self._display.store(row).prepare_session, row, project=view.project
                )
            except CacheProjectMismatch as error:
                raise AppError(str(error)) from error
        page = await self.read(row, view.project)
        if not current():
            return None
        if page is not None:
            return page
        unavailable = "无法建立分页索引。未改动原存档，也没有发送消息。"
        if local:
            raise AppError(unavailable)
        prefix = None
        if self._linked(row):
            prefix = await asyncio.to_thread(self._history.require_linked, row, view.project)
            if not current():
                return None
        if view.engine == OWN_ENGINE:
            segment = await self._own_turns(view, current)
            if not current():
                return None
            if segment is None:
                raise AppError(unavailable)
            turns = [encode(turn) for turn in prefix["turns"]] if prefix else []
            turns.extend(segment)
        else:
            if inspect is None:
                raise AppError("原会话离线，未导入记录。")
            async with inspect() as transcript:
                if not current():
                    return None
                if prefix:
                    prepend(transcript, prefix["turns"], row)
                turns = [encode(turn) for turn in transcript.turns]
        if not current():
            return None
        await self._display.put(
            row,
            {
                "project": view.project,
                "title": view.title,
                "activeAt": view.active_at,
                "turns": turns,
                "engine": view.engine,
                "meta": meta,
                "ledger": prefix["ledger"] if prefix else {},
            },
        )
        page = await self.read(row, view.project)
        if not current():
            return None
        if page is None:
            raise AppError(unavailable)
        return page
