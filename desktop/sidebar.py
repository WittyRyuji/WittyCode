# --------------------------------------------------------------------------
# Info      :   Assemble the desktop sidebar from already-authorized project and session data.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Pass snapshots and row lookups; this module never mutates the workspace.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Stateless sidebar projections for the desktop command adapter."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TypedDict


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
