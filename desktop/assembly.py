# --------------------------------------------------------------------------
# Info      :   Wire existing desktop engines to the platform supplied by the host.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Wire the source and packaged Electron host to the same service graph.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Compose the desktop service without importing a window implementation.

The event loop has no GUI toolkit. Platform supplies dialogs and media services; the Electron host owns its window.

Concepts
- A *conversation* is what one tab shows. Its controller is the engine's session (WittyCode's own loop, or Devin); when
  the user picks a model of the other engine the conversation gets a new controller that continues the same transcript,
  and the earlier text is handed over with the next message (``core/handoff``). The conversation id (``cid``) stays.
- Sidebar rows are saved sessions (native ids) plus open conversations (cids); a saved session that is open is shown once.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from core.fusion.expert_catalog import CatalogSource
from core.fusion.profile_refresh import ProfileRefresh
from desktop.setting.factory_panel import FactoryPanel
from desktop.ui.platform import Platform
from desktop.ui.cache import Cache
from core.extension import customization
from core.prompt import language
from desktop.setting.extension_panel import ExtensionPanel
from core.extension.connections import ConnectionStore
from core.extension.connector_auth import ConnectorStore
from core.session.conversation_history import ConversationHistory
from core.extension import skills
from desktop.setting import official_skill
from core.extension.hooks import Hooks
from desktop.setting.managed_test_hook import MANAGED_TEST_HOOK
from core.importer.workflow import ImportWorkflow
from core.memory.import_target import ImportedNotes
from core.session.import_target import ImportedHistory
from desktop.ui.import_panel import import_defaults
from desktop.ui.memory_view import MemoryBridge, explain
from core.memory.curator import Curator
from core.memory.turn_capture import ExtractionChannels
from core.provider.acp import side as devin_side
from core.fusion.title import draft_request as harness_title_request
from core.session import side_request as chatgpt_side
from core.extension.skill_marketplace import SkillMarketplace
from core.provider.model_discovery import ModelSources
from desktop.setting.devin_panel import DevinPanel
from desktop.setting.engine_values import acp_values, factory_values, model_values
from desktop.setting.model_menu import ModelMenu
from desktop.setting.plan_panel import PlanPanel
from desktop.setting.preferences import Preferences
from desktop.ui.audio import DesktopAudio
from desktop.ui.display_cache import DisplayCache
from desktop.setting.storage import StorageSettings
from core.session.identity import row_id
from core.session.engines import SessionEngines
from core.memory.launch import MemoryLaunch
from desktop.setting.data_layout import DataPaths, active_paths, layout
from desktop.setting.profile import (
    AppSettings,
    default_settings_path,
    load_settings,
    migrate_legacy_settings,
)
from desktop.ui.history_pages import HistoryPages
from workspace.project import Workspace
from collections.abc import Mapping
from operator import attrgetter
from desktop.ui.composer import ComposerPanel, ComposerSend
from desktop.setting.binding_models import BindingModels
from desktop.setting.session_choices import SessionChoices
from desktop.setting.fusion_panel import FusionPanel
from desktop.ui.project_panel import ProjectPanel
from core.provider.grok import GrokSubscription
from desktop.ui.file_panel import FilePanel, PreviewScope
from desktop.ui.platform import AppError, open_external
from desktop.ui.page_bootstrap import PageBootstrap
from core.fusion.title import offer_unnamed
from desktop.ui.tab_release import TabRelease
from desktop.ui.session_events import SessionPageEvents
from desktop.ui.page_updates import PageUpdates
from desktop.ui.service_lifetime import ServiceLifetime
from desktop.ui.command_bridge import CommandBridge
from desktop.ui.session_controls import SessionControls
from core.session import title as session_title
from desktop.ui.errors import error_text
from desktop.setting.provider_panel import ProviderPanel
from desktop.setting.grok_panel import GrokPanel
from desktop.ui.import_panel import ImportPanel
from desktop.ui.memory_panel import MemoryPanel
from core.memory.turn_capture import SessionCuration
from core.session.switch_intent import staged_sources
from core.harness.backend_change import BackendChange
from core.harness.switcher import BackendSwitcher
from desktop.setting.model_handoff import ModelHandoff
from desktop.setting.expert_panel import ExpertPanel
from desktop.ui.history_panel import HistoryPanel
from desktop.ui.session_presentation import SessionPresentation
from desktop.ui.session_tabs import SessionTabs, SessionTab
from desktop.ui.sidebar_listings import SidebarListings
from desktop.sidebar import Sidebar
from desktop.ui.session_rows import SessionRows, open_rows
from core.session.service import QUEUE_SECONDS, SessionService


