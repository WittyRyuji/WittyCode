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

import logging
from collections.abc import Callable, Mapping
from operator import attrgetter
from functools import cached_property, partial
from typing import Any

from desktop.setting.extension_panel import ExtensionPanel
from desktop.ui.display_cache import DisplayCache
from desktop.ui.history_pages import HistoryPages
from desktop.ui.composer import ComposerPanel, ComposerSend
from core.session.submission import SessionSubmission
from core.session.outbox import SessionOutbox
from core.session.delivery import SessionDelivery
from desktop.setting.preferences import Preferences
from desktop.setting.model_menu import ModelMenu
from desktop.setting.binding_models import BindingModels
from core.session.lifetime import SessionLifetime
from desktop.setting.session_choices import SessionChoices
from desktop.setting.fusion_panel import FusionPanel
from core.session.conversation_history import ConversationHistory
from core.fusion.profile_refresh import ProfileRefresh
from core.session.engines import SessionEngines
from desktop.setting.factory_panel import FactoryPanel
from desktop.ui.project_panel import ProjectPanel
from core.provider.api import is_api_model
from core.provider.grok import GrokSubscription
from desktop.ui.file_panel import FilePanel, PreviewScope
from desktop.ui.platform import AppError, Platform, open_external
from core.session.run_control import RunControl
from core.session.events import SessionEvents
from desktop.ui.page_bootstrap import PageBootstrap
from desktop.ui.session_events import SessionPageEvents
from desktop.ui.page_updates import PageUpdates
from desktop.ui.service_lifetime import ServiceLifetime
from desktop.ui.command_bridge import CommandBridge
from desktop.ui.session_controls import SessionControls
from core.extension import customization
from core.session import title as session_title
from desktop.errors import error_text
from desktop.setting.provider_panel import ProviderPanel
from desktop.setting.devin_panel import DevinPanel
from desktop.setting.grok_panel import GrokPanel
from desktop.setting.plan_panel import PlanPanel
from desktop.import_panel import ImportPanel
from desktop.memory_panel import MemoryPanel
from desktop.memory_view import MemoryBridge
from core.memory.curator import Curator
from core.session.switch_intent import staged_sources
from core.session.registry import SessionRegistry
from core.session.goal_execution import GoalExecution
from core.session.state import SessionState
from core.harness.backend_change import BackendChange
from core.harness.switcher import BackendSwitcher
from desktop.setting.model_handoff import ModelHandoff
from core.fusion.expert_catalog import CatalogSource
from desktop.setting.expert_panel import ExpertPanel
from workspace.project import Workspace
from desktop.ui.history_panel import HistoryPanel
from desktop.ui.session_presentation import SessionPresentation
from desktop.ui.session_tabs import SessionTabs, SessionTab
from core.session.saved_execution import SavedExecution
from desktop.ui.sidebar_listings import SidebarListings
from core.session.identity import row_id
from desktop.sidebar import Sidebar
from desktop.ui.session_rows import SessionRows, open_rows

log = logging.getLogger("desktop.app")

