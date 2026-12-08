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

LIMIT = 2_000_000


class ConnectionError(ValueError):
    pass


def local_path(path: str | Path) -> Path:
    raw = str(path)
    if raw.startswith(("\\\\", "//")) or "\x00" in raw:
        raise ConnectionError("连接配置只能从本地文件导入。")
    path = Path(os.path.abspath(os.path.expanduser(raw)))
    for part in reversed((path, *path.parents)):
        try:
            if linked(part):
                raise ConnectionError("连接来源含目录链接，请先提供无链接的本地副本。")
        except FileNotFoundError:
            continue
        except OSError as error:
            raise ConnectionError("连接来源路径不可访问，请检查文件夹和权限。") from error
    return path


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def read_config(path: Path) -> dict:
    try:
        if path.stat().st_size > LIMIT:
            raise ConnectionError("连接配置文件过大。")
        content = path.read_text(encoding="utf-8-sig")
        data = tomllib.loads(content) if path.suffix == ".toml" else json.loads(content)
        return dict(data) if isinstance(data, Mapping) else {}
    except (OSError, ValueError) as error:
        if isinstance(error, ConnectionError):
            raise
        raise ConnectionError("无法读取连接配置，请检查 JSON／TOML 格式和文件权限。") from error


def digest(data: Any) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def source_hash(path: Path) -> str:
    path = local_path(path)
    if not path.exists():
        raise ConnectionError("连接来源已经不存在，请重新选择。")
    if path.is_file():
        if path.stat().st_size > LIMIT:
            raise ConnectionError("连接配置文件过大。")
        return hashlib.sha256(path.read_bytes()).hexdigest()
    digest = hashlib.sha256()
    count, size = 0, 0
    for current, folders, names in os.walk(path, followlinks=False):
        if any(linked(Path(current) / name) for name in folders):
            raise ConnectionError("插件中存在目录符号链接，请先提供不包含链接的本地副本。")
        folders[:] = sorted(
            name for name in folders if name not in {"node_modules", ".git", "__pycache__"}
        )
        for name in sorted(names):
            file = Path(current) / name
            if linked(file):
                raise ConnectionError("插件中存在符号链接，请先提供不包含链接的本地副本。")
            count += 1
            size += file.stat().st_size
            if count > 1000 or size > 12_000_000:
                raise ConnectionError("插件超过本地导入上限（1000 个文件／12 MB）。")
            digest.update(file.relative_to(path).as_posix().encode("utf-8"))
            digest.update(file.read_bytes())
    return digest.hexdigest()


def codex_home(home: Path) -> Path:
    """CODEX_HOME replaces the default; an explicitly isolated test home never reads the real profile."""
    if home == Path.home() and os.environ.get("CODEX_HOME"):
        return Path(os.path.abspath(os.path.expanduser(os.environ["CODEX_HOME"])))
    return home / ".codex"