def load_profile(projects: Sequence[str] = ()) -> AppSettings:
    """Load the chosen profile and register CLI roots before creating the desktop service."""

    migrate_legacy_settings()
    settings = load_settings()
    workspace = Workspace(settings)
    for folder in projects:
        workspace.register(folder)
    return settings


def _make_devin(settings: AppSettings, root: Path, open_url) -> Any:
    """Build the native ACP engine; a broken distribution is a startup error."""

    from core.provider.acp.engine import DevinEngine

    from core.fusion.summary import devin_advisory

    engine = DevinEngine(acp_values(settings), profile_root=root, open_url=open_url)
    engine.rating_stream = partial(devin_advisory, engine, root)
    return engine


def _make_chatgpt(
    settings: AppSettings,
    root: Path,
    open_url: Callable[[str], None],
    providers: Any,
    storage: DataPaths,
) -> Any:
    """Build the existing own-harness engine with its plan and API-backed models."""

    from core.session.model_engine import ModelSessionEngine
    from core.provider.api.backend import ApiBackend
    from core.provider.grok import GrokSubscription

    subscription = GrokSubscription(root / "grok-subscription.bin", open_browser=open_url)
    api = ApiBackend(providers, grok_subscription=subscription)
    overrides = (
        storage.professors if storage == layout(root, modern=True) else root / "configs" / "agents"
    )
    return ModelSessionEngine(
        model_values(settings),
        root / "chatgpt",
        profile_root=root,
        open_browser=open_url,
        api=api,
        professors_dir=storage.professors,
        expert_overrides=overrides,
    )


def _make_factory(settings: AppSettings, root: Path) -> Any:
    """Build the native Factory binding using the existing settings root."""

    from core.provider.factory_engine import FactoryEngine

    from core.fusion.factory_seat import advisory

    engine = FactoryEngine(factory_values(settings), root / "factory")
    engine.rating_stream = partial(advisory, engine)
    return engine


def _prompt_hooks(
    settings: AppSettings, root: Path, connections: ConnectionStore, memory: MemoryLaunch | None
) -> Hooks:
    hooks = Hooks()
    if memory is not None:
        hooks.on_prompt(memory.prompt_hook)  # first for every engine
    hooks.on_prompt(partial(skills.prompt_hook, connections=connections))
    hooks.on_prompt(
        official_skill.prompt_hook(lambda: settings.numbered_reply, connections=connections)
    )
    hooks.on_prompt(
        language.prompt_hook(
            lambda: settings.think_chinese,
            lambda: settings.answer_language,
            lambda: settings.thinking_language,
        )
    )
    hooks.on_prompt(partial(customization.prompt_hook, root=root))
    return hooks


