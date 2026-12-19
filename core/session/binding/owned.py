# --------------------------------------------------------------------------
# Info      :   Own live local conversation identities, including private workers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Listing does not open a controller; an explicit reopen is serialized by physical ID.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from pathlib import Path
from weakref import WeakValueDictionary

from core.error.base import WittyError

from workspace.project import normalize_folder, same_folder


class SessionScopeError(WittyError, ValueError):
    pass


def require_public(project, saved_project, origin):
    if (
        not saved_project
        or not same_folder(project, saved_project)
        or origin.get("app") == "fusion"
    ):
        raise SessionScopeError("session.scope.project", sent="no")


class OwnedSessions:
    def __init__(self, store, create):
        self.store, self._create = store, create
        self._live = {}
        self._reopens = WeakValueDictionary()

    def all(self):
        return list(self._live.values())

    def find(self, key):
        ctl = self._live.get(key)
        return ctl if ctl is not None and not ctl.close_requested else None

    def register(self, ctl):
        if ctl.session_id in self._live:
            raise SessionScopeError("session.scope.held", sent="no")
        self._live[ctl.session_id] = ctl

    def release(self, ctl):
        if self._live.get(ctl.session_id) is ctl:
            del self._live[ctl.session_id]

    async def rows(self, project, limit):
        def pending():
            return {key for key, ctl in self._live.items() if not ctl.history_ready}

        hidden = pending()
        rows = await asyncio.to_thread(self.store.rows, str(project))
        hidden.update(pending())
        return [row for row in rows if row.id not in hidden][:limit]

    async def new(self, project, **options):
        ctl = self._create(project=Path(normalize_folder(project)), **options)
        self.register(ctl)
        try:
            await ctl.open_new()
        except BaseException as error:
            ctl.lifecycle.abandon(error)
            raise
        return ctl

    async def worker(self, parent, *, session_id, expert, resume_check=None, **options):
        if self.find(parent.session_id) is not parent:
            raise SessionScopeError("session.scope.parent_closed", sent="no")

        def checkpoint(saved):
            return (
                saved is not None
                and saved.project
                and same_folder(saved.project, parent.project)
                and saved.origin.get("app") == "fusion"
                and saved.origin.get("parent") == parent.session_id
                and saved.origin.get("expert") == expert
                and resume_check(saved)
            )

        if resume_check is not None and (live := self.find(session_id)) is not None:
            if live.fusion_parent is parent and not live.close_requested and checkpoint(live.saved):
                return live
            raise SessionScopeError("session.scope.rebound", sent="no")
        ctl = self._create(
            project=parent.project, session_id=session_id, fusion_parent=parent, **options
        )
        ctl.saved.origin = {"app": "fusion", "parent": parent.session_id, "expert": expert}
        self.register(ctl)
        try:
            if resume_check is not None:
                await ctl.open_saved(worker_checkpoint=checkpoint)
            else:
                await ctl.open_new()
                if self.store.contains(session_id):
                    raise SessionScopeError("session.scope.duplicate", sent="no")
            if self.find(parent.session_id) is not parent:
                raise SessionScopeError("session.scope.closed_during_start", sent="no")
        except BaseException as error:
            try:
                await ctl.servers.close()
            finally:
                ctl.lifecycle.abandon(error)
            raise
        return ctl

    async def reopen(self, project, key, *, title, modified):
        lock = self._reopens.setdefault(key, asyncio.Lock())
        async with lock:
            existing = self._live.get(key)
            if existing is not None:
                require_public(project, existing.project, existing.saved.origin)
                if not existing.close_requested:
                    return existing
                await existing.close()
            ctl = self._create(
                project=Path(normalize_folder(project)), session_id=key, saved_title=title or None
            )
            if modified is not None:
                ctl.active_at = modified
            self.register(ctl)
            try:
                await ctl.open_saved()
            except BaseException as error:
                ctl.lifecycle.abandon(error)
                raise
            return ctl
