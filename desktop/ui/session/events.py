# --------------------------------------------------------------------------
# Info      :   Present accepted session transitions to the desktop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Update page and sidebar state, never the provider clock or session ledger.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import logging
import time
from typing import Any

from core.session.state import SessionState

log = logging.getLogger(__name__)


class SessionPageEvents:
    def __init__(
        self,
        signals,
        rows,
        sidebar,
        delivery,
        composer,
        updates,
        *,
        notice,
        publish_tabs,
        note_run,
        disconnect,
        closing,
    ):
        self.signals, self.rows, self.sidebar = signals, rows, sidebar
        self.delivery, self.composer, self.updates = delivery, composer, updates
        self.notice, self.publish_tabs, self.note_run = notice, publish_tabs, note_run
        self.disconnect, self.closing = disconnect, closing

    def listen(self, controller: Any, kind: str) -> None:
        if self.closing():
            return
        try:
            self.receive(controller, kind)
        except Exception:
            log.exception("handling %s of a session failed", kind)

    def receive(self, controller: Any, kind: str) -> None:
        change = self.signals.receive(controller, kind)
        if change is None:
            return
        conv = change.session
        if kind == "evicted":
            self.notice(controller.eviction_notice)
            return
        if change.opened:
            self.rows.sync_key(conv)
            self.publish_tabs(select=conv.cid if change.selected else None)
        if not conv.switching and (run := getattr(controller, "run", "")):
            self.note_run(
                run, conv.engine, controller.session_id or "", controller.title, conv.project
            )
        if change.detached:
            self.disconnect(conv)
            return
        if controller.state not in (SessionState.OPENING, SessionState.DEAD):
            conv.opening_row = None
        if change.first == "retained":
            self.rows.retained(conv)
        elif change.first == "unsent":
            self.delivery.discard_title(conv)
        self.rows.sync_key(conv)
        conv.dirty = True
        if conv.frame.activity.observe(
            controller, awaiting_plan=self.delivery.awaiting_plan(controller)
        ):
            self.rows.promote(conv)
        if kind == "fusion_title":
            self.rows.remember_title(conv, conv.row, controller.title)
        elif kind == "state":
            self.sidebar.schedule(conv.project, reload=controller.state is SessionState.READY)
        elif conv.frame.activity.tick(controller, time.time()):
            self.sidebar.schedule(conv.project)
        if kind == "steer":
            self.composer.unadopted(conv)
        self.updates.schedule()

    def preview_title(self, conv) -> None:
        self.updates.flush(conv)
        self.sidebar.publish()

    def handoff(self, conv, old, settings, notice) -> None:
        conv.inspector.select(None)
        conv.requested = dict(settings)
        if conv.in_history:
            if old.session_id:
                conv.hidden.add(old.session_id)
            conv.sidebar_key = conv.row
        self.sidebar.publish()
        conv.frame.forget()
        conv.dirty = True
        self.updates.flush(conv)
        self.notice(notice)

    def binding_changed(self, conv) -> None:
        self.signals.account(conv)
        self.updates.changed(conv)
