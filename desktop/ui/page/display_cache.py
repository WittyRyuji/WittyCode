# --------------------------------------------------------------------------
# Info      :   Keep the desktop's first paint and local conversation pages available offline.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Display snapshots are not session archives and never restore a model connection.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import copy
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import Any

from core.provider.sources import GROK_PREFIX, OWN_ENGINE
from desktop.ui.page.cache import Cache
from desktop.setting.catalog import Catalog
from desktop.ui.page.turn_window import DiskView
from core.session.binding.identity import CHATGPT_ROW_PREFIX
from desktop.sidebar import SavedRow, row_from_cache, row_to_cache
from workspace.project import normalize_folder

INDEX_SECONDS = 1.0
SNAPSHOT_SECONDS = 2.0
Snapshot = tuple[str, dict[str, Any]]


class DisplayIndex:
    """First-paint metadata. Never treat a cached model or account as authority to connect."""

    def __init__(self, changed: Callable[[], None]):
        self._changed = changed
        self._data: dict[str, Any] = {}
        self.windows: dict[str, int] = {}
        self.loaded = False

    def load(self, store: Cache) -> bool:
        if self.loaded:
            return False
        self.loaded = True
        self._data = {k: v for k, v in store.load_index().items() if k != "v"}
        raw = self._data.get("windows")
        if isinstance(raw, dict):
            self.windows = {k: int(v) for k, v in raw.items() if self._window_size(v)}
        return True

    @staticmethod
    def _window_size(value: Any) -> bool:
        return (type(value) is int or type(value) is float and math.isfinite(value)) and value >= 1

    def snapshot(self) -> dict:
        return copy.deepcopy(self._data)

    def cached_rows(self, contains: Callable[[str], bool]) -> dict[str, list[SavedRow]]:
        rows = self._data.get("rows")
        return {
            folder: [row for item in items if (row := row_from_cache(item))]
            for folder, items in (rows.items() if isinstance(rows, dict) else ())
            if contains(folder) and isinstance(items, list)
        }

    def cached_models(self, grok_ids: set[str]) -> Catalog | None:
        models = self._data.get("models")
        if not isinstance(models, list):
            return None
        items = [
            m
            for m in models
            if isinstance(m, dict)
            and isinstance(mid := m.get("id"), str)
            and (not mid.startswith(GROK_PREFIX) or mid in grok_ids)
        ]
        return Catalog.from_items(items) if items else None

    def remember_accounts(self, payload: Mapping[str, Any]) -> None:
        devin = payload.get("devin")
        if isinstance(devin, Mapping) and devin.get("auth") in ("signed-in", "signed-out"):
            self._data["devin"] = {
                k: devin[k] for k in ("cli", "auth", "email", "plan") if k in devin
            }
            self._changed()

    def cached_devin(self, enabled: bool) -> dict | None:
        cached = self._data.get("devin")
        if isinstance(cached, dict) and cached.get("auth") in ("signed-in", "signed-out"):
            return {**cached, "cli": "found", "enabled": enabled}
        return None

    def remember_rows(self, folder: str, rows: Sequence[SavedRow]) -> None:
        if not isinstance(self._data.get("rows"), dict):
            self._data["rows"] = {}
        self._data["rows"][normalize_folder(folder)] = [row_to_cache(row) for row in rows]
        self._changed()

    def remember_models(self, catalog: Catalog) -> None:
        if catalog.models:
            self._data["models"] = catalog.cache_items()
            self._changed()

    def learn_window(
        self, catalog: Catalog, engine: str, model_id: str, served: str, window: Any
    ) -> None:
        if not isinstance(model_id, str) or not model_id or not self._window_size(window):
            return
        if self.windows.get(model_id) == window or (
            served and catalog.page_id(engine, served) != model_id
        ):
            return
        self.windows[model_id] = int(window)
        self._data["windows"] = self.windows
        self._changed()

    def learn_snapshot(self, snapshot: Mapping[str, Any], catalog: Catalog) -> None:
        meta = snapshot.get("meta")
        if not isinstance(meta, Mapping):
            return
        context, settings = meta.get("context"), meta.get("settings")
        if isinstance(context, Mapping) and isinstance(settings, Mapping):
            model = settings.get("model")
            if isinstance(model, str) and model not in self.windows:
                self.learn_window(
                    catalog,
                    str(snapshot.get("engine") or OWN_ENGINE),
                    model,
                    str(context.get("model") or ""),
                    context.get("window"),
                )


