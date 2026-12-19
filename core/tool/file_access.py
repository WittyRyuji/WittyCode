# --------------------------------------------------------------------------
# Info      :   Resolve local targets, protect reserved roots and reject links during traversal.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Resolve local targets, protect reserved roots and reject links during traversal."""

from __future__ import annotations

import difflib
import os
import sys
from pathlib import Path

from core.tool.paths import is_remote_path, unquoted
from core.tool.registry import (
    ToolContext,
    ToolError,
)

IS_WINDOWS = sys.platform == "win32"


FILE_ATTRIBUTE_REPARSE_POINT = 0x400


REMOTE_REFUSED = (
    "Access denied: {path} starts with two separators, so it is a network or a device path. The tools only work on "
    "local paths: reading a remote path would make Windows connect to that machine and authenticate as this account. "
    "Use a local path."
)


def _fold(text: str) -> str:
    return os.path.normcase(text)


def is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _resolve_quietly(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, ValueError, RuntimeError):
        return Path(os.path.abspath(path))


def resolve_path(ctx: ToolContext, raw: str) -> tuple[Path, bool]:
    """The absolute, symlink-free path for ``raw`` and whether it lies inside the project."""
    text = unquoted(raw)
    if not text:
        raise ToolError("tool.arguments", "The path is empty.")
    if is_remote_path(text):
        raise ToolError("tool.denied", REMOTE_REFUSED.format(path=text))
    path = Path(text)
    if not path.is_absolute():
        path = ctx.project / path
    try:
        resolved = path.resolve()
    except (OSError, ValueError, RuntimeError) as error:
        raise ToolError("tool.arguments", f"Invalid path {raw!r}: {error}") from None
    return resolved, is_within(resolved, _resolve_quietly(ctx.project))


def protected_roots(ctx: ToolContext) -> list[Path]:
    return [_resolve_quietly(Path(item)) for item in ctx.protected]


def is_protected(ctx: ToolContext, resolved: Path) -> bool:
    return any(is_within(resolved, root) for root in protected_roots(ctx))


def _target(ctx: ToolContext, raw: str) -> Path:
    resolved, _ = resolve_path(ctx, raw)
    if ctx.protected and is_protected(ctx, resolved):
        raise ToolError(
            "tool.denied",
            f"Access denied: {resolved} is a protected location (application settings or credentials). Tools cannot read or change it.",
        )
    return resolved


def _folder(ctx: ToolContext, raw: str | None) -> Path:
    path = ctx.project.resolve() if raw is None else _target(ctx, raw)
    if not path.exists():
        raise ToolError("tool.not_found", _not_found("Folder", path))
    if not path.is_dir():
        raise ToolError("tool.arguments", f"{path} is a file, not a folder.")
    return path


def _similar(path: Path) -> list[str]:
    try:
        names = os.listdir(path.parent)
    except OSError:
        return []
    by_folded = {name.lower(): name for name in names}
    close = difflib.get_close_matches(path.name.lower(), list(by_folded), n=3, cutoff=0.6)
    return [by_folded[name] for name in close]


def _not_found(what: str, path: Path) -> str:
    if not path.parent.exists():
        return f"{what} not found: {path}. The folder {path.parent} does not exist either."
    similar = _similar(path)
    hint = f" Did you mean: {', '.join(similar)}?" if similar else ""
    return f"{what} not found: {path}.{hint}"


def _io_error(action: str, path: Path, error: OSError) -> ToolError:
    return ToolError("tool.io", f"Cannot {action} {path}: {error.strerror or error}")


def _human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB"):
        value /= 1024
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
    return f"{size} B"


def _is_link_dir(entry: os.DirEntry[str]) -> bool:
    """A symlink or (on Windows) any reparse point such as a junction: a directory a walk must not enter."""
    try:
        if entry.is_symlink():
            return True
        if IS_WINDOWS:
            attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
            return bool(attributes & FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True
    return False
