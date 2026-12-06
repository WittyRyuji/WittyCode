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

from core.session.messages import MessageQueue
from core.session.usage import UsageLedger
from desktop.setting.catalog import Catalog
from desktop.ui.browse_session import BrowseSession
from desktop.ui.display_cache import DisplayIndex
from desktop.ui.session_presentation import PageFrame, SessionPresentation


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