class Desktop:
    """The assembled desktop service: its owners, the command bridge and their shutdown order.

    Panels and core services own the behavior; this object only names them for the service host
    and closes them in order. Calls (page -> here) are ``call(method, params)``; events (here ->
    page) are listed in ``desktop/frontend/protocol.ts``.
    """

    def say(self, text: str) -> None:
        self.emit("notice", {"text": text})

    async def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        return await self.bridge.call(method, params)

    @property
    def order(self) -> list[SessionTab]:
        """Presentation order, derived from live registrations rather than a second mutable list."""
        return list(self.sessions.values())

    def busy(self) -> list[SessionTab]:
        return self.session.busy()

    def _conversation(self, cid: str) -> SessionTab:
        conv = self.sessions.get(cid)
        if conv is None:
            raise AppError("这个会话已经关闭。")
        return conv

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

    def _has_api_models(self) -> bool:
        """Whether the model list holds a model of an API provider: it runs in the same engine as the ChatGPT plan's models, so
        that engine's saved conversations are listed for it even when the plan is switched off."""
        return self.catalog is not None and any(
            model.get("engine") == "chatgpt" for model in self.catalog.models
        )

    async def _devin_path_changed(self) -> None:
        """A new Devin program: read its account and models again, and drop the old process unless sessions use it."""
        stopped = await self.devin.path_changed()
        if not stopped:
            self.say(
                "Devin 的路径已改：已打开的 Devin 会话还在用原来的程序，把它们关掉之后新路径才会生效。"
            )
        self.emit("accounts", {"devin": await self.devin_panel.account({})})
        self.menu.schedule()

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


