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

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from desktop.localization.messages import current_text, message
from core.provider.sources import OWN_ENGINE
from core.fusion import CatalogSource, ProfileRefresh
from desktop.setting.factory_panel import FactoryPanel
from desktop.setting.antigravity_panel import AntigravityPanel
from desktop.ui.service.platform import Platform
from desktop.ui.service.errors import session_message
from desktop.ui.page.cache import Cache
from desktop.setting.extension_panel import ExtensionPanel
from core.extension.connections import ConnectionStore
from core.extension.connector_auth import ConnectorStore
from core.session.record.history import ConversationHistory
from desktop.setting.managed_test_hook import MANAGED_TEST_HOOK
from desktop.ui.panel.memory_view import MemoryBridge
from core.provider.acp import side as devin_side
from core.harness.title import draft_request as harness_title_request
from core.extension.skill_marketplace import SkillMarketplace
from core.provider.discovery import ModelSources
from desktop.setting.devin_panel import DevinPanel
from desktop.setting.model_menu import ModelMenu
from desktop.setting.plan_panel import PlanPanel
from desktop.setting.preferences import Preferences
from desktop.ui.media.audio import DesktopAudio
from desktop.ui.page.display_cache import DisplayCache
from desktop.setting.storage import StorageSettings
from core.session.binding.identity import row_id
from core.session.binding.engines import SessionEngines
from core.memory.launch import MemoryLaunch
from desktop.setting.data_layout import active_paths
from desktop.setting.profile import (
    AppSettings,
    default_settings_path,
)
from desktop.ui.history.pages import HistoryPages
from workspace.project import Workspace
from collections.abc import Mapping
from core.provider.grok.account import GrokAccount
from desktop.ui.service.errors import AppError
from desktop.ui.service.lifetime import ServiceLifetime
from core.session import title as session_title
from desktop.setting.grok_panel import GrokPanel
from desktop.ui.panel.memory_panel import MemoryPanel
from core.memory.turn_capture import SessionCuration
from desktop.setting.expert_panel import ExpertPanel
from desktop.ui.session.tabs import SessionTab
from desktop.ui.service.page_wiring import wire_page
from desktop.ui.service.session_owners import wire_sessions
from desktop.setting.backends import (
    make_chatgpt,
    make_antigravity,
    make_devin,
    make_factory,
    memory_launch,
    prompt_hooks,
)
from desktop.ui.service.memory_wiring import wire_memory


class Desktop:
    """The assembled desktop service: its owners, the command bridge and their shutdown order.

    Panels and core services own the behavior; this object only names them for the service host
    and closes them in order. Calls (page -> here) are ``call(method, params)``; events (here ->
    page) are listed in ``desktop/frontend/protocol.ts``.
    """

    def say(self, text: str | dict[str, object]) -> None:
        self.emit("notice", {"text": current_text(text)} if isinstance(text, str) else text)

    async def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        return await self.bridge.call(method, params)

    @property
    def order(self) -> list[SessionTab]:
        """Presentation order, derived from live registrations rather than a second mutable list."""
        return list(self.sessions.values())

    def busy(self) -> list[SessionTab]:
        return self.session.busy()

    def conversation(self, cid: str) -> SessionTab:
        conv = self.sessions.get(cid)
        if conv is None:
            raise AppError("session.closed")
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

    def has_api_models(self) -> bool:
        """Whether the model list holds a model of an API provider: it runs in the same engine as the ChatGPT plan's models, so
        that engine's saved conversations are listed for it even when the plan is switched off."""
        return self.catalog is not None and any(
            model.get("engine") == OWN_ENGINE for model in self.catalog.models
        )

    async def _devin_path_changed(self) -> None:
        """A new Devin program: read its account and models again, and drop the old process unless sessions use it."""
        stopped = await self.devin.path_changed()
        if not stopped:
            self.say(message("devin.path_changed"))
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
    antigravity_panel: AntigravityPanel,
    profiles: ProfileRefresh,
    grok: GrokAccount | None,
    experts: CatalogSource,
    display: DisplayCache,
    pages: HistoryPages,
    history: ConversationHistory,
    extensions: ExtensionPanel,
    memory: MemoryBridge | None,
) -> Desktop:
    app.service_lifetime = ServiceLifetime(app.say)
    app.preferences = preferences
    app.settings = preferences.settings
    app.profile_root = preferences.path.parent
    app.workspace = workspace
    app.platform = platform
    app.engines = engines
    app.factory = engines.get("factory")
    app.antigravity = engines.get("antigravity")
    app.devin = engines.get("devin")
    app.chatgpt = engines.get(OWN_ENGINE)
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
    app.profiles, app.factory_panel = profiles, factory_panel
    app.antigravity_panel = antigravity_panel
    app.plan_panel, app.devin_panel = plan_panel, devin_panel
    wire_sessions(app, title_sources)
    wire_page(app)
    return app


