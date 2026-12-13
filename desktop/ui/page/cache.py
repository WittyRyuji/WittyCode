# --------------------------------------------------------------------------
# Info      :   The application's own cache: what was last known, so the window shows it before…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The application's own cache: what was last known, so the window shows it before anything is connected.

Lives in ``<settings folder>\\cache\\`` (``%APPDATA%\\WittyCode\\cache``):

* ``index.json``: the saved-session rows of every project, the model list, the Codex account (plan, limits) and the
  Droid version, as they were last seen;
* ``sessions\\<id>.json``: one session's conversation as the page shows it (the view model's turns), plus metadata.
* ``turn-index\\<id>.json``: snapshot metadata and byte offsets, never a duplicate of the five most recent turns.

Nothing here is the truth: the engines are. The page is shown the cached state first, and the real state replaces it
as soon as it arrives (a moment later, in the background). A file that is missing, unreadable, from another version or
too large is simply not used; writing is atomic (a temporary file, then a rename) so a crash cannot leave half a file.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any, BinaryIO

from threading import RLock

from desktop.ui.service.errors import AppError

from core.provider.sources import runtime_engine, stored_engine
from core.session.archive import page_ranges
from core.session.archive.page_ranges import PAGE_SIZE, TurnCursor
from desktop.ui.page.turn_window import TurnPage

log = logging.getLogger("wittycode.cache")

