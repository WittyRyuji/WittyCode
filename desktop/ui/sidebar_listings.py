# --------------------------------------------------------------------------
# Info      :   Read saved session summaries for the registered project shown in the sidebar.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only the newest listing may publish; listing a row never restores its controller.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from core.session.identity import ROW_PREFIXES, row_id
from desktop.sidebar import SavedRow, Sidebar
from workspace.project import folder_key

Summaries = Callable[[str, None], Awaitable[Sequence[Any]]]


def aware(stamp: datetime | None) -> datetime:
    if stamp is None:
        return datetime.fromtimestamp(0, timezone.utc)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


class SidebarListings:
    """Own in-flight listing identity and activity timestamps, not the workspace or live sessions."""

    def __init__(
        self,
        sidebar: Sidebar,
        *,
        factory: Summaries | None,
        devin: Summaries | None,
        own: Summaries | None,
        has_api: Callable[[], bool],
        model: Callable[[str, str], str],
        include_devin: Callable[[str, bool], bool],
        cache: Callable[[str, Sequence[SavedRow]], None],
        staged_sources: Callable[[str, Sequence[str]], dict[str, str]],
    ) -> None:
        self.sidebar = sidebar
        self._factory, self._devin, self._own = factory, devin, own
        self._has_api, self._model = has_api, model
        self._include_devin, self._cache = include_devin, cache
        self._staged_sources = staged_sources
        self._spoken: dict[str, float] = {}
        self._loading: dict[str, asyncio.Future[None]] = {}
        self._closed = False

    def remember_activity(self, row: str, stamp: float) -> None:
        self._spoken[row] = max(stamp, self._spoken.get(row, 0.0))

    def forget(self, folder: str) -> None:
        self._loading.pop(folder_key(folder), None)
        self.sidebar.forget(folder)

    def close(self) -> None:
        self._closed = True
        self._loading.clear()

    async def refresh(self, folder: str) -> None:
        """An explicit refresh waits for the publication even if a later reload supersedes it."""
        root = self.sidebar.workspace.find(folder)
        if root is None:
            return
        key = folder_key(root)
        await self.reload(root)
        while latest := self._loading.get(key):
            await asyncio.shield(latest)

    async def reload(self, folder: str, *, cached: Sequence[SavedRow] | None = None) -> None:
        root = self.sidebar.workspace.find(folder)
        if root is None or self._closed:
            return
        key = folder_key(root)
        ticket = self._loading[key] = asyncio.get_running_loop().create_future()

        def current() -> bool:
            return self._loading.get(key) is ticket and self.sidebar.workspace.contains(root)

        try:
            if cached is not None:
                visible = await self._published(root, cached)
                if current():
                    self.sidebar.replace_saved(root, visible)
                return
            rows: list[SavedRow] = []
            native_prompts: dict[str, bool] = {}
            prefs = self.sidebar.settings
            own = prefs.chatgpt_enabled or self._has_api()
            feeds = (
                ("factory", self._factory if prefs.factory_enabled else None),
                ("devin", self._devin if prefs.devin_enabled else None),
            )
            for engine, read in (
                *feeds,
                ("chatgpt", self._own if own or any(f for _, f in feeds) else None),
            ):
                if not current():
                    return
                if read is None:
                    continue
                try:
                    # No activity cutoff: manually ordered rows can be older than the first page.
                    items = await read(root, None)
                except Exception:
                    # A transient native listing failure is not a deletion. Keep only this feed's rows.
                    rows.extend(
                        row
                        for row in self.sidebar.saved_for(root)
                        if row.engine == engine and (engine != "chatgpt" or own or row.fusion)
                    )
                    continue
                for item in items:
                    ident = row_id(engine, item.id)
                    if engine == "chatgpt":
                        if not own and not item.fusion:
                            continue  # A native Fusion seat reads the host archive, not the standalone CLI index.
                        rows.append(
                            SavedRow(
                                ident,
                                item.id,
                                engine,
                                item.title or "",
                                datetime.fromtimestamp(item.modified_at, timezone.utc),
                                item.messages,
                                self._model(engine, item.model) if item.model else "",
                                datetime.fromtimestamp(item.created_at, timezone.utc),
                                fusion=item.fusion,
                            )
                        )
                    else:
                        if engine == "devin":
                            native_prompts[ident] = getattr(item, "has_user_messages", False)
                        rows.append(
                            SavedRow(
                                ident,
                                item.id,
                                engine,
                                item.title or "",
                                aware(item.modified_at),
                                item.message_count or 0,
                                self._model(engine, item.model) if engine == "factory" else "",
                                aware(item.created_at) if engine == "devin" else item.created_at,
                            )
                        )
            if not current():
                return
            rows = await self._published(root, rows)
            if not current():
                return
            rows = [
                row
                for row in rows
                if row.id not in native_prompts
                or self._include_devin(row.id, native_prompts[row.id])
            ]
            for index, row in enumerate(rows):
                if (
                    row.engine != "factory"
                    and (spoken := self._spoken.get(row.id))
                    and spoken > row.modified.timestamp()
                ):
                    rows[index] = replace(
                        row, modified=datetime.fromtimestamp(spoken, timezone.utc)
                    )
            self._include_linked(root, rows)
            self.sidebar.replace_saved(root, rows)
            self._cache(root, rows)
            self.sidebar.schedule(root)
        finally:
            if self._loading.get(key) is ticket:
                del self._loading[key]
            ticket.set_result(None)

    async def _published(self, root: str, rows: Sequence[SavedRow]) -> list[SavedRow]:
        if not rows:
            return []
        sources = await asyncio.to_thread(self._staged_sources, root, [row.id for row in rows])
        # Read the live aliases after I/O. A staged checkpoint is not a second conversation.
        return [
            row
            for row in rows
            if row.id not in sources
            or self.sidebar.resolve(sources[row.id]) == self.sidebar.resolve(row.id)
        ]

    def _include_linked(self, root: str, rows: list[SavedRow]) -> None:
        # A committed replacement may not yet have messages in its native index.
        prefixes = {prefix: engine for engine, prefix in ROW_PREFIXES.items()}
        known = {row.id for row in rows}
        for head in set(self.sidebar.settings.session_links.values()):
            if head in known or self.sidebar.resolve(head) != head:
                continue
            cached = next((row for row in self.sidebar.saved_for(root) if row.id == head), None)
            if cached is None:
                previous = next((row for row in rows if self.sidebar.resolve(row.id) == head), None)
                prefix, sep, native = head.partition(":")
                engine = prefixes.get(prefix + sep)
                if previous is None or not engine or not native:
                    continue
                cached = replace(
                    previous, id=head, engine=engine, native=native, model="", fusion=False
                )
            rows.append(cached)
            known.add(head)
