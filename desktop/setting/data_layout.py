# --------------------------------------------------------------------------
# Info      :   Select one profile layout and migrate its owned data atomically.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Only an installer or explicit migration command may publish the switch.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""User data layout and checked, copy-first migration of managed directories."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

from desktop.core.file_lock import try_lock, unlock
from desktop.localization.messages import message

_MARKER = "data-layout.json"
_CURRENT = 2


class MigrationError(RuntimeError):
    """The original layout is still authoritative after a failed switch."""


@dataclass(frozen=True, slots=True)
class DataPaths:
    """One authoritative set of paths; only the named managed directories migrate."""

    professors: Path
    extensions: Path
    memories: Path
    sessions: Path

    def managed(self) -> tuple[Path, Path, Path]:
        """Return only the roots that participate in the versioned layout."""

        return self.professors, self.extensions, self.memories


def layout(root: Path, *, modern: bool) -> DataPaths:
    """Calculate profile-relative locations without opening any user data."""

    if modern:
        return DataPaths(
            root / "agents" / "professors", root / "extensions", root / "memories", root / "session"
        )
    return DataPaths(root / "fusion-experts", root / "plugins", root / "memory", root / "session")


def active_paths(root: Path) -> DataPaths:
    """Use the old roots until one complete layout marker exists; never write both sets."""

    marker = root / _MARKER
    if not marker.exists():
        return layout(root, modern=False)
    try:
        _regular(marker)
        settings = json.loads(marker.read_bytes())
        if not isinstance(settings, dict) or settings.get("version") != _CURRENT:
            raise ValueError("unsupported version")
    except (OSError, ValueError) as error:
        raise MigrationError(message("data.invalid_layout", language="en")) from error
    return layout(root, modern=True)


def _regular(path: Path) -> os.stat_result:
    """Reject links, junctions and special files before copying or following them."""

    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
    ):
        raise MigrationError("Profile migration encountered a link or a special file")
    return info


def _hash(path: Path) -> str:
    """Read a regular file in bounded blocks and return its content digest."""

    _regular(path)
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _manifest(root: Path) -> dict[str, str]:
    """Represent all directories and regular files, including empty directories."""

    if not root.exists() and not root.is_symlink():
        return {}
    if not stat.S_ISDIR(_regular(root).st_mode):
        raise MigrationError("Expected a dedicated profile directory")
    records: dict[str, str] = {}
    pending = [root]
    while pending:
        folder = pending.pop()
        for child in sorted(folder.iterdir()):
            rel = child.relative_to(root).as_posix()
            info = _regular(child)
            if stat.S_ISDIR(info.st_mode):
                records[rel] = "directory"
                pending.append(child)
            else:
                records[rel] = _hash(child)
    return records


def _copy(source: Path, target: Path, manifest: dict[str, str]) -> None:
    """Write a candidate from the manifest and fsync each copied file."""

    target.mkdir()
    for rel, digest in sorted(manifest.items()):
        origin = source / rel
        destination = target / rel
        _regular(origin)
        if digest == "directory":
            destination.mkdir()
        else:
            with origin.open("rb") as before, destination.open("xb") as after:
                shutil.copyfileobj(before, after, 1 << 20)
                after.flush()
                os.fsync(after.fileno())


@contextmanager
def _lock(root: Path) -> Iterator[BinaryIO]:
    """Serialize only launches of this migration under the supplied root."""

    if root.resolve() != root.absolute():
        raise MigrationError("Profile root must not resolve through a link")
    root.mkdir(parents=True, exist_ok=True)
    path = root / "data-layout.lock"
    if path.exists() or path.is_symlink():
        _regular(path)
    with path.open("a+b") as handle:
        try:
            try_lock(handle)
        except OSError as error:
            raise MigrationError("Another installer is preparing the profile layout") from error
        try:
            yield handle
        finally:
            unlock(handle)


def migrate(root: Path, *, step: Callable[[str], None] | None = None) -> DataPaths:
    """Copy and verify the three owned roots, then atomically select the new layout."""

    phase = step or (lambda _: None)
    with _lock(root):
        before = active_paths(root)
        after = layout(root, modern=True)
        if before == after:
            return after
        originals = tuple(_manifest(path) for path in before.managed())
        overrides = root / "configs" / "agents"
        if overrides.exists() and overrides.resolve() != overrides.absolute():
            raise MigrationError("Expert override directory resolves through a link")
        legacy = {
            name: digest
            for name, digest in _manifest(overrides).items()
            if "/" not in name and name.casefold().endswith(".md") and digest != "directory"
        }
        if any(originals[0][name] != legacy[name] for name in originals[0].keys() & legacy.keys()):
            raise MigrationError("Legacy expert overrides conflict with the expert catalog")
        manifest = (originals[0] | legacy, *originals[1:])
        with tempfile.TemporaryDirectory(prefix=".layout-", dir=root) as staging:
            work = Path(staging)
            candidates = [work / str(i) for i in range(len(manifest))]
            for source, candidate, facts in zip(before.managed(), candidates, originals):
                _copy(source, candidate, facts)
            if missing := legacy.keys() - originals[0].keys():
                additional = work / "overrides"
                _copy(overrides, additional, {name: legacy[name] for name in missing})
                for entry in additional.iterdir():
                    entry.rename(candidates[0] / entry.name)
            phase("copied")
            if tuple(_manifest(p) for p in candidates) != manifest:
                raise MigrationError("A copied profile directory failed verification")
            phase("verified")
            if tuple(_manifest(p) for p in before.managed()) != originals:
                raise MigrationError("Original profile data changed during migration")
            for candidate, target, facts in zip(candidates, after.managed(), manifest):
                if target.parent.resolve() != target.parent.absolute():
                    raise MigrationError("New profile path resolves through a link")
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists() or target.is_symlink():
                    if _manifest(target) != facts:
                        raise MigrationError(message("data.copy_conflict", language="en"))
                else:
                    candidate.rename(target)
            phase("before_switch")
            if (
                tuple(_manifest(p) for p in after.managed()) != manifest
                or tuple(_manifest(p) for p in before.managed()) != originals
                or any(_hash(overrides / name) != digest for name, digest in legacy.items())
            ):
                raise MigrationError(message("data.changed_before_commit", language="en"))
            marker = work / _MARKER
            counts = [sum(value != "directory" for value in facts.values()) for facts in manifest]
            package = json.dumps({"version": _CURRENT, "files": counts}).encode()
            with marker.open("xb") as handle:
                handle.write(package)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(marker, root / _MARKER)
        return after
