# --------------------------------------------------------------------------
# Info      :   Test pending-message identity and return order without a desktop host.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Use immutable synthetic messages and only in-memory attachments.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The session, not the window, owns pending messages and returned drafts."""

from __future__ import annotations

import pytest

from core.prompt.attachment import text_attachment
from core.session.input.messages import EmptyMessage, MessageQueue, QueuedMessage, restored_draft


def test_submitted_input_does_not_drop_a_missing_attachment_or_consume_a_reused_id():
    from dataclasses import replace

    from core.prompt.input import InvalidInput, SubmittedInput

    first = replace(text_attachment("one.txt", "one"), id="a1")
    later = replace(text_attachment("later.txt", "two"), id="a1")
    with pytest.raises(InvalidInput):
        SubmittedInput.select(" do not send ", [first], ["a1", "a2"])
    submitted = SubmittedInput.select(" question ", [first], ["a1"])
    assert submitted.text == "question" and submitted.raw == " question "
    assert submitted.remaining([first, later]) == [later]


def test_stale_queue_item_cannot_take_or_replace_its_edit() -> None:
    """An edit keeps the position and the original selected bytes."""

    attachment = text_attachment("reference.txt", "selected bytes")
    original = QueuedMessage("first", "old", (attachment,))
    second = QueuedMessage("second", "another")
    queue = MessageQueue("session")
    queue.append(original)
    queue.append(second)
    assert queue.edit("first", "  new text  ")
    assert queue.take(original) is None
    assert not queue.restore(original, position=1)
    edited, tail = tuple(queue)
    assert tail is second and edited is not original
    assert (edited.text, edited.raw_text, edited.attachments) == (
        "new text",
        "  new text  ",
        (attachment,),
    )
    with pytest.raises(EmptyMessage) as refused:
        queue.edit("second", " ")
    assert (refused.value.reason, refused.value.sent) == ("input.queue.empty", "no")
    assert queue.edit("first", " "), "an attachment-only submission is still valid"


@pytest.mark.parametrize(
    "change", ["none", "edit", "withdraw", "reorder", "rebind", "cancel", "reject"]
)
def test_only_the_checked_queue_head_and_binding_can_start_a_turn(change):
    import asyncio
    from core.session.input.messages import DeliveryRejected

    async def go():
        q = MessageQueue("tab")
        head = q.enqueue("first", (), raw_text="first")
        tail = q.enqueue("second", (), raw_text="second")
        bound, sent = True, []
        entered, resume = asyncio.Event(), asyncio.Event()

        async def prepare(current):
            assert current()
            entered.set()
            await resume.wait()
            return send

        def send():
            sent.append(head.text)
            return change != "reject"

        def attempt():
            return q.dispatch_next(head, current=lambda: bound, prepare=prepare)

        task = asyncio.create_task(attempt())
        await asyncio.wait_for(entered.wait(), 2)
        assert not await attempt(), "a second callback must not start even the preparation"
        if change == "edit":
            q.edit(head.id, "changed")
        elif change == "withdraw":
            q.withdraw(head.id)
        elif change == "reorder":
            q.prioritize(tail.id)
        elif change == "rebind":
            bound = False
        elif change == "cancel":
            task.cancel()
        resume.set()
        if change == "reject":
            with pytest.raises(DeliveryRejected):
                await task
            assert tuple(q) == (head, tail) and sent == ["first"]
        elif change == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not sent and await attempt()
        else:
            assert await task is (change == "none")
            assert sent == (["first"] if change == "none" else [])
            assert [m.text for m in q] == {
                "none": ["second"],
                "edit": ["changed", "second"],
                "withdraw": ["second"],
                "reorder": ["second", "first"],
                "rebind": ["first", "second"],
            }[change]

    asyncio.run(go())


def test_withdraw_preserves_order_and_puts_returned_attachments_before_draft() -> None:
    """A message temporarily reserved by transport is returned at most once."""

    first = text_attachment("first.txt", "one")
    second = text_attachment("second.txt", "two")
    draft = text_attachment("draft.txt", "draft")
    queue = MessageQueue("session")
    a = QueuedMessage("a", "first queued", (first,))
    b = QueuedMessage("b", "second queued", (second,))
    queue.append(a)
    queue.append(b)
    assert queue.take(a) == 0 and queue.take(a) is None
    assert queue.restore(a, position=0)
    assert not queue.restore(a, position=0)
    text, attachments = restored_draft(queue.drain(), (draft,))
    assert not queue and not queue.drain()
    assert text == "first queued\n\nsecond queued"
    assert attachments == [first, second, draft]


