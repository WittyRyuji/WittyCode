# --------------------------------------------------------------------------
# Info      :   Resolve trusted session identities and rebuild the transactional record locator.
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
from collections.abc import Iterable, Mapping
from pathlib import Path
from core.session import archive_io as io, archive_volumes as volumes
from core.session.archive_manifest import (
    ArchiveCorruption,
    ArchiveError,
    ArchiveUnavailable,
    SID,
    generation_path,
    read_manifest,
)


INDEX_NAME = io.INDEX_NAME
_INDEX_COMPLETE = 1
"""``PRAGMA user_version`` of an index rebuilt from every manifest; dev and newgate both mark it."""


log = logging.getLogger(__name__)


def record_event(
    db, sid: str, backend: str, iid: str, row: volumes.EventRow, *, keep: bool = False
) -> None:
    """Index one live event. ``keep`` leaves an existing location alone: it may already name the dump that
    evicted the event."""
    db.execute(
        f"INSERT OR {'IGNORE' if keep else 'REPLACE'} INTO locations"
        " (sid, record_id, generation, backend, iid, file, pos) VALUES (?, ?, NULL, ?, ?, ?, ?)",
        (sid, row.record_id, backend, iid, row.file, row.seq),
    )
    db.execute(
        "INSERT OR REPLACE INTO events (sid, backend, iid, seq, record_id, source, item_index, file,"
        " byte_offset, byte_length) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            sid,
            backend,
            iid,
            row.seq,
            row.record_id,
            row.source if isinstance(row.source, str) else None,
            row.index if isinstance(row.index, int) else None,
            row.file,
            row.offset,
            row.length,
        ),
    )


def index_at(root: Path) -> io.Index:
    return io.Index(root / INDEX_NAME)


def _ready_index(root: Path) -> io.Index | None:
    """Recover an absent or incomplete locator before a miss is treated as authoritative."""

    io.reject_link(root)
    if not root.exists():
        return None
    locator = root / INDEX_NAME
    io.reject_link(locator)
    if not locator.exists() and not any(_manifest_names(root)):
        return None
    index = index_at(root)
    version = index.query("PRAGMA user_version")[0]["user_version"]
    if version == 0:
        with index.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                _rebuild_rows(db, root, None)
                version = _INDEX_COMPLETE
    if version != _INDEX_COMPLETE:
        raise ArchiveError("Unsupported session archive index version.")
    return index


def locate_record(root: Path, sid: str, record_id: str) -> dict | None:
    """Where one record's original lives: ``{generation, backend, iid, file, pos}`` or None."""

    index = _ready_index(Path(root))
    if index is None:
        return None
    rows = index.query(
        "SELECT generation, backend, iid, file, pos FROM locations WHERE sid = ? AND record_id = ?",
        (sid, record_id),
    )
    return rows[0] if rows else None


def resolve_local(root: Path, connection: str, native_id: str) -> dict | None:
    """``(connection, native session id)`` → ``{sid, backend, iid}``: which local instance an ACP session is."""

    index = _ready_index(Path(root))
    if index is None:
        return None
    rows = index.query(
        "SELECT sid, backend, iid FROM identities WHERE connection = ? AND native_id = ?",
        (connection, native_id),
    )
    return rows[0] if rows else None


def resolve_native(root: Path, sid: str, backend: str, iid: str) -> dict | None:
    """``(sid, backend, iid)`` → ``{connection, native_id}``: the reverse direction of the same mapping."""

    index = _ready_index(Path(root))
    if index is None:
        return None
    rows = index.query(
        "SELECT connection, native_id FROM identities WHERE sid = ? AND backend = ? AND iid = ?",
        (sid, backend, iid),
    )
    return rows[0] if rows else None


def _index_events(db, root: Path, sid: str, manifest: Mapping) -> None:
    """Every event of every bound instance is locatable by ``(sid, event id)`` at its live position."""
    for identity in manifest["identities"]:
        backend, iid = identity["backend"], identity["iid"]
        directory = io.descend(root, sid, backend, iid)
        db.execute("SAVEPOINT instance_events")
        try:
            for row in volumes.scan(directory, sid, f"{backend}/{iid}"):
                record_event(db, sid, backend, iid, row)
        except (ArchiveCorruption, ValueError):
            db.execute("ROLLBACK TO instance_events")
            log.warning(
                "Malformed log for instance %s; not publishing partial rows.", iid, exc_info=True
            )
        db.execute("RELEASE instance_events")


