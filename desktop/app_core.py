# --------------------------------------------------------------------------
# Info      :   The application behind the React page: what the page asks for, and what it is told…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The application behind the React page: what the page asks for, and what it is told when things change.

The event loop has no GUI toolkit. Platform supplies dialogs and media services; the Electron host owns its window.

Concepts
- A *conversation* is what one tab shows. Its controller is the engine's session (WittyCode's own loop, or Devin); when
  the user picks a model of the other engine the conversation gets a new controller that continues the same transcript,
  and the earlier text is handed over with the next message (``core/handoff``). The conversation id (``cid``) stays.
- Sidebar rows are saved sessions (native ids) plus open conversations (cids); a saved session that is open is shown once.

Calls (page -> here) are ``call(method, params)``; events (here -> page) are listed in ``desktop/frontend/protocol.ts``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from operator import attrgetter
from functools import cached_property, partial
from pathlib import Path
from typing import Any

from desktop.setting.extension_panel import ExtensionPanel
from desktop.ui.display_cache import DisplayCache
from desktop.ui.history_pages import HistoryPages
from desktop.ui.composer import ComposerPanel, ComposerSend
from core.session.submission import SessionSubmission
from core.session.outbox import SessionOutbox
from core.session.delivery import InputRefused, SessionDelivery
from desktop.setting.preferences import Preferences
from desktop.setting.model_menu import ModelMenu
from desktop.setting.binding_models import BindingModels
from core.session.lifetime import SessionLifetime
from desktop.setting.session_choices import SessionChoices
from desktop.setting.fusion_panel import FusionPanel
from core.session.conversation_history import (
    ConversationHistory,
    HistoryUnavailable,
)
from core.fusion.profile_refresh import ProfileRefresh
from core.session.engines import EngineUnavailable, SessionEngines
from desktop.setting.factory_panel import FactoryPanel
from desktop.ui.project_panel import ProjectPanel
from desktop.core.llm.backend import is_api_model
from core.provider.grok import GrokSubscription
from desktop.ui.file_panel import FilePanel, PreviewScope
from desktop.ui.platform import AppError, Platform
from core.session import goal as goals
from desktop.core import customization
from core.session import title as session_title
from core.extension import skills
from desktop.errors import error_text
from desktop.setting.provider_panel import ProviderPanel
from desktop.setting.devin_panel import DevinPanel
from desktop.setting.grok_panel import GrokPanel
from desktop.setting.plan_panel import PlanPanel
from desktop.import_panel import ImportPanel
from desktop.memory_panel import MemoryPanel
from desktop.memory_view import MemoryBridge
from core.memory.curator import Curator
from core.session.switch_intent import SelectionError, staged_sources
from core.session.registry import ResumeError, SessionRegistry
from core.session.messages import (
    DeliveryRejected,
    DeliveryUncertain,
)
from core.session.goal_execution import GoalExecution
from core.session.state import SessionState
from core.harness.backend_change import BackendChange
from core.harness.switcher import BackendSwitcher
from desktop.setting.model_handoff import ModelHandoff, engine_label
from core.fusion.expert_catalog import CatalogSource
from desktop.setting.expert_panel import ExpertPanel
from workspace.project import ProjectError, Workspace
from core.session.turn import TurnStatus
from desktop.ui.history_panel import HistoryPanel
from desktop.ui.session_presentation import SessionPresentation
from desktop.ui.session_tabs import SessionTabs, SessionTab
from core.session.saved_execution import SavedExecution
from desktop.ui.sidebar_listings import SidebarListings
from desktop.ui.browse_session import BrowseSession
from core.session.identity import row_id
from desktop.sidebar import Sidebar
from desktop.ui.session_rows import SessionRows, open_rows

log = logging.getLogger("desktop.app")

FLUSH_SECONDS = 0.04
QUEUE_SECONDS = 180.0
"""How long a message typed while a session connects waits for it."""
ACTIVITY_STEP = 10.0
"""A running turn updates its displayed activity age at most this often, in seconds. Activity never changes row order."""
EVICTION_NOTICE = "已自动关闭最久未使用的会话"
OWN_ENGINE = "chatgpt"
"""WittyCode's own agent loop: ChatGPT Plan's models and the API providers' (``core/chatgpt``, ``core/harness``)."""