def _wire(
    app: Desktop,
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
) -> Desktop:
    app.service_lifetime = ServiceLifetime(app.say)
    app.preferences = preferences
    app.settings = settings = preferences.settings
    app.profile_root = preferences.path.parent
    app.workspace = workspace
    app.platform = platform
    app.engines = engines
    app.factory = engines.get("factory")
    app.devin = engines.get("devin")
    app.chatgpt = engines.get("chatgpt")
    app.grok = grok
    app.grok_panel = GrokPanel(grok)
    app.extensions = extensions
    app.history = history
    app.curation = SessionCuration(schedule=partial(app.service_lifetime.spawn, quiet=True))
    app.providers = providers
    app.offline = offline
    app.display, app.pages = display, pages
    app.expert_panel = ExpertPanel(experts)
    page = emit or (lambda event, payload: None)

    def emit_and_remember(event: str, payload: dict[str, Any]) -> None:
        if event == "accounts":
            app.display.index.remember_accounts(payload)
        page(event, payload)

    app.emit: Callable[[str, dict[str, Any]], None] = emit_and_remember

    app.memory_panel = MemoryPanel(
        memory,
        lambda state: app.emit("memory", state),
        lambda work: app.service_lifetime.spawn(work, quiet=True),
    )
    app.menu, app.catalog = menu, menu.catalog
    app.switcher = BackendSwitcher(
        lambda handle: app.service_lifetime.spawn(handle.close(), quiet=True),
        bound=lambda handle: not app.sessions.available(handle),
    )
    app.session = SessionService(
        engines,
        history,
        title_sources,
        spawn=app.service_lifetime.spawn,
        closing=lambda: app.service_lifetime.closing,
        limit=lambda: settings.max_open_sessions,
        evictable=SessionTab.can_close_for_space,
        evicted=app.say,
        detached=lambda *args: app.release_tab.closed(*args),
        links=lambda: settings.session_links,
        retire=lambda *args: app.switcher.forget(*args),
        refresh=lambda *args, **kw: app.binding_models.refresh_team(*args, **kw),
        check_speed=menu.check_saved_speed,
        title_started=lambda *args, **kw: app.updates.flush(*args, **kw),
        title_ready=lambda tab: app.page_events.preview_title(tab),
        title_discarded=lambda session: app.sidebar.schedule(session.project),
        returned=lambda *args, **kw: app.composer.undelivered(*args, **kw),
        settled=lambda *args, **kw: app.composer.returned(*args, **kw),
        recorded=lambda *args, **kw: record_title(*args, **kw),
        changed=lambda *args, **kw: app.updates.changed(*args, **kw),
        completed=lambda *args, **kw: app.curation.completed(*args, **kw),
        activity=lambda *args, **kw: app.updates.settled(*args, **kw),
        adopt=lambda *args, **kw: app.tabs.adopt(*args, **kw),
        candidates=app.switcher,
        model_id=lambda *args: app.catalog.page_id(*args),
        apply_pending=lambda *args, **kw: app.choices.apply_pending(*args, **kw),
        mode=lambda session: app.catalog.binding_settings(session).get("mode"),
        unconfirmed=lambda session: session.frame.activity.discard_completion(),
        queue_seconds=QUEUE_SECONDS,
    )
    app.sessions = app.session.registry
    app.delivery, app.outbox = app.session.delivery, app.session.outbox
    app.lifetime, app.saved_execution = app.session.lifetime, app.session.saved_execution
    app.signals, app.goal_execution = app.session.events, app.session.goals
    app.sidebar = Sidebar(
        app.workspace,
        settings,
        open_rows=partial(open_rows, app.sessions),
        emit=lambda name, data: app.emit(name, data),
        save=app.preferences.save,
        reload=lambda folder: app.service_lifetime.spawn(app.listings.reload(folder), quiet=True),
    )

    app.rows = SessionRows(
        app.sessions,
        app.sidebar,
        preferences,
        close=lambda session: app.lifetime.close(session),
        changed=lambda tab: app.updates.changed(tab),
        cache=lambda tab: app.updates.cache(tab),
    )
    app.views = SessionPresentation(
        lambda: app.catalog,
        display.index,
        lambda item: app.platform.thumbnail(item),
        title=app.rows.title,
        pinned=lambda key: key in settings.pinned_sessions,
    )
    app.history_panel = HistoryPanel(
        app.sessions, app.views, pages, lambda name, data: app.emit(name, data)
    )
    app.updates = PageUpdates(
        app.sessions,
        app.views,
        display,
        app.history_panel,
        emit=lambda name, data: app.emit(name, data),
        sound=preferences.audio.notify,
    )
    app.handoff = ModelHandoff(
        BackendChange(app.sessions, engines, app.switcher, history, preferences.storage.meter),
        menu,
        row=attrgetter("row"),
        title=app.rows.title,
        identity=preferences.rebind,
        global_rules=lambda: customization.global_instructions(app.profile_root),
        changed=lambda tab: app.page_events.binding_changed(tab),
        published=lambda *args: app.page_events.handoff(*args),
    )
    app.binding_models = BindingModels(
        app.sessions,
        menu,
        prompts=lambda session: app.views.prompts(session),
        handoff=app.handoff,
        changed=lambda tab: app.page_events.binding_changed(tab),
        notice=app.say,
    )
    app.choices = SessionChoices(
        app.binding_models,
        carry=app.handoff.carry,
        row=attrgetter("row"),
        flush=app.updates.schedule,
        closing=lambda: app.service_lifetime.closing,
        opening_timeout=QUEUE_SECONDS,
        activate=lambda tab: app.tabs.activate(tab),
    )
    app.fusion_panel = FusionPanel(
        app.sessions,
        menu,
        check_switch=app.binding_models.require_idle,
        activate=lambda tab: app.tabs.activate(tab),
        compact=app.handoff.compact,
        changed=lambda tab: app.page_events.binding_changed(tab),
    )

    def publish_projects() -> None:
        app.preferences.save()
        app.emit("settings", {"settings": app.preferences.view()})

    app.import_panel = ImportPanel(
        app.workspace,
        projects_changed=publish_projects,
        reload=partial(app.sidebar.schedule, reload=True),
        memory_state=lambda: app.memory_panel.require_view().state(),
    )
    app.listings = SidebarListings(
        app.sidebar,
        factory=getattr(app.factory, "list_sessions", None),
        devin=getattr(app.devin, "list_sessions", None),
        own=getattr(app.chatgpt, "list_sessions", None),
        has_api=app._has_api_models,
        model=lambda engine, model: app.catalog.page_id(engine, model),
        include_devin=app.rows.include_native,
        cache=display.index.remember_rows,
        staged_sources=partial(staged_sources, history),
    )
    app.profiles, app.factory_panel = profiles, factory_panel
    app.provider_panel = ProviderPanel(
        providers,
        settings,
        offline=offline,
        save_preferences=app.preferences.save,
        catalog_changed=app.menu.schedule,
        new_models=lambda added: app.service_lifetime.spawn(profiles.added(added), quiet=True),
        read_error=lambda error: app.say(f"读取 API Provider 失败：{error_text(error)}"),
    )
    app.composer = ComposerPanel(
        app.sessions,
        platform,
        describe=app.views.attachment,
        emit=lambda event, payload: app.emit(event, payload),
        flush=app.updates.schedule,
        notice=app.say,
        expedite=lambda session, item: app.delivery.expedite(session, item, wake=app.outbox.pump),
    )
    record_title = partial(
        offer_unnamed,
        eligible=lambda tab, row: not app.service_lifetime.closing and app.rows.unnamed(tab, row),
    )
    app.release_tab = TabRelease(
        display,
        app.listings,
        app.sidebar,
        retire=app.switcher.forget,
        close_media=lambda cid: app.file_panel.close_session(cid),
        publish_tabs=lambda: app.tabs.publish(),
        notice=app.say,
        closing=lambda: app.service_lifetime.closing,
    )
    app.project_panel = ProjectPanel(
        app.workspace,
        platform,
        app.sessions,
        app.lifetime,
        menu,
        app.listings,
        save=preferences.save,
        publish=app.sidebar.publish,
        spawn=lambda work: app.service_lifetime.spawn(work, quiet=True),
    )
    app.tabs = SessionTabs(
        app.sessions,
        history,
        pages,
        app.sidebar,
        app.views,
        reserve=app.lifetime.reserve,
        admission=app.workspace.admission,
        emit=lambda name, data: app.emit(name, data),
        activate=app.saved_execution.activate,
        activated=lambda source, kind: app.page_events.receive(source, kind),
        flush=app.updates.flush,
    )
    app.controls = SessionControls(
        app.tabs,
        app.session.run_control,
        app.goal_execution,
        find=app._conversation,
        close=app.lifetime.close,
        prepare_expert=app.history_panel.prepare_expert,
        inspect=None if offline else app.saved_execution.inspect,
        changed=app.updates.changed,
        closing=lambda: app.service_lifetime.closing,
    )
    app.composer.commands["session.send"] = ComposerSend(
        app.sessions,
        app.session.submission,
        activate=app.tabs.activate,
        show=app.updates.flush,
        changed=app.updates.schedule,
        restore=app.composer.restore,
        notice=app.say,
        closing=lambda: app.service_lifetime.closing,
    )

    app.plan_panel, app.devin_panel = plan_panel, devin_panel
    app.page = PageBootstrap(
        display,
        app.listings,
        workspace,
        menu,
        preferences,
        app.sessions,
        app.updates,
        app.sidebar,
        plan=plan_panel,
        providers=app.provider_panel,
        memory=app.memory_panel,
        grok=grok,
        has_devin=app.devin is not None,
        offline=offline,
        close_media=lambda: app.file_panel.close(),
        refresh_rows=lambda folder: app.service_lifetime.spawn(
            app.listings.reload(folder), quiet=True
        ),
        closing=lambda: app.service_lifetime.closing,
    )
    app.page_events = SessionPageEvents(
        app.signals,
        app.rows,
        app.sidebar,
        app.delivery,
        app.composer,
        app.updates,
        notice=app.say,
        publish_tabs=app.tabs.publish,
        note_run=app.memory_panel.note_run,
        disconnect=app.release_tab.disconnected,
        closing=lambda: app.service_lifetime.closing,
    )
    app.engines.listen(app.page_events.listen)
    if app.grok is not None:
        app.grok.on_models_changed = app.menu.schedule

    def preview_scope(cid: str) -> PreviewScope:
        conv = app._conversation(cid)
        return PreviewScope(
            conv.project,
            lambda: not app.service_lifetime.closing and app.sessions.get(cid) is conv,
        )

    app.file_panel = FilePanel(platform, preview_scope, lambda name, data: app.emit(name, data))
    panels = (
        app.preferences,
        app.file_panel,
        app.composer,
        app.memory_panel,
        app.import_panel,
        app.provider_panel,
        app.plan_panel,
        app.devin_panel,
        app.factory_panel,
        app.grok_panel,
        app.expert_panel,
        app.fusion_panel,
        app.extensions,
        app.sidebar,
        app.rows,
        app.project_panel,
        app.history_panel,
        app.tabs,
        app.choices,
        app.controls,
    )
    app.bridge = CommandBridge(
        *(panel.commands for panel in panels),
        {
            "app.init": app.page.initialize,
            "shell.openExternal": lambda params: open_external(app.platform.open_url, params),
        },
        closing=lambda: app.service_lifetime.closing,
    )

    return app


