# --------------------------------------------------------------------------
# Info      :   Read and fingerprint bounded local extension sources.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Reject links and remote paths before reading; never launch or enable a command.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import hashlib
import json
import os
import stat
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from core.error.base import WittyError

LIMIT = 2_000_000


class ConnectionError(WittyError, ValueError):
    pass


def local_path(path: str | Path) -> Path:
    raw = str(path)
    if raw.startswith(("\\\\", "//")) or "\x00" in raw:
        raise ConnectionError("connection.source.local")
    path = Path(os.path.abspath(os.path.expanduser(raw)))
    for part in reversed((path, *path.parents)):
        try:
            if linked(part):
                raise ConnectionError("connection.source.link")
        except FileNotFoundError:
            continue
        except OSError as error:
            raise ConnectionError("connection.source.access") from error
    return path


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def read_config(path: Path) -> dict:
    try:
        if path.stat().st_size > LIMIT:
            raise ConnectionError("connection.source.size")
        content = path.read_text(encoding="utf-8-sig")
        data = tomllib.loads(content) if path.suffix == ".toml" else json.loads(content)
        return dict(data) if isinstance(data, Mapping) else {}
    except (OSError, ValueError) as error:
        if isinstance(error, ConnectionError):
            raise
        raise ConnectionError("connection.source.read") from error


def digest(data: Any) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def source_hash(path: Path) -> str:
    path = local_path(path)
    if not path.exists():
        raise ConnectionError("connection.source.missing")
    if path.is_file():
        if path.stat().st_size > LIMIT:
            raise ConnectionError("connection.source.size")
        return hashlib.sha256(path.read_bytes()).hexdigest()
    digest = hashlib.sha256()
    count, size = 0, 0
    for current, folders, names in os.walk(path, followlinks=False):
        if any(linked(Path(current) / name) for name in folders):
            raise ConnectionError("connection.source.directory_link")
        folders[:] = sorted(
            name for name in folders if name not in {"node_modules", ".git", "__pycache__"}
        )
        for name in sorted(names):
            file = Path(current) / name
            if linked(file):
                raise ConnectionError("connection.source.file_link")
            count += 1
            size += file.stat().st_size
            if count > 1000 or size > 12_000_000:
                raise ConnectionError("connection.source.limit")
            digest.update(file.relative_to(path).as_posix().encode("utf-8"))
            digest.update(file.read_bytes())
    return digest.hexdigest()


def codex_home(home: Path) -> Path:
    """CODEX_HOME replaces the default; an explicitly isolated test home never reads the real profile."""
    if home == Path.home() and os.environ.get("CODEX_HOME"):
        return Path(os.path.abspath(os.path.expanduser(os.environ["CODEX_HOME"])))
    return home / ".codex"
