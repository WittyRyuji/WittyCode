# --------------------------------------------------------------------------
# Info      :   Own the controlled SQLite index and immutable expert Markdown files.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Validate fixed paths and hashes before I/O; only a completed transaction changes a visible version.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MAX_MARKDOWN_BYTES = 64 * 1024
SCHEMA_VERSION = "1"
_CONTENT_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_TIMEOUT = 10.0
_SCHEMA = """
CREATE TABLE IF NOT EXISTS experts (
    id TEXT PRIMARY KEY,
    id_key TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    work_type TEXT NOT NULL,
    tags TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    version INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    md_path TEXT NOT NULL,
    body_tokens INTEGER NOT NULL,
    role TEXT NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    deleted INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS experts_id_key ON experts(id_key);
CREATE UNIQUE INDEX IF NOT EXISTS experts_active_name ON experts(name_key) WHERE deleted = 0;
CREATE INDEX IF NOT EXISTS experts_active_work_type ON experts(work_type) WHERE deleted = 0;
CREATE TABLE IF NOT EXISTS expert_tags (
    id TEXT NOT NULL,
    tag TEXT NOT NULL,
    tag_key TEXT NOT NULL,
    PRIMARY KEY (id, tag_key)
);
CREATE INDEX IF NOT EXISTS expert_tags_key ON expert_tags(tag_key, id);
CREATE TABLE IF NOT EXISTS versions (
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    name TEXT NOT NULL,
    work_type TEXT NOT NULL,
    tags TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    md_path TEXT NOT NULL,
    body_tokens INTEGER NOT NULL,
    role TEXT NOT NULL,
    created REAL NOT NULL,
    deleted INTEGER NOT NULL,
    PRIMARY KEY (id, version)
);
CREATE INDEX IF NOT EXISTS versions_content_hash ON versions(content_hash);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class ExpertCatalogError(Exception):
    """The catalog cannot complete the requested operation."""


class ExpertStorageError(ExpertCatalogError):
    """Controlled storage is corrupt, unsafe or externally tampered with."""


def body_hash(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _body_file(content_hash: str) -> str:
    return "e-" + content_hash.removeprefix("sha256:") + ".md"


def body_relpath(content_hash: str) -> str:
    return "bodies/" + _body_file(content_hash)


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _reject_link(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if _is_link(info):
        raise ExpertStorageError("Expert catalog storage links are not allowed.")


class CatalogStorage:
    def __init__(self, root: Path) -> None:
        raw = Path(root).expanduser()
        try:
            _reject_link(raw)  # lstat also catches a broken symlink; exists() alone would miss it.
            if raw.exists() and not raw.is_dir():
                raise ExpertStorageError("Expert catalog root must be a directory.")
        except OSError as error:
            raise ExpertStorageError("Cannot inspect the expert catalog root.") from error
        self._root = raw.resolve()
        self._database = self._root / "experts.sqlite"
        self._bodies = self._root / "bodies"
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            _reject_link(self._root)
            _reject_link(self._bodies)
            if self._bodies.exists() and not self._bodies.is_dir():
                raise ExpertStorageError("Expert catalog bodies must be a directory.")
            self._bodies.mkdir(exist_ok=True)
        except OSError as error:
            raise ExpertStorageError("Cannot create the expert catalog folder.") from error
        self._initialize()

    def _initialize(self) -> None:
        deadline = time.monotonic() + _TIMEOUT
        last_lock = None
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                with self.connect(timeout=min(0.1, remaining)) as db:
                    if (
                        db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
                        or db.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
                    ):
                        db.executescript(
                            "BEGIN IMMEDIATE;\n"
                            + _SCHEMA
                            + f"""
INSERT OR IGNORE INTO meta VALUES ('schema', '{SCHEMA_VERSION}');
INSERT OR IGNORE INTO meta VALUES ('revision', '0');
COMMIT;
"""
                        )
                        if (
                            db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()[0]
                            != SCHEMA_VERSION
                        ):
                            raise ExpertStorageError("Unsupported expert catalog schema version.")
                        return
            except sqlite3.OperationalError as error:
                if (error.sqlite_errorcode & 0xFF) not in (
                    sqlite3.SQLITE_BUSY,
                    sqlite3.SQLITE_LOCKED,
                ):
                    raise
                last_lock = error
            delay = min(0.02, deadline - time.monotonic())
            if delay > 0:
                time.sleep(delay)
        raise ExpertStorageError("Could not initialize the expert catalog index.") from last_lock

    @contextmanager
    def connect(self, *, timeout: float = _TIMEOUT) -> Iterator[sqlite3.Connection]:
        _reject_link(self._root)
        for path in (
            self._database,
            self._database.with_name(self._database.name + "-wal"),
            self._database.with_name(self._database.name + "-shm"),
        ):
            _reject_link(path)
        db = sqlite3.connect(self._database, timeout=timeout, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db
        finally:
            db.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as db, db:
            # BEGIN IMMEDIATE is the cross-process writer lock; readers can still use the WAL snapshot.
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _body_path(self, content_hash: str, md_path: str) -> Path:
        if not _CONTENT_HASH.fullmatch(content_hash) or md_path != body_relpath(content_hash):
            raise ExpertStorageError("The controlled expert body path is invalid.")
        path = self._bodies / _body_file(content_hash)
        for part in (self._root, self._bodies, path):
            _reject_link(part)
        try:
            path.resolve(strict=False).relative_to(self._root)
        except (OSError, ValueError) as error:
            raise ExpertStorageError("The controlled expert body escapes the catalog.") from error
        return path

    def read_body(self, content_hash: str, md_path: str) -> tuple[str, bytes]:
        path = self._body_path(content_hash, md_path)
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ExpertStorageError("The controlled expert body is missing.")
            with path.open("rb") as stream:
                data = stream.read(MAX_MARKDOWN_BYTES + 1)
        except FileNotFoundError as error:
            raise ExpertStorageError("The controlled expert body is missing.") from error
        except OSError as error:
            raise ExpertStorageError("Cannot read the controlled expert body.") from error
        if len(data) > MAX_MARKDOWN_BYTES:
            raise ExpertStorageError("The controlled expert body is too large.")
        if body_hash(data) != content_hash:
            raise ExpertStorageError("The controlled expert body failed its integrity check.")
        try:
            return data.decode("utf-8"), data
        except UnicodeError as error:
            raise ExpertStorageError("The controlled expert body must be UTF-8.") from error

    def publish(self, content_hash: str, md_path: str, data: bytes) -> None:
        if len(data) > MAX_MARKDOWN_BYTES or body_hash(data) != content_hash:
            raise ExpertStorageError("Cannot publish bytes under a different expert body identity.")
        path = self._body_path(content_hash, md_path)
        if path.exists():
            _, previous = self.read_body(content_hash, md_path)
            if previous == data:
                return
            raise ExpertStorageError("An immutable expert body already has different content.")
        fd, temporary = tempfile.mkstemp(dir=self._bodies, prefix=".e-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
