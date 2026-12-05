# --------------------------------------------------------------------------
# Info      :   Own the sidebar row index, presentation order and deferred updates.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Pass snapshots and row lookups; this module never mutates the workspace.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Project and session presentation; never opens an engine or modifies project registrations."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any, Protocol, TypedDict

from desktop.core.sidebar_order import move_relative, pin_mirror
from desktop.core.timefmt import format_relative
from desktop.setting.profile import AppSettings, MAX_REMEMBERED_SESSIONS
from desktop.ui.platform import AppError
from workspace.project import folder_key, normalize_folder, same_folder

SIDEBAR_SECONDS = 0.4
DEVIN_ROW_PREFIX = "dv:"
"""Row ids of saved Devin sessions in the sidebar."""
CHATGPT_ROW_PREFIX = "cg:"
"""Row ids of saved conversations of WittyCode's own loop (ChatGPT Plan and the API providers) in the sidebar."""
ROW_PREFIXES = {"devin": DEVIN_ROW_PREFIX, "chatgpt": CHATGPT_ROW_PREFIX, "factory": "fy:"}


class SessionRow(TypedDict):
    """Identity and pin indicator for one visible session."""

    id: str
    key: str
    pinned: bool


def project_rows(
    folders: Iterable[str], *, session_ids: Callable[[str], Iterable[str]]
) -> list[dict[str, object]]:
    """Project the current registry and visible row IDs without changing either."""

    return [
        {
            "id": folder,
            "name": Path(folder).name or folder,
            "path": folder,
            "collapsed": False,
            "sessionIds": list(session_ids(folder)),
        }
        for folder in folders
    ]


def order_sessions(
    rows: Iterable[tuple[str, float, str]], *, pinned: Sequence[str], remembered: Sequence[str]
) -> list[SessionRow]:
    """Return pinned, new, then manually ordered sessions, using stable keys for ties."""

    pins = {key: index for index, key in enumerate(pinned)}
    ranks = {key: index for index, key in enumerate(remembered)}

    def rank(row: tuple[str, float, str]) -> tuple[int, float, str]:
        """Rank one row without reading or modifying persisted preferences."""

        key, active, _ = row
        if key in pins:
            return 0, pins[key], key
        if key in ranks:
            return 2, ranks[key], key
        return 1, -active, key

    return [
        {"id": ident, "key": key, "pinned": key in pins} for key, _, ident in sorted(rows, key=rank)
    ]


def row_id(engine: str, native: str) -> str:
    """The sidebar row id of a saved session: the engine's own id behind the engine's prefix."""
    return ROW_PREFIXES.get(engine, "") + native


@dataclass(frozen=True, slots=True)
class SavedRow:
    id: str
    native: str
    engine: str
    title: str
    modified: datetime
    count: int = 0
    model: str = ""
    """The page's id of the model, where the engine's list of conversations says which one it was on (the own loop's does)."""
    created: datetime | None = None
    fusion: bool = False


def row_to_cache(row: SavedRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "native": row.native,
        "engine": row.engine,
        "title": row.title,
        "modified": row.modified.timestamp(),
        "count": row.count,
        "model": row.model,
        "created": row.created.timestamp() if row.created else None,
        "fusion": row.fusion,
    }


def row_from_cache(raw: Any) -> SavedRow | None:
    try:
        return SavedRow(
            str(raw["id"]),
            str(raw["native"]),
            str(raw["engine"]),
            str(raw["title"]),
            datetime.fromtimestamp(float(raw["modified"]), timezone.utc),
            int(raw.get("count") or 0),
            str(raw.get("model") or ""),
            datetime.fromtimestamp(float(raw["created"]), timezone.utc)
            if raw.get("created")
            else None,
            fusion=raw.get("fusion") is True,
        )
    except (KeyError, TypeError, ValueError, OSError, OverflowError, AttributeError):
        return None


@dataclass(frozen=True, slots=True)
class LiveRow:
    """Display identity only: the sidebar cannot call the controller or mutate a conversation."""

    cid: str
    key: str
    native: str
    saved_key: str
    hidden: frozenset[str]
    listed: bool
    active_at: float


class ProjectList(Protocol):
    @property
    def projects(self) -> tuple[str, ...]: ...
    def contains(self, folder: str | Path) -> bool: ...
    def find(self, folder: object) -> str | None: ...


