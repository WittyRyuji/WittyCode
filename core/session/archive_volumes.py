# --------------------------------------------------------------------------
# Info      :   Encode, verify and recover the numbered event volumes of one archive instance.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Keep disk layout and transactional semantics independent of the desktop host.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from core.session import archive_io as io
from core.session.archive_manifest import ArchiveCorruption, ArchiveError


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


def append_bytes(path: Path, data: bytes, old_size: int) -> None:
    """Append at the verified end; never treat a stat failure as an empty file."""
    try:
        io.append_bytes(path, data)
    except OSError:
        _rollback_append(path, old_size, data)
        raise


@dataclass(slots=True)
class Tail:
    """The writable end of one instance's event log: its newest volume and the last event appended."""

    number: int
    size: int
    last: int
    turn: Any
    sealed: bool


@dataclass(frozen=True, slots=True)
class EventRow:
    """One live event's index entry: where its line lies and which controller item it records, never its body."""

    file: str
    offset: int
    length: int
    record_id: str
    seq: int
    source: Any
    index: Any


def filename(number: int) -> str:
    if not 1 <= number <= 0xFFFF:
        raise ArchiveError("Invalid event-log volume number.")
    return f"events.{number:04x}.jsonl"


def number_of(path: Path) -> int:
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


def files(directory: Path) -> list[Path]:
    """An instance's event-log volumes in order from ``events.0001.jsonl``; a log from before volumes keeps its
    unnumbered ``events.jsonl`` as volume 0 until it is migrated. A missing volume is an error."""
    found = {number_of(path): path for path in _log_files(directory)}
    first = 0 if 0 in found else 1
    if sorted(found) != list(range(first, first + len(found))):
        raise ArchiveCorruption(f"Instance {directory.name} is missing an event-log volume.")
    return [found[number] for number in sorted(found)]


def is_seal(record: Mapping) -> bool:
    return record.get("sealed") is True and "seq" not in record


def seal_line(number: int, last: int) -> bytes:
    """The tag closing a full volume. It carries no ``seq``, so a build that predates volumes refuses to append."""
    tag = {"sealed": True, "last": last, "next": filename(number + 1)}
    return json.dumps(tag).encode("utf-8") + b"\n"


SQLITE_MAX = 2**63 - 1
_MAX_SEAL_BYTES = len(seal_line(1, SQLITE_MAX))


def needs_roll(size: int, incoming: int, turn: Any, last_turn: Any, seq: int) -> bool:
    """Reserve the actual closing line, including its newline and the decimal width of last."""
    reserve = len(seal_line(1, seq))  # every successor name has the same width
    if incoming + reserve > VOLUME_HARD:
        raise ArchiveError("One event and its seal exceed the event-log volume limit.")
    return size > 0 and (
        size + incoming + reserve > VOLUME_HARD or size >= VOLUME_SEAL and turn != last_turn
    )


def decode_event(line: bytes, iid: str) -> dict:
    try:
        record = json.loads(line)
    except (ValueError, RecursionError) as error:
        raise ArchiveCorruption("Malformed JSON in the event log.") from error
    if not isinstance(record, dict):
        raise ArchiveCorruption("Expected an event-log record.")
    if not is_seal(record):
        seq = record.get("seq")
        if (
            type(seq) is not int
            or not 1 <= seq <= SQLITE_MAX
            or record.get("id") != f"e-{iid}-{seq:06d}"
        ):
            raise ArchiveCorruption("Malformed event identity in the event log.")
        index = record.get("index")
        if isinstance(index, int) and not 0 <= index <= SQLITE_MAX:
            raise ArchiveCorruption("Invalid controller position in the event log.")
    return record


