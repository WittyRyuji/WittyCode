# --------------------------------------------------------------------------
# Info      :   Check sidebar identity, display preferences and deferred publication.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Supply row snapshots, never a controller, native engine or Desktop.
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


@pytest.mark.parametrize("invalidate", ["newer", "remove-and-add", "shutdown"])
def test_late_native_summary_cannot_admit_a_draft_or_repopulate_the_index(tmp_path, invalidate):
    from types import SimpleNamespace
    from desktop.ui.sidebar_listings import SidebarListings

    async def scenario():
        root = str(tmp_path)
        settings = AppSettings(projects=[root], devin_enabled=True)
        workspace = Workspace(settings)
        view = Sidebar(
            workspace,
            settings,
            open_rows=lambda _: (),
            save=lambda: None,
            emit=lambda *_: None,
            reload=lambda _: None,
        )
        started, unblock = asyncio.Event(), asyncio.Event()
        replacing, complete = asyncio.Event(), asyncio.Event()
        admitted, cached = [], []

        def include(row, confirmed):
            admitted.append(row)
            return confirmed

        async def list_native(project, limit):
            assert project == root and limit is None
            late = not started.is_set()
            started.set()
            if late:
                await unblock.wait()
            else:
                replacing.set()
                await complete.wait()
            return [
                SimpleNamespace(
                    id="old" if late else "new",
                    title="Summary",
                    modified_at=None,
                    message_count=1,
                    created_at=None,
                    has_user_messages=True,
                )
            ]

        listings = SidebarListings(
            view,
            factory=None,
            own=None,
            devin=list_native,
            has_api=lambda: False,
            model=lambda *_: "",
            include_devin=include,
            cache=lambda _, rows: cached.extend(row.id for row in rows),
            staged_sources=lambda *_: {},
        )
        slow = asyncio.create_task(listings.refresh(root))
        await asyncio.wait_for(started.wait(), 2)
        if invalidate == "newer":
            latest = asyncio.create_task(listings.reload(root))
            await asyncio.wait_for(replacing.wait(), 2)
            unblock.set()
            await asyncio.sleep(0)
            assert not slow.done() and cached == []
            complete.set()
            await latest
        elif invalidate == "remove-and-add":
            assert workspace.remove(root)
            listings.forget(root)
            workspace.register(root)
        else:
            listings.close()
        unblock.set()
        await asyncio.wait_for(slow, 2)
        expected = ["dv:new"] if invalidate == "newer" else []
        assert cached == admitted == expected
        assert [row.id for row in view.saved_for(root)] == expected
        view.close()

    asyncio.run(scenario())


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


def test_linked_head_inherits_the_fusion_source_without_opening_a_backend(tmp_path):
    from types import SimpleNamespace

    from desktop.setting.profile import AppSettings
    from desktop.sidebar import Sidebar
    from desktop.ui.sidebar_listings import SidebarListings
    from workspace.project import Workspace

    async def scenario():
        root = str(tmp_path)
        settings = AppSettings(projects=[root], chatgpt_enabled=True)
        settings.session_links = {"cg:old": "dv:new"}
        view = Sidebar(
            Workspace(settings),
            settings,
            open_rows=lambda _: (),
            save=lambda: None,
            emit=lambda *_: None,
            reload=lambda _: None,
        )

        async def own(project, limit):
            return [
                SimpleNamespace(
                    id="old",
                    title="Fusion history",
                    modified_at=2,
                    created_at=1,
                    messages=1,
                    model="",
                    fusion=True,
                )
            ]

        listings = SidebarListings(
            view,
            factory=None,
            devin=None,
            own=own,
            has_api=lambda: False,
            model=lambda *_: "",
            include_devin=lambda *_: True,
            cache=lambda *_: None,
            staged_sources=lambda *_: {},
        )
        try:
            await listings.reload(root)
            rows = {row.id: row for row in view.saved_for(root)}
            assert rows["dv:new"].fusion and rows["dv:new"].native == "new"
            assert rows["dv:new"].engine == "devin"
        finally:
            listings.close()
            view.close()

    asyncio.run(scenario())
