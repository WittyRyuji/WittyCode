# --------------------------------------------------------------------------
# Info      :   Release the presentation resources of a detached tab.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   A released tab has no remaining media lease, pending queue watcher or display writer.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from desktop.localization.messages import message
from core.session.binding.identity import row_id
from core.session.state import SessionState


class TabRelease:
    def __init__(
        self, display, listings, sidebar, *, retire, close_media, publish_tabs, notice, closing
    ):
        self.display, self.listings, self.sidebar = display, listings, sidebar
        self.retire, self.close_media, self.publish_tabs = retire, close_media, publish_tabs
        self.notice, self.closing = notice, closing

    def disconnected(self, conv) -> None:
        if conv.queue:  # the tab goes with the session: the messages must not go with it unsaid
            key = "queue.unconnected" if len(conv.queue) == 1 else "queue.unconnected_many"
            items = message("common.clause").join(
                m.text or message("queue.attachments") for m in conv.queue
            )
            self.notice(message(key, items=items))
            conv.queue.clear()
        self._release(conv)

    def _release(self, conv) -> None:
        self.retire(conv.controller)
        self.close_media(conv.cid)
        controller = conv.controller
        native = getattr(controller, "session_id", None)
        active = getattr(controller, "active_at", None)
        if conv.in_history and native and active:
            row = row_id(conv.engine, native)
            self.listings.remember_activity(row, active)
        conv.queue.stop_waiting()
        self.display.release(
            conv.cid,
            save=conv.controller.state is not SessionState.RUNNING and not self.closing(),
        )
        self.sidebar.schedule(conv.project, reload=True)
        self.publish_tabs()

    def closed(self, conv) -> None:
        if conv.queue:
            self.notice(message("queue.closed", count=len(conv.queue)))
            conv.queue.clear()
        self._release(conv)
