# --------------------------------------------------------------------------
# Info      :   Observe binding events, cumulative usage and queue settlement without a renderer.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A closing, staged or retired handle does not acquire a live identity from a late event.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

from core.session.view.events import SessionEvents
from core.session.binding.live import LiveSession
from core.session.binding.registry import SessionRegistry
from core.session.state import SessionState
from core.session.meter.token_count import Tokens
from core.session.view.transcript import Transcript


def test_cumulative_usage_and_first_dispatch_are_recorded_with_no_page_listener():
    async def scenario():
        sessions, retired = SessionRegistry(), set()
        source = SimpleNamespace(
            engine="devin",
            session_id="example",
            transcript=Transcript(),
            state=SessionState.RUNNING,
            usage=Tokens(5, 2),
            history_ready=True,
        )
        stop = SimpleNamespace(
            retired=lambda h: id(h) in retired,
            forget=lambda h: retired.add(id(h)),
            capture=lambda _: False,
        )

        def adopt(handle):
            live = LiveSession("one", handle, "inventory", None)
            sessions.register(live)
            return live

        follow = Mock()
        events = SessionEvents(
            sessions, adopt=adopt, candidates=stop, model_id=lambda e, m: m, follow=follow
        )
        change = events.receive(source, "state")
        session = change.session
        assert (
            change.opened
            and change.first == "retained"
            and session.in_history
            and session.queue.ran
        )
        assert not change.selected
        source.state = SessionState.READY
        source.usage = Tokens(5, 4)
        assert not events.receive(source, "state").opened
        await asyncio.sleep(0)
        follow.assert_called_once_with(session, source)
        assert session.ledger.total == Tokens(5, 4)
        source.state = SessionState.CLOSED
        assert events.receive(source, "state").detached and not sessions
        source.state = SessionState.READY
        assert events.receive(source, "usage") is None and not sessions
        assert session.ledger.total == Tokens(5, 4)

    asyncio.run(scenario())


def test_restore_and_staged_candidates_are_not_adopted_by_a_headless_observer():
    sessions = SessionRegistry()
    source = SimpleNamespace(engine="devin", session_id="candidate")
    adopt = Mock(side_effect=AssertionError("candidate adopted"))
    candidates = Mock()
    candidates.retired.return_value = False
    candidates.capture.return_value = True
    events = SessionEvents(
        sessions, adopt=adopt, candidates=candidates, model_id=Mock(), follow=Mock()
    )
    with sessions.restore("devin", "candidate"):
        assert events.receive(source, "state") is None
        candidates.capture.assert_not_called()
    assert events.receive(source, "usage") is None
    candidates.capture.assert_called_once_with(source)
    adopt.assert_not_called()
