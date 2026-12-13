# --------------------------------------------------------------------------
# Info      :   Bridge a controller's append-only model log to one runtime-authorised logical…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bridge a controller's append-only model log to one runtime-authorised logical archive.

Indices in a controller log are local to its native session. Do not put archive ids into the
provider's request, or deduce time order from the names of the instance directories.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from core.provider.sources import OWN_ENGINE, runtime_engine
from core.session.storage.meter import ArchiveMeter
from core.session.archive.manifest import ArchiveError
from core.session.binding.native_handoff import NativeHandoff
from core.session.archive.manifest import Instance, PreparedDump
from core.session.archive.store import SessionArchive


ARCHIVE_ORIGIN = "sessionArchive"


@dataclass(frozen=True)
class PendingSnapshot:
    staged: PreparedDump
    start: int
    candidates: tuple[str, ...]


class ArchiveBinding:
    def __init__(self, archive: SessionArchive, native_id: str) -> None:
        self.archive = archive
        self.native_id = native_id
        self.instance = archive.current()
        self._ids: list[str] | None = None

    @classmethod
    def create(cls, manager: Any, native_id: str) -> ArchiveBinding:
        meter = getattr(manager, "archive_meter", None)
        return cls(
            SessionArchive.create(manager.root.parent / "session", meter=meter),
            native_id,
        )

    @classmethod
    def restore(cls, manager: Any, sid: str, native_id: str) -> ArchiveBinding:
        meter = getattr(manager, "archive_meter", None)
        return cls(
            SessionArchive.open(manager.root.parent / "session", sid, meter=meter),
            native_id,
        )

    def local_connection(self, backend: str, driver: str) -> str:
        """One local native id can run both ordinary and Fusion backends. Preserve the first backend's
        driver-only key (including existing archives); namespace the other backend without changing the native id."""
        owner = next(
            (
                identity["backend"]
                for identity in self.archive.manifest["identities"]
                if (identity["connection"], identity["native"]) == (driver, self.native_id)
            ),
            None,
        )
        return f"{backend}:{driver}" if owner is not None and owner != backend else driver

    def ensure_instance(self, backend: str, native_id: str, connection: str) -> Instance:
        item = self.instance
        if not item or (item.backend, item.connection, item.native_id) != (
            backend,
            connection,
            native_id,
        ):
            self.instance = self.archive.enter(backend, connection, native_id)
        return self.instance

    def _log_ids(self) -> list[str]:
        if self._ids is None:
            rows = self.archive.source_events(self.native_id)
            indices = [index for index, _ in rows]
            if any(not isinstance(index, int) or index < 0 for index in indices) or len(
                set(indices)
            ) != len(indices):
                raise ArchiveError("Ambiguous controller event position in the session archive.")
            if indices != list(range(len(indices))):
                raise ArchiveError("The session archive has a gap in its event log.")
            self._ids = [record_id for _, record_id in rows]
        return self._ids

    def sync(self, items: Sequence[dict], turns: Sequence[Any]) -> None:
        if self.instance is None:
            raise ArchiveError("Cannot archive a controller without an authorised instance.")
        ids = self._log_ids()
        if len(ids) > len(items):
            raise ArchiveError("The active log ends before its archived event boundary.")
        if len(ids) == len(items):
            return
        starts = [turn.start for turn in turns]
        for index in range(len(ids), len(items)):
            event = self.archive.append_event(
                self.instance,
                {
                    "source": self.native_id,
                    "index": index,
                    "turn": bisect_right(starts, index),
                    "item": items[index],
                },
                check_position=True,
            )
            ids.append(event["id"])

    def prepare(
        self, history: Sequence[dict], start: int, synthetic: int, *, provisional: bool = False
    ) -> PendingSnapshot:
        ids = self._log_ids()
        if (
            self.instance is None
            or start < 0
            or not 0 <= synthetic <= len(history)
            or len(ids) - start != len(history) - synthetic - int(provisional)
        ):
            raise ArchiveError("The compaction view does not match the persisted source log.")
        candidates = tuple(ids[start:])
        records = [
            (
                {"item": item}
                if i < synthetic or i >= synthetic + len(candidates)
                else {"id": candidates[i - synthetic], "item": item}
            )
            for i, item in enumerate(history)
        ]
        prepared = self.archive.prepare_dump(self.instance, records, evicted=candidates)
        return PendingSnapshot(prepared, start, candidates)

    def publish(
        self,
        pending: PendingSnapshot,
        entry: Mapping[str, Any],
        *,
        checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> None:
        cut = int(entry["upto"]) - pending.start
        if not 0 <= cut <= len(pending.candidates):
            raise ArchiveError("The summary ends outside the staged snapshot.")
        self.archive.publish(
            pending.staged, entry, evicted=pending.candidates[:cut], checkpoint=checkpoint
        )

    def abort(self, pending: PendingSnapshot) -> None:
        self.archive.abort(pending.staged)


async def archive_sid_of(root: Path, controller: Any) -> str | None:
    """Resolve the trusted archive identity, recovering the locator off the desktop loop."""

    binding = getattr(getattr(controller, "archive_mirror", None), "binding", None)
    if binding is not None:
        return binding.archive.sid
    sid = getattr(controller, "archive_sid", None)
    if isinstance(sid, str) and sid:
        return sid
    origin = getattr(getattr(controller, "saved", None), "origin", None)
    if isinstance(origin, dict):
        return origin.get("sessionArchive")
    native = getattr(controller, "session_id", None)
    if getattr(controller, "engine", "") != "devin" or not isinstance(native, str) or not native:
        return None
    from core.session.archive.index import resolve_local

    # The endpoint returned this native id; the page cannot supply a lookup identity.
    owner = await asyncio.to_thread(resolve_local, root, "devin", native)
    return owner["sid"] if owner is not None and owner["backend"] == "devin" else None


def adopt_archive(
    meter: ArchiveMeter, sid: str | None, new: Any, *, handoff: NativeHandoff | None = None
) -> None:
    """Hand the trusted logical-session sid to the freshly opened controller, so an engine switch stays one
    archive: a GPT/harness segment rebinds through ``ArchiveBinding.restore``; a native Devin session enters
    with the session id its endpoint actually returned (re-entering the same native id resumes its ``iid``).
    Let this run only inside the switch's guard: a failure rolls the switch back — it must never graft a
    wrong identity or invent a second sid beside the trusted one."""
    if sid is None:
        return
    if handoff is not None or new.engine == "devin":
        if handoff is None or (new.engine, sid, new.session_id) != (
            "devin",
            handoff.sid,
            handoff.native,
        ):
            raise ArchiveError("Native handoff does not match the proposed session")
        archive = SessionArchive.open(meter.root, sid, meter=meter)
        archive.enter("devin", "devin", new.session_id, handoff=handoff.receipt)
        new.archive, new.archive_sid = archive, sid
        return
    if runtime_engine(new.engine) != OWN_ENGINE:
        return
    binding = ArchiveBinding.restore(new.manager, sid, new.session_id)
    new.archive_mirror.adopt(binding)
