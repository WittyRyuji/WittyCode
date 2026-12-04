# --------------------------------------------------------------------------
# Info      :   The archive module.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The per-session archive: identity binding, the instance timeline, the append-only event log, committed
snapshot generations and the shared thin index (``outputs/session-context-recall-final.md`` §1–§4).

Layout under an explicitly supplied root (``.../session``)::

    index.sqlite                    rebuildable locator; identities and record positions only, no bodies
    <sid>/manifest.json             bindings, timeline, current instance, committed generations, latest
    <sid>/turn-budget.json          the live user turn's recall ledger (survives switches and restarts)
    <sid>/output/o-<sha256>.txt     the session's single tool-output store (desktop.core.harness.outputs)
    <sid>/<backend>/<iid>/events.0001.jsonl, events.0002.jsonl …   the instance's event log, in volumes
    <sid>/<backend>/<iid>/dumps/gNNNNNN.jsonl.gz

``sid`` is a logical session (16 ``[A-Za-z0-9]``), ``iid`` a backend instance (8). External native ids are only
stored in the identity mapping, never in paths. The index locates ``(sid, backend, iid)`` from
``(connection, native session id)`` and back, maps ``(sid, record id)`` to the generation/instance/file/line
holding the original record, and maps each live event to its volume, byte range and controller item; it stores
no message text and is rebuilt from manifests, event logs and committed dumps on demand. An index rebuilt from
every manifest is marked ``PRAGMA user_version = _INDEX_COMPLETE`` (1), the same mark newgate uses; an unmarked
index is rebuilt once before a miss counts.

An event log is a run of volumes numbered from ``events.0001.jsonl`` in 4 lowercase hex digits. A volume that
reached ``VOLUME_SEAL`` bytes still takes the rest of the turn being written — one turn stays in one volume — and
ends with a seal line (no ``seq``) before the next turn opens the next volume; an event that would push it past
``VOLUME_HARD`` rolls at once. Reopening a session reads only the newest volume's tail and the index, never a whole
log. A log in the unnumbered ``events.jsonl`` of earlier builds, or with a volume past ``VOLUME_HARD``, is migrated
once on open: re-packed by the same rule into ``<iid>/repack/``, verified byte for byte, then swapped in; an
interrupted swap is finished on the next open.

A caller binds one runtime-authorized ``sid`` per archive. Only index recovery enumerates sibling manifests;
all paths remain inside the archive root, and legacy session stores are never scanned.

With an ``ArchiveMeter`` (``desktop.core.storage_meter``) bound to the same root, every write passes a serialized
capacity check and is credited per category; a refused or failed write leaves the previous state — old generation,
old manifest, intact ledger — and rolls back its own partial bytes.

Pure: no Qt.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from desktop.core.harness.outputs import OutputStore
from desktop.core.session import archive_io as io
from desktop.core import storage_meter

SID_LEN = 16
IID_LEN = 8
SID = re.compile(rf"^[A-Za-z0-9]{{{SID_LEN}}}\Z")
IID = re.compile(rf"^[A-Za-z0-9]{{{IID_LEN}}}\Z")
BACKEND = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")
GENERATION = re.compile(r"^g(\d{6,})\.jsonl\.gz\Z")
VOLUME = re.compile(r"^events\.((?!0000)[0-9a-f]{4})\.jsonl\Z")
LEGACY_LOG = "events.jsonl"
"""The single unnumbered log written before volumes: read as volume 0, migrated to numbered volumes on open."""
VOLUME_BYTES = 32 * 1024 * 1024
"""An event-log volume's nominal size; from 90% of it the current turn is the last one the volume takes."""
VOLUME_SEAL = VOLUME_BYTES * 9 // 10
VOLUME_HARD = io.READ_LIMIT
"""No append may grow a volume past what one read may load; such an event rolls the volume mid-turn."""
VOLUME_LAST = 0xFFFF
REPACK = "repack"
"""Staging directory, inside an instance, for a log being re-packed into volumes; ``REPACK_DONE`` marks it verified."""
REPACK_DONE = "complete"
MANIFEST_FORMAT = "wittycode-session-manifest/1"
DUMP_FORMAT = "wittycode-session-dump/1"
INDEX_NAME = io.INDEX_NAME
_INDEX_COMPLETE = 1
"""``PRAGMA user_version`` of an index rebuilt from every manifest; dev and newgate both mark it."""

log = logging.getLogger(__name__)


class ArchiveError(RuntimeError):
    """The archive refused an operation, or stored data failed validation."""


class ArchiveCorruption(ArchiveError):
    """Stored evidence is malformed or ambiguous; do not append over it."""


class ArchiveUnavailable(ArchiveError, OSError):
    """I/O interrupted the operation. Reopen to reconcile before writing again."""


class GapError(ArchiveError):
    """A committed generation's file is missing or damaged: report the gap, never fabricate history."""


@dataclass(frozen=True, slots=True)
class Instance:
    """One backend instance of a logical session.``iid`` is the only id that may become a path segment."""

    sid: str
    backend: str
    iid: str
    connection: str
    native_id: str


@dataclass(frozen=True, slots=True)
class PreparedDump:
    """A snapshot that was saved and verified but not yet published; ``publish`` commits it, ``abort`` drops it."""

    generation: int
    parent: int | None
    instance: Instance
    staging: Path
    sha256: str
    evicted: tuple[str, ...]
    records: int


def _file_bytes(path: Path) -> int:
    """Bytes of a regular file; 0 for anything missing or not a plain file."""
    try:
        info = path.lstat()
    except OSError:
        return 0
    return info.st_size if stat.S_ISREG(info.st_mode) else 0


def _rollback_append(path: Path, old_size: int, data: bytes) -> None:
    """Undo our own append after a failed write — only when the file's tail is provably the bytes
    we wrote, in full or in part. Anything else stays: another writer's bytes are not ours to delete."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size <= old_size:
            return
        with path.open("rb") as stream:
            stream.seek(old_size)
            tail = stream.read()
        if tail == data or data.startswith(tail):
            os.truncate(path, old_size)
    except OSError:
        pass  # left bytes stay on disk; the next reconcile re-syncs the ledger


def _append(path: Path, data: bytes, old_size: int) -> None:
    """Append at the verified end; never treat a stat failure as an empty file."""
    try:
        io.append_bytes(path, data)
    except OSError:
        _rollback_append(path, old_size, data)
        raise


@dataclass(slots=True)
class _Volume:
    """The writable end of one instance's event log: its newest volume and the last event appended."""

    number: int
    size: int
    last: int
    turn: Any
    sealed: bool


@dataclass(frozen=True, slots=True)
class _Row:
    """One live event's index entry: where its line lies and which controller item it records, never its body."""

    file: str
    offset: int
    length: int
    record_id: str
    seq: int
    source: Any
    index: Any


def _volume_name(number: int) -> str:
    if not 1 <= number <= 0xFFFF:
        raise ArchiveError("Invalid event-log volume number.")
    return f"events.{number:04x}.jsonl"