def assemble_desktop(
    settings: AppSettings,
    platform: Platform,
    *,
    factory: Any = None,
    devin: Any = None,
    chatgpt: Any = None,
    providers: Any = None,
    memory: MemoryLaunch | None = None,
    cache: Cache | None = None,
    settings_path: Path | None = None,
    emit: Callable[[str, dict[str, Any]], None] | None = None,
    persist: bool = True,
    offline: bool = False,
) -> Desktop:
    """Bind explicitly supplied backends. No engine is started and no supplied store is replaced."""
    path = settings_path if settings_path is not None else default_settings_path()
    root = path.parent
    cache = cache if cache is not None else Cache(None)
    history_dir = root / "conversations"
    connections = ConnectionStore(
        root / "connections.json", extensions=active_paths(root).extensions
    )
    hooks = _prompt_hooks(settings, root, connections, memory)
    bridge = MemoryBridge(memory, row_id=row_id, review_mode=True) if memory is not None else None
    engine_root = getattr(chatgpt, "root", None)
    archive_root = (Path(engine_root).parent if engine_root is not None else root) / "session"
    storage = StorageSettings(
        settings, archive_root, cache, bridge.store.index_path if bridge is not None else None
    )
    for engine in (factory, devin, chatgpt):
        if engine is None:
            continue
        engine.connections = connections
        if hasattr(engine, "hooks"):
            engine.hooks = hooks
        if memory is not None and hasattr(engine, "memory"):
            engine.memory = memory
    if chatgpt is not None:
        chatgpt.factory, chatgpt.devin = factory, devin
        chatgpt.archive_meter = storage.meter
    workspace = Workspace(settings)
    plan = getattr(chatgpt, "subscription", None)
    grok = getattr(getattr(chatgpt, "api", None), "grok", None)
    plan_directory = getattr(chatgpt, "plan_directory", None)
    menu = ModelMenu(
        settings,
        ModelSources(factory, devin, plan_directory, providers, grok),
        model_info=getattr(chatgpt, "model_info", lambda _: None),
        devin_account=lambda: devin_panel.account({}),
        plan_account=lambda: plan_panel.account({}),
        plan_snapshot=lambda: plan_panel.snapshot(),
        save=lambda: preferences.save(),
        spawn=lambda work: core.service_lifetime.spawn(work, quiet=True),
        emit=lambda name, data: core.emit(name, data),
        changed=lambda profiles: core._models_changed(profiles),
    )
    preferences = Preferences(
        settings,
        path,
        storage,
        DesktopAudio(
            platform,
            enabled=lambda: settings.sound_enabled,
            selection=lambda kind: getattr(settings, "sound_" + kind),
            notice=lambda text: core.say(text),
            offline=offline,
        ),
        persist=persist,
        recent=lambda: workspace.recent,
        check_speed=menu.check_saved_speed,
        find_model=menu.catalog.find,
        path_changed=(lambda: core.service_lifetime.spawn(core._devin_path_changed(), quiet=True))
        if devin is not None
        else None,
        defaults=menu.defaults,
        emit=lambda name, data: core.emit(name, data),
    )
    plan_panel = PlanPanel(
        plan,
        settings,
        emit=lambda view: core.emit("accounts", {"chatgpt": view}),
        save=preferences.save,
        catalog=menu.schedule,
        invalidate=plan_directory.invalidate_models if plan_directory is not None else lambda: None,
        prune=menu.prune,
        reload_projects=lambda: core.reload_projects(),
    )
    devin_panel = DevinPanel(
        getattr(devin, "account_service", None),
        settings,
        emit=lambda view: core.emit("accounts", {"devin": view}),
        save=preferences.save,
        catalog=menu.schedule,
        reload_projects=lambda: core.reload_projects(),
    )

    def linked(row: str) -> bool:
        return row in settings.session_links.values()

    history = ConversationHistory(history_dir, archive_root=archive_root)
    display = DisplayCache(
        cache, cache if cache.enabled else Cache(history_dir / "pages"), linked=linked
    )
    history_store = getattr(chatgpt, "sessions", None)
    core = _wire(
        Desktop(),
        preferences,
        platform,
        workspace=workspace,
        menu=menu,
        title_sources={"chatgpt": harness_title_request, "devin": devin_side.draft_request},
        plan_panel=plan_panel,
        devin_panel=devin_panel,
        factory_panel=FactoryPanel(
            factory,
            settings,
            save=preferences.save,
            catalog=menu.schedule,
            reload_projects=lambda: core.reload_projects(),
        ),
        profiles=ProfileRefresh(root, menu.sources.api_native_names),
        grok=grok,
        experts=getattr(chatgpt, "professors", None)
        or CatalogSource(active_paths(root).professors),
        engines=SessionEngines({"factory": factory, "devin": devin, "chatgpt": chatgpt}),
        providers=providers,
        extensions=ExtensionPanel(
            workspace,
            root,
            platform.open_url,
            connections,
            ConnectorStore(root),
            SkillMarketplace(connections),
            hooks,
            session_project=lambda cid: core._conversation(cid).project,
        ),
        history=history,
        display=display,
        pages=HistoryPages(
            display,
            history,
            history_store,
            registry=getattr(chatgpt, "registry", None),
            thumbnail=platform.thumbnail,
            linked=linked,
        ),
        memory=bridge,
        offline=offline,
        emit=emit,
    )
    if bridge is not None:
        channels = {}
        if chatgpt is not None:
            channels["chatgpt"] = lambda _project, prompt: chatgpt_side.ask(chatgpt, prompt)
        if devin is not None:
            channels["devin"] = partial(devin_side.ask, devin)
        extraction = ExtractionChannels(channels)
        core.curation.curator = Curator(
            bridge.store,
            bridge.proposals,
            extraction.ask,
            review=bridge.review,
            learner=bridge.learner,
            enabled=lambda engine: settings.memory_enabled
            and settings.memory_curate
            and engine in settings.memory_engines
            and extraction.supports(engine),
            changed=core.memory_panel.changed,
        )
        core.import_panel.workflow = ImportWorkflow(
            ImportedNotes(bridge.store, rejection_text=explain),
            ImportedHistory(history_store, lambda: import_defaults(menu.catalog, settings))
            if history_store is not None
            else None,
        )
    return core


def make_core(
    settings: AppSettings,
    platform: Platform,
    *,
    emit: Callable[[str, dict[str, Any]], None] | None = None,
) -> Desktop:
    """Build one core with the current backend's storage and desktop hooks, not new owners."""

    from core.provider.api.store import ProviderStore

    path = default_settings_path()
    root = path.parent
    storage = active_paths(root)
    providers = ProviderStore(profile_root=root)
    memory = MemoryLaunch(
        storage.memories,
        enabled=lambda engine: settings.memory_enabled and engine in settings.memory_engines,
        recall=lambda: settings.memory_recall,
        capture=lambda: settings.memory_capture,
        learn=lambda: settings.memory_curate,
    )
    core = assemble_desktop(
        settings,
        platform,
        factory=_make_factory(settings, root),
        devin=_make_devin(settings, root, platform.open_url),
        chatgpt=_make_chatgpt(settings, root, platform.open_url, providers, storage),
        providers=providers,
        cache=Cache(root / "cache"),
        memory=memory,
        settings_path=path,
        emit=emit,
    )
    core.extensions.hooks.on_prompt(MANAGED_TEST_HOOK)
    return core
