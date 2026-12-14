# --------------------------------------------------------------------------
# Info      :   Wire the page-facing panels and the command bridge of the desktop service.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Called once by desktop/assembly.py after the session owners exist.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The page side of the desktop: panels that answer page calls, page events, and the command bridge.

Every panel publishes its ``commands``; the bridge binds each page method to exactly one of them."""

from __future__ import annotations

from functools import partial
from typing import Any

from core.provider.sources import SOURCES
from core.session.binding.switch_intent import staged_sources
from desktop.setting.provider_panel import ProviderPanel
from desktop.ui.service.command_bridge import CommandBridge
from desktop.ui.session.composer import ComposerPanel, ComposerSend
from desktop.ui.service.errors import error_notice
from desktop.ui.media.file_panel import FilePanel, PreviewScope
from desktop.ui.panel.import_panel import ImportPanel
from desktop.ui.page.bootstrap import PageBootstrap
from desktop.ui.service.platform import open_external
from desktop.ui.panel.project_panel import ProjectPanel
from desktop.ui.session.controls import SessionControls
from desktop.ui.session.events import SessionPageEvents
from desktop.ui.session.tabs import SessionTabs
from desktop.ui.sidebar.listings import SidebarListings
from desktop.ui.session.tab_release import TabRelease


def wire_page(app: Any) -> None:
    """Panels, tabs and page events over the session owners, then the bridge over every panel."""
    settings, menu, history, display, pages = (
        app.settings,
        app.menu,
        app.history,
        app.display,
        app.pages,
    )
    preferences, platform, workspace = app.preferences, app.platform, app.workspace
    providers, offline, grok, profiles = app.providers, app.offline, app.grok, app.profiles
    plan_panel = app.plan_panel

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
        native={
            source.engine: read
            for source in SOURCES
            if source.guarded
            and (read := getattr(app.engines.get(source.engine), "list_sessions", None)) is not None
        },
        own=getattr(app.chatgpt, "list_sessions", None),
        has_api=app.has_api_models,
        model=lambda engine, model: app.catalog.page_id(engine, model),
        include_devin=app.rows.include_native,
        cache=display.index.remember_rows,
        staged_sources=partial(staged_sources, history),
    )
    app.provider_panel = ProviderPanel(
        providers,
        settings,
        offline=offline,
        save_preferences=app.preferences.save,
        catalog_changed=app.menu.schedule,
        new_models=lambda added: app.service_lifetime.spawn(profiles.added(added), quiet=True),
        read_error=lambda error: app.say(error_notice(error, "diagnostics.provider_read")),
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
        find=app.conversation,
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
        app.grok.add_listener(lambda _: app.menu.schedule())

    def preview_scope(cid: str) -> PreviewScope:
        conv = app.conversation(cid)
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
        app.antigravity_panel,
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