def _volume_number(path: Path) -> int:
    """A volume's number; the unnumbered legacy log counts as 0, ahead of ``events.0001.jsonl``."""
    match = VOLUME.fullmatch(path.name)
    return int(match.group(1), 16) if match else 0


def _log_files(directory: Path) -> list[Path]:
    """Every real event-log file of an instance, the legacy name included, in no particular order."""
    if not directory.is_dir():
        return []
    files = []
    for entry in directory.iterdir():
        if entry.name == "events.0000.jsonl":
            raise ArchiveCorruption("Unexpected event-log volume zero.")
        if entry.name == LEGACY_LOG or VOLUME.fullmatch(entry.name):
            io.reject_link(entry)
            if not entry.is_file():
                raise ArchiveCorruption("Expected a regular event-log file.")
            files.append(entry)
    return files


def _volumes(directory: Path) -> list[Path]:
    """An instance's event-log volumes in order from ``events.0001.jsonl``; a log from before volumes keeps its
    unnumbered ``events.jsonl`` as volume 0 until it is migrated. A missing volume is an error."""
    found = {_volume_number(path): path for path in _log_files(directory)}
    first = 0 if 0 in found else 1
    if sorted(found) != list(range(first, first + len(found))):
        raise ArchiveCorruption(f"Instance {directory.name} is missing an event-log volume.")
    return [found[number] for number in sorted(found)]


def _is_seal(record: Mapping) -> bool:
    return record.get("sealed") is True and "seq" not in record


def _seal_line(number: int, last: int) -> bytes:
    """The tag closing a full volume. It carries no ``seq``, so a build that predates volumes refuses to append."""
    tag = {"sealed": True, "last": last, "next": _volume_name(number + 1)}
    return json.dumps(tag).encode("utf-8") + b"\n"


_SQLITE_MAX = 2**63 - 1
_MAX_SEAL_BYTES = len(_seal_line(1, _SQLITE_MAX))


def _rolls(size: int, incoming: int, turn: Any, last_turn: Any, seq: int) -> bool:
    """Reserve the actual closing line, including its newline and the decimal width of last."""
    reserve = len(_seal_line(1, seq))  # every successor name has the same width
    if incoming + reserve > VOLUME_HARD:
        raise ArchiveError("One event and its seal exceed the event-log volume limit.")
    return size > 0 and (
        size + incoming + reserve > VOLUME_HARD or size >= VOLUME_SEAL and turn != last_turn
    )


def _event_record(line: bytes, iid: str) -> dict:
    try:
        record = json.loads(line)
    except (ValueError, RecursionError) as error:
        raise ArchiveCorruption("Malformed JSON in the event log.") from error
    if not isinstance(record, dict):
        raise ArchiveCorruption("Expected an event-log record.")
    if not _is_seal(record):
        seq = record.get("seq")
        if (
            type(seq) is not int
            or not 1 <= seq <= _SQLITE_MAX
            or record.get("id") != f"e-{iid}-{seq:06d}"
        ):
            raise ArchiveCorruption("Malformed event identity in the event log.")
        index = record.get("index")
        if isinstance(index, int) and not 0 <= index <= _SQLITE_MAX:
            raise ArchiveCorruption("Invalid controller position in the event log.")
    return record


def _records(paths: Iterable[Path], iid: str) -> Iterator[tuple[Path, int, bytes, dict]]:
    """Validate the sequence, including the seal joining each pair of volumes."""
    seq, sealed = 0, True
    for path in paths:
        if not sealed:
            raise ArchiveCorruption("The preceding event-log volume is not sealed.")
        sealed = False
        for offset, line in io.iter_lines(path, require_newline=True):
            record = _event_record(line, iid)
            if sealed:
                raise ArchiveCorruption("Unexpected data after an event-log seal.")
            if _is_seal(record):
                if (
                    type(record.get("last")) is not int
                    or record["last"] != seq
                    or record.get("next") != _volume_name(_volume_number(path) + 1)
                ):
                    raise ArchiveCorruption("Invalid event-log seal.")
                sealed = True
                continue
            if record["seq"] != seq + 1:
                raise ArchiveCorruption("The session archive has a gap in its event log.")
            seq = record["seq"]
            yield path, offset, line, record


def _scan(directory: Path, sid: str, prefix: str) -> Iterator[_Row]:
    """An instance's index rows in event order, read from its volumes a line at a time."""
    for path, offset, line, record in _records(_volumes(directory), directory.name):
        yield _Row(
            f"{prefix}/{path.name}",
            offset,
            len(line),
            record["id"],
            record["seq"],
            record.get("source"),
            record.get("index"),
        )


def _outdated(paths: list[Path]) -> bool:
    """A log still named ``events.jsonl`` or holding a volume past what one read may load must be migrated."""
    for path in paths:
        size = path.stat().st_size
        if path.name == LEGACY_LOG or size > VOLUME_HARD:
            return True
        # Older numbered logs reserved no space for the seal. Only a nearly full
        # unsealed volume can need migration solely because of the new reservation.
        if path == paths[-1] and size and size + _MAX_SEAL_BYTES > VOLUME_HARD:
            record = _event_record(io.last_line(path, require_newline=True), path.parent.name)
            if not _is_seal(record) and size + len(_seal_line(1, record["seq"])) > VOLUME_HARD:
                return True
    return False


def _sync_close(stream) -> None:
    if not stream.closed:
        try:
            stream.flush()
            os.fsync(stream.fileno())
        finally:
            stream.close()


def _finish_repack(directory: Path) -> bool:
    """Swap a verified re-packed log into place, also after an interruption; drop a staging set never verified."""
    staging = directory / REPACK
    io.reject_link(staging)
    if not staging.exists():
        return False
    marker = io.descend(staging, REPACK_DONE)
    if not marker.exists():
        shutil.rmtree(staging)  # verification precedes the first swap
        return False
    proof = io.read_json(marker)
    # Earlier builds stored only the last volume number. Validate their whole
    # candidate sequence before removing any source; new markers also bind the bytes.
    last = len(proof) if isinstance(proof, list) else proof
    if type(last) is not int or not 1 <= last <= VOLUME_LAST:
        raise ArchiveCorruption("Invalid verified event-log volume count.")
    if any(not 1 <= _volume_number(path) <= last for path in staging.iterdir() if path != marker):
        raise ArchiveCorruption("Unexpected files in the verified volume set.")
    candidates = []
    for number in range(1, last + 1):
        name = _volume_name(number)
        staged, live = io.descend(staging, name), io.descend(directory, name)
        candidate = staged if staged.exists() else live
        if not candidate.is_file() or (
            isinstance(proof, list) and io.sha256_file(candidate) != proof[number - 1]
        ):
            raise ArchiveCorruption("A verified event-log volume is missing or changed.")
        candidates.append(candidate)
    if isinstance(proof, int):
        for _ in _records(candidates, directory.name):
            pass
    for candidate in candidates:
        if candidate.parent == staging:
            os.replace(candidate, directory / candidate.name)
    for path in _log_files(directory):
        if not 1 <= _volume_number(path) <= last:
            path.unlink()
    # The index transaction has not committed yet. Its caller retires the marker.
    return True


