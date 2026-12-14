# --------------------------------------------------------------------------
# Info      :   Wire the session owners of the assembled desktop service.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Called once by desktop/assembly.py; owners read each other through the service object.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The conversation side of the desktop: Session service, rows, views, page updates and switching.

Each owner gets late-bound callbacks into the service object (``app``), so construction order does not matter."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from operator import attrgetter
from typing import Any

from core.extension import customization
from core.harness.title import offer_unnamed
from core.harness.backend_change import BackendChange
from core.harness.switcher import BackendSwitcher
from core.session import title as session_title
from core.session.service import QUEUE_SECONDS, SessionService
from desktop.setting.binding_models import BindingModels
from desktop.setting.fusion_panel import FusionPanel
from desktop.setting.model_handoff import ModelHandoff
from desktop.setting.session_choices import SessionChoices
from desktop.sidebar import Sidebar
from desktop.ui.history.panel import HistoryPanel
from desktop.ui.page.updates import PageUpdates
from desktop.ui.session.presentation import SessionPresentation
from desktop.ui.service.errors import session_message
from desktop.ui.session.rows import SessionRows, open_rows
from desktop.ui.session.tabs import SessionTab


def wire_sessions(
    app: Any, title_sources: Mapping[str, Callable[[Any], session_title.TitleRequest]]
) -> None:
    """Session service and the owners that present and switch its conversations."""
    settings, menu, engines, history = app.settings, app.menu, app.engines, app.history
    display, pages, preferences = app.display, app.pages, app.preferences
    record_title = partial(
        offer_unnamed,
        eligible=lambda tab, row: not app.service_lifetime.closing and app.rows.unnamed(tab, row),
    )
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
        present=session_message,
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
