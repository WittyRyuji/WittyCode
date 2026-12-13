# --------------------------------------------------------------------------
# Info      :   Verify the source-bound permit between asynchronous preparation and a single prompt dispatch.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Exercise Session with synthetic handles; no desktop, model, account or archive is needed.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.prompt.input import SubmittedInput
from core.session.input.delivery import SessionDelivery
from core.session.input.messages import DeliveryRejected, DeliveryUncertain, MessageQueue
from core.session.input.outbox import SessionOutbox
from core.session.turn.preparation import Preparation
from core.session.binding.registry import SessionRegistry
from core.session.state import SessionState
from core.session.binding.switch_intent import SwitchIntent
from core.session.title import FirstTitle


def setup():
    source = SimpleNamespace(
        state=SessionState.READY,
        attachment_problem=Mock(return_value=None),
        speed_choice=Mock(return_value="plan"),
        send_prompt=Mock(return_value=True),
    )
    session = SimpleNamespace(
        cid="tab",
        first_title=FirstTitle(),
        controller=source,
        engine="native",
        in_history=False,
        selection=SwitchIntent("work", Mock()),
    )
    sessions = SessionRegistry()
    sessions.register(session)
    speed = AsyncMock()
    return (
        sessions,
        session,
        SessionDelivery(
            sessions,
            {},
            refresh=AsyncMock(),
            check_speed=speed,
            title_started=Mock(),
            title_ready=Mock(),
            title_discarded=Mock(),
        ),
        speed,
    )


@pytest.mark.parametrize("change", ["none", "close", "speed", "intent", "state"])
def test_settling_rechecks_session_speed_and_intent_at_the_last_boundary(change):
    async def go():
        registry, session, delivery, speed = setup()
        source = session.controller

        def settle(s):
            if change == "close":
                registry.release(s)
            elif change == "speed":
                source.speed_choice.return_value = "other"
            elif change == "intent":
                s.selection.begin_choice()
            elif change == "state":
                source.state = SessionState.DEAD

        call = delivery.send(
            session,
            SubmittedInput(" hello ", ()),
            apply_pending=AsyncMock(),
            row=Mock(),
            settle=settle,
        )
        if change == "none":
            assert await call
            source.send_prompt.assert_called_once_with("hello", ())
        else:
            with pytest.raises(DeliveryRejected):
                await call
            source.send_prompt.assert_not_called()
        speed.assert_awaited_once_with("plan")

    asyncio.run(go())


@pytest.mark.parametrize("change", ["intent", "plan", "edit", "resume"])
def test_queued_input_cannot_send_on_a_stale_speed_receipt(change):
    async def go():
        _, session, delivery, speed = setup()
        source = session.controller
        session.queue = MessageQueue(session.cid)
        head = session.queue.enqueue("first", (), raw_text="first")

        async def changed(_):
            if change == "intent":
                session.selection.begin_choice()
            elif change == "plan":
                source.saved = SimpleNamespace(plan={"status": "pending"})
            elif change == "edit":
                session.queue.edit(head.id, "updated")
            else:
                source.fusion_resume_waiting = True

        speed.side_effect = changed
        with pytest.raises(DeliveryRejected):
            await delivery.send_queued(session, source, head, settle=Mock())
        source.send_prompt.assert_not_called()
        assert [item.text for item in session.queue] == ["updated" if change == "edit" else "first"]

    asyncio.run(go())


@pytest.mark.parametrize("close", [False, True])
def test_steer_receipt_only_wakes_the_same_still_ready_binding(close):
    from core.session.state import SteerOutcome

    async def go():
        registry, session, delivery, _ = setup()
        session.queue = MessageQueue(session.cid)
        head = session.queue.enqueue("first", (), raw_text="first")
        source = session.controller
        source.state = SessionState.RUNNING

        async def ended(*_):
            source.state = SessionState.READY
            return SteerOutcome(False, over=True)

        source.steer = ended
        wake = Mock()
        receipt = await delivery.expedite(session, head, wake=wake)
        assert receipt.status == "first" and session.queue[0] is head
        if close:
            assert registry.release(session)
        await asyncio.sleep(0)
        if close:
            wake.assert_not_called()
        else:
            wake.assert_called_once_with(session)
        source.send_prompt.assert_not_called()

    asyncio.run(go())


