# --------------------------------------------------------------------------
# Info      :   Describe the destination operations available to a read-only import source workflow.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Preview can only inspect; destination owners perform confirmed writes and issue receipts.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple, Protocol

from core.importer.base import MemoryCandidate, Message, SessionInfo


class ExistingNote(NamedTuple):
    title: str
    text: str
    scope: str
    project: str


class Receipt(NamedTuple):
    id: str
    title: str


class NoteTarget(Protocol):
    def existing(self) -> Sequence[ExistingNote]: ...
    def add(self, candidate: MemoryCandidate) -> Receipt: ...
    def undo(self, note_id: str) -> bool: ...


class HistoryTarget(Protocol):
    def contains(self, key: str) -> bool: ...
    def add(self, info: SessionInfo, messages: Sequence[Message]) -> Receipt | None: ...
