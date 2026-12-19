# --------------------------------------------------------------------------
# Info      :   Write confirmed imported notes and undo only the revisions created by this destination.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Source text is untrusted; use the normal MemoryStore validation and journal.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import threading

from core.importer.base import ImportFailed, MemoryCandidate
from core.importer.ports import ExistingNote, Receipt
from core.memory.store import MemoryRejected, MemoryStore, agent


class ImportedNotes:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store
        self._revisions: dict[str, int] = {}
        self._lock = threading.Lock()

    def existing(self) -> list[ExistingNote]:
        return [
            ExistingNote(entry.title, entry.text, entry.scope, entry.project)
            for entry in self.store.entries(status="active", limit=100_000)
        ]

    def add(self, candidate: MemoryCandidate) -> Receipt:
        try:
            entry = self.store.create(
                title=candidate.title,
                text=candidate.text,
                scope=candidate.scope,
                project=candidate.project,
                kind=candidate.kind,
                tags=candidate.tags,
                by=agent(candidate.app),
            )
        except MemoryRejected as error:
            raise ImportFailed(
                error.reason, params=error.params, sent=error.sent, detail=error.detail
            ) from error
        with self._lock:
            self._revisions[entry.id] = entry.rev
        return Receipt(entry.id, entry.title)

    def undo(self, note_id: str) -> bool:
        with self._lock:
            revision = self._revisions.get(note_id)
            if revision is None:
                return False
            try:
                self.store.forget(note_id, by="user", expected_revision=revision)
            except MemoryRejected:
                return False
            del self._revisions[note_id]
            return True
