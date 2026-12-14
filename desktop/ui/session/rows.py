# --------------------------------------------------------------------------
# Info      :   Present live or saved sessions as sidebar rows and commit explicit display changes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Archiving a row is not rewriting a transcript. Save the display marker before dismissing its tab.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import time

from core.session.title import is_default
from desktop.localization.messages import caption
from desktop.setting.profile import MAX_SESSION_TITLE
from desktop.sidebar import LiveRow
from desktop.ui.service.errors import AppError
from workspace.project import same_folder


def open_rows(sessions, folder):
    return [
        LiveRow(
            tab.cid,
            tab.sidebar_key,
            getattr(tab.controller, "session_id", "") or "",
            tab.row,
            frozenset(tab.hidden),
            bool(tab.in_history or tab.first_title.draft),
            tab.sidebar_active_at,
        )
        for tab in sessions.values()
        if same_folder(tab.project, folder)
    ]


class SessionRows:
    def __init__(self, sessions, sidebar, preferences, *, close, changed, cache):
        self._sessions, self._sidebar, self._preferences = sessions, sidebar, preferences
        self._settings = preferences.settings
        self._close, self._changed, self._cache = close, changed, cache
        self.commands = {
            "session.archive": self.archive,
            "session.unarchive": self.unarchive,
            "session.rename": self.rename,
        }

    def title(self, tab):
        row = self._sidebar.resolve(tab.row)
        return (
            self._settings.session_titles.get(row)
            or tab.first_title.draft
            or self._settings.session_auto_titles.get(row)
            or tab.controller.title
            or caption("sidebar.new")
        )

    def unnamed(self, tab, row):
        return (
            self._sessions.owns(tab)
            and row not in self._settings.session_titles
            and is_default(self.title(tab))
        )

    def remember_title(self, tab, row, title):
        self._settings.session_auto_titles[row] = title
        self._preferences.save()
        if self._sessions.owns(tab):
            self._cache(tab)
            self._changed(tab)
        self._sidebar.schedule(tab.project, reload=True)

    def sync_key(self, tab):
        if tab.switching or not tab.in_history:
            return
        key = tab.row or tab.sidebar_key or tab.cid
        if key != tab.sidebar_key:
            previous, tab.sidebar_key = tab.sidebar_key, key
            self._sidebar.replace_key(previous, key, tab.created_at)

    def retained(self, tab):
        self.sync_key(tab)
        if tab.first_title.draft:
            self.remember_title(tab, tab.sidebar_key, tab.first_title.draft)
            tab.first_title.admit()
        self.promote(tab)
        self._sidebar.schedule(tab.project, reload=True)

    def promote(self, tab):
        tab.sidebar_active_at = tab.controller.active_at
        self._sidebar.promote(tab.project, tab.sidebar_key)

    def include_native(self, row, has_prompt):
        tab = next((t for t in self._sessions.values() if t.row == row), None)
        if tab is not None and not tab.in_history:
            if not has_prompt:
                return False
            if tab.retain():
                self.retained(tab)
        return True

    def _find(self, ident):
        if not isinstance(ident, str) or not ident:
            raise AppError("session.missing")
        if (tab := self._sessions.get(ident)) is not None:
            return tab.row, tab
        row = self._sidebar.resolve(ident)
        tab = next((t for t in self._sessions.values() if t.row == row), None)
        if (
            tab is None
            and not self._sidebar.has_saved(row)
            and row not in self._settings.archived_sessions
        ):
            raise AppError("session.missing")
        return row, tab

    async def archive(self, params):
        row, tab = self._find(params.get("id"))
        if tab is not None:
            if tab.controller.busy:
                raise AppError("app.archive.running")
            if not tab.in_history or not row:
                raise AppError("app.archive.empty")
            row = tab.sidebar_key or row
        self._preferences.archive_row(row, int(time.time() * 1000))
        if tab is not None:
            await self._close(tab)
        self._sidebar.publish()
        return {"ok": True}

    async def unarchive(self, params):
        row, _ = self._find(params.get("id"))
        changed = self._preferences.archive_row(row, None)
        if changed:
            self._sidebar.publish()
        return {"ok": changed}

    async def rename(self, params):
        row, tab = self._find(params.get("id"))
        title = params.get("title")
        if not isinstance(title, str):
            raise AppError("app.rename.invalid")
        if tab is not None and (not tab.in_history or not row):
            raise AppError("app.rename.empty")
        name = " ".join(title.split())[:MAX_SESSION_TITLE]
        self._preferences.name_row(row, name)
        if tab is not None:
            self._changed(tab)
        self._sidebar.publish()
        return {"ok": True, "title": name}