def _index_dumps(db, root: Path, sid: str, manifest: Mapping) -> None:
    """An evicted record's location is the first committed dump that holds it; later copies do not move it."""
    for entry in manifest["generations"]:
        path = generation_path(root, sid, entry)
        if not path.is_file() or io.is_link(path) or io.sha256_file(path) != entry["sha256"]:
            continue
        positions: dict[str, int] = {}
        for number, line in enumerate(io.gzip_read_lines(path)[1:], start=2):
            record = json.loads(line)
            if isinstance(record.get("id"), str):
                positions.setdefault(record["id"], number)
        relative = f"{entry['backend']}/{entry['iid']}/dumps/{entry['file']}"
        for record_id in entry["evicted"]:
            if record_id in positions:
                db.execute(
                    "INSERT INTO locations (sid, record_id, generation, backend, iid, file, pos)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (sid, record_id) DO UPDATE SET"
                    " generation = excluded.generation, file = excluded.file, pos = excluded.pos"
                    " WHERE locations.generation IS NULL",
                    (
                        sid,
                        record_id,
                        entry["gen"],
                        entry["backend"],
                        entry["iid"],
                        relative,
                        positions[record_id],
                    ),
                )


def _manifest_names(root: Path) -> Iterable[str]:
    """Find real manifests without creating an index for an unused root."""

    for entry in root.iterdir():
        if (
            SID.fullmatch(entry.name)
            and not io.is_link(entry)
            and (entry / "manifest.json").is_file()
        ):
            yield entry.name


def _rebuild_rows(db: sqlite3.Connection, root: Path, sids: Iterable[str] | None) -> int:
    """Rebuild inside the same writer transaction that publishes index readiness."""

    if sids is None:
        db.execute("DELETE FROM identities")
        db.execute("DELETE FROM locations")
        db.execute("DELETE FROM events")
        sids_to_rebuild = _manifest_names(root)
    else:
        sids_to_rebuild = sids
    names = sorted({sid for sid in sids_to_rebuild if SID.fullmatch(sid or "")})
    count = 0
    for sid in names:
        if not (root / sid / "manifest.json").is_file():
            continue
        if sids is not None:
            db.execute("DELETE FROM identities WHERE sid = ?", (sid,))
            db.execute("DELETE FROM locations WHERE sid = ?", (sid,))
            db.execute("DELETE FROM events WHERE sid = ?", (sid,))
        try:
            manifest = read_manifest(root, sid)
            for identity in manifest["identities"]:
                db.execute(
                    "INSERT INTO identities (sid, backend, iid, connection, native_id) VALUES (?, ?, ?, ?, ?)",
                    (
                        sid,
                        identity["backend"],
                        identity["iid"],
                        identity["connection"],
                        identity["native"],
                    ),
                )
            _index_events(db, root, sid, manifest)
            _index_dumps(db, root, sid, manifest)
        except ArchiveUnavailable:
            raise  # transient manifest read; do not mark an incomplete rebuild ready
        except (ArchiveError, ValueError):
            # A damaged session must not blind every other one; opening it re-indexes its instances.
            # An I/O failure still aborts, so the unready index is rebuilt again instead of trusted.
            log.warning(
                "Could not index session %s; its logs are re-read when it opens.",
                sid,
                exc_info=True,
            )
        count += 1
    if sids is None:
        db.execute(f"PRAGMA user_version = {_INDEX_COMPLETE}")
    return count


def rebuild_index(root: Path, sids: Iterable[str] | None = None) -> int:
    """Atomically replace all index rows, or only those of the explicitly named sessions."""

    root = Path(root)
    io.reject_link(root)
    if not root.exists():
        return 0
    with index_at(root).write() as db:
        return _rebuild_rows(db, root, sids)


def mark_ready(root: Path) -> None:
    """Make the root's index ready when a session is created or opened, not only at the first lookup.

    A failed rebuild leaves the index unmarked and is retried by the next lookup; it never blocks the open."""
    try:
        _ready_index(root)
    except (ArchiveError, OSError, sqlite3.Error):
        log.warning(
            "The session archive index is not ready yet; the next lookup retries.", exc_info=True
        )
