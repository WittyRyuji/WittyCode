# --------------------------------------------------------------------------
# Info      :   Append, finish or retract exactly one submitted input and its physical turn record.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A reused log offset does not identify a turn. Only the original tail record can be settled.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import time
import uuid

from core.session.record.saved import SavedSession, SavedTurn


class AttemptRecord:
    def __init__(self, saved: SavedSession):
        self.saved = saved
        self.start = len(saved.items)
        self.entry: SavedTurn | None = None

    def append(self, item, *, model: str, update=None, declaration=None):
        if self.entry is not None:
            raise RuntimeError("Input already recorded")
        if update is not None:
            self.saved.items.append(update)
        self.start = len(self.saved.items)
        declaration = declaration or {}
        kind = declaration.get("kind", "") if declaration.get("intent") == "execute" else ""
        self.entry = SavedTurn(
            self.start,
            time.time(),
            None,
            "running",
            "",
            model,
            fusion_task=(declaration.get("task_id") or uuid.uuid4().hex) if kind else "",
            fusion_kind=kind,
            fusion_resume_source=declaration.get("resume_source", ""),
        )
        self.saved.items.append(item)
        self.saved.turns.append(self.entry)

    @property
    def current(self) -> bool:
        return (
            self.entry is not None and bool(self.saved.turns) and self.saved.turns[-1] is self.entry
        )

    def finish(self, status, error="", note=""):
        if self.current and self.entry.finished is None:
            self.entry.finished, self.entry.status, self.entry.error, self.entry.note = (
                time.time(),
                status,
                error,
                note,
            )

    def retract(self, *, written, unsent=False) -> bool:
        if not self.current or (
            not unsent
            and (self.entry.finished is not None or len(self.saved.items) != self.start + 1)
        ):
            return False
        del self.saved.items[self.start :]
        self.saved.turns.pop()
        if not written:
            self.saved.prompt = {}
        return True
