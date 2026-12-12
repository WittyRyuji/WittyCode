# --------------------------------------------------------------------------
# Info      :   Read five-turn projections of indexed model-session checkpoints.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Shares the execution store lock; browsing never rebuilds an index or opens a backend.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass

from core.session.checkpoint.index import build_index, encoded
from core.session.archive import page_ranges
from core.session.archive.io import atomic_write
from core.session.record.store import INDEX, SESSIONS, SessionStore
from core.session.checkpoint.codec import decode_turn
from core.session.record.saved import SavedRow, SavedSession, SavedTurn
from workspace.project import same_folder

log = logging.getLogger("desktop.chatgpt")


@dataclass
class CheckpointPage:
    turns: list[tuple[SavedTurn, list[dict]]]
    cursor: page_ranges.TurnCursor
    meta: dict
    session: SavedSession


class IndexedSessionStore(SessionStore):
    """Add a disposable byte directory to session checkpoints, never to model context.

    The execution store still owns serialization, locking, recovery and durability. Its compact
    UTF-8 encoding gives us offsets at save time without opening or expanding any saved output.
    """

    def rows(self, project=None, limit=None):
        """A sidebar refresh may inspect directory metadata, but must not rebuild an old index from bodies."""
        with self._index_lock:
            try:
                rows = json.loads((self.root / INDEX).read_bytes())["sessions"]
                if not isinstance(rows, dict):
                    rows = {}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                rows = {}
            found = []
            for path in (self.root / SESSIONS).glob("*.json"):
                row = rows.get(path.stem)
                try:
                    if (
                        not isinstance(row, dict)
                        or "project" not in row
                        or "created_at" not in row
                        and self._manifest(path.stem).is_file()
                    ):
                        index = json.loads(self._manifest(path.stem).read_bytes())
                        if index["key"] != path.stem or index["stamp"] != self._stamp(path.stat()):
                            continue
                        meta = index["meta"]
                        row = {
                            **meta,
                            "messages": len(index["bodies"]),
                            "fusion_expert": meta["origin"]["app"] == "fusion",
                        }
                    if not row.get("fusion_expert") and (
                        project is None or same_folder(row["project"], project)
                    ):
                        found.append(
                            SavedRow(
                                path.stem,
                                row["project"],
                                row["title"],
                                row["modified_at"],
                                row["messages"],
                                row.get("model", ""),
                                row.get("created_at") or row["modified_at"],
                                fusion=bool(row.get("fusion")),
                            )
                        )
                except (OSError, ValueError, TypeError, KeyError):
                    continue
            return sorted(found, key=lambda row: row.modified_at, reverse=True)[:limit]

    def _manifest(self, sid):
        return self.root / "turn-index" / self._path(sid).name

    @staticmethod
    def _stamp(stat):
        return f"{stat.st_ino}:{stat.st_mtime_ns}:{stat.st_size}"

    def _publish(self, sid, raw, stamp):
        index = build_index(sid, raw, stamp)
        if index is None:
            return False
        path = self._manifest(sid)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, encoded(index))
        return True

    def save(self, session):
        with self._index_lock:
            raw = self._save_locked(session)
            try:
                self._publish(session.id, raw, self._stamp(self._path(session.id).stat()))
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("Could not index the history; execution checkpoint retained.")

    @staticmethod
    def _can_read(key, origin, binding):
        if binding is not None:
            return binding.matches(key, origin)
        return isinstance(origin, dict) and origin.get("app") != "fusion"

    def prepare_pages(self, sid, project, *, binding=None):
        """Explicit one-time preparation of an older compact JSON checkpoint; no writer claim or replay."""
        with self._index_lock:
            try:
                with self._path(sid).open("rb", buffering=0) as stream:
                    stat = os.fstat(stream.fileno())
                    data = page_ranges.read_body(stream, stat.st_size, phase="prepare")
                raw = json.loads(data)
                if (
                    raw.get("id") != sid
                    or not same_folder(raw["project"], project)
                    or not self._can_read(sid, raw.get("origin", {}), binding)
                    or data != encoded(raw)
                ):
                    return False
                return self._publish(sid, raw, self._stamp(stat))
            except (OSError, ValueError, KeyError, TypeError):
                return False

    def delete(self, session_id):
        with self._index_lock:
            super().delete(session_id)
            if not self._path(session_id).exists():
                self._manifest(session_id).unlink(missing_ok=True)

    def read_page(self, key, cursor=None, *, project, binding=None):
        """Decode turn metadata, input and referenced tool results only within the requested page."""
        with self._index_lock:
            return self._read_locked(key, cursor, project, binding)

    def _read_locked(self, key, cursor, project, binding):
        # The publication lock covers both the manifest read and the stamped checkpoint handle.
        try:
            index = json.loads(self._manifest(key).read_bytes())
            meta = index["meta"]
            stamp = index["stamp"]
            origin = meta["origin"]
            if index["key"] != key or not same_folder(meta["project"], project):
                return None
            if not self._can_read(key, origin, binding):
                return None
            if cursor and (cursor.key != key or cursor.stamp != stamp):
                return None
            count = len(index["bodies"])
            end = cursor.end if cursor else count
            if not 0 <= end <= count:
                return None
            start = max(0, end - page_ranges.PAGE_SIZE)
            turns = []
            saved = SavedSession(key, project, model=meta["model"])
            outputs = self.outputs(key)
            with self._path(key).open("rb", buffering=0) as stream:
                if self._stamp(os.fstat(stream.fileno())) != stamp:
                    return None

                def value(span):
                    lo, hi = span
                    stream.seek(lo)
                    return json.loads(page_ranges.read_body(stream, hi - lo, phase="browse"))

                for i in range(start, end):
                    record = (
                        decode_turn(value(index["turns"][i]))
                        if index["turns"]
                        else SavedTurn(0, 0, 0)
                    )
                    items = page_ranges.read_array(stream, *index["bodies"][i])
                    for item in items:
                        ident = item.get("call_id")
                        if ident in index["tools"] and ident not in saved.tools:
                            saved.tools[ident] = value(index["tools"][ident])
                    turns.append((record, outputs.expand(items, strict=False)))
            return CheckpointPage(turns, page_ranges.TurnCursor(key, stamp, start), meta, saved)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None
