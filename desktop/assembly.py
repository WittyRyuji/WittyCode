# --------------------------------------------------------------------------
# Info      :   Wire existing desktop engines to the platform supplied by the host.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Wire the source and packaged Electron host to the same service graph.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Compose the desktop service without importing a window implementation."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from core.fusion.expert_catalog import CatalogSource
from core.fusion.profile_refresh import ProfileRefresh
from desktop.setting.factory_panel import FactoryPanel
from desktop.app_core import AppCore
from desktop.ui.platform import Platform
from desktop.ui.cache import Cache
from core.extension import customization
from core.prompt import language
from desktop.setting.extension_panel import ExtensionPanel
from core.extension.connections import ConnectionStore
from core.extension.connector_auth import ConnectorStore
from core.session.conversation_history import ConversationHistory
from core.extension import skills
from desktop import official_skill
from core.extension.hooks import Hooks
from desktop.managed_test_hook import MANAGED_TEST_HOOK
from core.importer.workflow import ImportWorkflow
from core.memory.import_target import ImportedNotes
from core.session.import_target import ImportedHistory
from desktop.import_panel import import_defaults
from desktop.memory_view import MemoryBridge, explain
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
) -> AppCore:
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
    core = AppCore(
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
) -> AppCore:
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
