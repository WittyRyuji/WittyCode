# --------------------------------------------------------------------------
# Info      :   What the memory page's import wizard asks of the other coding agents…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Preview read-only sources and coordinate confirmed writes through destination ports.

The page only ever sees a preview: the notes an app's memory files would become (split by heading, de-clashed against the
memory and against each other) and its conversations. Nothing is written until the user ticks and confirms; then the
files are read again, so the page sends keys and never the text itself, and what lands in the memory is what the files
say now. Conversations land in the configured Session destination and appear in the sidebar as its own.

Everything here is synchronous and called from a worker thread by the desktop import panel; a source is not for two threads at once,
so every call makes its own (``make_sources``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from core.importer.ports import ExistingNote, HistoryTarget, NoteTarget
from core.importer import (
    APPS,
    ImportFailed,
    MemoryCandidate,
    SessionInfo,
    Source,
    sources,
    text_digest,
    tidy,
)

log = logging.getLogger(__name__)


def _keys(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(item for item in value if isinstance(item, str) and item))


def _ms(seconds: float) -> int:
    return int(seconds * 1000)


def _apps(value: Any) -> tuple[str, ...]:
    """The apps the page ticked (all of them when it sent none it knows)."""
    if not isinstance(value, list):
        return APPS
    chosen = tuple(name for name in value if name in APPS)
    return chosen or APPS


class ImportWorkflow:
    def __init__(
        self,
        notes: NoteTarget,
        histories: HistoryTarget | None,
        *,
        make_sources: Callable[[], Sequence[Source]] = sources,
    ) -> None:
        self.notes = notes
        self.histories = histories
        self.make_sources = make_sources

    # ------------------------------------------------------------------ the preview

    def _chosen(self, apps: Iterable[str]) -> list[Source]:
        wanted = set(apps)
        return [source for source in self.make_sources() if source.app in wanted]

    def _read(self, what: Callable[[Source], Any], source: Source) -> Any:
        """What one source says, or nothing when its files cannot be read: one app's trouble does not stop the rest."""
        try:
            return what(source)
        except Exception:
            log.warning("could not read what %s keeps", source.app, exc_info=True)
            return []

    @staticmethod
    def _available(source: Source) -> bool:
        try:
            return bool(source.available())
        except Exception:
            log.warning("could not look for %s", source.app, exc_info=True)
            return False

    def scan(self, params: Mapping[str, Any]) -> dict[str, Any]:
        out = []
        for source in self.make_sources():
            entry: dict[str, Any] = {
                "app": source.app,
                "label": source.label,
                "available": False,
                "memories": 0,
                "sessions": 0,
            }
            entry["available"] = available = self._available(source)
            if available:
                entry["memories"] = len(self._read(lambda s: s.memories(), source))
                entry["sessions"] = len(self._read(lambda s: s.sessions(), source))
            problem = next(iter(source.report.problems), None)
            if problem:
                entry["error"] = problem
            out.append(entry)
        return {"sources": out}

    def _candidates(self, apps: Iterable[str]) -> list[MemoryCandidate]:
        found: list[MemoryCandidate] = []
        for source in self._chosen(apps):
            if self._available(source):
                found.extend(self._read(lambda s: s.memories(), source))
        return found

    def _planned(
        self, candidates: Sequence[MemoryCandidate], existing: Sequence[ExistingNote]
    ) -> tuple[dict[str, MemoryCandidate], set[str]]:
        """The candidates as the memory will take them: the names ``tidy`` gives (one text once, no title the memory would
        refuse), and the digests of those it already holds."""
        have = {text_digest(entry.text) for entry in existing}
        fresh = [candidate for candidate in candidates if candidate.digest not in have]
        planned = {
            candidate.key: candidate
            for candidate in tidy(
                fresh, [(entry.scope, entry.project, entry.title) for entry in existing]
            )
        }
        return planned, have

    def memories(self, params: Mapping[str, Any]) -> dict[str, Any]:
        candidates = self._candidates(_apps(params.get("apps")))
        planned, have = self._planned(candidates, self.notes.existing())
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for candidate in candidates:
            if candidate.digest in have:
                if (
                    candidate.digest not in seen
                ):  # (the memory holds this text once, however many files say it)
                    seen.add(candidate.digest)
                    items.append(self._memory_json(candidate, True))
                continue
            kept = planned.get(candidate.key)
            if kept is None or candidate.digest in seen:
                continue  # (the same text came from somewhere else too: it is imported once, under its first name)
            seen.add(candidate.digest)
            items.append(self._memory_json(kept, False))
        return {"items": items}

    def sessions_list(self, params: Mapping[str, Any]) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for source in self._chosen(_apps(params.get("apps"))):
            if not self._available(source):
                continue
            for info in self._read(lambda s: s.sessions(), source):
                items.append(self._session_json(info))
        return {"items": items}

    # ------------------------------------------------------------------ the shapes the page reads

    def _memory_json(self, candidate: MemoryCandidate, exists: bool) -> dict[str, Any]:
        return {
            "key": candidate.key,
            "app": candidate.app,
            "title": candidate.title,
            "text": candidate.text,
            "scope": candidate.scope,
            "project": candidate.project,
            "projectName": Path(candidate.project).name if candidate.project else "",
            "kind": candidate.kind,
            "tags": list(candidate.tags),
            "origin": candidate.origin,
            "exists": exists,
        }

    def _session_json(self, info: SessionInfo) -> dict[str, Any]:
        return {
            "key": info.key,
            "app": info.app,
            "title": info.title,
            "project": info.project,
            "projectName": Path(info.project).name if info.project else "",
            "started": _ms(info.started),
            "updated": _ms(info.updated),
            "messages": info.messages,
            "imported": self.histories is not None and self.histories.contains(info.key),
        }

    # ------------------------------------------------------------------ the import itself

    def commit(self, params: Mapping[str, Any]) -> dict[str, Any]:
        notes: list[dict[str, Any]] = []
        sessions: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        projects: list[str] = []
        wanted = _keys(params.get("memories"))
        if wanted:
            self._import_memories(wanted, notes, skipped)
        wanted = _keys(params.get("sessions"))
        if wanted:
            self._import_sessions(wanted, sessions, skipped, projects)
        return {"notes": notes, "sessions": sessions, "skipped": skipped, "projects": projects}

    def _import_memories(
        self, wanted: Sequence[str], notes: list[dict[str, Any]], skipped: list[dict[str, Any]]
    ) -> None:
        existing = self.notes.existing()
        found: dict[str, MemoryCandidate] = {}
        for source in self.make_sources():
            if not self._available(source):
                continue
            for candidate in self._read(lambda s: s.memories(), source):
                found.setdefault(candidate.key, candidate)
        planned, have = self._planned([found[key] for key in wanted if key in found], existing)
        for key in wanted:
            candidate = found.get(key)
            if candidate is None:
                skipped.append(
                    {"key": key, "title": "", "error": ImportFailed("import.memory.gone")}
                )
                continue
            if candidate.digest in have:
                skipped.append(
                    {
                        "key": key,
                        "title": candidate.title,
                        "error": ImportFailed("import.memory.exists"),
                    }
                )
                continue
            kept = planned.get(key)
            if kept is None:
                skipped.append(
                    {
                        "key": key,
                        "title": candidate.title,
                        "error": ImportFailed("import.memory.duplicate"),
                    }
                )
                continue
            try:
                entry = self.notes.add(kept)
            except ImportFailed as rejected:
                skipped.append({"key": key, "title": candidate.title, "error": rejected})
                continue
            except OSError:
                log.warning("could not write an imported note", exc_info=True)
                skipped.append(
                    {
                        "key": key,
                        "title": candidate.title,
                        "error": ImportFailed("import.memory.busy"),
                    }
                )
                continue
            have.add(kept.digest)
            notes.append({"key": key, "id": entry.id, "title": entry.title})

    def _import_sessions(
        self,
        wanted: Sequence[str],
        saved: list[dict[str, Any]],
        skipped: list[dict[str, Any]],
        projects: list[str],
    ) -> None:
        if self.histories is None:
            for key in wanted:
                skipped.append(
                    {
                        "key": key,
                        "title": "",
                        "error": ImportFailed("import.session.unavailable"),
                    }
                )
            return
        found: dict[str, tuple[Source, SessionInfo]] = {}
        for source in self.make_sources():
            if not self._available(source):
                continue
            for info in self._read(lambda s: s.sessions(), source):
                found.setdefault(info.key, (source, info))
        for key in wanted:
            pair = found.get(key)
            if pair is None:
                skipped.append(
                    {"key": key, "title": "", "error": ImportFailed("import.session.gone")}
                )
                continue
            source, info = pair
            if not info.project:
                skipped.append(
                    {
                        "key": key,
                        "title": info.title,
                        "error": ImportFailed("import.session.project"),
                    }
                )
                continue
            try:
                # No need to reopen external message bodies for a conversation already imported.
                conversation = (
                    None
                    if self.histories.contains(key)
                    else self.histories.add(info, source.read(info))
                )
            except ImportFailed as failed:
                skipped.append({"key": key, "title": info.title, "error": failed})
                continue
            except (OSError, ValueError):
                log.warning("could not save an imported conversation", exc_info=True)
                skipped.append(
                    {
                        "key": key,
                        "title": info.title,
                        "error": ImportFailed("import.session.save"),
                    }
                )
                continue
            if conversation is None:
                skipped.append(
                    {
                        "key": key,
                        "title": info.title,
                        "error": ImportFailed("import.session.exists"),
                    }
                )
                continue
            saved.append(
                {
                    "key": key,
                    "id": conversation.id,
                    "title": conversation.title,
                }
            )
            if info.project not in projects:
                projects.append(info.project)

    def undo(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """Forget the notes an import made (they stay in the journal, so 显示已忘记 can bring them back)."""
        forgotten = 0
        for note_id in _keys(params.get("ids")):
            try:
                forgotten += self.notes.undo(note_id)
            except OSError:
                log.warning("could not forget an imported note", exc_info=True)
                continue
        return {"forgotten": forgotten}
