# --------------------------------------------------------------------------
# Info      :   Exercise new-session admission and saved execution without a desktop or a provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Late or foreign receipts must not leave an execution binding or replace the reader's ledger.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.session.binding.engines import SessionLaunch
from core.session.binding.identity import SavedAddress
from core.session.binding.lifetime import SessionLifetime, StartRequest
from core.session.binding.live import LiveSession
from core.session.binding.registry import ResumeError, SessionRegistry
from core.session.turn.control import RunControl
from core.session.binding.saved import SavedExecution
from core.session.state import SessionState


def handle(transcript, *, model="chosen"):
    return SimpleNamespace(
        project="project",
        engine="devin",
        model=model,
        session_id="native",
        transcript=transcript,
        state=SessionState.READY,
        title="Test",
        active_at=1,
        used_at=1,
        close=AsyncMock(),
    )


@pytest.mark.parametrize(
    "outcome",
    [
        "ready",
        "foreign",
        "missing-event",
        "wrong-model",
        "stale",
        "stale-event",
        "failed-open",
        "cancelled",
        "refused-policy",
    ],
)
def test_only_the_admitted_handle_can_complete_or_be_revoked(outcome):
    async def scenario():
        sessions = SessionRegistry()
        foreign = handle(object())
        existing = LiveSession("existing", foreign, "project", None)
        sessions.register(existing)
        opened, detached = [], []

        async def open_new(launch, project, transcript):
            source = handle(transcript, model="other" if outcome == "wrong-model" else launch.model)
            opened.append(source)
            if outcome != "missing-event":
                sessions.register(LiveSession("candidate", source, project, None))
            if outcome == "failed-open":
                raise OSError("unavailable")
            if outcome == "cancelled":
                raise asyncio.CancelledError
            return foreign if outcome == "foreign" else source

        def check():
            if (opened and outcome == "stale-event") or (
                "candidate" in sessions and outcome == "stale"
            ):
                raise ValueError("changed choice")

        engine = SimpleNamespace(require=Mock(), open_new=open_new)
        configure = Mock(side_effect=ValueError("refused") if outcome == "refused-policy" else None)
        lifetime = SessionLifetime(
            sessions,
            engine,
            limit=lambda: 2,
            evictable=lambda _: False,
            evicted=Mock(),
            detached=detached.append,
            closing=lambda: False,
        )
        request = StartRequest(
            SessionLaunch("devin", "chosen", "low", "ask", None), {}, check, configure
        )
        if outcome == "ready":
            session = await lifetime.start("project", request)
            assert session.controller is opened[0] and sessions.owns(session)
            configure.assert_called_once_with(opened[0])
            opened[0].close.assert_not_awaited()
        else:
            with pytest.raises(
                {
                    "stale": ValueError,
                    "stale-event": ValueError,
                    "failed-open": OSError,
                    "cancelled": asyncio.CancelledError,
                    "refused-policy": ValueError,
                }.get(outcome, ResumeError)
            ):
                await lifetime.start("project", request)
            assert list(sessions) == ["existing"]
            opened[0].close.assert_awaited_once()
            assert [s.cid for s in detached] == (
                [] if outcome in ("missing-event", "stale-event") else ["candidate"]
            )
            assert configure.call_count == int(outcome == "refused-policy")
        assert sessions.for_handle(foreign) is existing
        foreign.close.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("change", ["none", "new-turn", "closed", "replaced"])
def test_a_delayed_stop_applies_only_to_the_observed_execution(change):
    sessions = SessionRegistry()
    pending = []
    source = handle(Mock(active_turn=object()))
    source.busy, source.interrupt = True, AsyncMock()
    tab = LiveSession("test", source, "project", None)
    sessions.register(tab)
    control = RunControl(sessions, spawn=pending.append, pause_goal=Mock(), present=Mock())
    control.stop(tab)
    if change == "new-turn":
        source.transcript.active_turn = object()
    elif change == "closed":
        sessions.release(tab)
    elif change == "replaced":
        assert sessions.bind(tab, source, handle(object()))
    (work,) = pending
    asyncio.run(work)
    assert source.interrupt.await_count == int(change == "none")


@pytest.mark.parametrize("when", ["before-history", "during-history", "during-open", "unrelated"])
def test_changed_saved_segments_cannot_acquire_a_handle_or_publish_usage(when):
    async def scenario():
        links = {"cg:first": "dv:native"}
        address = SavedAddress.capture(links, "cg:first")
        sessions = SessionRegistry()
        source, target = handle(object()), handle(object())
        session = LiveSession("reader", source, "project", None, in_history=True)
        sessions.register(session)
        previous = session.ledger
        record = {"ledger": previous.to_json(), "turns": []}

        def read(row, project):
            assert (row, project) == (address.row, "project")
            if when == "during-history":
                del links["cg:first"]
            return record

        async def open_saved(*args, **kwargs):
            if when == "during-open":
                links["cg:other"] = address.row
            elif when == "unrelated":
                links["cg:other"] = "dv:elsewhere"
            return target

        if when == "before-history":
            links[address.row] = "cg:new"
        engines = SimpleNamespace(
            get=lambda _: object(), open_saved=AsyncMock(side_effect=open_saved)
        )
        history = SimpleNamespace(require_linked=Mock(side_effect=read))
        retired = []
        saved = SavedExecution(
            sessions, engines, history, links=lambda: links, retire=retired.append
        )
        if when == "unrelated":
            assert await saved.activate(session, source, address, keep_ledger=False) is target
            assert session.history is record and session.ledger is not previous
            assert sessions.for_handle(target) is session
        else:
            with pytest.raises(ResumeError):
                await saved.activate(session, source, address, keep_ledger=False)
            assert (
                session.controller is source
                and session.ledger is previous
                and session.history is None
            )
        assert history.require_linked.call_count == int(when != "before-history")
        assert engines.open_saved.await_count == int(when in ("during-open", "unrelated"))
        assert target.close.await_count == int(when == "during-open")
        assert retired == ([target] if when == "during-open" else [])
        source.close.assert_not_awaited()

    asyncio.run(scenario())
