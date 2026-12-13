# --------------------------------------------------------------------------
# Info      :   Own project identity, registration, ordering, and root selection.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Inject persisted fields; a workspace never writes settings or archives.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Window-independent project registry and working-directory resolver."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from core.error.base import WittyError


class ProjectError(WittyError, ValueError):
    """A project operation could not be resolved or validated."""


class ProjectPreferences(Protocol):
    """Fields supplied by the profile, independent of how it is read or written."""

    projects: list[str]
    last_project: str


def normalize_folder(folder: str | Path) -> str:
    """Resolve a directory spelling without requiring it to be online."""

    return str(Path(folder).expanduser().resolve(strict=False))


def folder_key(folder: str | Path) -> str:
    """Return the case-normalized identity used for project and archive lookup."""

    return os.path.normcase(normalize_folder(folder))


def same_folder(a: str | Path, b: str | Path) -> bool:
    """Compare spellings using the operating system's path rules."""

    return folder_key(a) == folder_key(b)


def decode_projects(value: object) -> list[str]:
    """Read unique saved paths in order without rewriting their stored spellings."""

    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    projects: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        key = _key_or_none(item)
        if key is not None and key not in seen:
            seen.add(key)
            projects.append(item)
    return projects


def _key_or_none(folder: object) -> str | None:
    """Ignore malformed paths instead of letting one corrupt entry hide others."""

    if not isinstance(folder, (str, Path)) or not str(folder).strip() or "\0" in str(folder):
        return None
    try:
        return folder_key(folder)
    except (OSError, RuntimeError, ValueError):
        return None


class Workspace:
    """Mutate one project registry without owning user files or conversation archives."""

    def __init__(self, preferences: ProjectPreferences) -> None:
        """Share the profile's storage fields without duplicating mutable state."""

        self._preferences = preferences
        self._revision: dict[str, int] = {}
        self._removing: set[str] = set()

    def admission(self, folder: str | Path) -> Callable[[], None]:
        """An open begun before the folder was removed cannot complete on a later registration."""
        key = folder_key(folder)
        revision = self._revision.get(key, 0)

        def check() -> None:
            if key in self._removing or self._revision.get(key, 0) != revision:
                raise ProjectError("project.open.changed")

        check()
        return check

    @contextmanager
    def removing(self, folder: str | Path) -> Iterator[None]:
        key = folder_key(folder)
        if key in self._removing:
            raise ProjectError("project.removing")
        self._revision[key] = self._revision.get(key, 0) + 1
        self._removing.add(key)
        try:
            yield
        finally:
            self._removing.remove(key)

    @property
    def projects(self) -> tuple[str, ...]:
        """Return the ordered registrations as a read-only snapshot."""

        return tuple(self._preferences.projects)

    @property
    def recent(self) -> str:
        """Return the last chosen folder, retaining legacy spelling on read."""

        return self._preferences.last_project

    def find(self, folder: object) -> str | None:
        """Match a caller's project identity to its existing registration."""

        key = _key_or_none(folder)
        if key is None:
            return None
        return next(
            (item for item in self._preferences.projects if _key_or_none(item) == key), None
        )

    def contains(self, folder: object) -> bool:
        """Report whether a folder appears in this workspace."""

        return self.find(folder) is not None

    def register(self, folder: str | Path, *, require_directory: bool = False) -> str | None:
        """Register a root at the front without reordering an existing entry."""

        if require_directory and not Path(folder).is_dir():
            raise ProjectError("project.folder.invalid", params={"folder": folder})
        root = normalize_folder(folder)
        if folder_key(root) in self._removing:
            raise ProjectError("project.removing")
        if self.contains(root):
            return None
        self._preferences.projects.insert(0, root)
        return root

    def remove(self, folder: str | Path) -> bool:
        """Forget matching registrations only; the directory and its data stay intact."""

        key = _key_or_none(folder)
        if key is None:
            return False
        entries = self._preferences.projects
        remaining = [item for item in entries if _key_or_none(item) != key]
        if len(remaining) == len(entries):
            return False
        entries[:] = remaining
        if key not in self._removing:
            self._revision[key] = self._revision.get(key, 0) + 1
        return True

    def reorder(self, source: object, target: object, *, after: object) -> bool:
        """Move a project beside another registered project without changing any pins."""

        if not isinstance(source, str) or not isinstance(target, str) or type(after) is not bool:
            raise ProjectError("project.order.invalid")
        if _key_or_none(source) is None or _key_or_none(target) is None:
            raise ProjectError("project.order.invalid")
        origin, anchor = self.find(source), self.find(target)
        if origin is None or anchor is None:
            raise ProjectError("project.order.missing")
        if origin == anchor:
            return False
        projects = self._preferences.projects
        projects.remove(origin)
        projects.insert(projects.index(anchor) + int(after), origin)
        return True

    def cwd(self, project: str | Path | None = None, *, inherited: str | None = None) -> Path:
        """Resolve an explicit, inherited, or default project as a session working directory."""

        selected = project or inherited
        if not selected and self._preferences.projects:
            selected = self._preferences.projects[0]
        if not selected:
            raise ProjectError("project.folder.required")
        return Path(normalize_folder(selected))

    def remember(self, folder: str | Path) -> bool:
        """Record the chosen folder and report if persistence is needed."""

        recent = normalize_folder(folder)
        if self._preferences.last_project == recent:
            return False
        self._preferences.last_project = recent
        return True