def _repack(directory: Path, sid: str) -> bool:
    """Re-pack an outdated log (``events.jsonl`` from before volumes, or a volume past ``VOLUME_HARD``) into
    volumes numbered from ``events.0001.jsonl`` by the append rule.

    Every event line is copied byte for byte into ``REPACK``; the copy is re-read and its digest compared
    before it is marked verified and swapped in, so the original stays until a complete, checked copy exists."""
    paths = _volumes(directory)
    if not _outdated(paths):
        return False
    staging = directory / REPACK
    io.reject_link(staging)
    staging.mkdir()
    try:
        _stage_volumes(paths, staging, directory.name)
    except Exception:
        # This call created staging and has not started installing it. A verified
        # copy can be replayed; otherwise retain only the untouched source.
        if not (staging / REPACK_DONE).exists():
            shutil.rmtree(staging)
        raise
    return _finish_repack(directory)


def _stage_volumes(paths: list[Path], staging: Path, iid: str) -> None:
    original, number, size, seq, turn = hashlib.sha256(), 1, 0, 0, None
    stream = (staging / _volume_name(number)).open("wb")
    try:
        for _path, _offset, line, record in _records(paths, iid):
            data = line + b"\n"
            if _rolls(size, len(data), record.get("turn"), turn, record["seq"]):
                if number >= VOLUME_LAST:
                    raise ArchiveError(f"Instance {iid} has no event-log volume left.")
                stream.write(_seal_line(number, seq))
                _sync_close(stream)
                number, size = number + 1, 0
                stream = (staging / _volume_name(number)).open("wb")
            stream.write(data)
            original.update(data)
            size, seq, turn = size + len(data), record["seq"], record.get("turn")
    finally:
        _sync_close(stream)
    copy = hashlib.sha256()
    staged = _volumes(staging)
    for _path, _offset, line, _record in _records(staged, iid):
        copy.update(line + b"\n")
    if copy.digest() != original.digest():
        raise ArchiveCorruption(f"Instance {iid} could not be re-packed faithfully.")
    io.atomic_write_text(
        staging / REPACK_DONE, json.dumps([io.sha256_file(path) for path in staged])
    )


def _index_event(db, sid: str, backend: str, iid: str, row: _Row, *, keep: bool = False) -> None:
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


def _index(root: Path) -> io.Index:
    return io.Index(root / INDEX_NAME)


def _new_sid(root: Path, source: Callable[[], str] | None) -> str:
    return io.reserve_name(root, SID_LEN, source=source)


def _new_iid(instance_parent: Path, source: Callable[[], str] | None) -> str:
    return io.reserve_name(instance_parent, IID_LEN, source=source)


def _dump_name(generation: int) -> str:
    return f"g{generation:06d}.jsonl.gz"


def _validate_manifest(data: Any, sid: str) -> dict:
    if (
        not isinstance(data, dict)
        or data.get("format") != MANIFEST_FORMAT
        or data.get("sid") != sid
    ):
        raise ArchiveError(f"Not a session manifest for {sid}.")
    if not isinstance(data.get("identities"), list) or not isinstance(data.get("timeline"), list):
        raise ArchiveError(f"Session manifest {sid} is missing its identity records.")
    for entry in data["identities"]:
        if (
            not isinstance(entry, dict)
            or BACKEND.fullmatch(entry.get("backend") or "") is None
            or IID.fullmatch(entry.get("iid") or "") is None
            or not isinstance(entry.get("connection"), str)
            or not isinstance(entry.get("native"), str)
        ):
            raise ArchiveError(f"Session manifest {sid} has a malformed identity record.")
    pairs = {(item["backend"], item["iid"]) for item in data["identities"]}
    if len(pairs) != len(data["identities"]) or len(
        {item["iid"] for item in data["identities"]}
    ) != len(pairs):
        raise ArchiveError(f"Session manifest {sid} repeats an instance id.")
    generations = data.get("generations")
    latest = data.get("latest")
    if not isinstance(generations, list) or (latest is not None and not isinstance(latest, int)):
        raise ArchiveError(f"Session manifest {sid} is missing its generation records.")
    for entry in generations:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("gen"), int)
            or not isinstance(entry.get("sha256"), str)
            or not isinstance(entry.get("evicted"), list)
            or GENERATION.fullmatch(entry.get("file") or "") is None
        ):
            raise ArchiveError(f"Session manifest {sid} has a malformed generation record.")
    if generations and latest != max(item["gen"] for item in generations):
        raise ArchiveError(
            f"Session manifest {sid} does not point at its newest committed generation."
        )
    return data


def read_manifest(root: Path, sid: str) -> dict:
    """The manifest of a known, runtime-authorized sid. For integration callers; never scans other sessions."""
    root = Path(root)
    if SID.fullmatch(sid or "") is None:
        raise ArchiveError(f"Illegal session id: {sid!r}")
    try:
        directory = io.descend(root, sid, must_exist=True)
        return _validate_manifest(io.read_json(directory / "manifest.json"), sid)
    except ArchiveError:
        raise
    except ValueError as error:
        raise ArchiveCorruption(f"Session manifest {sid} cannot be read.") from error
    except OSError as error:
        raise ArchiveUnavailable(f"Session manifest {sid} cannot be read.") from error


def generation_chain(root: Path, sid: str) -> list[dict]:
    """Committed generations oldest to newest, each with its ``parent``: the recall walk order."""
    return sorted(read_manifest(root, sid)["generations"], key=lambda item: item["gen"])


def latest_generation(root: Path, sid: str) -> tuple[int | None, int | None]:
    """``(latest, parent)`` — where a recall starts and where it goes next; ``(None, None)`` before any dump."""
    manifest = read_manifest(root, sid)
    latest = manifest["latest"]
    if latest is None:
        return None, None
    entry = next(item for item in manifest["generations"] if item["gen"] == latest)
    return latest, entry["parent"]


def _generation_path(root: Path, sid: str, entry: Mapping) -> Path:
    return io.descend(root, sid, entry["backend"], entry["iid"], "dumps", entry["file"])


def read_generation(root: Path, sid: str, generation: int) -> dict:
    """The committed snapshot of one generation: ``{"header": …, "records": […]}`` read locally.

    The file's sha256 is verified against the manifest before any record is returned; a missing or damaged
    generation raises ``GapError`` so the caller can report the gap instead of inventing evidence."""
    root = Path(root)
    manifest = read_manifest(root, sid)
    entry = next((item for item in manifest["generations"] if item["gen"] == generation), None)
    if entry is None:
        raise GapError(f"Session {sid} has no committed generation {generation}.")
    path = _generation_path(root, sid, entry)
    if not path.is_file() or io.is_link(path):
        raise GapError(f"Generation {generation} of session {sid} is missing from the archive.")
    if io.sha256_file(path) != entry["sha256"]:
        raise GapError(f"Generation {generation} of session {sid} failed its integrity check.")
    try:
        lines = io.gzip_read_lines(path)
    except (OSError, EOFError) as error:
        raise GapError(f"Generation {generation} of session {sid} is unreadable.") from error
    if not lines:
        raise GapError(f"Generation {generation} of session {sid} is empty.")
    header = json.loads(lines[0])
    if (
        header.get("format") != DUMP_FORMAT
        or header.get("sid") != sid
        or header.get("generation") != generation
    ):
        raise GapError(f"Generation {generation} of session {sid} is not the manifest's dump.")
    return {
        "header": header,
        "records": [json.loads(line) for line in lines[1:]],
        "evicted": list(entry["evicted"]),
        "summary": dict(entry["summary"]),
        "parent": entry["parent"],
    }


