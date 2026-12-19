# --------------------------------------------------------------------------
# Info      :   Carry a session's display preferences to its current native row.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Build replacements without touching the shared settings object before commit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from typing import Any

from core.session.binding.identity import relink
from desktop.setting.profile import AppSettings


def display_keys(
    settings: AppSettings, previous: str, key: str, created_at: float
) -> dict[str, Any]:
    """Preserve manual order, global and project pin positions, and the original creation time."""

    def moved(rows: list[str]) -> list[str]:
        return list(dict.fromkeys(key if item == previous else item for item in rows))

    created = dict(settings.session_created)
    created.pop(previous, None)
    created[key] = created_at
    return {
        "session_order": moved(settings.session_order),
        "pinned_sessions": moved(settings.pinned_sessions),
        "session_pins": {folder: moved(rows) for folder, rows in settings.session_pins.items()},
        "session_created": created,
    }


def binding_keys(
    settings: AppSettings, old: str, new: str, displayed: str, created_at: float
) -> dict[str, Any]:
    fields = display_keys(settings, displayed, new, created_at)
    fields["session_links"] = relink(settings.session_links, old, new)
    for name in ("session_titles", "session_auto_titles", "archived_sessions"):
        rows = getattr(settings, name).copy()
        if old in rows:
            rows[new] = rows.pop(old)
        fields[name] = rows
    return fields