class AppCore:
    def __init__(
        self,
        preferences: Preferences,
        platform: Platform,
        *,
        engines: SessionEngines,
        providers: Any = None,
        emit: Callable[[str, dict[str, Any]], None] | None = None,
        offline: bool = False,
        workspace: Workspace,
        menu: ModelMenu,
        title_sources: Mapping[str, Callable[[Any], session_title.TitleRequest]],
        plan_panel: PlanPanel,
        devin_panel: DevinPanel,
        factory_panel: FactoryPanel,
        profiles: ProfileRefresh,
        grok: GrokSubscription | None,
        experts: CatalogSource,
        display: DisplayCache,
        pages: HistoryPages,
        history: ConversationHistory,
        extensions: ExtensionPanel,
        memory: MemoryBridge | None,
    ) -> None:
        self.preferences = preferences
        self.settings = settings = preferences.settings
        self.profile_root = preferences.path.parent
        self.workspace = workspace
        self.platform = platform
        self.engines = engines
        self.factory = engines.get("factory")
        self.devin = engines.get("devin")
        self.chatgpt = engines.get(OWN_ENGINE)
        self.grok = grok
        self.grok_panel = GrokPanel(grok)
        self.extensions = extensions
        self.history = history
        self.curator: Curator | None = None
        self.providers = providers
        self.offline = offline
        self.display, self.pages = display, pages
        self.expert_panel = ExpertPanel(experts)
        page = emit or (lambda event, payload: None)

        def emit_and_remember(event: str, payload: dict[str, Any]) -> None:
            if event == "accounts":
                self.display.index.remember_accounts(payload)
            page(event, payload)

        self.emit: Callable[[str, dict[str, Any]], None] = emit_and_remember

        self.memory_panel = MemoryPanel(
            memory,
            lambda state: self.emit("memory", state),
            lambda work: self._spawn(work, quiet=True),
        )
        self.menu, self.catalog = menu, menu.catalog
        self.sessions = SessionRegistry[SessionTab]()
        self.switcher = BackendSwitcher(
            lambda handle: self._spawn(handle.close(), quiet=True),
            bound=lambda handle: not self.sessions.available(handle),
        )
        self.sidebar = Sidebar(
            self.workspace,
            settings,
            open_rows=partial(open_rows, self.sessions),
            emit=lambda name, data: self.emit(name, data),
            save=self.preferences.save,
            reload=lambda folder: self._spawn(self.listings.reload(folder), quiet=True),
        )

        self.rows = SessionRows(
            self.sessions,
            self.sidebar,
            preferences,
            close=lambda session: self.lifetime.close(session),
            changed=self._changed_tab,
            cache=self._mark_cache_dirty,
        )
        self.handoff = ModelHandoff(
            BackendChange(
                self.sessions, engines, self.switcher, history, preferences.storage.meter
            ),
            menu,
            row=attrgetter("row"),
            title=self.rows.title,
            identity=preferences.rebind,
            global_rules=lambda: customization.global_instructions(self.profile_root),
            changed=self._binding_changed,
            published=self._publish_handoff,
        )
        self.binding_models = BindingModels(
            self.sessions,
            menu,
            prompts=lambda session: self.views.prompts(session),
            handoff=self.handoff,
            changed=self._binding_changed,
            notice=self.say,
        )
        self.choices = SessionChoices(
            self.binding_models,
            carry=self.handoff.carry,
            row=attrgetter("row"),
            flush=self._schedule_flush,
            closing=lambda: self._shutting_down,
            opening_timeout=QUEUE_SECONDS,
        )
        self.fusion_panel = FusionPanel(
            self.sessions,
            menu,
            check_switch=self.binding_models.require_idle,
            compact=self.handoff.compact,
            changed=self._binding_changed,
        )

        def publish_projects() -> None:
            self.preferences.save()
            self.emit("settings", {"settings": self.preferences.view()})

        self.import_panel = ImportPanel(
            self.workspace,
            projects_changed=publish_projects,
            reload=partial(self.sidebar.schedule, reload=True),
            memory_state=lambda: self.memory_panel.require_view().state(),
        )
        self.listings = SidebarListings(
            self.sidebar,
            factory=getattr(self.factory, "list_sessions", None),
            devin=getattr(self.devin, "list_sessions", None),
            own=getattr(self.chatgpt, "list_sessions", None),
            has_api=self._has_api_models,
            model=lambda engine, model: self.catalog.page_id(engine, model),
            include_devin=self.rows.include_native,
            cache=display.index.remember_rows,
            staged_sources=partial(staged_sources, history),
        )
        self._tasks: set[asyncio.Future[Any]] = set()
        self.profiles, self.factory_panel = profiles, factory_panel
        self.provider_panel = ProviderPanel(
            providers,
            settings,
            offline=offline,
            save_preferences=self.preferences.save,
            catalog_changed=self.menu.schedule,
            new_models=lambda added: self._spawn(profiles.added(added), quiet=True),
            read_error=lambda error: self.say(f"读取 API Provider 失败：{error_text(error)}"),
        )
        self._flush_handle: asyncio.TimerHandle | None = None
        self.views = SessionPresentation(
            lambda: self.catalog,
            display.index,
            lambda item: self.platform.thumbnail(item),
            title=self.rows.title,
            pinned=lambda key: key in settings.pinned_sessions,
        )
        self.history_panel = HistoryPanel(
            self.sessions, self.views, pages, lambda name, data: self.emit(name, data)
        )
        self.delivery = SessionDelivery(
            self.sessions,
            title_sources,
            refresh=self.binding_models.refresh_team,
            check_speed=menu.check_saved_speed,
            title_started=self._flush,
            title_ready=self._preview_title,
            title_discarded=lambda session: self.sidebar.schedule(session.project),
        )
        self.composer = ComposerPanel(
            self.sessions,
            platform,
            describe=self.views.attachment,
            emit=lambda event, payload: self.emit(event, payload),
            flush=self._schedule_flush,
            notice=self.say,
            expedite=lambda session, item: self.delivery.expedite(
                session, item, wake=self.outbox.pump
            ),
        )
        self.outbox = SessionOutbox(
            self.sessions,
            self.delivery,
            timeout=QUEUE_SECONDS,
            spawn=lambda work: self._spawn(work, quiet=True),
            returned=self.composer.undelivered,
            settled=self.composer.returned,
            recorded=self._start_title,
            changed=self._changed_tab,
            follow=lambda session, source: self._follow_queue(session, source),
            closing=lambda: self._shutting_down,
        )
        self.lifetime = SessionLifetime(
            self.sessions,
            engines,
            limit=lambda: settings.max_open_sessions,
            evictable=SessionTab.can_close_for_space,
            evicted=self.say,
            detached=self._closed_tab,
            closing=lambda: self._shutting_down,
        )
        self.project_panel = ProjectPanel(
            self.workspace,
            platform,
            self.sessions,
            self.lifetime,
            menu,
            self.listings,
            save=preferences.save,
            publish=self.sidebar.publish,
            spawn=lambda work: self._spawn(work, quiet=True),
        )
        self.saved_execution = SavedExecution(
            self.sessions,
            engines,
            history,
            links=lambda: settings.session_links,
            retire=self.switcher.forget,
        )
        self.tabs = SessionTabs(
            self.sessions,
            history,
            pages,
            self.sidebar,
            self.views,
            reserve=self.lifetime.reserve,
            admission=self.workspace.admission,
            sync_key=self.rows.sync_key,
            emit=lambda name, data: self.emit(name, data),
            activate=self.saved_execution.activate,
            activated=self._handle_event,
            flush=self._flush,
        )
        self.goal_execution = GoalExecution(
            self.sessions,
            self.delivery,
            apply_pending=self.choices.apply_pending,
            mode=lambda session: self.catalog.binding_settings(session).get("mode"),
            spawn=lambda work: self._spawn(work, quiet=True),
            changed=self._changed_tab,
            unconfirmed=lambda session: session.frame.activity.discard_completion(),
            titled=self._start_title,
            released=self.outbox.released,
        )
        self.composer.commands["session.send"] = ComposerSend(
            self.sessions,
            SessionSubmission(
                self.sessions,
                self.delivery,
                apply_pending=self.choices.apply_pending,
                settle=self.outbox.settle,
                dispatched=self.outbox.record,
                queued=self.outbox.queued,
            ),
            activate=self.tabs.activate,
            show=self._flush,
            changed=self._schedule_flush,
            restore=self.composer.restore,
            notice=self.say,
            closing=lambda: self._shutting_down,
        )
        self._shutting_down = False

        self.plan_panel, self.devin_panel = plan_panel, devin_panel
        self.engines.listen(self._on_event)
        if self.grok is not None:
            self.grok.on_models_changed = self.menu.schedule

    # ------------------------------------------------------------------ plumbing

    def _spawn(self, coroutine: Awaitable[Any], *, quiet: bool = False) -> asyncio.Future[Any]:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)

        def done(finished: asyncio.Future[Any]) -> None:
            self._tasks.discard(finished)
            if finished.cancelled():
                return
            error = finished.exception()
            if error is not None:
                log.error("background task failed", exc_info=error)
                if not quiet:
                    self.say(f"操作失败：{error_text(error)}")

        task.add_done_callback(done)
        return task

    def say(self, text: str) -> None:
        self.emit("notice", {"text": text})

    def _preview_scope(self, cid: str) -> PreviewScope:
        conv = self._conversation(cid)
        return PreviewScope(
            conv.project, lambda: not self._shutting_down and self.sessions.get(cid) is conv
        )

    @cached_property
    def file_panel(self) -> FilePanel:
        return FilePanel(self.platform, self._preview_scope, self.emit)

    async def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        panels = {
            **dict.fromkeys(("settings", "sounds", "storage", "models"), self.preferences),
            "files": self.file_panel,
            "attachments": self.composer,
            "memory": self.memory_panel,
            "import": self.import_panel,
            "providers": self.provider_panel,
            "chatgpt": self.plan_panel,
            "devin": self.devin_panel,
            "factory": self.factory_panel,
            "grok": self.grok_panel,
            "experts": self.expert_panel,
            "fusion": self.fusion_panel,
            **dict.fromkeys(
                ("connections", "connectors", "marketplace", "customization"), self.extensions
            ),
        }
        panel = panels.get(method.partition(".")[0])
        handler = (
            panel.commands.get(method)
            if panel is not None
            else self.sidebar.commands.get(method)
            or self.rows.commands.get(method)
            or self.project_panel.commands.get(method)
            or self.history_panel.commands.get(method)
            or self.composer.commands.get(method)
            or self.tabs.commands.get(method)
            or self.choices.commands.get(method)
            or getattr(self, "_m_" + method.replace(".", "_"), None)
        )
        if handler is None:
            raise AppError(f"没有这个操作：{method}")
        try:
            args = dict(params or {})
            if method in {
                "session.compact",
                "session.choose",
                "session.approvePlan",
                "fusion.transferExpert",
                "fusion.changeMain",
                "fusion.authorizeModel",
                "fusion.updateBudget",
                "fusion.resumeExpert",
            }:
                conv = self.sessions.get(args.get("id"))
                if conv is not None and isinstance(conv.controller, BrowseSession):
                    await self.tabs.activate(conv)
            return await handler(args)
        except EngineUnavailable as error:
            raise AppError(
                {
                    "devin": "没有找到 Devin 命令行：先在「设置 → 账号与模型」里安装并登录。",
                    "factory": "这个版本未提供 Factory CLI 兼容。",
                    OWN_ENGINE: "WittyCode 自己的代理循环在这个版本里不可用。",
                }.get(str(error), "所选引擎不可用。")
                if not self._shutting_down
                else "应用正在退出，未打开会话。"
            ) from error
        except (
            ProjectError,
            SelectionError,
            InputRefused,
            DeliveryUncertain,
            ResumeError,
            HistoryUnavailable,
        ) as error:
            raise AppError(str(error)) from error

    # ------------------------------------------------------------------ settings and payloads

    # ------------------------------------------------------------------ models and accounts

    def _models_changed(self, refresh_profiles: bool) -> None:
        self.display.index.remember_models(self.catalog)
        for conv in self.sessions.values():
            conv.dirty = True
        self._schedule_flush()
        if refresh_profiles:
            self._spawn(self.profiles.startup(self.menu.profile_candidates()), quiet=True)

    def reload_projects(self) -> None:
        for folder in self.workspace.projects:
            self._spawn(self.listings.reload(folder), quiet=True)

    # ------------------------------------------------------------------ the cache

    def _mark_cache_dirty(self, conv: SessionTab) -> None:
        if not isinstance(conv.controller, BrowseSession) and not self._shutting_down:
            self.display.mark(
                conv.cid,
                conv.row,
                partial(self.views.snapshot, conv),
                ready=conv.controller.state
                in (SessionState.READY, SessionState.RUNNING, SessionState.DEAD),
            )

    # ------------------------------------------------------------------ init

    async def _m_app_init(self, params: dict[str, Any]) -> dict[str, Any]:
        self.file_panel.close()  # reloading the page may skip the old player's React cleanup
        index = self.display.index
        first_init = index.load(self.display.primary)
        if first_init:
            cached = index.cached_rows(self.workspace.contains)
            await asyncio.gather(
                *(self.listings.reload(folder, cached=rows) for folder, rows in cached.items())
            )
            if not self.catalog.models:
                grok_ids = (
                    {spec.id for spec in self.grok.specs()} if self.grok is not None else set()
                )
                self.menu.restore(index.cached_models(grok_ids))
        for conv in self.sessions.values():
            conv.frame.reload()
            conv.dirty = True
            conv.inspector.window.reset()
        self._schedule_flush()
        for folder in list(self.workspace.projects):
            self._spawn(self.listings.reload(folder), quiet=True)
        self.menu.schedule(startup=True, refresh_profiles=first_init and not self.offline)
        devin = (
            index.cached_devin(self.settings.devin_enabled) if self.devin is not None else None
        ) or {
            "cli": "found" if self.devin is not None else "missing",
            "auth": "checking" if self.devin is not None else "signed-out",
            "enabled": self.settings.devin_enabled,
        }
        memory = await self.memory_panel.initialize()
        return {
            "version": 1,
            "memory": memory,
            **self.sidebar.snapshot(),
            "tabs": list(self.sessions),
            "models": self.catalog.models,
            "defaults": self.menu.defaults(),
            "settings": self.preferences.view(),
            "devin": devin,
            "chatgpt": self.plan_panel.snapshot(),
            "providers": self.provider_panel.rows(),
            "maximized": False,  # Electron supplies its native state in the app.init reply.
            "offline": self.offline,
        }

    # ------------------------------------------------------------------ conversations: events from the engines

    def _on_event(self, controller: Any, kind: str) -> None:
        if self._shutting_down or self.switcher.retired(controller):
            return
        try:
            self._handle_event(controller, kind)
        except Exception:
            log.exception("handling %s of a session failed", kind)

    def _handle_event(self, controller: Any, kind: str) -> None:
        conv = self.sessions.for_handle(controller)
        if conv is None and self.sessions.restoring(
            getattr(controller, "engine", OWN_ENGINE), getattr(controller, "session_id", None)
        ):
            return  # only publish after the complete execution restore succeeds
        if conv is None and self.switcher.capture(controller):
            return
        if kind == "evicted":
            if conv is not None:
                self.say(controller.eviction_notice)
            return
        if conv is None:
            if controller.state is SessionState.CLOSED:
                return
            conv = self.tabs.adopt(controller)
        if not conv.switching:
            conv.ledger.observe(controller, partial(self.catalog.page_id, conv.engine))
            if run := getattr(controller, "run", ""):
                self.memory_panel.note_run(
                    run, conv.engine, controller.session_id or "", controller.title, conv.project
                )
        if controller.state is SessionState.CLOSED:
            self._drop(conv, controller)
            return
        if controller.state is not SessionState.OPENING:
            conv.opening_row = None
        status = conv.first_dispatch()
        if status == "retained":
            self.rows.retained(conv)
        elif status == "unsent":
            self.delivery.discard_title(conv)
        self.rows.sync_key(conv)
        conv.restore_prefix()
        conv.dirty = True
        if conv.frame.activity.observe(
            controller, awaiting_plan=self.delivery.awaiting_plan(controller)
        ):
            self.rows.promote(conv)
        if kind == "fusion_title":
            self.rows.remember_title(conv, conv.row, controller.title)
        elif kind == "state":
            self.sidebar.schedule(conv.project, reload=controller.state is SessionState.READY)
        elif (
            controller.state is SessionState.RUNNING
            and time.time() - controller.active_at >= ACTIVITY_STEP
        ):
            # A long turn is conversation too: keep its displayed activity age current without changing its position.
            controller.active_at = time.time()
            self.sidebar.schedule(conv.project)
        if kind == "steer":
            self.composer.unadopted(conv)
        if controller.state is SessionState.RUNNING:
            conv.queue.ran = True
        elif conv.queue or conv.queue.ran:
            asyncio.get_running_loop().call_soon(self._follow_queue, conv, controller)
        self._schedule_flush()

    def _drop(self, conv: SessionTab, controller: Any) -> None:
        if conv.controller is not controller or conv.switching or not self.sessions.release(conv):
            return
        if conv.queue:  # the tab goes with the session: the messages must not go with it unsaid
            if len(conv.queue) == 1:
                self.say(f"没有连上，这条消息没有发出：{conv.queue[0].text or '（只有附件）'}")
            else:
                self.say(
                    "没有连上，这些消息没有发出："
                    + "；".join(m.text or "（只有附件）" for m in conv.queue)
                )
            conv.queue.clear()
        self._detach_tab(conv)

    def _detach_tab(self, conv: SessionTab) -> None:
        self.switcher.forget(conv.controller)
        self.file_panel.close_session(conv.cid)
        controller = conv.controller
        native = getattr(controller, "session_id", None)
        active = getattr(controller, "active_at", None)
        if conv.in_history and native and active:
            row = row_id(conv.engine, native)
            self.listings.remember_activity(row, active)
        conv.queue.stop_waiting()
        self.display.release(
            conv.cid,
            save=conv.controller.state is not SessionState.RUNNING and not self._shutting_down,
        )
        self.sidebar.schedule(conv.project, reload=True)
        self.tabs.publish()

    # ------------------------------------------------------------------ conversations: what the page is told

    def _schedule_flush(self) -> None:
        if self._flush_handle is None and not self._shutting_down:
            self._flush_handle = asyncio.get_running_loop().call_later(
                FLUSH_SECONDS, self._flush_all
            )

    def _flush_all(self) -> None:
        self._flush_handle = None
        if self._shutting_down:
            return
        for conv in list(self.sessions.values()):
            if conv.dirty:
                try:
                    self._flush(conv)
                except Exception:
                    log.exception("sending a session to the page failed")

    def _flush(self, conv: SessionTab) -> None:
        conv.dirty = False
        try:
            mark, capture = self.views.present(conv, self.emit)
        except Exception:
            conv.dirty = True
            raise
        if sound := conv.frame.activity.published(
            conv.controller,
            mark,
            (p.id for p in self.views.prompts(conv)) if mark == "attention" else (),
            muted=self._shutting_down or conv.switching,
        ):
            self.preferences.audio.notify(sound)
        if capture or self.display.dirty(conv.cid):
            self._mark_cache_dirty(conv)
        self.history_panel.flush(conv)

    def _has_api_models(self) -> bool:
        """Whether the model list holds a model of an API provider: it runs in the same engine as the ChatGPT plan's models, so
        that engine's saved conversations are listed for it even when the plan is switched off."""
        return self.catalog is not None and any(
            model.get("engine") == "chatgpt" for model in self.catalog.models
        )

    def _conversation(self, cid: str) -> SessionTab:
        conv = self.sessions.get(cid)
        if conv is None:
            raise AppError("这个会话已经关闭。")
        return conv

    def _closed_tab(self, conv: SessionTab) -> None:
        if conv.queue:
            self.say(f"已关闭会话，{len(conv.queue)} 条排队的消息没有发出。")
            conv.queue.clear()
        self._detach_tab(conv)

    async def _m_session_close(self, params: dict[str, Any]) -> None:
        await self.lifetime.close(self._conversation(params["id"]))

    async def _m_session_stop(self, params: dict[str, Any]) -> None:
        conv = self._conversation(params["id"])
        if conv.preparation.cancel():
            return
        if conv.controller.busy:
            self._spawn(conv.controller.interrupt())
        elif cancel := getattr(conv.controller, "cancel_waiting_fusion", None):
            if cancel() and conv.goals.active is not None:
                self.goal_execution.pause(conv, "目标已取消，未标记完成。")

    async def _m_session_reconnect(self, params: dict[str, Any]) -> None:
        cid, _, agent_id = params["id"].partition("::")
        conv = self._conversation(cid)
        if agent_id:
            await self.history_panel.prepare_expert(conv, agent_id)
            return
        if isinstance(conv.controller, BrowseSession):
            await self.tabs.prepare(
                conv, inspect=None if self.offline else self.saved_execution.inspect
            )
        elif conv.controller.state is SessionState.DEAD:
            self._spawn(conv.controller.reconnect())

    # ------------------------------------------------------------------ commands typed with a slash

    async def _m_session_compact(self, params: dict[str, Any]) -> dict[str, Any]:
        """``/compact``: the conversation so far becomes a summary now, by the engine's own means (the own loop writes it);
        the controller runs it as a turn the page shows."""
        conv = self._conversation(params["id"])
        start = getattr(conv.controller, "start_compaction", None)
        if start is None:
            return {
                "ok": False,
                "text": f"{engine_label(conv.engine, None)} 没有提供手动压缩：它自己管上下文。",
            }
        if not any(
            turn.user_block is not None and turn.status is TurnStatus.DONE
            for turn in conv.controller.transcript.turns
        ):
            return {"ok": False, "text": "还没有对话可以压缩。"}
        if conv.queue:
            return {"ok": False, "text": "还有排队的消息没有发出：它们发完后再压缩。"}
        if conv.goals.active is not None:
            return {
                "ok": False,
                "text": "目标还在进行：先用「/goal off」取消它，或等它结束，再压缩。",
            }
        problem = start()
        if problem:
            return {"ok": False, "text": problem}
        conv.dirty = True
        self._schedule_flush()
        return {"ok": True, "text": ""}

    async def _m_session_goal(self, params: dict[str, Any]) -> dict[str, Any]:
        conv = self._conversation(params["id"])
        text = str(params.get("text", "")).strip()
        if not text:
            return {"ok": False, "text": "用法：/goal 目标，例如 /goal 让所有测试通过。"}
        if text.lower() not in goals.STOP_WORDS:
            conv.selection.require_readable()
        await self.tabs.activate(conv)
        try:
            if text.lower() in goals.STOP_WORDS:
                changed = self.goal_execution.clear(conv)
                return {"ok": True, "text": "目标已取消。" if changed else "现在没有进行中的目标。"}
            await self.goal_execution.start(conv, text)
        except (DeliveryRejected, AppError) as error:
            return {"ok": False, "text": str(error)}
        except asyncio.CancelledError:
            if self._shutting_down:
                raise
            return {"ok": False, "text": "准备已停止，目标没有启动。"}
        return {"ok": True, "text": ""}

    async def _m_skills_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """The skills and custom commands the message box offers after a slash, for the project of a conversation (``id``) or a
        project (``projectId``); read from the files every time, so a skill made a moment ago is there."""
        project = ""
        if params.get("id"):
            project = self._conversation(params["id"]).project
        elif params.get("projectId"):
            project = str(params["projectId"])
        if not project:
            project = self.workspace.recent or str(Path.home())
        items = await asyncio.to_thread(
            skills.listing, project, connections=self.extensions.connections
        )
        return {"items": items}

    # ------------------------------------------------------------------ messages

    def _start_title(self, conv: SessionTab, question: str) -> None:
        """Only existing, unnamed Fusion sessions use the optional legacy path."""
        controller = conv.controller
        if not conv.in_history or getattr(controller, "_fusion", None) is None:
            return
        row = conv.row

        def unnamed() -> bool:
            return (
                not self._shutting_down
                and self.sessions.owns(conv)
                and conv.controller is controller
                and row not in self.settings.session_titles
                and session_title.is_default(self.rows.title(conv))
            )

        if unnamed() and question.strip() and not controller.fusion_title_attempted:
            controller.prepare_fusion_title(question, unnamed)

    def _preview_title(self, conv: SessionTab) -> None:
        self._flush(conv)
        self.sidebar.publish()

    async def _m_session_approvePlan(self, params: dict[str, Any]) -> dict[str, Any]:
        conv = self._conversation(params["id"])
        plan_id = params.get("planId")
        approve = getattr(conv.controller, "approve_plan", None)
        if (
            conv.switching
            or conv.queue
            or conv.composer.attachments
            or not isinstance(plan_id, str)
            or approve is None
        ):
            return {"ok": False}
        return {"ok": bool(approve(plan_id))}

    def _follow_queue(self, conv: SessionTab, controller) -> None:
        """The state of the conversation changed with messages waiting (or a turn that has just ended)."""
        settled = self.delivery.follow(conv, controller)
        if settled is None:
            return
        previous_goal = conv.goals.active
        self.composer.returned(conv, settled)
        if settled.disconnected:
            return
        if settled.ended:
            self._curate(conv)
        if conv.queue:
            self.outbox.pump(conv)
        elif settled.ended:
            self.goal_execution.advance(conv)
        if not self._shutting_down and conv.frame.activity.settled(
            conv, had_goal=previous_goal is not None
        ):
            conv.dirty = True
            self._schedule_flush()

    async def _m_session_answerPermission(self, params: dict[str, Any]) -> dict[str, Any]:
        conv = self._conversation(params["id"])
        agent_id = params.get("agentId")
        if agent_id:  # a sub-agent's approval, shown in the side panel
            answer = getattr(conv.controller, "answer_agent_permission", None)
            return {
                "ok": bool(answer and answer(str(agent_id), params["promptId"], params["value"]))
            }
        return {"ok": conv.controller.answer_permission(params["promptId"], params["value"])}

    async def _m_session_answerQuestion(self, params: dict[str, Any]) -> dict[str, Any]:
        conv = self._conversation(params["id"])
        agent_id = params.get("agentId")
        if agent_id:
            answer = getattr(conv.controller, "answer_agent_question", None)
            return {
                "ok": bool(
                    answer and answer(str(agent_id), params["promptId"], params.get("answers"))
                )
            }
        return {"ok": conv.controller.answer_question(params["promptId"], params.get("answers"))}

    def _publish_handoff(self, conv: SessionTab, old, settings, history, notice) -> None:
        conv.inspector.select(None)
        conv.requested = dict(settings)
        if conv.in_history:
            if old.session_id:
                conv.hidden.add(old.session_id)
            conv.sidebar_key = conv.row
            conv.history = history
        self.sidebar.publish()
        conv.frame.forget()
        conv.dirty = True
        self._flush(conv)
        self.say(notice)

    def _binding_changed(self, conv: SessionTab) -> None:
        conv.ledger.observe(conv.controller, partial(self.catalog.page_id, conv.engine))
        self._changed_tab(conv)

    def _changed_tab(self, conv):
        if self.sessions.owns(conv):
            conv.dirty = True
            self._schedule_flush()

    def _curate(self, conv: SessionTab) -> None:
        """A turn has just ended: show the curator what was said (once per turn, and only a turn that went well)."""
        if getattr(conv.controller, "_fusion", None) is not None:
            return  # Do not make an unbudgeted side-model call from a Fusion session.
        curator = self.curator
        turns = conv.controller.transcript.turns
        if curator is None or not turns or self._shutting_down:
            return
        controller = conv.controller
        native = getattr(controller, "session_id", None) or ""
        exchange = conv.memory_capture.observe(
            turns[-1],
            permitted=not (
                conv.engine == "chatgpt" and is_api_model(str(getattr(controller, "model", "")))
            ),
            engine=conv.engine,
            project=conv.project,
            title=controller.title,
            row=row_id(conv.engine, native) if native else "",
            key=conv.cid,
        )
        if exchange is not None and curator.worth_asking(exchange):
            self._spawn(curator.consider(exchange), quiet=True)

    async def _devin_path_changed(self) -> None:
        """A new Devin program: read its account and models again, and drop the old process unless sessions use it."""
        stopped = await self.devin.path_changed()
        if not stopped:
            self.say(
                "Devin 的路径已改：已打开的 Devin 会话还在用原来的程序，把它们关掉之后新路径才会生效。"
            )
        self.emit("accounts", {"devin": await self.devin_panel.account({})})
        self.menu.schedule()

    # ------------------------------------------------------------------ the window and the system

    async def _m_shell_openExternal(self, params: dict[str, Any]) -> None:
        url = str(params.get("url", ""))
        if url.startswith(("http://", "https://", "mailto:")):
            self.platform.open_url(url)

    # ------------------------------------------------------------------ shutdown

    @property
    def order(self) -> list[SessionTab]:
        """Presentation order, derived from live registrations rather than a second mutable list."""
        return list(self.sessions.values())

    def busy(self) -> list[SessionTab]:
        return [c for c in self.sessions.values() if c.controller.busy]

    async def shutdown(self) -> None:
        """Close every session (consumers are cancelled first) and stop talking to the page."""
        self._shutting_down = True
        self.preferences.audio.closed = True
        self.devin_panel.close()
        self.plan_panel.close()
        self.listings.close()
        self.sidebar.close()
        self.memory_panel.close()
        self.engines.stop()
        try:
            await self._stop_consumers()
        finally:
            await self.engines.close()

    async def _stop_consumers(self) -> None:
        try:
            await self.display.flush(close=True)
        except Exception:
            log.exception("could not save session snapshots during shutdown")
        self.file_panel.close()
        if self.grok is not None:
            await self.grok.cancel_login()
        await self.extensions.close()
        if self._flush_handle is not None:
            self._flush_handle.cancel()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            _, pending = await asyncio.wait(list(self._tasks), timeout=10)
            if pending:
                log.warning("%d application tasks did not finish during shutdown", len(pending))