def _ready_index(root: Path) -> io.Index | None:
    """Recover an absent or incomplete locator before a miss is treated as authoritative."""

    io.reject_link(root)
    if not root.exists():
        return None
    locator = root / INDEX_NAME
    io.reject_link(locator)
    if not locator.exists() and not any(_manifest_names(root)):
        return None
    index = _index(root)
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
            for row in _scan(directory, sid, f"{backend}/{iid}"):
                _index_event(db, sid, backend, iid, row)
        except (ArchiveCorruption, ValueError):
            db.execute("ROLLBACK TO instance_events")
            log.warning(
                "Malformed log for instance %s; not publishing partial rows.", iid, exc_info=True
            )
        db.execute("RELEASE instance_events")


def _index_dumps(db, root: Path, sid: str, manifest: Mapping) -> None:
    """An evicted record's location is the first committed dump that holds it; later copies do not move it."""
    for entry in manifest["generations"]:
        path = _generation_path(root, sid, entry)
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
    with _index(root).write() as db:
        return _rebuild_rows(db, root, sids)


def _mark_ready(root: Path) -> None:
    """Make the root's index ready when a session is created or opened, not only at the first lookup.

    A failed rebuild leaves the index unmarked and is retried by the next lookup; it never blocks the open."""
    try:
        _ready_index(root)
    except (ArchiveError, OSError, sqlite3.Error):
        log.warning(
            "The session archive index is not ready yet; the next lookup retries.", exc_info=True
        )


