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

from desktop.core.prompt.attachment import text_attachment
from desktop.core.session.messages import EmptyMessage, MessageQueue, QueuedMessage, restored_draft


def test_stale_queue_item_cannot_take_or_replace_its_edit() -> None:
    """An edit keeps the position and the original selected bytes."""

    attachment = text_attachment("reference.txt", "selected bytes")
    original = QueuedMessage("first", "old", (attachment,))
    second = QueuedMessage("second", "another")
    queue = MessageQueue()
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
    with pytest.raises(EmptyMessage):
        queue.edit("second", " ")
    assert queue.edit("first", " "), "an attachment-only submission is still valid"


def test_withdraw_preserves_order_and_puts_returned_attachments_before_draft() -> None:
    """A message temporarily reserved by transport is returned at most once."""

    first = text_attachment("first.txt", "one")
    second = text_attachment("second.txt", "two")
    draft = text_attachment("draft.txt", "draft")
    queue = MessageQueue()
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
