# --------------------------------------------------------------------------
# Info      :   Open saved tabs on local history and publish changes to their reading windows.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A tab carries display state; only an explicit execution request may promote its read-only handle.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from functools import partial

from core.memory.turn_capture import TurnCapture
from core.session.identity import ROW_PREFIXES, SavedAddress
from core.session.live import LiveSession
from core.session.state import SessionState
from core.session.switch_intent import SwitchIntent
from desktop.sidebar import SavedRow
from desktop.ui.browse_session import BrowseSession
from desktop.ui.composer import ComposerDraft
from desktop.ui.expert_history import ExpertHistory
from desktop.ui.platform import AppError
from desktop.ui.session_presentation import PageFrame
from desktop.ui.sidebar_listings import aware
from workspace.project import normalize_folder, same_folder


@dataclass(eq=False)
class SessionTab(LiveSession):
    requested: dict[str, str] = field(default_factory=dict)
    hidden: set[str] = field(default_factory=set)
    frame: PageFrame = field(default_factory=PageFrame)
    composer: ComposerDraft = field(default_factory=ComposerDraft)
    dirty: bool = True
    sidebar_key: str = ""
    sidebar_active_at: float = 0.0
    opening_row: SavedRow | None = None
    memory_capture: TurnCapture = field(default_factory=TurnCapture)
    inspector: ExpertHistory = field(default_factory=ExpertHistory)

    def can_close_for_space(self) -> bool:
        return (
            self.evictable()
            and not self.composer.attachments
            and not (isinstance(self.controller, BrowseSession) and self.controller.lock.locked())
        )


class SessionTabs:
    def __init__(
        self,
        sessions,
        history,
        pages,
        sidebar,
        views,
        *,
        reserve,
        emit,
        activate,
        activated,
        flush,
    ):
        self._sessions, self._history, self._pages = sessions, history, pages
        self._sidebar, self._views = sidebar, views
        self._reserve, self._emit, self._activated, self._flush = reserve, emit, activated, flush
        self._activate = activate
        self._opening = asyncio.Lock()
        self.commands = {"session.openSaved": self.open}

    def publish(self, *, select=None):
        self._emit("tabs", {"tabs": list(self._sessions), "select": select})
        self._sidebar.publish()

    def sync_key(self, tab):
        if tab.switching or not tab.in_history:
            return
        key = tab.row or tab.sidebar_key or tab.cid
        if key != tab.sidebar_key:
            previous, tab.sidebar_key = tab.sidebar_key, key
            self._sidebar.replace_key(previous, key, tab.created_at)

    def adopt(self, controller):
        folder = normalize_folder(controller.project)
        tab = SessionTab(
            self._sessions.next_id(),
            controller,
            folder,
            SwitchIntent(folder, self._history),
            sidebar_active_at=controller.active_at,
        )
        saved = next((r for r in self._sidebar.saved_for(folder) if r.id == tab.row), None)
        tab.in_history = saved is not None
        if controller.state is SessionState.OPENING:
            tab.opening_row = saved
        tab.created_at = self._sidebar.settings.session_created.get(tab.row) or (
            aware(saved.created).timestamp() if saved and saved.created else tab.created_at
        )
        requested = self._sessions.register(tab)
        if requested is not None:
            tab.requested = requested
        self.sync_key(tab)
        self.publish(select=tab.cid if requested is not None else None)
        return tab

    async def open(self, params):
        settings = self._sidebar.settings
        address = SavedAddress.capture(settings.session_links, params["id"])
        row, folder = address.row, normalize_folder(params["projectId"])

        def check():
            if not address.current(settings.session_links):
                raise AppError("此记录不是已提交的会话绑定，请从项目列表打开当前会话。")

        async with self._opening:
            check()
            for tab in self._sessions.values():
                if same_folder(tab.project, folder) and row in (tab.cid, tab.row, *tab.hidden):
                    return {"id": tab.cid}
            engine = next((k for k, prefix in ROW_PREFIXES.items() if row.startswith(prefix)), None)
            if engine is None:
                raise AppError("无法识别此会话的引擎。")
            selection = SwitchIntent(folder, self._history)
            source = await asyncio.to_thread(selection.restore, row, aliases=address.predecessors)
            check()
            if source and source not in address.predecessors:
                raise AppError("此记录不是已提交的会话绑定，请从项目列表打开当前会话。")
            saved = next(
                (entry for entry in self._sidebar.saved_for(folder) if entry.id == row), None
            )
            disk = await self._pages.read(row, folder)
            check()
            if disk is None and saved is None:
                raise AppError("当前项目中没有可读取的会话。")
            async with self._reserve({}, check=check) as transcript:
                active = (
                    saved.modified.timestamp()
                    if saved
                    else disk.page.meta.get("activeAt")
                    or disk.page.meta.get("modified_at")
                    or time.time()
                )
                view = BrowseSession(
                    folder,
                    engine,
                    row[len(ROW_PREFIXES[engine]) :],
                    params.get("title") or (saved.title if saved else ""),
                    active,
                    transcript=transcript,
                    predecessors=address.predecessors,
                )
                tab = SessionTab(
                    self._sessions.next_id(),
                    view,
                    folder,
                    selection,
                    in_history=True,
                    opening_row=saved,
                    created_at=settings.session_created.get(row) or active,
                    sidebar_key=row,
                    sidebar_active_at=active,
                )
                if disk is not None:
                    tab.frame.cached, tab.ledger = view.attach(
                        disk, self._views.catalog, self._views.index
                    )
                self._sessions.register(tab)
            self.publish(select=tab.cid)
            self._flush(tab)
            return {"id": tab.cid}

    async def activate(self, tab):
        view = tab.controller
        if not isinstance(view, BrowseSession):
            return
        async with view.lock:
            if not self._sessions.owns(tab):
                raise AppError("这个会话已经关闭。")
            if tab.controller is not view:
                if tab.controller is not view.promoted or not view.address.current(
                    self._sidebar.settings.session_links
                ):
                    raise AppError("会话绑定已改变，没有执行原请求。")
                return
            target = await self._activate(
                tab, view, view.address, keep_ledger=view.disk is not None
            )
            view.promoted = target
            tab.frame.turns.window.reset()
            tab.inspector.select(tab.inspector.agent)
            self._activated(target, "state")
            self._flush(tab)

    async def prepare(self, tab, *, inspect):
        view = tab.controller
        if not isinstance(view, BrowseSession) or view.disk is not None:
            return False

        def current():
            return self._sessions.for_handle(view) is tab and view.address.current(
                self._sidebar.settings.session_links
            )

        async with view.lock:
            if not current() or view.disk is not None:
                return False
            disk = await self._pages.prepare(
                view.address.row,
                view,
                meta=tab.frame.cached,
                current=current,
                encode=self._views.encode,
                inspect=partial(inspect, tab, view) if inspect is not None else None,
            )
            if disk is None or not current():
                return False
            tab.frame.cached, tab.ledger = view.attach(disk, self._views.catalog, self._views.index)
            self._flush(tab)
            return True
