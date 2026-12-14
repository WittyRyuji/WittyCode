# --------------------------------------------------------------------------
# Info      :   Check explicit goal admission, checkpoint receipts and ordered continuation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Use session entry points and synthetic send receipts, never a live model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.session.input.delivery import DeliveryPermit
from core.session.goal.goal import Goal, GoalCheckpoint, GoalRefused, GoalRun
from core.session.goal.execution import GoalExecution
from core.session.binding.live import LiveSession
from core.session.binding.registry import SessionRegistry
from core.session.state import SessionState
from desktop.ui.service.errors import session_message
from core.session.input.messages import DeliveryRejected, DeliveryUncertain
from core.session.turn.record import TurnStatus


@pytest.mark.parametrize("failure", ["write", "refused", "lost", "receipt"])
def test_goal_dispatch_uses_a_write_ahead_receipt_and_refuses_ambiguous_resume(failure):
    previous = Goal("earlier", 2).to_json()
    record = SimpleNamespace(goal=previous.copy())
    writes = []

    def save():
        writes.append(record.goal.copy())
        return failure != "write" and not (failure == "receipt" and len(writes) == 2)

    store = GoalCheckpoint(record, save)
    goal, run = Goal("new"), GoalRun()

    def backend():
        assert store.raw == {**goal.to_json(), "deliveryUncertain": True}
        if failure == "refused":
            raise DeliveryRejected("input.delivery.not_ready", sent="no")
        if failure == "lost":
            raise ConnectionError("no receipt")
        return True

    send = Mock(side_effect=backend)
    uncertain = failure in ("receipt", "lost")
    with pytest.raises(DeliveryUncertain if uncertain else DeliveryRejected) as caught:
        run.dispatch(goal, store, send)
    assert run.active is None and send.call_count == (0 if failure == "write" else 1)
    if uncertain:
        assert caught.value.sent == ("yes" if failure == "receipt" else "unknown")
        with pytest.raises(GoalRefused, match="goal.receipt"):
            GoalRun().requested("resume", store)
    else:
        assert store.raw == previous


def test_cancellation_invalidates_preparation_and_one_settled_turn_counts_only_once():
    run = GoalRun()
    store = GoalCheckpoint(None, lambda: pytest.fail("no native goal store"))
    with run.preparing() as current:
        assert current() and run.clear(store) and not current()
    run.active = Goal("demo")
    turn = SimpleNamespace(status=TurnStatus.DONE, blocks=[], tools={})
    handle = SimpleNamespace(transcript=SimpleNamespace(turns=[turn]))
    assert run.after_turn(handle, require_receipt=False).prompt
    assert not run.after_turn(handle, require_receipt=False).prompt and run.active.rounds == 1


@pytest.mark.parametrize(
    "outcome",
    ["sent", "wrong-turn", "changed-mode", "approval", "changed-binding", "lost", "stopped"],
)
def test_goal_continuation_checks_the_committed_turn_and_the_current_delivery_permit(outcome):
    async def scenario():
        sessions = SessionRegistry()
        turn = SimpleNamespace(status=TurnStatus.DONE, blocks=[], tools={})
        record = SimpleNamespace(goal=Goal("check").to_json())
        source = SimpleNamespace(
            engine="chatgpt",
            session_id="demo",
            state=SessionState.READY,
            transcript=Mock(turns=[turn]),
            goal_checkpoint=lambda _: GoalCheckpoint(record, lambda: True),
            reply_committed=lambda t: t is turn and outcome != "wrong-turn",
            send_prompt=Mock(return_value=True),
        )
        selection = SimpleNamespace(target=None, dispatch=lambda row, send: send())
        session = LiveSession("tab", source, "project", selection, in_history=True)
        sessions.register(session)
        session.goals.active = Goal("check")
        mode, pending = "auto", False

        async def prepare(_session, _source, _message, current):
            nonlocal mode, pending
            if outcome == "changed-mode":
                mode = "spec"
            if outcome == "approval":
                pending = True
            if outcome == "changed-binding":
                assert sessions.bind(session, source, SimpleNamespace())
            return DeliveryPermit(current)

        if outcome == "lost":
            source.send_prompt.side_effect = OSError("no receipt")
        delivery = SimpleNamespace(
            awaiting_plan=lambda _: pending, prepare=AsyncMock(side_effect=prepare)
        )
        driver = GoalExecution(
            sessions,
            delivery,
            apply_pending=AsyncMock(),
            mode=lambda _: mode,
            spawn=asyncio.create_task,
            changed=Mock(),
            unconfirmed=Mock(),
            titled=Mock(),
            released=Mock(),
            present=session_message,
        )
        driver.advance(session)
        task = session.preparation.task
        if outcome == "stopped":
            assert session.preparation.cancel()
        if task:
            await asyncio.gather(task, return_exceptions=True)
        assert delivery.prepare.await_count == int(outcome not in ("wrong-turn", "stopped"))
        assert source.send_prompt.call_count == int(outcome in ("sent", "lost"))
        assert record.goal.get("deliveryUncertain", False) == (outcome == "lost")
        if outcome not in ("sent", "changed-binding"):
            assert session.goals.active is None and source.transcript.add_notice.called
        if outcome == "changed-binding":
            assert session.goals.active is None
            assert (
                record.goal == Goal("check").to_json() and not source.transcript.add_notice.called
            )

    asyncio.run(scenario())
