# --------------------------------------------------------------------------
# Info      :   Saved conversations of the application's own harness.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Saved conversations of the application's own harness.

No engine keeps these for us (Droid and Codex keep their own sessions), so each conversation is a file,
``<root>\\sessions\\<id>.json``: the Responses items to send with the next request (``items``), which of them begin a turn
(``turns``, for rebuilding what the page shows), what each tool call came to (``tools``: the outcome and the diff, which the
items do not hold), the settings and the token figures. ``index.json`` lists them for the sidebar without reading every file.

Every write is atomic (a temp file in the same folder, then ``os.replace``): a crash leaves the old file or the new one.
A file that cannot be read is skipped, never fatal. The index is a cache of the files: when it is missing or wrong it is
rebuilt from them.

A conversation is also saved while a turn runs, so a file can hold a turn the application did not live to end (it was
killed, crashed, lost power): the turn is still ``running``, and a call in it may have no result yet. What is written
then has ``LOST`` as the output of such a call (files of the earlier version have no output at all, and their running
turn says ``done`` with no end). ``recover`` makes such a file one the conversation can go on from: every call has
exactly one output after it (the rule of the loop's history, ``loop``), and the turn is ``interrupted`` with a note
that says why. Nothing is run again: the model reads ``LOST`` and decides.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from threading import RLock
from typing import Any

from core.session.record.saved import SavedRow, SavedSession
from workspace.project import same_folder

from core.session.checkpoint.codec import SESSION_ID, VERSION, encode_session, decode_session

log = logging.getLogger(__name__)

SESSIONS = "sessions"
INDEX = "index.json"
FIRST_PROMPT = "firstPromptPending"
"""A new conversation's recovery checkpoint, written before its first request can reach the model."""


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


class SessionStore:
    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)
        self._index_lock = (
            RLock()
        )  # All in-process writes/rebuilds of this index are one read-modify-write operation.

    def _path(self, session_id: str) -> Path:
        if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
            raise ValueError(f"not a session id: {session_id!r}")
        return self.root / SESSIONS / f"{session_id}.json"

    def outputs(self, session_id: str):
        from core.session.record.output import OutputStore

        self._path(session_id)
        return OutputStore(self.root / "outputs" / session_id)

    def claim(self, session_id: str) -> Any:
        """One writer for an open conversation, across processes. The OS releases the lock after a crash."""
        from core.file_lock import try_lock as _try_lock

        self._path(session_id)  # validate before making any path
        folder = self.root / "locks"
        folder.mkdir(parents=True, exist_ok=True)
        handle = (folder / f"{session_id}.lock").open("a+b")
        try:
            _try_lock(handle)
        except OSError:
            handle.close()
            raise OSError(
                "这个会话正在另一个窗口中打开；请先关闭那个窗口里的会话，再重试。"
            ) from None
        return handle

    @staticmethod
    def release(handle: Any) -> None:
        from core.file_lock import unlock as _unlock

        try:
            _unlock(handle)
        finally:
            handle.close()

    def contains(self, session_id: str) -> bool:
        """Preview existence without parsing or recovering a transcript."""
        return self._path(session_id).is_file()

    def legacy_import_ids(self) -> dict[str, str]:
        """Recognize pre-upgrade imports by their stored origin without renaming a session."""
        found = {}
        for path in (self.root / SESSIONS).glob("im-*-" + "?" * 28 + ".json"):
            if not SESSION_ID.fullmatch(path.stem):
                continue
            session = self.load(path.stem)
            if session is not None:
                app, native = session.origin.get("app"), session.origin.get("native")
                if isinstance(app, str) and isinstance(native, str):
                    found[f"{app}:{native}"] = session.id
        return found

    def save_import(self, session: SavedSession) -> bool:
        """Never replace a local continuation, including one that is open in another process."""
        if self.contains(session.id):
            return False
        handle = self.claim(session.id)
        try:
            with self._index_lock:
                if self.contains(session.id):
                    return False
                self.save(session)
                return True
        finally:
            self.release(handle)

    def save(self, session: SavedSession) -> None:
        with self._index_lock:
            self._save_locked(session)

    def _save_locked(self, session: SavedSession) -> dict:
        raw = encode_session(session)
        write_json(self._path(session.id), raw)
        index = self._index()
        index[session.id] = self._row_json(session)
        self._write_index(index)
        return raw

    def load(self, session_id: str) -> SavedSession | None:
        """The conversation as it was saved, a turn the application did not live to end included (``recover``)."""
        try:
            # Windows readers without delete sharing can otherwise block the worker's atomic replace.
            with self._index_lock:
                text = self._path(session_id).read_text(encoding="utf-8")
            raw = json.loads(text)
        except (OSError, ValueError):
            return None
        saved = decode_session(raw)
        return saved if saved is not None and saved.id == session_id else None

    def discard_first_prompt(self, session_id: str) -> None:
        """Roll back our own rejected first dispatch, while still holding its writer lock.

        Never act on an ordinary archive or on a checkpoint with model/tool output, even if the caller is mistaken.
        """
        with self._index_lock:
            saved = self.load(session_id)
            if (
                saved is None
                or saved.origin.get(FIRST_PROMPT) is not True
                or len(saved.turns) != 1
                or saved.turns[0].status != "running"
                or saved.turns[0].start != 0
                or len(saved.items) != 1
                or saved.items[0].get("role") != "user"
            ):
                return
            index = self._index()  # take the existing index before unlinking, so it need not be rebuilt for this removal
            self._path(session_id).unlink()
            index.pop(session_id, None)
            self._write_index(index)

    def delete(self, session_id: str) -> None:
        with self._index_lock:
            try:
                self._path(session_id).unlink()
            except OSError:
                pass
            if not self._path(session_id).exists():
                from core.tool.registry import ToolError

                try:
                    self.outputs(session_id).delete()
                except (OSError, ToolError):
                    log.warning("could not delete retained outputs", exc_info=True)
            index = self._index()
            if index.pop(session_id, None) is not None:
                self._write_index(index)

    def rows(self, project: str | None = None, limit: int | None = None) -> list[SavedRow]:
        rows = []
        with self._index_lock:
            index = self._index()
        for session_id, raw in index.items():
            if raw.get("fusion_expert") is True:
                continue
            if project is not None and not same_folder(raw.get("project", ""), project):
                continue
            rows.append(
                SavedRow(
                    session_id,
                    str(raw.get("project") or ""),
                    str(raw.get("title") or ""),
                    float(raw.get("modified_at") or 0.0),
                    int(raw.get("messages") or 0),
                    str(raw.get("model") or ""),
                    float(raw.get("created_at") or 0.0),
                    fusion=raw.get("fusion") is True,
                )
            )
        rows.sort(key=lambda row: row.modified_at, reverse=True)
        return rows[:limit] if limit is not None else rows

    # ------------------------------------------------------------------ index

    @staticmethod
    def _row_json(session: SavedSession) -> dict[str, Any]:
        row = {
            "project": session.project,
            "title": session.title,
            "created_at": session.created_at,
            "modified_at": session.modified_at,
            "messages": session.messages,
            "model": session.model,
        }
        row["fusion"] = bool(session.fusion) and session.fusion.get("enabled", True) is True
        if session.origin.get("app") == "fusion":
            row["fusion_expert"] = True
        return row

    def _index(self) -> dict[str, dict[str, Any]]:
        path = self.root / INDEX
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            index = (
                raw.get("sessions")
                if isinstance(raw, Mapping) and raw.get("version") == VERSION
                else None
            )
            if isinstance(index, dict) and self._consistent(index):
                return {str(k): dict(v) for k, v in index.items() if isinstance(v, Mapping)}
        except (OSError, ValueError):
            pass
        return self._rebuild()

    def _consistent(self, index: Mapping[str, Any]) -> bool:
        if any(
            not isinstance(row, Mapping)
            or "created_at" not in row
            or not isinstance(row.get("fusion"), bool)
            for row in index.values()
        ):
            return False  # old indices lack creation times or the active Fusion flag; rebuild the cache once
        folder = self.root / SESSIONS
        try:
            names = {entry.stem for entry in folder.glob("*.json")}
        except OSError:
            return not index
        return names == set(index)

    def _rebuild(self) -> dict[str, dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for path in sorted((self.root / SESSIONS).glob("*.json")):
            session = self.load(path.stem)
            if session is not None:
                index[session.id] = self._row_json(session)
        if index or (self.root / INDEX).exists():
            self._write_index(index)
        return index

    def _write_index(self, index: Mapping[str, Any]) -> None:
        try:
            write_json(self.root / INDEX, {"version": VERSION, "sessions": index})
        except OSError:
            log.warning("could not write the session index", exc_info=True)