class DisplayCache:
    """Own deferred captures and serialize writes for each row (and for the shared index)."""

    def __init__(self, primary: Cache, native: Cache, *, linked: Callable[[str], bool]):
        self.primary, self._native, self._linked = primary, native, linked
        self.index = DisplayIndex(self._index_changed)
        self._index_timer: asyncio.TimerHandle | None = None
        self._timers: dict[str, asyncio.TimerHandle] = {}
        self._dirty: dict[str, Callable[[], Snapshot | None]] = {}
        self._writers: dict[str | None, asyncio.Task] = {}
        self._closed = False

    def store(self, row: str) -> Cache:
        return self._native if row.startswith(("dv:", "fy:")) or self._linked(row) else self.primary

    def _enqueue(self, key: str | None, write: Callable[[], None]) -> asyncio.Task:
        previous = self._writers.get(key)

        async def ordered():
            try:
                if previous is not None:
                    await asyncio.gather(previous, return_exceptions=True)
                await asyncio.to_thread(write)
            finally:
                if self._writers.get(key) is asyncio.current_task():
                    del self._writers[key]

        task = self._writers[key] = asyncio.create_task(ordered())
        task.add_done_callback(self._observe_write)
        return task

    @staticmethod
    def _observe_write(task: asyncio.Task) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            logging.getLogger(__name__).warning("display cache write failed: %s", error)

    def _index_changed(self) -> None:
        if self.primary.enabled and self._index_timer is None and not self._closed:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self._index_timer = loop.call_later(INDEX_SECONDS, self._commit_index)

    def _commit_index(self) -> None:
        if self._index_timer is not None:
            self._index_timer.cancel()
            self._index_timer = None
        if self.primary.enabled and (snapshot := self.index.snapshot()):
            self._enqueue(None, partial(self.primary.save_index, snapshot))

    def dirty(self, cid: str) -> bool:
        return cid in self._dirty

    def mark(
        self, cid: str, row: str, capture: Callable[[], Snapshot | None], *, ready: bool
    ) -> None:
        if self._closed or not self.store(row).enabled:
            return
        self._dirty[cid] = capture
        if ready and cid not in self._timers:
            self._timers[cid] = asyncio.get_running_loop().call_later(
                SNAPSHOT_SECONDS, self.release, cid
            )

    def release(self, cid: str, *, save: bool = True) -> None:
        if timer := self._timers.pop(cid, None):
            timer.cancel()
        capture = self._dirty.pop(cid, None)
        if save and capture is not None and (built := capture()) is not None:
            self._save(*built)

    def _save(self, row: str, data: dict) -> asyncio.Task:
        # Rendered turns are detached values. Freeze caller-owned mutable metadata before the worker starts.
        snapshot = {
            key: list(value) if key == "turns" else copy.deepcopy(value)
            for key, value in data.items()
        }
        return self._enqueue(row, partial(self.store(row).save_session, row, snapshot))

    async def put(self, row: str, data: dict) -> None:
        if not self._closed:
            await asyncio.shield(self._save(row, copy.deepcopy(data)))

    async def read(
        self, row: str, folder: str, native_reader: Callable[[], Callable | None]
    ) -> DiskView | None:
        if pending := self._writers.get(row):
            await asyncio.shield(pending)
        if row.startswith(CHATGPT_ROW_PREFIX) and not self._linked(row):
            reader = native_reader()
            if (
                reader
                and (page := await asyncio.to_thread(reader, row[len(CHATGPT_ROW_PREFIX) :]))
                is not None
            ):
                if self.primary.enabled:
                    meta = await asyncio.to_thread(self.primary.display_meta, row, folder)
                    page.meta["speed"] = meta.get("speed")
                return DiskView(page, reader)
        reader = partial(self.store(row).read_page, project=folder)
        page = await asyncio.to_thread(reader, row)
        return DiskView(page, reader) if page is not None else None

    async def flush(self, *, close: bool = False) -> None:
        if close:
            self._closed = True
        for cid in tuple(self._dirty):
            self.release(cid)
        self._commit_index()
        if self._writers:
            await asyncio.shield(asyncio.gather(*self._writers.values(), return_exceptions=True))
