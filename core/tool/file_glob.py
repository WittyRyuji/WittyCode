# --------------------------------------------------------------------------
# Info      :   Enumerate matching local paths in modification order.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Enumerate matching local paths in modification order."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

from core.tool.file_access import (
    FILE_ATTRIBUTE_REPARSE_POINT,
    _fold,
    _folder,
    _is_link_dir,
    _resolve_quietly,
    is_protected,
    protected_roots,
)
from core.tool.file_inventory import SKIP_DIRS, _git_inventory, _named_dirs
from core.tool.file_patterns import (
    _glob_matcher,
    _normalise_pattern,
    _segment_matcher,
    expand_braces,
    has_magic,
)
from core.tool.registry import (
    ToolContext,
    ToolResult,
)

MAX_GLOB_RESULTS = 200
MAX_GLOB_COLLECT = 20_000


class _Globber:
    def __init__(self, ctx: ToolContext, allow: frozenset[str]) -> None:
        self.ctx = ctx
        self.allow = allow
        self.found: dict[str, tuple[bool, float]] = {}
        self.full = False
        self._blocked = [_fold(str(root)) for root in protected_roots(ctx)]

    def _skipped(self, name: str) -> bool:
        lowered = name.lower()
        return lowered in SKIP_DIRS and lowered not in self.allow

    def _under_protected(self, path: str) -> bool:
        if not self._blocked:
            return False
        folded = _fold(os.path.abspath(path))
        return any(folded == root or folded.startswith(root + os.sep) for root in self._blocked)

    def _emit(self, path: str, rel: str, is_dir: bool | None = None) -> None:
        if self._under_protected(path):
            return
        try:
            info = os.lstat(path)  # listing a link does not grant permission to stat its target
        except OSError:
            return
        if is_dir is None:
            is_dir = stat.S_ISDIR(info.st_mode)
        if len(self.found) >= MAX_GLOB_COLLECT:
            self.full = True
            return
        self.found.setdefault(rel, (is_dir, info.st_mtime))

    def _subdirs(self, directory: str) -> list[tuple[str, str]]:
        found = []
        try:
            with os.scandir(directory) as scan:
                for entry in scan:
                    if (
                        entry.is_dir(follow_symlinks=False)
                        and not _is_link_dir(entry)
                        and not self._skipped(entry.name)
                    ):
                        if not self._under_protected(entry.path):
                            found.append((entry.name, entry.path))
        except OSError:
            return []
        return sorted(found)

    def walk(self, directory: str, rel: str, segments: list[str], index: int) -> None:
        if self.full or self.ctx.abort.is_set():
            return
        segment, last = segments[index], index == len(segments) - 1
        if segment == "**":
            if last:
                if rel:
                    self._emit(directory, rel.rstrip("/"), True)
            else:
                self.walk(directory, rel, segments, index + 1)
            for name, sub in self._subdirs(directory):
                self.walk(sub, f"{rel}{name}/", segments, index)
            return
        if not has_magic(segment):
            target = os.path.join(directory, segment)
            # A literal after a wildcard is still discovered implicitly, not part of policy's approved prefix.
            if not last and any(has_magic(part) for part in segments[:index]):
                try:
                    info = os.lstat(target)
                except OSError:
                    return
                if (
                    stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    return
            if last:
                if os.path.lexists(target):
                    self._emit(target, rel + segment)
            elif os.path.isdir(target) and not self._under_protected(target):
                self.walk(target, f"{rel}{segment}/", segments, index + 1)
            return
        matches = _segment_matcher(segment)
        try:
            with os.scandir(directory) as scan:
                entries = sorted(scan, key=lambda item: item.name)
        except OSError:
            return
        for entry in entries:
            if not matches(entry.name):
                continue
            if not last and _is_link_dir(entry):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            if is_dir and self._skipped(entry.name):
                continue
            if last:
                self._emit(entry.path, rel + entry.name, is_dir)
            elif is_dir and not _is_link_dir(entry) and not self._under_protected(entry.path):
                self.walk(entry.path, f"{rel}{entry.name}/", segments, index + 1)


def glob(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    folder = _folder(ctx, args.get("folder"))
    patterns = [item for raw in args["patterns"] for item in expand_braces(raw)]
    globber = _Globber(ctx, _named_dirs(patterns))
    segments_of = [_normalise_pattern(pattern) for pattern in patterns]
    explicit = (
        folder != _resolve_quietly(ctx.project)
        or bool(globber.allow)
        or any(not has_magic(parts[0]) and parts[0] != "**" for parts in segments_of)
    )
    inventory = None if explicit else _git_inventory(folder, globber._blocked, directories=True)
    if inventory is not None:
        matches = [_glob_matcher("/".join(parts)) for parts in segments_of]
        for name in inventory:
            if not any(part.lower() in SKIP_DIRS for part in Path(name).parts[:-1]) and any(
                match(name) for match in matches
            ):
                globber._emit(str(folder / name), name)
    else:
        for segments in segments_of:
            globber.walk(str(folder), "", segments, 0)
    found = globber.found
    if ctx.protected:
        found = {
            rel: value
            for rel, value in found.items()
            if not is_protected(ctx, _resolve_quietly(folder / rel))
        }
    header = [f"Paths are relative to {folder}"] if folder != _resolve_quietly(ctx.project) else []
    if not found:
        return ToolResult("\n".join([*header, "No files matched."]))
    ordered = sorted(found.items(), key=lambda item: (-item[1][1], item[0]))
    lines = [rel + ("/" if is_dir else "") for rel, (is_dir, _) in ordered[:MAX_GLOB_RESULTS]]
    if len(ordered) > MAX_GLOB_RESULTS:
        lines.append(
            f"[Showing the newest {MAX_GLOB_RESULTS} of {len(ordered)} matches. Narrow the pattern to see the rest.]"
        )
    if globber.full:
        lines.append(
            f"[The search stopped after {MAX_GLOB_COLLECT} matches; the list may be incomplete. Narrow the pattern.]"
        )
    return ToolResult("\n".join([*header, *lines]))
