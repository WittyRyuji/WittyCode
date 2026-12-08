# --------------------------------------------------------------------------
# Info      :   Validate archive manifests and read committed generations for an authorized session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Shared by the reader, writer and quota reclaim pass; no writer or account is constructed here.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.session import archive_io as io

SID_LEN = 16
IID_LEN = 8
SID = re.compile(rf"^[A-Za-z0-9]{{{SID_LEN}}}\Z")
IID = re.compile(rf"^[A-Za-z0-9]{{{IID_LEN}}}\Z")
BACKEND = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")
GENERATION = re.compile(r"^g(\d{6,})\.jsonl\.gz\Z")
MANIFEST_FORMAT = "wittycode-session-manifest/1"
DUMP_FORMAT = "wittycode-session-dump/1"


class ArchiveError(RuntimeError):
    """The archive refused an operation, or stored data failed validation."""


class ArchiveCorruption(ArchiveError):
    """Stored evidence is malformed or ambiguous; do not append over it."""


class ArchiveUnavailable(ArchiveError, OSError):
    """I/O interrupted the operation. Reopen to reconcile before writing again."""


class GapError(ArchiveError):
    """A committed generation's file is missing or damaged: report the gap, never fabricate history."""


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


def generation_path(root: Path, sid: str, entry: Mapping) -> Path:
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
    path = generation_path(root, sid, entry)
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