def test_disconnect_settles_unsent_and_waiting_inputs_once_in_order_only_for_the_owner():
    from core.session.turn.record import Turn, TurnStatus

    registry, session, delivery, _ = setup()
    source = session.controller
    session.queue, session.switching = MessageQueue(session.cid), False
    session.preparation = SimpleNamespace(task=None)
    turn = Turn("t1", status=TurnStatus.FAILED)
    source.state, source.transcript, source.unsent_prompt = (
        SessionState.DEAD,
        SimpleNamespace(turns=[turn]),
        turn.id,
    )
    session.queue.ran = True
    session.queue.track(source, turn, "first", ())
    session.queue.enqueue("second", (), raw_text="second")
    stale = SimpleNamespace(state=SessionState.DEAD)
    assert registry.for_handle(stale) is None and delivery.follow(session, stale) is None
    result = delivery.follow(session, source)
    assert result.disconnected and result.was_running and not result.ended
    assert result.items == (("first", ()), ("second", ()))
    assert not delivery.follow(session, source).items
    source.state = SessionState.READY
    assert not delivery.follow(session, source).ended


def test_unknown_prompt_receipt_cannot_reuse_even_a_current_permit():
    async def go():
        _, session, delivery, _ = setup()
        permit = await delivery.prepare(
            session, session.controller, SubmittedInput("hello", ()), lambda: True
        )
        send = Mock(side_effect=DeliveryUncertain("input.delivery.unknown"))
        with pytest.raises(DeliveryUncertain):
            permit.dispatch(send)
        with pytest.raises(DeliveryRejected):
            permit.dispatch(send)
        send.assert_called_once()

    asyncio.run(go())


@pytest.mark.parametrize("detached", ["never", "settlement", "completion"])
def test_followup_rechecks_the_binding_before_advancing_a_goal(detached):
    sessions, session, _, _ = setup()
    source = session.controller
    delivery = Mock()
    delivery.follow.return_value = SimpleNamespace(ended=True, disconnected=False)
    session.goals = SimpleNamespace(active=object())
    session.queue = []
    finished = Mock(side_effect=lambda s: sessions.release(s) if detached == "completion" else None)
    advance, activity = Mock(), Mock()
    outbox = SessionOutbox(
        sessions,
        delivery,
        timeout=1,
        spawn=Mock(),
        returned=Mock(),
        settled=lambda s, _: sessions.release(s) if detached == "settlement" else None,
        recorded=Mock(),
        changed=Mock(),
        completed=finished,
        advance_goal=advance,
        activity=activity,
        closing=lambda: False,
    )
    outbox.follow(session, source)
    assert finished.call_count == int(detached != "settlement")
    assert advance.call_count == activity.call_count == int(detached == "never")


@pytest.mark.parametrize("outcome", ["plan", "stopped", "refused", "lost"])
def test_failed_or_unacknowledged_outbox_item_returns_the_queue_once_in_order(outcome):
    async def go():
        sessions, session, delivery, _ = setup()
        source = session.controller
        source.transcript = SimpleNamespace(turns=[])
        session.switching, session.preparation = False, Preparation()
        session.queue = MessageQueue(session.cid)
        session.queue.enqueue("first", (), raw_text="first")
        session.queue.enqueue("second", (), raw_text="second")
        if outcome == "plan":
            source.saved = SimpleNamespace(plan={"status": "pending"})
        elif outcome == "lost":
            source.send_prompt.side_effect = OSError("no receipt")
        else:
            source.send_prompt.return_value = False
        returned, recorded, follow = Mock(), Mock(), Mock()
        outbox = SessionOutbox(
            sessions,
            delivery,
            timeout=1,
            spawn=asyncio.create_task,
            returned=returned,
            settled=Mock(),
            recorded=recorded,
            changed=Mock(),
            completed=follow,
            advance_goal=Mock(),
            activity=Mock(),
            closing=lambda: False,
        )
        outbox.queued(session, source)
        if task := session.preparation.task:
            if outcome == "stopped":
                assert session.preparation.cancel()
            await asyncio.gather(task, return_exceptions=True)
        outbox.pump(session)
        returned.assert_called_once()
        owner, receipt = returned.call_args.args
        assert (
            owner is session
            and receipt.reason
            == {"plan": "plan", "stopped": "cancelled", "refused": "rejected", "lost": "unknown"}[
                outcome
            ]
        )
        assert receipt.items == (("first", ()), ("second", ())) and not session.queue
        assert source.send_prompt.call_count == int(outcome in ("refused", "lost"))
        follow.assert_not_called()
        recorded.assert_not_called()

    asyncio.run(go())
