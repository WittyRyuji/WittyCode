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

from core.session.checkpoint_index import build_index, encoded
from desktop.core import turn_window
from desktop.core.cache import _write_atomic
from desktop.core.harness.store import (
    INDEX,
    SESSIONS,
    SessionStore,
    _session_json,
    _turn_from,
)
from core.session.record import SavedRow, SavedSession, SavedTurn
from desktop.core.session import history as saved_history
from core.session.transcript import Transcript
from desktop.core.viewmodel import turn_json
from workspace.project import same_folder

log = logging.getLogger("desktop.chatgpt")


class DesktopSessionStore(SessionStore):
    """Add a disposable byte directory to desktop checkpoints, never to model context.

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
        _write_atomic(self._manifest(sid), encoded(index))
        return True

    def save(self, session):
        with self._index_lock:
            super().save(session)
            try:
                self._publish(
                    session.id, _session_json(session), self._stamp(self._path(session.id).stat())
                )
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("Could not index a desktop history; execution checkpoint retained.")

    def prepare_pages(self, sid, project):
        """Explicit one-time preparation of an older compact JSON checkpoint; no writer claim or replay."""
        with self._index_lock:
            try:
                with self._path(sid).open("rb", buffering=0) as stream:
                    stat = os.fstat(stream.fileno())
                    data = turn_window.read_body(stream, stat.st_size, phase="prepare")
                raw = json.loads(data)
                if (
                    raw.get("id") != sid
                    or not same_folder(raw["project"], project)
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

    def read_page(self, key, cursor=None, *, project, registry, binding=None, thumbnail=None):
        """Decode turn metadata, input and referenced tool results only within the requested page."""
        with self._index_lock:
            return self._read_locked(key, cursor, project, registry, binding, thumbnail)

    def _read_locked(self, key, cursor, project, registry, binding, thumbnail):
        # The publication lock covers both the manifest read and the stamped checkpoint handle.
        try:
            index = json.loads(self._manifest(key).read_bytes())
            meta = index["meta"]
            stamp = index["stamp"]
            origin = meta["origin"]
            if index["key"] != key or not same_folder(meta["project"], project):
                return None
            if origin.get("app") == "fusion" or binding is not None:
                if (
                    binding is None
                    or origin.get("app") != "fusion"
                    or origin.get("parent") != binding[0]
                    or binding[1]
                    and (origin.get("expert"), origin.get("generation")) != binding[1:]
                ):
                    return None
            if cursor and (cursor.key != key or cursor.stamp != stamp):
                return None
            count = len(index["bodies"])
            end = cursor.end if cursor else count
            if not 0 <= end <= count:
                return None
            start = max(0, end - turn_window.PAGE_SIZE)
            turns, attachments = [], {}
            saved = SavedSession(key, project, model=meta["model"])
            outputs = self.outputs(key)
            with self._path(key).open("rb", buffering=0) as stream:
                if self._stamp(os.fstat(stream.fileno())) != stamp:
                    return None

                def value(span):
                    lo, hi = span
                    stream.seek(lo)
                    return json.loads(turn_window.read_body(stream, hi - lo, phase="browse"))

                for i in range(start, end):
                    record = (
                        _turn_from(value(index["turns"][i]))
                        if index["turns"]
                        else SavedTurn(0, 0, 0)
                    )
                    items = turn_window.read_array(stream, *index["bodies"][i])
                    for item in items:
                        ident = item.get("call_id")
                        if ident in index["tools"] and ident not in saved.tools:
                            saved.tools[ident] = value(index["tools"][ident])
                    builder = Transcript()
                    turn = saved_history.build_turn(
                        builder, registry, saved, i, record, outputs.expand(items, strict=False)
                    )
                    shown = turn_json(turn, thumbnail)
                    for block in shown["blocks"]:
                        for chip in block.get("attachments", ()):
                            original = builder.attachment(chip["id"])
                            chip["id"] = f"{key}:{i}:{chip['id']}"
                            attachments[chip["id"]] = original
                    shown["id"] = f"history-{i + 1}"
                    turns.append(shown)
            return turn_window.TurnPage(
                turns, turn_window.TurnCursor(key, stamp, start), meta, attachments
            )
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None