class Sidebar:
    def __init__(
        self,
        workspace: ProjectList,
        settings: AppSettings,
        *,
        open_rows: Callable[[str], Sequence[LiveRow]],
        emit: Callable[[str, dict[str, Any]], None],
        save: Callable[[], None],
        reload: Callable[[str], object],
    ) -> None:
        self.workspace, self.settings = workspace, settings
        self._open_rows = open_rows
        self.emit, self._save, self._reload = emit, save, reload
        self._saved: dict[str, tuple[SavedRow, ...]] = {}
        self._pending_reload: set[str] = set()
        self._timer: asyncio.TimerHandle | None = None
        self._closed = False
        self.commands = {"session.pin": self.pin, "session.reorder": self.reorder}

    def saved_for(self, folder: str | Path) -> tuple[SavedRow, ...]:
        return self._saved.get(normalize_folder(folder), ())

    def replace_saved(self, folder: str | Path, rows: Iterable[SavedRow]) -> None:
        self._saved[normalize_folder(folder)] = tuple(rows)

    def forget(self, folder: str | Path) -> None:
        self._saved.pop(normalize_folder(folder), None)

    def has_saved(self, ident: str) -> bool:
        return any(item.id == ident for rows in self._saved.values() for item in rows)

    def resolve(self, row: str) -> str:
        seen = set()
        while row in self.settings.session_links and row not in seen:
            seen.add(row)
            row = self.settings.session_links[row]
        return row

    def _visible_saved(self, folder: str) -> list[SavedRow]:
        return [row for row in self.saved_for(folder) if self.resolve(row.id) == row.id]

    def _mirror_pins(self, folder: str, *, add: str = "", drop: str = "") -> None:
        """Keep this project's legacy ``session_pins`` a mirror of the global pin list, in its order."""
        key = folder_key(folder)
        known = {row["key"] for row in self.rows_for(folder) if row["pinned"]} | set(
            self.settings.session_pins.get(key, ())
        )
        if add:
            known.add(add)
        known.discard(drop)
        mirror = pin_mirror(self.settings.pinned_sessions, known)
        if mirror:
            self.settings.session_pins[key] = mirror
        else:
            self.settings.session_pins.pop(key, None)

    def rows_for(self, folder: str) -> list[SessionRow]:
        """Collect each native or live conversation once before projecting its visible order."""

        open_here = self._open_rows(folder)
        taken: set[str] = set()
        for conv in open_here:
            taken |= conv.hidden
            taken.add(conv.key)
            native = conv.native
            if native:
                taken.add(native)
                taken.update(prefix + native for prefix in ROW_PREFIXES.values())
        rows: list[tuple[str, float, str]] = []
        for saved in self._visible_saved(folder):
            if (
                saved.native in taken
                or saved.id in taken
                or saved.id in self.settings.archived_sessions
            ):
                continue
            rows.append((saved.id, saved.modified.timestamp(), saved.id))
        for conv in open_here:
            # A titled first draft already has its row: the first dispatch decides whether it stays or goes again.
            if conv.listed and conv.key not in self.settings.archived_sessions:
                rows.append(
                    (
                        conv.key or conv.saved_key or conv.cid,
                        conv.active_at,
                        conv.cid,
                    )
                )
        return order_sessions(
            rows, pinned=self.settings.pinned_sessions, remembered=self.settings.session_order
        )

    def replace_key(self, previous: str, key: str, created_at: float) -> None:
        if previous in self.settings.session_order:
            self.settings.session_order = list(
                dict.fromkeys(
                    key if item == previous else item for item in self.settings.session_order
                )
            )
        if previous in self.settings.pinned_sessions:
            self.settings.pinned_sessions = list(
                dict.fromkeys(
                    key if item == previous else item for item in self.settings.pinned_sessions
                )
            )
        for mirror in self.settings.session_pins.values():
            if previous in mirror:
                mirror[:] = dict.fromkeys(key if item == previous else item for item in mirror)
        if previous:
            self.settings.session_created.pop(previous, None)
        self.settings.session_created[key] = created_at
        self._save()

    def _remember_session_order(self, keys: list[str]) -> None:
        known = set(keys)
        self.settings.session_order = keys + [
            item for item in self.settings.session_order if item not in known
        ]

    def promote(self, folder: str, key: str) -> None:
        """Activity moves only an ordinary row; pinned order is always manual."""
        keys = [row["key"] for row in self.rows_for(folder) if not row["pinned"]]
        if key not in keys:
            return
        keys.remove(key)
        self._remember_session_order([key, *keys])
        self._save()
        self.schedule(folder)

    def _registered_project(self, folder: Any) -> str:
        """Require a registered project for sidebar actions."""

        match = self.workspace.find(folder)
        if match is None:
            raise AppError("找不到这个项目。")
        return match

    async def pin(self, params: dict[str, Any]) -> dict[str, Any]:
        folder = self._registered_project(params.get("projectId"))
        ident, pinned = params.get("id"), params.get("pinned")
        if not isinstance(ident, str) or not isinstance(pinned, bool):
            raise AppError("置顶参数不合法。")
        rows = self.rows_for(folder)
        row = next((item for item in rows if item["id"] == ident), None)
        if row is None or not row["key"].startswith(tuple(ROW_PREFIXES.values())):
            raise AppError("只能置顶本项目列表中已保存的会话。")
        if row["pinned"] == pinned:
            return {"ok": True}
        key, pins = row["key"], self.settings.pinned_sessions
        if pinned:
            if len(pins) >= MAX_REMEMBERED_SESSIONS:
                raise AppError("置顶会话已达到上限。")
            pins.insert(0, key)  # the newest pin leads the zone
            self._mirror_pins(folder, add=key)
        else:
            pins.remove(key)
            self._mirror_pins(folder, drop=key)
            self._remember_session_order(
                [key, *(item["key"] for item in rows if not item["pinned"])]
            )
        self._save()
        if any(live.cid == ident for live in self._open_rows(folder)):
            self.emit("session", {"id": ident, "patch": {"pinned": pinned}})
        self.publish()
        return {"ok": True}

    async def reorder(self, params: dict[str, Any]) -> dict[str, Any]:
        folder = self._registered_project(params.get("projectId"))
        ident, target, after = params.get("id"), params.get("targetId"), params.get("after", False)
        if not isinstance(ident, str) or not isinstance(target, str) or not isinstance(after, bool):
            raise AppError("会话顺序不合法。")
        rows = self.rows_for(folder)
        by_id = {row["id"]: row for row in rows}
        source = by_id.get(ident)
        if source is None:
            raise AppError("只能拖动仍在列表中的会话。")
        if ident == target:
            return {"ok": True}
        if source["pinned"]:
            found = next(
                (
                    (other, row)
                    for other in self.workspace.projects
                    for row in self.rows_for(other)
                    if row["id"] == target
                ),
                None,
            )
            if found is None or not found[1]["pinned"]:
                raise AppError("只能在同一置顶分区内拖动会话。")
            move_relative(self.settings.pinned_sessions, source["key"], found[1]["key"], after)
            self._mirror_pins(folder)
            if not same_folder(found[0], folder):
                self._mirror_pins(found[0])
        else:
            target_row = by_id.get(target)
            if target_row is None or target_row["pinned"]:
                raise AppError("只能在同一个项目内拖动仍在列表中的会话。")
            keys = [row["key"] for row in rows if not row["pinned"]]
            move_relative(keys, source["key"], target_row["key"], after)
            self._remember_session_order(keys)
        self._save()
        self.publish()
        return {"ok": True}

    def saved_json(self, saved: SavedRow, folder: str, *, pinned: bool) -> dict[str, Any]:
        return {
            "id": saved.id,
            "projectId": folder,
            "title": self.settings.session_titles.get(saved.id)
            or self.settings.session_auto_titles.get(saved.id)
            or saved.title
            or "（无标题）",
            "modified": format_relative(saved.modified),
            "modifiedAt": int(saved.modified.timestamp() * 1000),
            "engine": saved.engine,
            "fusion": saved.fusion,
            "pinned": pinned,
            "settings": {"model": saved.model, "reasoning": "", "autonomy": "", "mode": "auto"},
            "usage": None,
            "context": {"used": None, "window": 0, "model": "", "compacted": False},
            "workingLabel": "",
        }

    def snapshot(self) -> dict[str, Any]:
        """Publish the project groups and global pins from the same ordered rows."""
        folders = self.workspace.projects
        pins = {key: rank for rank, key in enumerate(self.settings.pinned_sessions)}
        ordered = {folder: self.rows_for(folder) for folder in folders}
        pinned = [row for rows in ordered.values() for row in rows if row["pinned"]]
        sessions = {}
        archived = []
        for folder in folders:
            for saved in self._visible_saved(folder):
                row = self.saved_json(saved, folder, pinned=saved.id in pins)
                stamp = self.settings.archived_sessions.get(saved.id)
                if stamp is None:
                    sessions[saved.id] = row
                else:
                    archived.append((stamp, row))
        return {
            "projects": project_rows(
                folders, session_ids=lambda folder: (r["id"] for r in ordered[folder])
            ),
            "pinnedSessionIds": [r["id"] for r in sorted(pinned, key=lambda r: pins[r["key"]])],
            "sessions": sessions,
            "archived": [
                row for _, row in sorted(archived, key=lambda pair: pair[0], reverse=True)
            ],
        }

    def publish(self) -> None:
        self.emit("sidebar", self.snapshot())

    def schedule(self, folder: str | Path, *, reload: bool = False) -> None:
        if self._closed or not self.workspace.contains(folder):
            return
        if reload:
            self._pending_reload.add(normalize_folder(folder))
        if self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(SIDEBAR_SECONDS, self._flush)

    def _flush(self) -> None:
        self._timer = None
        if self._closed:
            return
        reload, self._pending_reload = self._pending_reload, set()
        for key in reload:
            folder = self.workspace.find(key)
            if folder is not None:
                self._reload(folder)
        self.publish()

    def close(self) -> None:
        self._closed = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._pending_reload.clear()
