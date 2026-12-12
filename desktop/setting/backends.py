# --------------------------------------------------------------------------
# Info      :   Build the production engines and prompt hooks from the user's profile.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Only make_core uses these; tests pass their own engines to assemble_desktop.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The production backends of the desktop: the profile, the three engines and the prompt hooks every engine shares."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from core.extension import customization, skills
from core.extension.connections import ConnectionStore
from core.extension.hooks import Hooks
from core.memory.launch import MemoryLaunch
from core.prompt import language
from desktop.setting import official_skill
from desktop.setting.data_layout import DataPaths, layout
from desktop.setting.engine_values import (
    acp_values,
    antigravity_values,
    factory_values,
    model_values,
)
from desktop.setting.profile import AppSettings, load_settings, migrate_legacy_settings
from workspace.project import Workspace


def load_profile(projects: Sequence[str] = ()) -> AppSettings:
    """Load the chosen profile and register CLI roots before creating the desktop service."""

    migrate_legacy_settings()
    settings = load_settings()
    workspace = Workspace(settings)
    for folder in projects:
        workspace.register(folder)
    return settings


def make_devin(settings: AppSettings, root: Path, open_url) -> Any:
    """Build the native ACP engine; a broken distribution is a startup error."""

    from core.provider.devin.engine import DevinEngine

    from core.harness.native_summary import native_advisory

    engine = DevinEngine(acp_values(settings), profile_root=root, open_url=open_url)
    engine.rating_stream = partial(native_advisory, engine)
    return engine


def make_chatgpt(
    settings: AppSettings,
    root: Path,
    open_url: Callable[[str], None],
    providers: Any,
    storage: DataPaths,
) -> Any:
    """Build the existing own-harness engine with its plan and API-backed models."""

    from core.session.harness_engine import ModelSessionEngine
    from core.provider.api.transport import ApiTransport
    from core.provider.grok.account import GrokAccount
    from core.provider.grok.transport import GrokTransport

    subscription = GrokAccount(root / "grok-subscription.bin", open_browser=open_url)
    overrides = (
        storage.professors if storage == layout(root, modern=True) else root / "configs" / "agents"
    )
    return ModelSessionEngine(
        model_values(settings),
        root / "chatgpt",
        profile_root=root,
        open_browser=open_url,
        api=ApiTransport(providers),
        grok=GrokTransport(subscription),
        professors_dir=storage.professors,
        expert_overrides=overrides,
    )


def make_factory(settings: AppSettings, root: Path) -> Any:
    """Build the native Factory binding using the existing settings root."""

    from core.provider.factory.engine import FactoryEngine

    from core.harness.native_summary import native_advisory

    engine = FactoryEngine(factory_values(settings), root / "factory")
    engine.rating_stream = partial(native_advisory, engine)
    return engine


def make_antigravity(settings: AppSettings, root: Path) -> Any:
    from core.provider.antigravity.engine import AntigravityEngine
    from core.harness.native_summary import native_advisory

    engine = AntigravityEngine(
        antigravity_values(settings),
        root / "antigravity",
        project=lambda: Path(
            settings.last_project or (settings.projects[0] if settings.projects else Path.cwd())
        ),
    )
    engine.rating_stream = partial(native_advisory, engine)
    return engine


def prompt_hooks(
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


def memory_launch(settings: AppSettings, folder: Path) -> MemoryLaunch:
    """The shared memory as the settings switch it per engine."""
    return MemoryLaunch(
        folder,
        enabled=lambda engine: settings.memory_enabled and engine in settings.memory_engines,
        recall=lambda: settings.memory_recall,
        capture=lambda: settings.memory_capture,
        learn=lambda: settings.memory_curate,
    )