def assemble_desktop(
    settings: AppSettings,
    platform: Platform,
    *,
    factory: Any = None,
    antigravity: Any = None,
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
    hooks = prompt_hooks(settings, root, connections, memory)
    bridge = MemoryBridge(memory, row_id=row_id, review_mode=True) if memory is not None else None
    engine_root = getattr(chatgpt, "root", None)
    archive_root = (Path(engine_root).parent if engine_root is not None else root) / "session"
    storage = StorageSettings(
        settings, archive_root, cache, bridge.store.index_path if bridge is not None else None
    )
    for engine in (factory, antigravity, devin, chatgpt):
        if engine is None:
            continue
        engine.connections = connections
        if hasattr(engine, "present"):
            engine.present = session_message
        if hasattr(engine, "hooks"):
            engine.hooks = hooks
        if memory is not None and hasattr(engine, "memory"):
            engine.memory = memory
    if chatgpt is not None:
        chatgpt.factory, chatgpt.devin, chatgpt.antigravity = factory, devin, antigravity
        chatgpt.archive_meter = storage.meter
    workspace = Workspace(settings)
    plan = getattr(chatgpt, "subscription", None)
    subscription = getattr(chatgpt, "grok", None)
    grok = subscription.account if subscription is not None else None
    plan_directory = getattr(chatgpt, "plan_directory", None)
    menu = ModelMenu(
        settings,
        ModelSources(
            factory,
            devin,
            plan_directory,
            providers,
            grok.directory if grok is not None else None,
            antigravity=antigravity,
        ),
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
        language_changed=lambda: core.updates.retranslate(),
        emit=lambda name, data: core.emit(name, data),
    )
    plan_panel = PlanPanel(
        plan,
        settings,
        emit=lambda view: core.emit("accounts", {"chatgpt": view}),
        save=preferences.save,
        catalog=menu.schedule,
        invalidate=plan_directory.invalidate if plan_directory is not None else lambda: None,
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
        title_sources={OWN_ENGINE: harness_title_request, "devin": devin_side.draft_request},
        plan_panel=plan_panel,
        devin_panel=devin_panel,
        factory_panel=FactoryPanel(
            factory,
            settings,
            save=preferences.save,
            catalog=menu.schedule,
            reload_projects=lambda: core.reload_projects(),
        ),
        antigravity_panel=AntigravityPanel(
            antigravity,
            settings,
            save=preferences.save,
            catalog=menu.schedule,
            reload_projects=lambda: core.reload_projects(),
        ),
        profiles=ProfileRefresh(root, menu.sources.api_native_names),
        grok=grok,
        experts=getattr(chatgpt, "professors", None)
        or CatalogSource(active_paths(root).professors),
        engines=SessionEngines(
            {"factory": factory, "devin": devin, OWN_ENGINE: chatgpt, "antigravity": antigravity}
        ),
        providers=providers,
        extensions=ExtensionPanel(
            workspace,
            root,
            platform.open_url,
            connections,
            ConnectorStore(root),
            SkillMarketplace(connections),
            hooks,
            session_project=lambda cid: core.conversation(cid).project,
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
        wire_memory(
            core,
            bridge,
            chatgpt=chatgpt,
            devin=devin,
            history_store=history_store,
            menu=menu,
            settings=settings,
        )
    return core


def make_core(
    settings: AppSettings,
    platform: Platform,
    *,
    emit: Callable[[str, dict[str, Any]], None] | None = None,
) -> Desktop:
    """Build one core with the current backend's storage and desktop hooks, not new owners."""

    from core.provider.api.account import ApiAccount

    path = default_settings_path()
    root = path.parent
    storage = active_paths(root)
    providers = ApiAccount(profile_root=root)
    memory = memory_launch(settings, storage.memories)
    core = assemble_desktop(
        settings,
        platform,
        factory=make_factory(settings, root),
        antigravity=make_antigravity(settings, root),
        devin=make_devin(settings, root, platform.open_url),
        chatgpt=make_chatgpt(settings, root, platform.open_url, providers, storage),
        providers=providers,
        cache=Cache(root / "cache"),
        memory=memory,
        settings_path=path,
        emit=emit,
    )
    core.extensions.hooks.on_prompt(MANAGED_TEST_HOOK)
    return core