def test_failed_delivery_returns_in_order_once_and_is_scoped_to_the_turn_and_binding():
    from core.session.state import SessionState
    from core.session.turn.record import Turn, TurnStatus

    queue = MessageQueue("session")
    old, new = object(), object()
    rejected, other = Turn("t1", status=TurnStatus.FAILED), Turn("t1", status=TurnStatus.FAILED)
    queue.ran = True
    assert queue.failed_tail(SessionState.READY, [rejected]) is rejected
    queue.track(old, rejected, "first", ())
    queue.enqueue("second", (), raw_text="second")
    for owner, turn in ((new, rejected), (old, other)):
        assert queue.settle(owner, turn, submitted=None, unsent_id="t1") == (None, [])
        assert len(queue) == 1
    assert queue.settle(old, rejected, submitted=None, unsent_id="t1") == (
        ("first", ()),
        [("second", ())],
    )
    assert queue.settle(old, rejected, submitted=None, unsent_id="t1") == (None, [])
    assert rejected in queue.unsent and other not in queue.unsent
    queue.track(new, other, "later", ())
    queue.retire(old)
    assert queue.settle(new, other, submitted=None, unsent_id="t1") == (("later", ()), [])


def test_an_accepted_native_prompt_is_not_a_retry_draft_after_a_terminal_error():
    from core.session.turn.record import Turn, TurnStatus

    queue = MessageQueue("session")
    binding, turn = object(), Turn("t1")
    attachment = text_attachment("note.txt", "note")
    queue.track(binding, turn, "sent", [attachment])
    assert queue.settle(binding, None, submitted=None, unsent_id=None) == (None, [])
    turn.status = TurnStatus.FAILED
    queue.enqueue("not sent", (), raw_text="not sent")
    assert queue.settle(binding, turn, submitted=lambda t: t is turn, unsent_id=None) == (
        None,
        [("not sent", ())],
    )
    assert turn not in queue.unsent


def test_steering_reasons_survive_both_queue_paths_without_exception_text():
    import asyncio
    from types import SimpleNamespace

    from core.prompt.input import SubmittedInput
    from core.session.input.steering import LiveSteers
    from core.session.state import SessionState, SteerOutcome
    from core.session.turn.record import TurnStatus

    async def scenario():
        queue = MessageQueue("tab")
        message = SubmittedInput("question", (text_attachment("note.txt", "sample"),))
        turn = SimpleNamespace(status=TurnStatus.RUNNING, stopping=False)

        def encode(text, attachments):
            raise ValueError("private diagnostic。")

        async def steer(text, attachments):
            return LiveSteers().submit(
                turn, text, attachments, transcript=None, encode=encode, changed=None
            )

        for send, expected in [
            (None, SteerOutcome(False, reason="steer.unsupported")),
            (steer, SteerOutcome(False, reason="steer.attachment", params={"count": 1})),
        ]:
            result = await queue.submit(
                message,
                state=lambda: SessionState.RUNNING,
                prefer_steer=True,
                steer=send,
                current=lambda: True,
            )
            assert result.route == "queued" and result.notice == expected
            (item,) = queue
            receipt = await queue.steer(item.id, send, current=lambda: True)
            assert receipt.status == "waiting" and receipt.notice == expected
            assert queue.withdraw(item.id) is item

    asyncio.run(scenario())


def test_steering_claim_cannot_be_delivered_twice_or_requeued_after_a_binding_change():
    import asyncio

    from core.session.state import SteerOutcome

    async def scenario():
        queue = MessageQueue("open-session")
        item = queue.enqueue("second", (), raw_text=" second ")
        started, finish = asyncio.Event(), asyncio.Event()
        current, sent = True, []

        async def steer(text, attachments):
            sent.append(text)
            started.set()
            await finish.wait()
            return SteerOutcome(False, over=True)

        attempt = asyncio.create_task(queue.steer(item.id, steer, current=lambda: current))
        await started.wait()
        assert (await queue.steer(item.id, steer, current=lambda: True)).status == "missing"
        current = False
        finish.set()
        result = await attempt
        assert result.status == "detached" and result.message is item
        assert not queue and sent == ["second"]

    asyncio.run(scenario())