QUEUE_SECONDS = 180.0
"""How long a message typed while a session connects waits for it."""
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
        self.service_lifetime = ServiceLifetime(self.say)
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
            lambda work: self.service_lifetime.spawn(work, quiet=True),
        )
        self.menu, self.catalog = menu, menu.catalog
        self.sessions = SessionRegistry[SessionTab]()
        self.switcher = BackendSwitcher(
            lambda handle: self.service_lifetime.spawn(handle.close(), quiet=True),
            bound=lambda handle: not self.sessions.available(handle),
        )
        self.sidebar = Sidebar(
            self.workspace,
            settings,
            open_rows=partial(open_rows, self.sessions),
            emit=lambda name, data: self.emit(name, data),
            save=self.preferences.save,
            reload=lambda folder: self.service_lifetime.spawn(
                self.listings.reload(folder), quiet=True
            ),
        )

        self.rows = SessionRows(
            self.sessions,
            self.sidebar,
            preferences,
            close=lambda session: self.lifetime.close(session),
            changed=lambda tab: self.updates.changed(tab),
            cache=lambda tab: self.updates.cache(tab),
        )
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
        self.updates = PageUpdates(
            self.sessions,
            self.views,
            display,
            self.history_panel,
            emit=lambda name, data: self.emit(name, data),
            sound=preferences.audio.notify,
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
            flush=self.updates.schedule,
            closing=lambda: self.service_lifetime.closing,
            opening_timeout=QUEUE_SECONDS,
            activate=lambda tab: self.tabs.activate(tab),
        )
        self.fusion_panel = FusionPanel(
            self.sessions,
            menu,
            check_switch=self.binding_models.require_idle,
            activate=lambda tab: self.tabs.activate(tab),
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
        self.profiles, self.factory_panel = profiles, factory_panel
        self.provider_panel = ProviderPanel(
            providers,
            settings,
            offline=offline,
            save_preferences=self.preferences.save,
            catalog_changed=self.menu.schedule,
            new_models=lambda added: self.service_lifetime.spawn(profiles.added(added), quiet=True),
            read_error=lambda error: self.say(f"读取 API Provider 失败：{error_text(error)}"),
        )
        self.delivery = SessionDelivery(
            self.sessions,
            title_sources,
            refresh=self.binding_models.refresh_team,
            check_speed=menu.check_saved_speed,
            title_started=self.updates.flush,
            title_ready=self._preview_title,
            title_discarded=lambda session: self.sidebar.schedule(session.project),
        )
        self.composer = ComposerPanel(
            self.sessions,
            platform,
            describe=self.views.attachment,
            emit=lambda event, payload: self.emit(event, payload),
            flush=self.updates.schedule,
            notice=self.say,
            expedite=lambda session, item: self.delivery.expedite(
                session, item, wake=self.outbox.pump
            ),
        )
        self.outbox = SessionOutbox(
            self.sessions,
            self.delivery,
            timeout=QUEUE_SECONDS,
            spawn=lambda work: self.service_lifetime.spawn(work, quiet=True),
            returned=self.composer.undelivered,
            settled=self.composer.returned,
            recorded=self._start_title,
            changed=self.updates.changed,
            follow=lambda session, source: self._follow_queue(session, source),
            closing=lambda: self.service_lifetime.closing,
        )
        self.lifetime = SessionLifetime(
            self.sessions,
            engines,
            limit=lambda: settings.max_open_sessions,
            evictable=SessionTab.can_close_for_space,
            evicted=self.say,
            detached=self._closed_tab,
            closing=lambda: self.service_lifetime.closing,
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
            spawn=lambda work: self.service_lifetime.spawn(work, quiet=True),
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
            emit=lambda name, data: self.emit(name, data),
            activate=self.saved_execution.activate,
            activated=lambda source, kind: self.page_events.receive(source, kind),
            flush=self.updates.flush,
        )
        self.signals = SessionEvents(
            self.sessions,
            adopt=self.tabs.adopt,
            candidates=self.switcher,
            model_id=self.catalog.page_id,
            follow=self._follow_queue,
        )
        self.goal_execution = GoalExecution(
            self.sessions,
            self.delivery,
            apply_pending=self.choices.apply_pending,
            mode=lambda session: self.catalog.binding_settings(session).get("mode"),
            spawn=lambda work: self.service_lifetime.spawn(work, quiet=True),
            changed=self.updates.changed,
            unconfirmed=lambda session: session.frame.activity.discard_completion(),
            titled=self._start_title,
            released=self.outbox.released,
        )
        self.controls = SessionControls(
            self.tabs,
            RunControl(
                self.sessions,
                spawn=self.service_lifetime.spawn,
                pause_goal=self.goal_execution.pause,
            ),
            self.goal_execution,
            find=self._conversation,
            close=self.lifetime.close,
            prepare_expert=self.history_panel.prepare_expert,
            inspect=None if offline else self.saved_execution.inspect,
            changed=self.updates.changed,
            closing=lambda: self.service_lifetime.closing,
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
            show=self.updates.flush,
            changed=self.updates.schedule,
            restore=self.composer.restore,
            notice=self.say,
            closing=lambda: self.service_lifetime.closing,
        )

        self.plan_panel, self.devin_panel = plan_panel, devin_panel
        self.page = PageBootstrap(
            display,
            self.listings,
            workspace,
            menu,
            preferences,
            self.sessions,
            self.updates,
            self.sidebar,
            plan=plan_panel,
            providers=self.provider_panel,
            memory=self.memory_panel,
            grok=grok,
            has_devin=self.devin is not None,
            offline=offline,
            close_media=lambda: self.file_panel.close(),
            refresh_rows=lambda folder: self.service_lifetime.spawn(
                self.listings.reload(folder), quiet=True
            ),
            closing=lambda: self.service_lifetime.closing,
        )
        self.page_events = SessionPageEvents(
            self.signals,
            self.rows,
            self.sidebar,
            self.delivery,
            self.composer,
            self.updates,
            notice=self.say,
            publish_tabs=self.tabs.publish,
            note_run=self.memory_panel.note_run,
            disconnect=self._disconnected_tab,
            closing=lambda: self.service_lifetime.closing,
        )
        self.engines.listen(self.page_events.listen)
        if self.grok is not None:
            self.grok.on_models_changed = self.menu.schedule

    # ------------------------------------------------------------------ plumbing

    def say(self, text: str) -> None:
        self.emit("notice", {"text": text})

    def _preview_scope(self, cid: str) -> PreviewScope:
        conv = self._conversation(cid)
        return PreviewScope(
            conv.project,
            lambda: not self.service_lifetime.closing and self.sessions.get(cid) is conv,
        )

    @cached_property
    def file_panel(self) -> FilePanel:
        return FilePanel(
            self.platform, self._preview_scope, lambda name, data: self.emit(name, data)
        )

    @cached_property
    def bridge(self) -> CommandBridge:
        panels = (
            self.preferences,
            self.file_panel,
            self.composer,
            self.memory_panel,
            self.import_panel,
            self.provider_panel,
            self.plan_panel,
            self.devin_panel,
            self.factory_panel,
            self.grok_panel,
            self.expert_panel,
            self.fusion_panel,
            self.extensions,
            self.sidebar,
            self.rows,
            self.project_panel,
            self.history_panel,
            self.tabs,
            self.choices,
            self.controls,
        )
        return CommandBridge(
            *(panel.commands for panel in panels),
            {
                "app.init": self.page.initialize,
                "shell.openExternal": partial(open_external, self.platform.open_url),
            },
            closing=lambda: self.service_lifetime.closing,
        )

    async def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        return await self.bridge.call(method, params)

    # ------------------------------------------------------------------ models and accounts

    def _models_changed(self, refresh_profiles: bool) -> None:
        self.display.index.remember_models(self.catalog)
        for conv in self.sessions.values():
            conv.dirty = True
        self.updates.schedule()
        if refresh_profiles:
            self.service_lifetime.spawn(
                self.profiles.startup(self.menu.profile_candidates()), quiet=True
            )

    def reload_projects(self) -> None:
        for folder in self.workspace.projects:
            self.service_lifetime.spawn(self.listings.reload(folder), quiet=True)

    # ------------------------------------------------------------------ conversations: events from the engines

    def _disconnected_tab(self, conv: SessionTab) -> None:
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
            save=conv.controller.state is not SessionState.RUNNING
            and not self.service_lifetime.closing,
        )
        self.sidebar.schedule(conv.project, reload=True)
        self.tabs.publish()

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

    # ------------------------------------------------------------------ messages

    def _start_title(self, conv: SessionTab, question: str) -> None:
        """Only existing, unnamed Fusion sessions use the optional legacy path."""
        controller = conv.controller
        if not conv.in_history or getattr(controller, "active_team", None) is None:
            return
        row = conv.row

        def unnamed() -> bool:
            return (
                not self.service_lifetime.closing
                and self.sessions.owns(conv)
                and conv.controller is controller
                and row not in self.settings.session_titles
                and session_title.is_default(self.rows.title(conv))
            )

        if unnamed() and question.strip():
            from core.fusion.title import prepare

            prepare(controller, question, unnamed)

    def _preview_title(self, conv: SessionTab) -> None:
        self.updates.flush(conv)
        self.sidebar.publish()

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
        if not self.service_lifetime.closing and conv.frame.activity.settled(
            conv, had_goal=previous_goal is not None
        ):
            conv.dirty = True
            self.updates.schedule()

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
        self.updates.flush(conv)
        self.say(notice)

    def _binding_changed(self, conv: SessionTab) -> None:
        self.signals.account(conv)
        self.updates.changed(conv)

    def _curate(self, conv: SessionTab) -> None:
        """A turn has just ended: show the curator what was said (once per turn, and only a turn that went well)."""
        if getattr(conv.controller, "active_team", None) is not None:
            return  # Do not make an unbudgeted side-model call from a Fusion session.
        curator = self.curator
        turns = conv.controller.transcript.turns
        if curator is None or not turns or self.service_lifetime.closing:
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
            self.service_lifetime.spawn(curator.consider(exchange), quiet=True)

    async def _devin_path_changed(self) -> None:
        """A new Devin program: read its account and models again, and drop the old process unless sessions use it."""
        stopped = await self.devin.path_changed()
        if not stopped:
            self.say(
                "Devin 的路径已改：已打开的 Devin 会话还在用原来的程序，把它们关掉之后新路径才会生效。"
            )
        self.emit("accounts", {"devin": await self.devin_panel.account({})})
        self.menu.schedule()

    # ------------------------------------------------------------------ shutdown

    @property
    def order(self) -> list[SessionTab]:
        """Presentation order, derived from live registrations rather than a second mutable list."""
        return list(self.sessions.values())

    def busy(self) -> list[SessionTab]:
        return [c for c in self.sessions.values() if c.controller.busy]

    async def shutdown(self) -> None:
        """Close every session (consumers are cancelled first) and stop talking to the page."""
        await self.service_lifetime.shutdown(
            stop=(
                self.updates.close,
                self.preferences.audio.close,
                self.devin_panel.close,
                self.plan_panel.close,
                self.listings.close,
                self.sidebar.close,
                self.memory_panel.close,
                self.engines.stop,
                self.file_panel.close,
            ),
            drain=(
                partial(self.display.flush, close=True),
                *((self.grok.cancel_login,) if self.grok is not None else ()),
                self.extensions.close,
            ),
            close_engines=self.engines.close,
        )
