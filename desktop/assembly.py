# --------------------------------------------------------------------------
# Info      :   Wire existing desktop engines to the platform supplied by the host.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Both desktop hosts use the same engines, settings and hook registry.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Compose the desktop service without depending on either window host."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from desktop.app_core import AppCore, Platform
from desktop.core.cache import Cache
from desktop.core.hooks import MANAGED_TEST_HOOK
from desktop.core.memory.launch import MemoryLaunch
from desktop.setting.data_layout import active_paths
from desktop.setting.profile import AppSettings, default_settings_path, load_settings, migrate_legacy_settings
from workspace.project import Workspace


def load_profile(projects: Sequence[str] = ()) -> AppSettings:
    """Load the chosen profile and register CLI roots before starting either host."""

    migrate_legacy_settings()
    settings = load_settings()
    workspace = Workspace(settings)
    for folder in projects:
        workspace.register(folder)
    return settings


def _make_devin(settings: AppSettings, root: Path) -> Any:
    """Build the Devin engine when this distribution includes it."""

    try:
        from desktop.core.devin import DevinEngine
    except ImportError:
        return None
    return DevinEngine(settings, profile_root=root)


def _make_chatgpt(
    settings: AppSettings, root: Path, open_url: Callable[[str], None], providers: Any
) -> Any:
    """Build the existing own-harness engine with its plan and API-backed models."""

    try:
        from desktop.core.provider.openai.engine import ChatGPTEngine
        from desktop.core.llm.backend import ApiBackend
        from desktop.core.llm.grok import GrokSubscription
    except ImportError:
        return None
    subscription = GrokSubscription(root / "grok-subscription.bin", open_browser=open_url)
    api = ApiBackend(providers, grok_subscription=subscription)
    return ChatGPTEngine(settings, root / "chatgpt", profile_root=root, open_browser=open_url, api=api)


def _make_factory(settings: AppSettings, root: Path) -> Any:
    """Build the native Factory binding using the existing settings root."""

    from desktop.core.factory import FactoryEngine

    return FactoryEngine(settings, root / "factory")


def make_core(
    settings: AppSettings,
    platform: Platform,
    *,
    emit: Callable[[str, dict[str, Any]], None] | None = None,
) -> AppCore:
    """Build one core with the current backend's storage and desktop hooks, not new owners."""

    from desktop.core.providers import ProviderStore

    path = default_settings_path()
    root = path.parent
    providers = ProviderStore(profile_root=root)
    memory = MemoryLaunch(
        active_paths(root).memories,
        enabled=lambda engine: settings.memory_enabled and engine in settings.memory_engines,
        recall=lambda: settings.memory_recall,
        capture=lambda: settings.memory_capture,
        learn=lambda: settings.memory_curate,
    )
    core = AppCore(
        settings,
        platform,
        factory=_make_factory(settings, root),
        devin=_make_devin(settings, root),
        chatgpt=_make_chatgpt(settings, root, platform.open_url, providers),
        providers=providers,
        cache=Cache(root / "cache"),
        memory=memory,
        settings_path=path,
        emit=emit,
    )
    core.hooks.on_prompt(MANAGED_TEST_HOOK)
    return core
