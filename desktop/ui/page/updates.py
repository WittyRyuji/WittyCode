# --------------------------------------------------------------------------
# Info      :   Coalesce dirty tab projections, publish their deltas, and retain disposable display snapshots.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Sound follows a published transition. Display cache writes never promote a read-only history binding.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from functools import partial
import logging

from core.session.state import SessionState
from desktop.ui.session.browse import BrowseSession

log = logging.getLogger(__name__)
FLUSH_SECONDS = 0.04


class PageUpdates:
    def __init__(self, sessions, views, display, history, *, emit, sound):
        self._sessions, self._views, self._display, self._history = (
            sessions,
            views,
            display,
            history,
        )
        self._emit, self._sound = emit, sound
        self._timer: asyncio.TimerHandle | None = None
        self._closed = False

    def cache(self, tab):
        if not self._closed and not isinstance(tab.controller, BrowseSession):
            self._display.mark(
                tab.cid,
                tab.row,
                partial(self._views.snapshot, tab),
                ready=tab.controller.state
                in (SessionState.READY, SessionState.RUNNING, SessionState.DEAD),
            )

    def changed(self, tab):
        if self._sessions.owns(tab):
            tab.dirty = True
            self.schedule()

    def settled(self, tab, had_goal):
        if self._sessions.owns(tab) and tab.frame.activity.settled(tab, had_goal=had_goal):
            self.changed(tab)

    def retranslate(self):
        for tab in self._sessions.values():
            tab.frame.turns.retranslate()
            tab.inspector.window.sent.clear()
            tab.dirty = True
        self.schedule()

    def reload(self):
        for tab in self._sessions.values():
            tab.frame.reload()
            tab.dirty = True
            tab.inspector.window.reset()
        self.schedule()

    def schedule(self):
        if not self._closed and self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(FLUSH_SECONDS, self._flush_dirty)

    def _flush_dirty(self):
        self._timer = None
        for tab in tuple(self._sessions.values()):
            if tab.dirty:
                try:
                    self.flush(tab)
                except Exception:
                    log.exception("sending a session to the page failed")

    def flush(self, tab):
        if self._closed or not self._sessions.owns(tab):
            return
        tab.dirty = False
        try:
            mark, capture = self._views.present(tab, self._emit)
        except Exception:
            tab.dirty = True
            raise
        if sound := tab.frame.activity.published(
            tab.controller,
            mark,
            (p.id for p in self._views.prompts(tab)) if mark == "attention" else (),
            muted=tab.switching,
        ):
            self._sound(sound)
        if capture or self._display.dirty(tab.cid):
            self.cache(tab)
        self._history.flush(tab)

    def cancel_pending(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def close(self):
        self._closed = True
        self.cancel_pending()
