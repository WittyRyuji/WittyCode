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

from core.session.binding.registry import ResumeError, SessionRegistry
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
@pytest.mark.parametrize("browse", [False, True])
def test_only_the_requested_live_binding_can_be_resumed_or_inspected(outcome, browse):
    async def scenario():
        registry = SessionRegistry()
        source = SimpleNamespace(
            engine="native", session_id="saved", project="project", title="title", active_at=5
        )
        target = SimpleNamespace(
            engine=source.engine,
            session_id=source.session_id,
            project=source.project,
            transcript=object(),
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

        async def request():
            if browse:
                async with registry.inspect_saved(
                    session, source, open_peer, retired.append
                ) as transcript:
                    assert outcome == "ready" and transcript is target.transcript
                    assert registry.restoring("native", "saved")
                    assert registry.for_handle(target) is None and session.controller is source
            else:
                assert await registry.resume(session, source, open_peer, retired.append) is target
                assert registry.for_handle(target) is session

        if outcome == "ready":
            await request()
        else:
            with pytest.raises(ResumeError):
                await request()
            assert session.controller is source
        discard = (browse and outcome == "ready") or outcome in {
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


@pytest.mark.parametrize("rebind", [True, False])
def test_settings_writes_are_ordered_and_do_not_cross_a_rebound_handle(rebind):
    async def scenario():
        registry = SessionRegistry()
        entered, release = asyncio.Event(), asyncio.Event()
        received = []

        async def apply(*, mode):
            received.append(mode)
            entered.set()
            await release.wait()
            return True

        handle = SimpleNamespace(state=SessionState.READY, update_settings=apply)
        session = Session(registry.next_id(), handle)
        registry.register(session)

        def update(mode):
            return asyncio.create_task(
                registry.update_settings(session, handle, {"mode": mode}, current=lambda: True)
            )

        first = update("spec")
        await asyncio.wait_for(entered.wait(), 2)
        second = update("auto")
        await asyncio.sleep(0)
        assert received == ["spec"]
        if rebind:
            other = Handle()
            assert registry.bind(session, handle, other) and registry.bind(session, other, handle)
        release.set()
        assert await asyncio.gather(first, second) == ([None, None] if rebind else [True, True])
        assert received == (["spec"] if rebind else ["spec", "auto"])

    asyncio.run(scenario())


def test_close_revokes_before_cancelling_preparation_and_survives_a_cancelled_client():
    async def scenario():
        registry = SessionRegistry()
        started, cancelled, proceed, closed = (asyncio.Event() for _ in range(4))
        target = Handle()
        source = SimpleNamespace(close=AsyncMock(side_effect=closed.set))
        session = Session("closing", source)
        other = Session("other", Handle())
        registry.register(session)
        registry.register(other)

        async def prepare():
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
                await proceed.wait()
                assert not registry.bind(session, source, target)

        preparing = asyncio.create_task(prepare())
        await started.wait()
        detached = []
        request = asyncio.create_task(
            registry.close(
                session, preparing=preparing, detached=lambda: detached.append(session.cid)
            )
        )
        await asyncio.wait_for(cancelled.wait(), 2)
        assert not registry.owns(session) and not registry.available(source)
        with pytest.raises(ValueError):
            registry.register(Session("recycled", source))
        assert not registry.bind(other, other.controller, source)
        assert not await registry.close(
            session, preparing=None, detached=lambda: pytest.fail("double detach")
        )
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        source.close.assert_not_awaited()
        proceed.set()
        await asyncio.wait_for(closed.wait(), 2)
        source.close.assert_awaited_once_with()
        assert registry.available(source) and detached == [session.cid] and registry.owns(other)

    asyncio.run(scenario())


def test_close_cannot_cancel_its_own_request_and_releases_even_if_the_view_fails():
    async def scenario():
        registry = SessionRegistry()
        source = SimpleNamespace(close=AsyncMock())
        session = Session("tab", source)
        registry.register(session)

        def broken_view():
            raise ValueError("view detached")

        with pytest.raises(ValueError, match="view detached"):
            await registry.close(session, preparing=asyncio.current_task(), detached=broken_view)
        source.close.assert_awaited_once_with()
        assert registry.available(source) and not registry

    asyncio.run(scenario())


def test_preparation_cannot_be_stolen_and_cancel_before_start_releases_it():
    from core.session.turn.preparation import Preparation, PreparationBusy

    async def scenario():
        preparation = Preparation()
        done = []
        with preparation.current():
            with preparation.current():
                assert preparation.task is asyncio.current_task()

            async def competing():
                with preparation.current():
                    pytest.fail("another command captured the active send")

            with pytest.raises(PreparationBusy):
                await asyncio.create_task(competing())
            with pytest.raises(PreparationBusy):
                preparation.start(lambda: pytest.fail("must not schedule a second task"))
        pending = asyncio.get_running_loop().create_future()
        preparation.start(lambda: pending, done.append)
        assert preparation.cancel()
        await asyncio.sleep(0)
        assert done == [pending] and pending.cancelled() and preparation.task is None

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


def test_legacy_restore_reservation_covers_only_the_same_wittyharness_row():
    registry = SessionRegistry()
    with registry.restore("chatgpt", "one") as first:
        assert first and registry.restoring("wittyharness", "one")
        with registry.restore("wittyharness", "one") as second:
            assert not second
        assert not registry.restoring("wittyharness", "two")
        assert not registry.restoring("devin", "one")
    assert not registry.restoring("chatgpt", "one")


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