def records(paths: Iterable[Path], iid: str) -> Iterator[tuple[Path, int, bytes, dict]]:
    """Validate the sequence, including the seal joining each pair of volumes."""
    seq, sealed = 0, True
    for path in paths:
        if not sealed:
            raise ArchiveCorruption("The preceding event-log volume is not sealed.")
        sealed = False
        for offset, line in io.iter_lines(path, require_newline=True):
            record = decode_event(line, iid)
            if sealed:
                raise ArchiveCorruption("Unexpected data after an event-log seal.")
            if is_seal(record):
                if (
                    type(record.get("last")) is not int
                    or record["last"] != seq
                    or record.get("next") != filename(number_of(path) + 1)
                ):
                    raise ArchiveCorruption("Invalid event-log seal.")
                sealed = True
                continue
            if record["seq"] != seq + 1:
                raise ArchiveCorruption("The session archive has a gap in its event log.")
            seq = record["seq"]
            yield path, offset, line, record


def scan(directory: Path, sid: str, prefix: str) -> Iterator[EventRow]:
    """An instance's index rows in event order, read from its volumes a line at a time."""
    for path, offset, line, record in records(files(directory), directory.name):
        yield EventRow(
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
            record = decode_event(io.last_line(path, require_newline=True), path.parent.name)
            if not is_seal(record) and size + len(seal_line(1, record["seq"])) > VOLUME_HARD:
                return True
    return False


def _sync_close(stream) -> None:
    if not stream.closed:
        try:
            stream.flush()
            os.fsync(stream.fileno())
        finally:
            stream.close()


def finish_repack(directory: Path) -> bool:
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
    if any(not 1 <= number_of(path) <= last for path in staging.iterdir() if path != marker):
        raise ArchiveCorruption("Unexpected files in the verified volume set.")
    candidates = []
    for number in range(1, last + 1):
        name = filename(number)
        staged, live = io.descend(staging, name), io.descend(directory, name)
        candidate = staged if staged.exists() else live
        if not candidate.is_file() or (
            isinstance(proof, list) and io.sha256_file(candidate) != proof[number - 1]
        ):
            raise ArchiveCorruption("A verified event-log volume is missing or changed.")
        candidates.append(candidate)
    if isinstance(proof, int):
        for _ in records(candidates, directory.name):
            pass
    for candidate in candidates:
        if candidate.parent == staging:
            os.replace(candidate, directory / candidate.name)
    for path in _log_files(directory):
        if not 1 <= number_of(path) <= last:
            path.unlink()
    # The index transaction has not committed yet. Its caller retires the marker.
    return True


def stage_repack(directory: Path, sid: str) -> bool:
    """Re-pack an outdated log (``events.jsonl`` from before volumes, or a volume past ``VOLUME_HARD``) into
    volumes numbered from ``events.0001.jsonl`` by the append rule.

    Every event line is copied byte for byte into ``REPACK``; the copy is re-read and its digest compared
    before it is marked verified and swapped in, so the original stays until a complete, checked copy exists."""
    paths = files(directory)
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
    return finish_repack(directory)


def _stage_volumes(paths: list[Path], staging: Path, iid: str) -> None:
    original, number, size, seq, turn = hashlib.sha256(), 1, 0, 0, None
    stream = (staging / filename(number)).open("wb")
    try:
        for _path, _offset, line, record in records(paths, iid):
            data = line + b"\n"
            if needs_roll(size, len(data), record.get("turn"), turn, record["seq"]):
                if number >= VOLUME_LAST:
                    raise ArchiveError(f"Instance {iid} has no event-log volume left.")
                stream.write(seal_line(number, seq))
                _sync_close(stream)
                number, size = number + 1, 0
                stream = (staging / filename(number)).open("wb")
            stream.write(data)
            original.update(data)
            size, seq, turn = size + len(data), record["seq"], record.get("turn")
    finally:
        _sync_close(stream)
    copy = hashlib.sha256()
    staged = files(staging)
    for _path, _offset, line, _record in records(staged, iid):
        copy.update(line + b"\n")
    if copy.digest() != original.digest():
        raise ArchiveCorruption(f"Instance {iid} could not be re-packed faithfully.")
    io.atomic_write_text(
        staging / REPACK_DONE, json.dumps([io.sha256_file(path) for path in staged])
    )
