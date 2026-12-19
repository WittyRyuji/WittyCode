# --------------------------------------------------------------------------
# Info      :   Exercise session frame recovery without running the desktop or an engine.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A renderer failure may replay visible facts, never a command or a user prompt.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from types import SimpleNamespace

import pytest

from core.session.input.messages import MessageQueue
from core.session.meter.token_count import UsageLedger
from desktop.setting.catalog import Catalog
from desktop.ui.session.browse import BrowseSession
from desktop.ui.page.display_cache import DisplayIndex
from desktop.ui.session.presentation import PageFrame, SessionPresentation


def test_refreshing_the_activity_age_never_timestamps_the_session_or_a_replacement():
    from core.session.state import SessionState

    clock = PageFrame().activity
    old = SimpleNamespace(state=SessionState.RUNNING, active_at=1.0)
    new = SimpleNamespace(state=SessionState.RUNNING, active_at=2.0)
    clock.observe(old, awaiting_plan=False)
    assert clock.tick(old, 12) and clock.modified_at(old) == 12 and old.active_at == 1
    assert not clock.tick(old, 15)
    clock.observe(new, awaiting_plan=False)
    assert not clock.tick(old, 30) and clock.modified_at(new) == 2
    assert clock.tick(new, 30) and new.active_at == 2
    new.state = SessionState.READY
    assert clock.modified_at(new) == 2


@pytest.mark.parametrize("lost", ["turns", "session"])
def test_lost_renderer_frame_replays_full_state_without_promoting_a_browse_tab(lost):
    catalog = Catalog()
    handle = BrowseSession("project", "chatgpt", "native", "Inventory", 1.0)
    handle.transcript.start_turn("read-only history")
    session = SimpleNamespace(
        cid="tab",
        engine=handle.engine,
        project=handle.project,
        controller=handle,
        preparation=SimpleNamespace(task=None),
        selection=SimpleNamespace(target=None),
        frame=PageFrame(),
        in_history=True,
        requested={},
        opening_row=None,
        ledger=UsageLedger(),
        queue=MessageQueue("tab"),
        sidebar_key="cg:native",
        goals=SimpleNamespace(active=None),
        first_title=SimpleNamespace(running=False),
    )
    view = SessionPresentation(
        lambda: catalog,
        DisplayIndex(lambda: None),
        lambda _: None,
        title=lambda s: s.controller.title,
        pinned=lambda _: False,
    )
    session.frame.cached["settings"] = {"model": "chatgpt:historical"}
    assert catalog.binding_settings(session) == {} and view.snapshot(session) is None
    assert view.shown_settings(session) == {"model": "chatgpt:historical"}

    def disconnected(name, _payload):
        if name == lost:
            raise OSError("renderer detached")

    with pytest.raises(OSError, match="renderer detached"):
        view.present(session, disconnected)
    received = {}
    assert view.present(session, received.__setitem__) == ("ready", True)
    assert received["turns"]["all"] and received["turns"]["id"] == session.cid
    patch = received["session"]["patch"]
    assert patch["historyNeedsPreparation"] and patch["title"] == handle.title
    assert view.present(session, lambda *_: pytest.fail("unchanged frame")) == ("ready", False)
    assert not session.queue and session.controller is handle


def test_failed_restore_retains_fusion_display_identity():
    from core.session.state import SessionState

    conv = SimpleNamespace(
        controller=SimpleNamespace(state=SessionState.DEAD),
        selection=SimpleNamespace(target=None),
        opening_row=SimpleNamespace(fusion=True),
    )
    assert SessionPresentation.shows_fusion(conv)
