# --------------------------------------------------------------------------
# Info      :   Check sidebar identity, display preferences and deferred publication.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Supply row snapshots, never a controller, native engine or AppCore.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from desktop import sidebar
from desktop.setting.profile import AppSettings
from desktop.sidebar import LiveRow, SavedRow, Sidebar
from desktop.ui.platform import AppError
from workspace.project import Workspace


def test_pin_uses_live_display_id_but_persists_only_the_saved_key(tmp_path):
    folder = str(tmp_path)
    settings = AppSettings(projects=[folder])
    sent, commits = [], []
    view = Sidebar(
        Workspace(settings),
        settings,
        open_rows=lambda _: [LiveRow("tab", "cg:a", "a", "cg:a", frozenset(), True, 4)],
        head=lambda key: key,
        save=lambda: commits.append(True),
        emit=lambda event, payload: sent.append((event, payload)),
        reload=lambda _: pytest.fail("changing display order must not load native history"),
    )
    view.replace_saved(
        folder, [SavedRow("cg:a", "a", "chatgpt", "Example", datetime.now(timezone.utc))]
    )
    asyncio.run(view.commands["session.pin"]({"projectId": folder, "id": "tab", "pinned": True}))
    assert settings.pinned_sessions == ["cg:a"] and commits == [True]
    assert sent[0] == ("session", {"id": "tab", "patch": {"pinned": True}})
    assert sent[1] == ("sidebar", view.snapshot())
    assert sent[1][1]["pinnedSessionIds"] == sent[1][1]["projects"][0]["sessionIds"] == ["tab"]
    with pytest.raises(AppError):
        asyncio.run(
            view.commands["session.pin"](
                {"projectId": str(tmp_path / "other"), "id": "tab", "pinned": False}
            )
        )
    assert settings.pinned_sessions == ["cg:a"] and commits == [True] and len(sent) == 2


def test_refresh_is_coalesced_and_cannot_outlive_the_sidebar(tmp_path, monkeypatch):
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    settings = AppSettings(projects=[a, b])
    projects = Workspace(settings)
    reloads, notifications = [], []
    monkeypatch.setattr(sidebar, "SIDEBAR_SECONDS", 0)

    async def scenario():
        delivered = asyncio.Event()

        def emit(name, payload):
            notifications.append((name, payload))
            delivered.set()

        view = Sidebar(
            projects,
            settings,
            open_rows=lambda _: (),
            head=lambda r: r,
            emit=emit,
            save=lambda: None,
            reload=reloads.append,
        )
        for folder in (a, b, a):
            view.schedule(folder, reload=True)
        projects.remove(b)
        await asyncio.wait_for(delivered.wait(), 1)
        assert reloads == [a] and notifications == [("sidebar", view.snapshot())]
        view.schedule(a, reload=True)
        view.close()
        view.schedule(a, reload=True)
        # Yield past the already scheduled zero-delay publication, without a wall-clock delay.
        next_tick = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_later(0, next_tick.set_result, None)
        await next_tick
        assert reloads == [a] and len(notifications) == 1

    asyncio.run(scenario())
