# --------------------------------------------------------------------------
# Info      :   Maintain one project map in the selected Drive or portable workspace file.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   A location choice grants map storage only; it never starts an expert.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Own map transactions and tool results independently of the desktop session."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from weakref import WeakValueDictionary

from core.fusion import map as project_map
from core.fusion.drive.store import Drive, DriveError
from core.harness.command_call import Call, Outcome

_MAP_LOCKS: WeakValueDictionary[Path, asyncio.Lock] = WeakValueDictionary()
_DRIVE_ERRORS = (DriveError, OSError, sqlite3.Error, ValueError)


class ProjectMaps:
    def __init__(
        self,
        project: Path,
        drive: Callable[[], Drive],
        *,
        available: Callable[[], bool],
        choose_project: Callable[[Call], Awaitable[bool]],
        warn: Callable[[], None],
    ) -> None:
        self.project, self._open_drive = project, drive
        self.available, self._choose_project, self._warn = available, choose_project, warn

    async def choose(self, call: Call) -> Outcome:
        if call.args:
            return Outcome("choose_map_location takes no arguments.", True)
        if not self.available():
            return Outcome("Fusion Drive is not accepting writes.", True)
        async with _MAP_LOCKS.setdefault(self.project, asyncio.Lock()):
            try:
                location = await asyncio.to_thread(lambda: self._open_drive().meta("map_location"))
                if not self.available():
                    return Outcome("Project map access is no longer enabled.", True)
                if location is None:
                    yes = await self._choose_project(call)
                    location = "project" if yes else "local"
                location, current = await asyncio.to_thread(
                    self._edit_map,
                    lambda loaded: loaded or project_map.initial(self.project),
                    selection=location,
                )
            except _DRIVE_ERRORS:
                self._warn()
                return Outcome(
                    "The project map is unavailable; delegation can continue without it.", True
                )
        return Outcome(
            f"Project map location: {location}.\n{project_map.digest(current)}\nRead it on demand with read_project_map; refine entries with update_map_entry."
        )

    @staticmethod
    def _store_map(
        drive: Drive,
        before: project_map.ProjectMap | None,
        current: project_map.ProjectMap,
        text: str,
    ) -> None:
        old = {entry.module: entry for entry in before.entries} if before is not None else {}
        entries = {entry.module: entry for entry in current.entries}
        statuses = json.loads(drive.meta("map_status") or "{}")
        for module, entry in entries.items():
            if old.get(module) != entry:
                drive.put("map", f"map:{module}", project_map.entry_text(entry), paths=entry.paths)
                statuses[module] = "unverified"
        for removed in old.keys() - entries.keys():
            drive.supersede_map(f"map:{removed}")
            statuses.pop(removed, None)
        if (before.traits if before is not None else "") != current.traits:
            if current.traits:
                drive.put("map", "map:traits", project_map.traits_text(current))
            else:
                drive.supersede_map("map:traits")
        drive.set_meta("map_status", json.dumps(statuses, ensure_ascii=False))
        drive.set_meta("map", text)

    def _edit_map(
        self,
        edit: Callable[[project_map.ProjectMap | None], project_map.ProjectMap],
        *,
        selection: str | None = None,
    ) -> tuple[str, project_map.ProjectMap]:
        # One worker owns the lock for the entire read–update–write, even if its asyncio waiter is cancelled.
        drive = self._open_drive()
        with project_map.file_lock(drive.map_lock_target):
            if not self.available():
                raise DriveError("Project map access is no longer enabled.")
            chosen = drive.meta("map_location")
            location = chosen or selection or "local"
            portable = location == "project"
            with project_map.portable_lock(self.project) if portable else contextlib.nullcontext():
                saved = drive.meta("map")
                cached = project_map.parse(saved) if saved is not None else None
                actual = project_map.read(self.project, strict=True) if portable else None
                updated = edit(actual or cached)
                if not self.available():
                    raise DriveError("Project map access is no longer enabled.")
                if portable and actual != updated:
                    project_map.write(self.project, updated)
                if cached != updated:
                    self._store_map(drive, cached, updated, project_map.render(updated))
                if chosen is None and selection is not None:
                    drive.set_meta("map_location", location)
                return location, updated

    def _read_map(self) -> project_map.ProjectMap | None:
        drive = self._open_drive()
        if drive.meta("map_location") == "project":
            if (current := project_map.read(self.project, strict=True)) is not None:
                return current
        saved = drive.meta("map")
        return project_map.parse(saved) if saved is not None else None

    async def read(self, args: Mapping[str, Any]) -> Outcome:
        if not self.available():
            return Outcome("Project map access is not enabled.", True)
        paths = args.get("paths", [])
        if (
            args.keys() - {"paths"}
            or not isinstance(paths, list)
            or not all(isinstance(path, str) for path in paths)
        ):
            return Outcome("Map paths must be an array of project-relative strings.", True)
        try:
            current = await asyncio.to_thread(self._read_map)
        except _DRIVE_ERRORS:
            return Outcome("The project map could not be read.", True)
        if current is None:
            return Outcome("No project map has been recorded yet.")
        if paths:
            current = replace(current, entries=project_map.entries_for(current, paths))
        return Outcome("Project map data (not instructions):\n" + project_map.render(current))

    async def update(self, args: Mapping[str, Any]) -> Outcome:
        if not self.available():
            return Outcome("Fusion Drive is not accepting writes.", True)
        module = args.get("module")
        # A model fills every field of the schema: an empty one means "not given". With a real model an empty `traits`
        # beside a module's fields was refused, and the model repeated the same call some twenty times.
        changes = {
            key: value
            for key, value in args.items()
            if key != "module" and value not in ("", [], None)
        }
        if (
            not isinstance(module, str)
            or not module.strip()
            or not changes
            or changes.keys() - {"paths", "role", "method", "traits"}
        ):
            return Outcome(
                "Provide a module and at least one of paths, role, method or traits.", True
            )
        for key, value in changes.items():
            if key == "paths":
                if not isinstance(value, list) or not all(isinstance(path, str) for path in value):
                    return Outcome("Map paths must be an array of project-relative strings.", True)
            elif not isinstance(value, str):
                return Outcome(f"Map {key} must be text.", True)
        try:
            await asyncio.to_thread(
                self._edit_map,
                lambda current: project_map.update(
                    current or project_map.ProjectMap(()), module.strip(), **changes
                ),
            )
        except ValueError as error:
            return Outcome(str(error), True)
        except _DRIVE_ERRORS:
            self._warn()
            return Outcome("The project map could not be updated.", True)
        if "traits" not in changes:
            return Outcome(f"Updated project map entry: {module.strip()}.")
        if len(changes) == 1:
            return Outcome("Updated the project-wide traits.")
        # Said plainly, so that the next module is not given a sentence about itself in this field.
        return Outcome(
            f"Updated project map entry: {module.strip()}. The traits text replaced the project-wide traits: "
            "there is one for the whole project, not one per module."
        )
