# --------------------------------------------------------------------------
# Info      :   Verify stable logical identity across browse, resume, replacement and close.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Handles deliberately compare equal; only object identity can grant ownership.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.session.registry import ResumeError, SessionRegistry
from core.session.state import SessionState


@dataclass
class Handle:
    native: str = "same-native-id"


@dataclass
class Session:
    cid: str
    controller: Handle


def test_replacement_is_conditional_and_preserves_other_sessions_and_ids():
    registry = SessionRegistry[Session]()
    view, resumed, other = Handle(), Handle(), Handle()
    session = Session(registry.next_id(), view)
    another = Session(registry.next_id(), other)
    registry.register(session)
    registry.register(another)
    assert not registry.bind(session, view, other)
    assert registry.for_handle(other) is another
    with pytest.raises(ValueError):
        registry.register(Session(registry.next_id(), view))

    def interrupted():
        raise OSError("failed to prepare")

    with pytest.raises(OSError):
        registry.bind(session, view, resumed, prepare=interrupted)
    assert session.controller is view and registry.for_handle(resumed) is None
    assert registry.bind(session, view, resumed)
    assert registry[session.cid] is session and registry.for_handle(view) is None
    assert registry.for_handle(resumed) is session and not registry.bind(session, view, Handle())
    assert registry.release(session) and not registry.release(session)
    assert not registry.bind(session, resumed, Handle()) and registry.for_handle(resumed) is None
    assert registry[another.cid] is another


@pytest.mark.parametrize(
    "outcome",
    [
        "ready",
        "already-closed",
        "closed-during-open",
        "foreign",
        "wrong-id",
        "wrong-engine",
        "wrong-project",
        "dead",
    ],
)
def test_only_the_requested_live_binding_can_be_resumed(outcome):
    async def scenario():
        registry = SessionRegistry()
        source = SimpleNamespace(
            engine="native", session_id="saved", project="project", title="title", active_at=5
        )
        target = SimpleNamespace(
            engine=source.engine,
            session_id=source.session_id,
            project=source.project,
            state=SessionState.READY,
            close=AsyncMock(),
        )
        session = Session(registry.next_id(), source)
        registry.register(session)
        if outcome == "already-closed":
            registry.release(session)
        if outcome == "foreign":
            registry.register(Session(registry.next_id(), target))
        if outcome == "wrong-id":
            target.session_id = "other"
        if outcome == "wrong-engine":
            target.engine = "other"
        if outcome == "wrong-project":
            target.project = "other-project"
        if outcome == "dead":
            target.state = SessionState.DEAD

        async def open_saved(project, sid, *, title, modified):
            assert registry.restoring("native", "saved")
            assert (project, sid, title, modified) == ("project", "saved", "title", 5)
            if outcome == "closed-during-open":
                registry.release(session)
            return target

        open_peer, retired = AsyncMock(side_effect=open_saved), []
        if outcome == "ready":
            assert await registry.resume(session, source, open_peer, retired.append) is target
            assert registry.for_handle(target) is session
        else:
            with pytest.raises(ResumeError):
                await registry.resume(session, source, open_peer, retired.append)
            assert session.controller is source
        discard = outcome in {
            "closed-during-open",
            "wrong-id",
            "wrong-engine",
            "wrong-project",
            "dead",
        }
        assert retired == ([target] if discard else []) and target.close.await_count == int(discard)
        assert open_peer.await_count == int(outcome != "already-closed")
        assert not registry.restoring("native", "saved")

    asyncio.run(scenario())


def test_opening_time_wait_does_not_follow_a_replacement_to_ready():
    async def go():
        registry = SessionRegistry()
        original = SimpleNamespace(state=SessionState.OPENING)
        session = Session("tab", original)
        registry.register(session)
        assert not await registry.wait_connected(session, original, 0)
        wait = asyncio.create_task(registry.wait_connected(session, original, 2))
        await asyncio.sleep(0)
        target = SimpleNamespace(state=SessionState.READY)
        assert registry.bind(session, original, target)
        original.state = SessionState.READY
        assert not await wait
        assert await registry.wait_connected(session, target, 0)
        registry.release(session)
        assert not await registry.wait_connected(session, target, 0)

    asyncio.run(go())


def test_openings_count_pending_slots_and_match_settings_by_transcript():
    from core.session.state import SessionLimitError

    async def scenario():
        sessions = SessionRegistry()
        evict = AsyncMock()
        open_slot = lambda name: sessions.opening(
            {"model": name}, limit=2, evictable=lambda _: True, evict=evict
        )

        def register(transcript):
            return sessions.register(
                Session(
                    sessions.next_id(),
                    SimpleNamespace(transcript=transcript, state=SessionState.READY, used_at=0),
                )
            )

        async with open_slot("first") as first, open_slot("second") as second:
            with pytest.raises(SessionLimitError):
                async with open_slot("excess"):
                    pytest.fail("unpublished opens already reserved both slots")
            assert register(second) == {"model": "second"}
            with pytest.raises(ValueError):
                register(second)
            with pytest.raises(SessionLimitError):
                async with open_slot("still-full"):
                    pytest.fail("an opening cannot evict the ready candidate of another opening")
            assert register(first) == {"model": "first"}
        assert len(sessions) == 2
        evict.assert_not_awaited()

    asyncio.run(scenario())


def test_cancelling_an_unpublished_open_releases_its_slot():
    async def scenario():
        sessions = SessionRegistry()
        started = asyncio.Event()

        def open_slot():
            return sessions.opening({}, limit=1, evictable=lambda _: False, evict=AsyncMock())

        async def hold():
            async with open_slot():
                started.set()
                await asyncio.Future()

        pending = asyncio.create_task(hold())
        await asyncio.wait_for(started.wait(), 2)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        async with open_slot() as transcript:
            assert sessions.register(Session("new", SimpleNamespace(transcript=transcript))) == {}
        assert len(sessions) == 1

    asyncio.run(scenario())


def test_restore_reservations_hide_only_the_same_backend_and_native_id_until_cleanup():
    registry = SessionRegistry()
    with pytest.raises(OSError):
        with registry.restore("source", "n") as reserved:
            assert reserved and registry.restoring("source", "n")
            assert not registry.restoring("other", "n")
            with registry.restore("source", "n") as second:
                assert not second
            assert registry.restoring("source", "n")
            raise OSError("failed to restore")
    assert not registry.restoring("source", "n") and not registry