class SessionArchive:
    """One logical session bound at runtime. All reads and writes stay under ``<root>/<sid>``."""

    def __init__(
        self,
        root: Path,
        sid: str,
        manifest: dict,
        *,
        clock: Callable[[], float] = time.time,
        meter: storage_meter.ArchiveMeter | None = None,
    ) -> None:
        self._root = Path(root)
        self.sid = sid
        self._manifest = manifest
        self._clock = clock
        self._meter = meter
        self._lock = threading.Lock()
        self._volumes: dict[tuple[str, str], _Volume] = {}
        self._blocked: dict[tuple[str, str], ArchiveError] = {}
        self._staged: set[PreparedDump] = set()

    # ---- construction -----------------------------------------------------

    @classmethod
    def create(
        cls,
        root: Path | str,
        *,
        name_source: Callable[[], str] | None = None,
        clock: Callable[[], float] = time.time,
        meter: storage_meter.ArchiveMeter | None = None,
    ) -> SessionArchive:
        """Claim a fresh ``sid`` directory under the explicit archive root and bind it.

        With ``meter`` the first manifest write already passes the capacity gate; a refused create
        removes the freshly claimed — provably empty — directory and leaves nothing behind."""
        root = Path(root)
        io.reject_link(root)
        root.mkdir(parents=True, exist_ok=True)
        sid = _new_sid(root, name_source)
        manifest = {
            "format": MANIFEST_FORMAT,
            "sid": sid,
            "created": clock(),
            "identities": [],
            "timeline": [],
            "current": None,
            "generations": [],
            "latest": None,
        }
        archive = cls(root, sid, manifest, clock=clock, meter=meter)
        if meter is None:
            archive._write_manifest()
        else:
            try:
                with meter.txn() as tx:
                    archive._manifest_write_gated(tx)
            except BaseException:
                try:
                    (root / sid).rmdir()
                except OSError:
                    pass  # a dir that is not provably empty stays; nothing unsafe is deleted
                raise
        _mark_ready(root)
        return archive

    @classmethod
    def open(
        cls,
        root: Path | str,
        sid: str,
        *,
        clock: Callable[[], float] = time.time,
        meter: storage_meter.ArchiveMeter | None = None,
    ) -> SessionArchive:
        """Bind a runtime-authorized sid that already exists; the manifest must validate.

        With ``meter`` the session's own files are re-synced into the ledger once — the explicit
        stat list that also adopts sessions written before metering reached them."""
        manifest = read_manifest(Path(root), sid)
        archive = cls(Path(root), sid, manifest, clock=clock, meter=meter)
        archive._repack_instances()
        _mark_ready(archive._root)
        if meter is not None:
            with meter.txn() as tx:
                archive._reconcile_meter(tx)
        return archive

    @classmethod
    def bind(
        cls,
        root: Path | str,
        sid: str,
        *,
        clock: Callable[[], float] = time.time,
        meter: storage_meter.ArchiveMeter | None = None,
    ) -> SessionArchive:
        """Alias of ``open``: the runtime binds the sid it was authorized for; no arbitrary id or path is taken."""
        return cls.open(root, sid, clock=clock, meter=meter)

    # ---- basic properties --------------------------------------------------

    @property
    def root(self) -> Path:
        return self._root

    @property
    def dir(self) -> Path:
        return io.descend(self._root, self.sid, must_exist=True)

    @property
    def manifest(self) -> dict:
        return dict(self._manifest)

    @property
    def outputs(self) -> OutputStore:
        """The session's single tool-output directory; backend instances and dumps reference, never copy.

        With a meter the store is wrapped: ``put`` passes the capacity gate first and credits the
        bytes actually written, ``delete`` frees what the ledger held."""
        store = OutputStore(io.descend(self.dir, "output"))
        return _MeteredOutputs(store, self, self._meter) if self._meter is not None else store

    # ---- identity: bind, recover, timeline --------------------------------

    def _instance_dir(self, backend: str, iid: str) -> Path:
        return io.descend(self.dir, backend, iid)

    def _write_manifest(self) -> None:
        io.atomic_write_text(
            self.dir / "manifest.json",
            json.dumps(self._manifest, ensure_ascii=False, indent=2) + "\n",
        )

    def _manifest_write_gated(self, tx: storage_meter.MeterTxn, content: str | None = None) -> None:
        """Inside a meter transaction: gate the manifest's growth, write it, credit the actual bytes.

        Only growth is gated — a rewrite that does not enlarge the file can never push usage up,
        so it is never refused (cleanup paths must not be able to brick themselves)."""
        path = self.dir / "manifest.json"
        content = (
            content
            if content is not None
            else json.dumps(self._manifest, ensure_ascii=False, indent=2) + "\n"
        )
        delta = len(content.encode("utf-8")) - _file_bytes(path)
        if delta > 0:
            tx.check("history", delta)
        io.atomic_write_text(path, content)
        tx.record(f"{self.sid}/manifest.json", "history", _file_bytes(path))

    def _reconcile_meter(self, tx: storage_meter.MeterTxn) -> None:
        """Re-sync the ledger to this session's real files: an explicit stat list of the paths the
        archive itself owns — manifest, recall ledger, each identity's event log, committed or
        staged dumps, retained outputs — never a recursive scan. Entries the list misses were
        never ours; stale ledger rows for this sid are dropped."""
        sid = self.sid
        base = self.dir
        expected: dict[str, str] = {}

        def add(path: Path, category: str) -> None:
            if path.is_file() and not io.is_link(path):
                expected[path.relative_to(self._root).as_posix()] = category

        add(base / "manifest.json", "history")
        add(base / "turn-budget.json", "history")
        output = base / "output"
        if output.is_dir():
            for file in output.glob("*.txt"):
                add(file, "history")
        for identity in self._manifest["identities"]:
            instance = self._instance_dir(identity["backend"], identity["iid"])
            # Meter observed bytes without treating a refused volume name as writable.
            for volume in instance.glob("events*.jsonl"):
                if volume.name in (LEGACY_LOG, "events.0000.jsonl") or VOLUME.fullmatch(
                    volume.name
                ):
                    add(volume, "history")
            dumps = instance / "dumps"
            if dumps.is_dir():
                for file in dumps.iterdir():
                    if GENERATION.fullmatch(file.name) or file.name.endswith(".staging"):
                        add(file, "dump")
        for rel in tx.files_under(f"{sid}/"):
            if rel not in expected:
                tx.drop(rel)
        for rel, category in expected.items():
            tx.record(rel, category, _file_bytes(self._root / rel))

    def _identity_of(self, connection: str, native_id: str) -> dict | None:
        return next(
            (
                entry
                for entry in self._manifest["identities"]
                if entry["connection"] == connection and entry["native"] == native_id
            ),
            None,
        )

    def enter(
        self,
        backend: str,
        connection: str,
        native_id: str,
        *,
        id_source: Callable[[], str] | None = None,
    ) -> Instance:
        """Bind a backend instance to this session: re-entering the same ``(connection, native session id)``
        resumes its ``iid``; only a newly established native session claims a new ``iid``.

        Every call is one timeline entry, so ``GPT → Devin → GPT`` keeps the order of its three entries even
        though the third reuses the first ``iid``. A native id already bound to another session is refused."""
        if BACKEND.fullmatch(backend or "") is None:
            raise ArchiveError(f"Illegal backend name: {backend!r}")
        if (
            not isinstance(connection, str)
            or not connection
            or not isinstance(native_id, str)
            or not native_id
        ):
            raise ArchiveError(
                "An instance bind needs a connection identifier and a native session id."
            )
        with self._lock:
            found = self._identity_of(connection, native_id)
            if found is not None and found["backend"] != backend:
                raise ArchiveError(
                    f"Native session {native_id!r} is already bound to backend {found['backend']!r}."
                )
            owner = resolve_local(self._root, connection, native_id)
            if owner is not None and owner["sid"] != self.sid:
                raise ArchiveError(
                    f"Native session {native_id!r} is already bound to another session."
                )
            if found is not None:
                iid, identities, result = found["iid"], self._manifest["identities"], "resumed"
            else:
                parent = self.dir / backend
                io.reject_link(parent)
                parent.mkdir(exist_ok=True)
                iid = _new_iid(parent, id_source)
                found = {
                    "backend": backend,
                    "iid": iid,
                    "connection": connection,
                    "native": native_id,
                }
                identities = self._manifest["identities"] + [found]
                result = "new"
            entry = {
                "n": len(self._manifest["timeline"]) + 1,
                "backend": backend,
                "iid": iid,
                "connection": connection,
                "native": native_id,
                "result": result,
            }
            updated = {
                **self._manifest,
                "identities": identities,
                "timeline": self._manifest["timeline"] + [entry],
                "current": {"backend": backend, "iid": iid},
            }
            content = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
            insert = "INSERT INTO identities (sid, backend, iid, connection, native_id) VALUES (?, ?, ?, ?, ?)"
            identity = (self.sid, backend, iid, connection, native_id)
            try:
                if self._meter is None:
                    with _index(self._root).write() as db:
                        if result == "new":
                            db.execute(insert, identity)
                        io.atomic_write_text(self.dir / "manifest.json", content)
                else:
                    with self._meter.txn() as tx:
                        if result == "new":
                            tx.db.execute(insert, identity)
                        self._manifest_write_gated(tx, content)
            except BaseException:
                if result == "new":
                    try:
                        (self.dir / backend / iid).rmdir()
                    except OSError:
                        pass  # the claimed instance dir stays if not provably empty
                raise
            self._manifest = updated
            return Instance(self.sid, backend, iid, connection, native_id)

    def timeline(self) -> list[dict]:
        """Instance entries in entry order; the sequence is explicit, not inferred from names or times."""
        return [dict(entry) for entry in self._manifest["timeline"]]

    def current(self) -> Instance | None:
        current = self._manifest["current"]
        if current is None:
            return None
        identity = next(
            item for item in self._manifest["identities"] if item["iid"] == current["iid"]
        )
        return Instance(
            self.sid,
            identity["backend"],
            identity["iid"],
            identity["connection"],
            identity["native"],
        )

    # ---- events -------------------------------------------------------------

    def _require_writable(self, backend: str, iid: str) -> Path:
        failure = self._blocked.get((backend, iid))
        if failure is not None:
            raise type(failure)(str(failure))
        directory = self._instance_dir(backend, iid)
        if (directory / REPACK).exists() or (directory / LEGACY_LOG).exists():
            raise ArchiveUnavailable(f"Instance {iid} needs event-log recovery before writing.")
        return directory

    def _volume(self, backend: str, iid: str) -> _Volume:
        """Observe the writable tail under the database writer lock, including other handles' appends."""
        paths = _volumes(self._require_writable(backend, iid))
        number = _volume_number(paths[-1]) if paths else 1
        size = paths[-1].stat().st_size if paths else 0
        cached = self._volumes.get((backend, iid))
        if cached is not None and (cached.number, cached.size) == (number, size):
            return cached
        volume = _Volume(number, size, 0, None, False)
        if size or len(paths) > 1:
            path = paths[-1] if size else paths[-2]
            record = _event_record(io.last_line(path, require_newline=True), iid)
            if _is_seal(record):
                if (
                    type(record.get("last")) is not int
                    or record["last"] <= 0
                    or record.get("next") != _volume_name(_volume_number(path) + 1)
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

        A volume past ``VOLUME_SEAL`` takes the rest of its turn; the next turn, or an event that would grow
        it past ``VOLUME_HARD``, seals it and goes to the next volume. With a meter the capacity check, the
        appends, the ledger credit and the index rows share one serialized window: a refused write appends
        nothing, and a failed append is truncated back to the size the log had before."""
        self._check_instance(instance)
        event = dict(record)
        position = event.get("index")
        if isinstance(position, int) and not 0 <= position <= _SQLITE_MAX:
            raise ArchiveError("Invalid controller position.")
        with self._lock, self._guard_io(instance.backend, instance.iid):
            window = self._meter.txn() if self._meter else _index(self._root).write()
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
                    _rolls(volume.size, len(data), event["turn"], volume.turn, seq) or volume.sealed
                )
                if roll and volume.number >= VOLUME_LAST:
                    raise ArchiveError(f"Instance {instance.iid} has no event-log volume left.")
                seal = _seal_line(volume.number, volume.last) if roll and not volume.sealed else b""
                if seal and volume.size + len(seal) > VOLUME_HARD:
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
        volume: _Volume,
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
            full = directory / _volume_name(volume.number)
            _append(full, seal, volume.size)
            volume.sealed = True
            if tx is not None:
                tx.record(f"{prefix}/{full.name}", "history", volume.size + len(seal))
        if roll:
            volume = _Volume(volume.number + 1, 0, volume.last, None, False)
            self._volumes[(instance.backend, instance.iid)] = volume
        path = directory / _volume_name(volume.number)
        offset = volume.size
        _append(path, data, offset)
        volume.size, volume.last, volume.turn = offset + len(data), event["seq"], event["turn"]
        row = _Row(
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
        _index_event(db, self.sid, instance.backend, instance.iid, row)

    def events(self, instance: Instance) -> list[dict]:
        """This instance's own events in session order across its volumes; another session's log is never opened."""
        self._check_instance(instance)
        with self._lock, self._guard_io(instance.backend, instance.iid):
            directory = self._instance_dir(instance.backend, instance.iid)
            if (directory / REPACK / REPACK_DONE).exists():
                raise ArchiveUnavailable("Verified event-log volumes are still being installed.")
            return [record for _, _, _, record in _records(_volumes(directory), instance.iid)]

    def source_events(self, source: str) -> list[tuple[Any, str]]:
        """``(item index, event id)`` of every event one controller archived in this session, by item index.

        Answered by the index. An instance whose rows do not match its log's tail (written by an older build,
        a crash between an append and its row, the first open after an upgrade) is re-indexed first, reading
        its volumes a line at a time: no log is ever loaded whole for this."""
        with self._lock, _index(self._root).write() as db:
            for identity in self._manifest["identities"]:
                backend, iid = identity["backend"], identity["iid"]
                with self._guard_io(backend, iid):
                    directory = self._instance_dir(backend, iid)
                    if (
                        (backend, iid) in self._blocked
                        and not (directory / REPACK).exists()
                        and _volumes(directory) == [directory / LEGACY_LOG]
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
            if tail[0] == f"{backend}/{iid}/{_volume_name(number)}" and (
                not volume.size
                or tail[1] + (len(_seal_line(volume.number, volume.last)) if volume.sealed else 0)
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
        for row in _scan(self._instance_dir(backend, iid), self.sid, f"{backend}/{iid}"):
            _index_event(db, self.sid, backend, iid, row, keep=True)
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

    def _repack_instances(self) -> None:
        """Finish each journal in its own transaction; rollback cannot publish half an instance's rows."""
        for identity in self._manifest["identities"]:
            backend, iid = identity["backend"], identity["iid"]
            try:
                with self._guard_io(backend, iid):
                    directory = self._instance_dir(backend, iid)
                    index = _index(self._root)
                    marker = directory / REPACK / REPACK_DONE
                    while True:
                        with index.write() as db:
                            if not (_finish_repack(directory) or _repack(directory, self.sid)):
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

    def _check_instance(self, instance: Instance) -> None:
        identity = (
            self._identity_of(instance.connection, instance.native_id)
            if isinstance(instance, Instance)
            else None
        )
        if (
            identity is None
            or instance.sid != self.sid
            or (instance.backend, instance.iid) != (identity["backend"], identity["iid"])
        ):
            raise ArchiveError("The instance is not bound to this session.")

    # ---- snapshots: prepare, publish, abort ---------------------------------

    def _dumps_dir(self, instance: Instance) -> Path:
        directory = self._instance_dir(instance.backend, instance.iid) / "dumps"
        io.reject_link(directory)
        return directory

    def prepare_dump(
        self,
        instance: Instance,
        records: Iterable[Mapping[str, Any]],
        *,
        evicted: Iterable[str] = (),
    ) -> PreparedDump:
        """Stage one snapshot: fix the input boundary (``records`` as given), save it, then verify it by
        reading the staged gzip back. Nothing is published; the manifest still points at the old latest."""
        self._check_instance(instance)
        self._require_writable(instance.backend, instance.iid)
        materialized = [dict(record) for record in records]
        evicted_ids = tuple(evicted)
        if any(not isinstance(item, str) or not item for item in evicted_ids):
            raise ArchiveError("The evicted range must be event ids of this session.")
        generation = (self._manifest["latest"] or 0) + 1
        parent = self._manifest["latest"]
        header = {
            "format": DUMP_FORMAT,
            "sid": self.sid,
            "backend": instance.backend,
            "iid": instance.iid,
            "generation": generation,
            "parent": parent,
            "covers": {"evicted": list(evicted_ids)},
        }
        lines = [json.dumps(header, ensure_ascii=False).encode("utf-8")]
        lines += [json.dumps(record, ensure_ascii=False).encode("utf-8") for record in materialized]
        dumps = self._dumps_dir(instance)
        dumps.mkdir(parents=True, exist_ok=True)
        staging = dumps / f"g{generation:06d}-{os.urandom(4).hex()}.staging"
        io.check_final_path(dumps / _dump_name(generation))
        io.gzip_write(staging, lines)
        # Verify before offering it: a staged dump that cannot be read back in full is never published.
        try:
            read_back = io.gzip_read_lines(staging)
        except (OSError, EOFError) as error:
            staging.unlink(missing_ok=True)
            raise ArchiveError("The staged snapshot failed verification.") from error
        if len(read_back) != len(lines) or json.loads(read_back[0])["generation"] != generation:
            staging.unlink(missing_ok=True)
            raise ArchiveError("The staged snapshot failed verification.")
        if self._meter is not None:
            try:
                with self._meter.txn() as tx:
                    tx.check("dump", _file_bytes(staging))
                    tx.record(
                        f"{self.sid}/{instance.backend}/{instance.iid}/dumps/{staging.name}",
                        "dump",
                        _file_bytes(staging),
                    )
            except BaseException:
                staging.unlink(missing_ok=True)
                raise
        prepared = PreparedDump(
            generation,
            parent,
            instance,
            staging,
            io.sha256_file(staging),
            evicted_ids,
            len(materialized),
        )
        with self._lock:
            self._staged.add(prepared)
        return prepared

    def _claim_staged(self, prepared: object, what: str) -> PreparedDump:
        """Accept only a live handle this archive's own ``prepare_dump`` issued, refused before any
        path or delete operation: a fabricated handle, another archive's handle — even for the same
        sid — or one already published or aborted never reaches the filesystem checks that follow.
        ``publish`` re-verifies staleness inside the commit transaction, where the lock is held."""
        if not isinstance(prepared, PreparedDump):
            raise ArchiveError(f"{what} takes the object prepare_dump() returned.")
        instance = prepared.instance
        if not isinstance(instance, Instance) or instance.sid != self.sid:
            raise ArchiveError("The staged snapshot belongs to another session.")
        self._check_instance(instance)
        if prepared not in self._staged:
            raise ArchiveError(
                "The staged snapshot was not issued by this archive or has already ended."
            )
        name = prepared.staging.name if isinstance(prepared.staging, Path) else ""
        pattern = rf"g{prepared.generation:06d}-[0-9a-f]{{8}}\.staging"
        if re.fullmatch(pattern, name) is None or prepared.staging.parent != self._dumps_dir(
            instance
        ):
            raise ArchiveError("The staged snapshot path is not the one this archive issued.")
        return prepared

    def _require_committable(self, prepared: PreparedDump, final: Path) -> None:
        """Inside ``self._lock``: the handle is still live and its generation is still the next one —
        the loser of a parallel stage stops here. A refusal keeps the handle live for retry or abort;
        it is consumed only at the point of no return, right before the staged file is replaced."""
        self._require_writable(prepared.instance.backend, prepared.instance.iid)
        expected = (self._manifest["latest"] or 0) + 1
        if prepared not in self._staged:
            raise ArchiveError(
                "The staged snapshot was not issued by this archive or has already ended."
            )
        if (
            prepared.generation != expected
            or prepared.parent != self._manifest["latest"]
            or final.exists()
        ):
            raise ArchiveError(
                "The staged snapshot is stale; it cannot replace the current latest."
            )

    def publish(
        self,
        prepared: PreparedDump,
        summary: Mapping[str, Any],
        evicted: Iterable[str] | None = None,
        *,
        checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> dict:
        """Commit a staged snapshot: verify it is unchanged, move it to its final ``gNNNNNN.jsonl.gz`` name,
        then point the manifest's ``latest`` at it — inside one index transaction, so a failed publish leaves
        the previous generation latest, the old view intact and no half-committed snapshot.

        ``evicted`` is the event range actually removed from the active window (chosen once the summary
        succeeded); it defaults to the boundary declared at ``prepare_dump`` and may only narrow it, never
        widen past it or past what the staged dump holds. A record already owned by an earlier generation
        keeps that ownership: appearing again in a full view does not move it.

        ``checkpoint`` — an optional conditional-commit hook, run inside the commit window after the new
        manifest is durable but before the locator rows and the in-memory switch commit. It receives the
        generation entry. When it raises — the caller's own companion save failed — the previous manifest
        is restored, the just-landed snapshot is removed and the index transaction unwinds: a mid-commit
        failure never leaves the new file as ``latest``. The hook must not call back into this archive
        (the commit lock is held). Without it the behaviour is exactly as before."""
        self._claim_staged(prepared, "publish()")
        if not isinstance(summary, Mapping) or not summary:
            raise ArchiveError("A generation may only be published with its verified summary.")
        evicted_ids = list(prepared.evicted if evicted is None else evicted)
        if any(not isinstance(item, str) or not item for item in evicted_ids):
            raise ArchiveError("The evicted range must be event ids of this session.")
        if not set(evicted_ids) <= set(prepared.evicted):
            raise ArchiveError(
                "The evicted range cannot widen past the boundary fixed at prepare_dump."
            )
        staging = prepared.staging
        dumps = self._dumps_dir(prepared.instance)
        final = dumps / _dump_name(prepared.generation)
        if final.exists() or io.is_link(final):
            raise ArchiveError(
                f"Generation {prepared.generation} already has a committed snapshot."
            )
        if (
            not staging.is_file()
            or io.is_link(staging)
            or io.sha256_file(staging) != prepared.sha256
        ):
            raise ArchiveError("The staged snapshot changed or is missing; publish refuses it.")
        lines = io.gzip_read_lines(staging)
        header = json.loads(lines[0]) if lines else {}
        expected = {
            "format": DUMP_FORMAT,
            "sid": self.sid,
            "backend": prepared.instance.backend,
            "iid": prepared.instance.iid,
            "generation": prepared.generation,
            "parent": prepared.parent,
        }
        if any(header.get(key) != value for key, value in expected.items()):
            raise ArchiveError("The staged snapshot's header does not match its handle.")
        positions: dict[str, int] = {}
        for number, line in enumerate(lines[1:], start=2):
            record = json.loads(line)
            if isinstance(record.get("id"), str):
                positions.setdefault(record["id"], number)
        missing = [record_id for record_id in evicted_ids if record_id not in positions]
        if missing:
            raise ArchiveError(f"The staged snapshot does not hold evicted record(s) {missing!r}.")
        relative = f"{prepared.instance.backend}/{prepared.instance.iid}/dumps/{final.name}"
        entry = {
            "gen": prepared.generation,
            "parent": prepared.parent,
            "backend": prepared.instance.backend,
            "iid": prepared.instance.iid,
            "file": final.name,
            "sha256": prepared.sha256,
            "evicted": evicted_ids,
            "summary": dict(summary),
            "at": self._clock(),
        }
        if self._meter is None:
            with self._lock, _index(self._root).write() as db:
                self._require_committable(prepared, final)
                self._staged.discard(prepared)
                os.replace(staging, final)
                try:
                    updated = {
                        **self._manifest,
                        "generations": self._manifest["generations"] + [entry],
                        "latest": prepared.generation,
                    }
                    io.atomic_write_text(
                        self.dir / "manifest.json",
                        json.dumps(updated, ensure_ascii=False, indent=2) + "\n",
                    )
                except BaseException:
                    final.unlink(missing_ok=True)
                    raise
                self._commit_checkpoint(checkpoint, entry, final)
                self._manifest = updated
                for record_id in evicted_ids:
                    db.execute(
                        "INSERT INTO locations (sid, record_id, generation, backend, iid, file, pos)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)"
                        " ON CONFLICT (sid, record_id) DO UPDATE SET"
                        " generation = excluded.generation, file = excluded.file, pos = excluded.pos"
                        " WHERE locations.generation IS NULL",
                        (
                            self.sid,
                            record_id,
                            prepared.generation,
                            prepared.instance.backend,
                            prepared.instance.iid,
                            relative,
                            positions[record_id],
                        ),
                    )
        else:
            inst = prepared.instance
            staging_rel = f"{self.sid}/{inst.backend}/{inst.iid}/dumps/{staging.name}"
            final_rel = f"{self.sid}/{inst.backend}/{inst.iid}/dumps/{final.name}"
            with self._lock, self._meter.txn() as tx:
                self._require_committable(prepared, final)
                updated = {
                    **self._manifest,
                    "generations": self._manifest["generations"] + [entry],
                    "latest": prepared.generation,
                }
                content = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
                manifest_path = self.dir / "manifest.json"
                delta = len(content.encode("utf-8")) - _file_bytes(manifest_path)
                if delta > 0:
                    tx.check("history", delta)
                self._staged.discard(prepared)
                os.replace(staging, final)
                try:
                    io.atomic_write_text(manifest_path, content)
                except BaseException:
                    final.unlink(missing_ok=True)
                    tx.drop(staging_rel)
                    tx.flush()
                    raise
                tx.move(staging_rel, final_rel)
                tx.record(f"{self.sid}/manifest.json", "history", _file_bytes(manifest_path))
                self._commit_checkpoint(
                    checkpoint,
                    entry,
                    final,
                    restore=lambda: self._restore_committed(tx, manifest_path, final_rel),
                )
                self._manifest = updated
                for record_id in evicted_ids:
                    tx.db.execute(
                        "INSERT INTO locations (sid, record_id, generation, backend, iid, file, pos)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)"
                        " ON CONFLICT (sid, record_id) DO UPDATE SET"
                        " generation = excluded.generation, file = excluded.file, pos = excluded.pos"
                        " WHERE locations.generation IS NULL",
                        (
                            self.sid,
                            record_id,
                            prepared.generation,
                            prepared.instance.backend,
                            prepared.instance.iid,
                            relative,
                            positions[record_id],
                        ),
                    )
        return dict(entry)

    def _commit_checkpoint(
        self,
        checkpoint: Callable[[Mapping[str, Any]], None] | None,
        entry: Mapping[str, Any],
        final: Path,
        restore: Callable[[], None] | None = None,
    ) -> None:
        """Run the caller's conditional-commit hook inside the commit window. On a hook failure the
        previous manifest is written back and the just-landed snapshot removed, so a file committed
        mid-fault is never left as ``latest``; ``self._manifest`` and the index rows are untouched
        because the caller has not switched yet. ``restore`` carries the metered path's extra
        bookkeeping. If the old manifest itself cannot be restored, that is said plainly."""
        if checkpoint is None:
            return
        try:
            checkpoint(dict(entry))
        except BaseException as error:
            manifest_path = self.dir / "manifest.json"
            old_content = json.dumps(self._manifest, ensure_ascii=False, indent=2) + "\n"
            try:
                io.atomic_write_text(manifest_path, old_content)
            except OSError:
                final.unlink(missing_ok=True)
                if restore is not None:
                    restore()
                raise ArchiveError(
                    "The commit's checkpoint failed and the previous manifest could not be restored."
                ) from error
            final.unlink(missing_ok=True)
            if restore is not None:
                restore()
            raise

    def _restore_committed(
        self, tx: storage_meter.MeterTxn, manifest_path: Path, final_rel: str
    ) -> None:
        """Meter bookkeeping for a checkpoint rollback, flushed before the transaction unwinds."""
        tx.drop(final_rel)
        tx.record(f"{self.sid}/manifest.json", "history", _file_bytes(manifest_path))
        tx.flush()

    def abort(self, prepared: PreparedDump) -> None:
        """Drop a staged snapshot: the previous latest generation stays the only valid view.
        Only a live handle this archive itself issued may delete its own staging file — an
        already-ended or foreign handle is refused before anything is removed."""
        self._claim_staged(prepared, "abort()")
        with self._lock:
            if prepared not in self._staged:
                raise ArchiveError(
                    "The staged snapshot was not issued by this archive or has already ended."
                )
            self._staged.discard(prepared)
        if self._meter is None:
            prepared.staging.unlink(missing_ok=True)
            return
        inst = prepared.instance
        rel = f"{self.sid}/{inst.backend}/{inst.iid}/dumps/{prepared.staging.name}"
        with self._meter.txn() as tx:
            prepared.staging.unlink(missing_ok=True)
            tx.drop(rel)

    # ---- committed-generation reads ----------------------------------------

    def read_generation(self, generation: int) -> dict:
        """This session's committed snapshot of one generation; see the module-level ``read_generation``."""
        return read_generation(self._root, self.sid, generation)

    def latest(self) -> tuple[int | None, int | None]:
        """``(latest committed generation, its parent)`` for this session."""
        return latest_generation(self._root, self.sid)

    def locate(self, record_id: str) -> dict | None:
        """Where one of this session's records lives, from the index."""
        return locate_record(self._root, self.sid, record_id)

    # ---- the user-turn recall ledger ----------------------------------------

    def budget(self) -> dict | None:
        """The live user turn's recall ledger (``turn-budget.json``), or None before the first delivery.
        It belongs to the logical session: switching backend, retrying and restarting never clears it."""
        path = self.dir / "turn-budget.json"
        if not path.is_file():
            return None
        data = io.read_json(path)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("turn"), str)
            or not isinstance(data.get("ranges"), list)
            or not isinstance(data.get("tokens"), int)
        ):
            raise ArchiveError(f"Session {self.sid} has a malformed turn-budget ledger.")
        return data

    def save_budget(self, ledger: Mapping[str, Any]) -> None:
        """Persist the recall ledger atomically; ``{"turn": str, "ranges": [...], "tokens": int}``."""
        data = dict(ledger)
        if (
            not isinstance(data.get("turn"), str)
            or not data["turn"]
            or not isinstance(data.get("ranges"), list)
            or not isinstance(data.get("tokens"), int)
            or data["tokens"] < 0
        ):
            raise ArchiveError(
                "The recall ledger needs a turn id, delivered ranges and a token total."
            )
        content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if self._meter is None:
            io.atomic_write_text(self.dir / "turn-budget.json", content)
            return
        path = self.dir / "turn-budget.json"
        with self._meter.txn() as tx:
            delta = len(content.encode("utf-8")) - _file_bytes(path)
            if delta > 0:
                tx.check("history", delta)
            io.atomic_write_text(path, content)
            tx.record(f"{self.sid}/turn-budget.json", "history", _file_bytes(path))


class _MeteredOutputs:
    """The session's output store behind the same gate: ``put`` passes the capacity check first and
    credits the bytes actually written; ``delete`` frees what the ledger held. Reads, expansion and
    listing delegate unchanged."""

    def __init__(
        self, store: OutputStore, archive: SessionArchive, meter: storage_meter.ArchiveMeter
    ) -> None:
        self._store, self._archive, self._meter = store, archive, meter

    @property
    def root(self) -> Path:
        return self._store.root

    def put(self, text: str) -> str:
        data = text.encode("utf-8")
        prefix = f"{self._archive.sid}/output"
        with self._meter.txn() as tx:
            tx.check("history", len(data))
            reference = self._store.put(text)
            tx.record(
                f"{prefix}/{reference}.txt",
                "history",
                _file_bytes(self._store.root / (reference + ".txt")),
            )
        return reference

    def delete(self) -> None:
        prefix = f"{self._archive.sid}/output/"
        with self._meter.txn() as tx:
            self._store.delete()
            for rel in tx.files_under(prefix):
                tx.drop(rel)

    def __getattr__(self, name: str):
        return getattr(self._store, name)
