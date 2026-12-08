# --------------------------------------------------------------------------
# Info      :   Maintain the writable tail, index rows and recovery state of one session event log.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Keep disk layout and transactional semantics independent of the desktop host.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import logging
import sqlite3
from _thread import LockType
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from core.session import (
    archive_index as locator,
    archive_io as io,
    archive_volumes as volumes,
    storage_meter,
)
from core.session.archive_manifest import (
    ArchiveError,
    ArchiveUnavailable,
    ArchiveCorruption,
    Instance,
)


log = logging.getLogger(__name__)


class EventJournal:
    """Serialize appends and keep a failed instance blocked until an explicit reopen."""

    def __init__(
        self, root: Path, sid: str, lock: LockType, meter: storage_meter.ArchiveMeter | None
    ) -> None:
        self._root, self.sid, self._lock, self._meter = root, sid, lock, meter
        self._volumes: dict[tuple[str, str], volumes.Tail] = {}
        self._blocked: dict[tuple[str, str], ArchiveError] = {}

    def _instance_dir(self, backend: str, iid: str) -> Path:
        return io.descend(io.descend(self._root, self.sid, must_exist=True), backend, iid)

    def require_writable(self, backend: str, iid: str) -> Path:
        failure = self._blocked.get((backend, iid))
        if failure is not None:
            raise type(failure)(str(failure))
        directory = self._instance_dir(backend, iid)
        if (directory / volumes.REPACK).exists() or (directory / volumes.LEGACY_LOG).exists():
            raise ArchiveUnavailable(f"Instance {iid} needs event-log recovery before writing.")
        return directory

    def _volume(self, backend: str, iid: str) -> volumes.Tail:
        """Observe the writable tail under the database writer lock, including other handles' appends."""
        paths = volumes.files(self.require_writable(backend, iid))
        number = volumes.number_of(paths[-1]) if paths else 1
        size = paths[-1].stat().st_size if paths else 0
        cached = self._volumes.get((backend, iid))
        if cached is not None and (cached.number, cached.size) == (number, size):
            return cached
        volume = volumes.Tail(number, size, 0, None, False)
        if size or len(paths) > 1:
            path = paths[-1] if size else paths[-2]
            record = volumes.decode_event(io.last_line(path, require_newline=True), iid)
            if volumes.is_seal(record):
                if (
                    type(record.get("last")) is not int
                    or record["last"] <= 0
                    or record.get("next") != volumes.filename(volumes.number_of(path) + 1)
                ):
                    raise ArchiveCorruption(f"Instance {iid} has an invalid seal.")
                volume.last, volume.sealed = record["last"], bool(size)
            elif size:
                volume.last, volume.turn = record["seq"], record.get("turn")
            else:
                raise ArchiveCorruption("An empty volume follows an unsealed event log.")
        self._volumes[(backend, iid)] = volume
        return volume

    def append_event(
        self, instance: Instance, record: Mapping[str, Any], *, check_position: bool = False
    ) -> dict:
        """Append one event to the instance's log with a stable ``e-<iid>-<seq>`` id and its session order;
        resuming an instance continues the same log. A copy with the assigned ids is returned.

        A volume past ``volumes.VOLUME_SEAL`` takes the rest of its turn; the next turn, or an event that would grow
        it past ``volumes.VOLUME_HARD``, seals it and goes to the next volume. With a meter the capacity check, the
        appends, the ledger credit and the index rows share one serialized window: a refused write appends
        nothing, and a failed append is truncated back to the size the log had before."""
        event = dict(record)
        position = event.get("index")
        if isinstance(position, int) and not 0 <= position <= volumes.SQLITE_MAX:
            raise ArchiveError("Invalid controller position.")
        with self._lock, self._guard_io(instance.backend, instance.iid):
            window = self._meter.txn() if self._meter else locator.index_at(self._root).write()
            with window as writer:
                tx = writer if self._meter else None
                db = tx.db if tx else writer
                volume = self._volume(instance.backend, instance.iid)
                top = self._indexed_tail(db, instance.backend, instance.iid)
                if top != volume.last:
                    raise ArchiveUnavailable(
                        "The event log and index differ; reopen before writing."
                    )
                if check_position:
                    # A binding caches its controller positions. Another handle may have advanced
                    # them since sync() read the index; never append the same controller item twice.
                    previous = db.execute(
                        "SELECT MAX(item_index) FROM events WHERE sid = ? AND source = ?",
                        (self.sid, event["source"]),
                    ).fetchone()[0]
                    expected = 0 if previous is None else previous + 1
                    if type(event.get("index")) is not int or event["index"] != expected:
                        raise ArchiveError("Ambiguous controller position or gap in the event log.")
                seq = volume.last + 1
                event.update(id=f"e-{instance.iid}-{seq:06d}", seq=seq)
                event.setdefault("turn", 0)
                try:
                    data = json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n"
                except (TypeError, ValueError) as error:
                    raise ArchiveError(
                        "The supplied event cannot be encoded as UTF-8 JSON."
                    ) from error
                roll = (
                    volumes.needs_roll(volume.size, len(data), event["turn"], volume.turn, seq)
                    or volume.sealed
                )
                if roll and volume.number >= volumes.VOLUME_LAST:
                    raise ArchiveError(f"Instance {instance.iid} has no event-log volume left.")
                seal = (
                    volumes.seal_line(volume.number, volume.last)
                    if roll and not volume.sealed
                    else b""
                )
                if seal and volume.size + len(seal) > volumes.VOLUME_HARD:
                    raise ArchiveUnavailable(
                        "The old volume has no room for its seal; reopen to migrate."
                    )
                if tx:
                    tx.check("history", len(seal) + len(data))
                self._write_event(instance, volume, roll, seal, event, data, db, tx)
        return event

    def _write_event(
        self,
        instance: Instance,
        volume: volumes.Tail,
        roll: bool,
        seal: bytes,
        event: dict,
        data: bytes,
        db: sqlite3.Connection,
        tx: storage_meter.MeterTxn | None,
    ) -> None:
        """Inside the index writer transaction ``db``: seal and roll the volume when asked, append the event,
        then credit and index what landed."""
        directory = self._instance_dir(instance.backend, instance.iid)
        prefix = f"{self.sid}/{instance.backend}/{instance.iid}"
        if seal:
            full = directory / volumes.filename(volume.number)
            volumes.append_bytes(full, seal, volume.size)
            volume.sealed = True
            if tx is not None:
                tx.record(f"{prefix}/{full.name}", "history", volume.size + len(seal))
        if roll:
            volume = volumes.Tail(volume.number + 1, 0, volume.last, None, False)
            self._volumes[(instance.backend, instance.iid)] = volume
        path = directory / volumes.filename(volume.number)
        offset = volume.size
        volumes.append_bytes(path, data, offset)
        volume.size, volume.last, volume.turn = offset + len(data), event["seq"], event["turn"]
        row = volumes.EventRow(
            f"{instance.backend}/{instance.iid}/{path.name}",
            offset,
            len(data) - 1,
            event["id"],
            event["seq"],
            event.get("source"),
            event.get("index"),
        )
        if tx is not None:
            tx.record(f"{prefix}/{path.name}", "history", volume.size)
        locator.record_event(db, self.sid, instance.backend, instance.iid, row)

    def events(self, instance: Instance) -> list[dict]:
        """This instance's own events in session order across its volumes; another session's log is never opened."""
        with self._lock, self._guard_io(instance.backend, instance.iid):
            directory = self._instance_dir(instance.backend, instance.iid)
            if (directory / volumes.REPACK / volumes.REPACK_DONE).exists():
                raise ArchiveUnavailable("Verified event-log volumes are still being installed.")
            return [
                record
                for _, _, _, record in volumes.records(volumes.files(directory), instance.iid)
            ]

    def source_events(self, identities: Iterable[dict], source: str) -> list[tuple[Any, str]]:
        """``(item index, event id)`` of every event one controller archived in this session, by item index.

        Answered by the index. An instance whose rows do not match its log's tail (written by an older build,
        a crash between an append and its row, the first open after an upgrade) is re-indexed first, reading
        its volumes a line at a time: no log is ever loaded whole for this."""
        # The archive holds the shared lock from selecting these identities through this query.
        with locator.index_at(self._root).write() as db:
            for identity in identities:
                backend, iid = identity["backend"], identity["iid"]
                with self._guard_io(backend, iid):
                    directory = self._instance_dir(backend, iid)
                    if (
                        (backend, iid) in self._blocked
                        and not (directory / volumes.REPACK).exists()
                        and volumes.files(directory) == [directory / volumes.LEGACY_LOG]
                    ):
                        # A failed pre-swap migration left the single original intact. It may
                        # still answer verified reads, but no code may reopen it as volume zero.
                        self._reindex(db, backend, iid)
                    else:
                        self._reindex_if_stale(db, backend, iid)
            rows = db.execute(
                "SELECT item_index, record_id FROM events WHERE sid = ? AND source = ? ORDER BY item_index, seq",
                (self.sid, source),
            ).fetchall()
        return [(row["item_index"], row["record_id"]) for row in rows]

    def _indexed_tail(self, db, backend: str, iid: str) -> int:
        return db.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM events WHERE sid = ? AND backend = ? AND iid = ?",
            (self.sid, backend, iid),
        ).fetchone()[0]

    def _reindex_if_stale(self, db, backend: str, iid: str) -> None:
        volume = self._volume(backend, iid)
        count, top = db.execute(
            "SELECT COUNT(*), COALESCE(MAX(seq), 0) FROM events WHERE sid = ? AND backend = ? AND iid = ?",
            (self.sid, backend, iid),
        ).fetchone()
        if count == top == volume.last:
            if not top:
                return
            # Older releases could retire the repack marker before commit. A correct
            # count alone doesn't tell us that the tail row names the current layout.
            tail = db.execute(
                "SELECT file, byte_offset + byte_length + 1 FROM events"
                " WHERE sid = ? AND backend = ? AND iid = ? AND seq = ?",
                (self.sid, backend, iid, top),
            ).fetchone()
            number = volume.number if volume.size else volume.number - 1
            if tail[0] == f"{backend}/{iid}/{volumes.filename(number)}" and (
                not volume.size
                or tail[1]
                + (len(volumes.seal_line(volume.number, volume.last)) if volume.sealed else 0)
                == volume.size
            ):
                return
        self._reindex(db, backend, iid)

    def _reindex(self, db, backend: str, iid: str) -> None:
        """Replace one instance atomically. Never erase committed events or evicted-record ownership."""
        top = self._indexed_tail(db, backend, iid)
        db.execute(
            "DELETE FROM events WHERE sid = ? AND backend = ? AND iid = ?", (self.sid, backend, iid)
        )
        db.execute(
            "DELETE FROM locations WHERE sid = ? AND backend = ? AND iid = ? AND generation IS NULL",
            (self.sid, backend, iid),
        )
        last = 0
        for row in volumes.scan(self._instance_dir(backend, iid), self.sid, f"{backend}/{iid}"):
            locator.record_event(db, self.sid, backend, iid, row, keep=True)
            last = row.seq
        if last < top:
            raise ArchiveCorruption("The event log ends before its committed index boundary.")

    @contextmanager
    def _guard_io(self, backend: str, iid: str):
        """A failed write/commit may have landed. This handle cannot guess or retry its cached end."""
        try:
            yield
        except (ArchiveError, ValueError, OSError, sqlite3.Error) as error:
            if isinstance(error, (ValueError, ArchiveCorruption)):
                failure = ArchiveCorruption(str(error))
            elif isinstance(error, (OSError, sqlite3.Error)):
                failure = ArchiveUnavailable(str(error))
            else:
                raise
            self._volumes.pop((backend, iid), None)
            self._blocked[backend, iid] = type(failure)(
                str(failure)
            )  # do not retain frames and event bodies
            raise failure from error

    def recover(self, identities: Iterable[dict]) -> None:
        """Finish each journal in its own transaction; rollback cannot publish half an instance's rows."""
        for identity in identities:
            backend, iid = identity["backend"], identity["iid"]
            try:
                with self._guard_io(backend, iid):
                    directory = self._instance_dir(backend, iid)
                    index = locator.index_at(self._root)
                    marker = directory / volumes.REPACK / volumes.REPACK_DONE
                    while True:
                        with index.write() as db:
                            if not (
                                volumes.finish_repack(directory)
                                or volumes.stage_repack(directory, self.sid)
                            ):
                                self._reindex_if_stale(db, backend, iid)
                                break
                            proof = io.read_json(marker)
                            self._reindex(db, backend, iid)
                        # A crash on either side of commit replays the verified files/rows. Don't
                        # retire a different opener's journal during the lock handoff.
                        with index.write():
                            if marker.exists() and io.read_json(marker) == proof:
                                marker.unlink()
                                marker.parent.rmdir()
                        # A marker from an older build may itself have installed oversized volumes.
            except ArchiveError as error:
                self._blocked[backend, iid] = type(error)(str(error))
                log.warning(
                    "Event-log recovery failed for %s; writes require a successful reopen.",
                    iid,
                    exc_info=True,
                )