CACHE_VERSION = 1
MAX_SESSION_BYTES = 12 * 1024 * 1024
"""A conversation bigger than this is not cached (it would take longer to read than to load the real history)."""
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def _write_atomic(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(text.encode("utf-8") if isinstance(text, str) else text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


class CacheProjectMismatch(AppError, RuntimeError):
    """An explicit import cannot replace an existing snapshot belonging to another project."""


class Cache:
    """``Cache(None)`` caches nothing (tests, the offline replay)."""

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder
        self._writes = RLock()

    @property
    def enabled(self) -> bool:
        return self.folder is not None

    # ------------------------------------------------------------------ the index

    @property
    def index_path(self) -> Path | None:
        return None if self.folder is None else self.folder / "index.json"

    def load_index(self) -> dict[str, Any]:
        return self._read(self.index_path) or {}

    def save_index(self, index: dict[str, Any]) -> None:
        path = self.index_path
        if path is None:
            return
        self._write(path, {"v": CACHE_VERSION, **index})

    # ------------------------------------------------------------------ one session

    def session_path(self, key: str) -> Path | None:
        return (
            None
            if self.folder is None
            else self.folder / "sessions" / f"{_UNSAFE.sub('_', key)}.json"
        )

    def load_session(self, key: str) -> dict[str, Any] | None:
        return self._read(self.session_path(key))

    @staticmethod
    def _page_index(path: Path) -> Path:
        # v1 manifests embedded the tail bodies. Never even open one on a browse read.
        return path.parent.parent / "turn-index" / path.name

    @staticmethod
    def _same_snapshot(stream: BinaryIO, index: dict[str, Any]) -> bool:
        stamp = index.get("stamp")
        if not isinstance(stamp, str) or re.fullmatch(r"[a-f0-9]{32}", stamp) is None:
            return False
        prefix = f'{{"stamp":"{stamp}",'.encode("ascii")
        return stream.read(len(prefix)) == prefix and stream.seek(0, os.SEEK_END) == index.get(
            "size"
        )

    def display_meta(self, key: str, project: str) -> dict:
        """Optional measurements only. Check identity and stamp without reading any turn body."""
        from workspace.project import same_folder

        path = self.session_path(key)
        index = self._read(self._page_index(path)) if path is not None else None
        if (
            not index
            or index.get("key") != key
            or not index.get("project")
            or not same_folder(index["project"], project)
        ):
            return {}
        try:
            with path.open("rb", buffering=0) as stream:
                meta = index.get("meta")
                return meta if isinstance(meta, dict) and self._same_snapshot(stream, index) else {}
        except OSError:
            return {}

    def load_session_preview(self, key: str) -> dict[str, Any] | None:
        # Compatibility entry point for callers explicitly asking for a legacy snapshot.
        page = self.read_page(key)
        return (
            {**page.meta, "turns": page.turns, "pageStart": page.cursor.end}
            if page
            else self.load_session(key)
        )

    def read_page(
        self, key: str, cursor: TurnCursor | None = None, *, project: str | None = None
    ) -> TurnPage | None:
        path = self.session_path(key)
        index = self._read(self._page_index(path)) if path is not None else None
        if path is None or index is None or index.get("key") != key:
            return None
        from workspace.project import same_folder

        if project is not None and (
            not index.get("project") or not same_folder(index["project"], project)
        ):
            return None
        stamp = index.get("stamp")
        if cursor and (key != cursor.key or stamp != cursor.stamp):
            return None
        offsets = index.get("offsets")
        if not isinstance(offsets, list) or not offsets:
            return None
        end = cursor.end if cursor else len(offsets) - 1
        if type(end) is not int or not 0 <= end < len(offsets):
            return None
        start = max(0, end - PAGE_SIZE)
        lo, hi = offsets[start], offsets[end]
        if not (type(lo) is type(hi) is int and 0 < lo <= hi <= MAX_SESSION_BYTES):
            return None
        try:
            with path.open("rb", buffering=0) as stream:
                if not self._same_snapshot(stream, index):
                    return None
                turns = page_ranges.read_array(stream, lo, hi)
            if len(turns) != end - start or not all(
                isinstance(t, dict) and isinstance(t.get("id"), str) for t in turns
            ):
                return None
            return TurnPage(turns, TurnCursor(key, stamp, start), index)
        except (OSError, ValueError):
            return None

    def load_session_page(self, key: str, stamp: str, end: int) -> list[dict[str, Any]] | None:
        page = self.read_page(key, TurnCursor(key, stamp, end))
        return page.turns if page else None

    def prepare_session(self, key: str, *, project: str | None = None) -> bool:
        """Explicit migration only. A browse miss must never invoke this full read."""
        from workspace.project import same_folder

        path = self.session_path(key)
        if path is None:
            return False
        with self._writes:
            try:
                with path.open("rb", buffering=0) as stream:
                    size = os.fstat(stream.fileno()).st_size
                    if size > MAX_SESSION_BYTES:
                        return False
                    snapshot = json.loads(page_ranges.read_body(stream, size, phase="prepare"))
                if (
                    snapshot.get("v") != CACHE_VERSION
                    or snapshot.get("key") != key
                    or not isinstance(snapshot.get("turns"), list)
                ):
                    return False
                if project is not None and (
                    not isinstance(owner := snapshot.get("project"), str)
                    or not owner
                    or not same_folder(owner, project)
                ):
                    raise CacheProjectMismatch("session.history.project")
                snapshot.pop("stamp", None)
                return self.save_session(key, snapshot)
            except (OSError, ValueError, AttributeError):
                return False

    def save_session(self, key: str, data: dict[str, Any]) -> bool:
        """Normal JSON for compatibility, with a separate index that can read just the requested UTF-8 range."""
        with self._writes:
            return self._save_session(key, data)

    def _save_session(self, key: str, data: dict[str, Any]) -> bool:
        path = self.session_path(key)
        if path is None:
            return False
        if "engine" in data:
            data = {**data, "engine": stored_engine(data["engine"])}
        turns = data.get("turns")
        if not isinstance(turns, list):
            return self._write(
                path, {"v": CACHE_VERSION, "key": key, **data}, limit=MAX_SESSION_BYTES
            )
        index_path = self._page_index(path)
        stamp = uuid.uuid4().hex
        meta = {"v": CACHE_VERSION, "key": key, **{k: v for k, v in data.items() if k != "turns"}}
        try:
            encode = lambda value: json.dumps(
                value, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            blob = bytearray(encode({"stamp": stamp, **meta})[:-1] + b',"turns":[')
            offsets = []
            for i, turn in enumerate(turns):
                if i:
                    blob.extend(b",")
                offsets.append(len(blob))
                blob.extend(encode(turn))
                if len(blob) + 2 > MAX_SESSION_BYTES:
                    self.forget_session(key)
                    return False
            offsets.append(len(blob))
            blob.extend(b"]}")
            if len(blob) > MAX_SESSION_BYTES:
                self.forget_session(key)
                return False
            _write_atomic(path, bytes(blob))
            start = max(0, len(turns) - PAGE_SIZE)
            plans = (turn.get("plan") for turn in reversed(turns[:start]) if isinstance(turn, dict))
            plan = next((value for value in plans if value is not None), None)
            return self._write(
                index_path,
                {
                    **meta,
                    "stamp": stamp,
                    "size": len(blob),
                    "offsets": offsets,
                    "pageStart": start,
                    "olderPlan": plan,
                },
            )
        except (OSError, TypeError, ValueError) as error:
            log.warning("could not write cache file %s: %s", path.name, error)
            return False

    def forget_session(self, key: str) -> None:
        path = self.session_path(key)
        if path is not None:
            self.forget_stale(path)
            self.forget_stale(self._page_index(path))
            self.forget_stale(path.parent.parent / "session-pages" / path.name)

    # ------------------------------------------------------------------ files

    def _read(self, path: Path | None) -> dict[str, Any] | None:
        if path is None:
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            log.warning("cache file %s is unreadable (%s): not used", path.name, error)
            return None
        if not isinstance(data, dict) or data.get("v") != CACHE_VERSION:
            return None
        if "engine" in data:
            data["engine"] = runtime_engine(data["engine"])
        return data

    def _write(self, path: Path, data: dict[str, Any], *, limit: int | None = None) -> bool:
        try:
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            if limit is not None and len(text) > limit:
                log.info("cache file %s would be %d bytes: not written", path.name, len(text))
                self.forget_stale(path)
                return False
            _write_atomic(path, text)
            return True
        except (OSError, TypeError, ValueError) as error:
            log.warning("could not write cache file %s: %s", path.name, error)
            return False

    @staticmethod
    def forget_stale(path: Path) -> None:
        """An older, smaller copy of a file that can no longer be written is worse than none: it shows old content."""
        try:
            path.unlink()
        except OSError:
            pass
