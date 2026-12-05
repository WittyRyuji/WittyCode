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
from core.session.delivery import SessionDelivery
from core.session.messages import DeliveryRejected, DeliveryUncertain, MessageQueue
from core.session.registry import SessionRegistry
from core.session.state import SessionState
from core.session.switch_intent import SwitchIntent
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


def test_unknown_prompt_receipt_cannot_reuse_even_a_current_permit():
    async def go():
        _, session, delivery, _ = setup()
        permit = await delivery.prepare(
            session, session.controller, SubmittedInput("hello", ()), lambda: True
        )
        send = Mock(side_effect=DeliveryUncertain("no receipt"))
        with pytest.raises(DeliveryUncertain):
            permit.dispatch(send)
        with pytest.raises(DeliveryRejected):
            permit.dispatch(send)
        send.assert_called_once()

    asyncio.run(go())
