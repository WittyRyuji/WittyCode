# --------------------------------------------------------------------------
# Info      :   Keep queued turns and returned message content in the session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   The caller owns transport, scheduling, and user-visible notifications.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The single ordered queue and restore rules for pending user messages."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

from desktop.core.prompt.attachment import Attachment


@dataclass(frozen=True, slots=True, eq=False)
class QueuedMessage:
    """An immutable queued user message, with a stable identity until it is edited."""

    id: str
    text: str
    attachments: tuple[Attachment, ...] = ()
    raw_text: str | None = None


class EmptyMessage(ValueError):
    """An edit would turn a text-only message into an empty submission."""


class MessageQueue:
    """Own waiting order without opening a connection, starting a turn, or emitting UI events."""

    def __init__(self) -> None:
        """Start with no waiting messages."""

        self._waiting: list[QueuedMessage] = []

    def __len__(self) -> int:
        return len(self._waiting)

    def __iter__(self) -> Iterator[QueuedMessage]:
        return iter(self._waiting)

    def __getitem__(self, position: int) -> QueuedMessage:
        return self._waiting[position]

    def append(self, message: QueuedMessage) -> None:
        """Schedule a new message behind all messages already waiting."""

        self._waiting.append(message)

    def find(self, message_id: str) -> QueuedMessage | None:
        """Get the current message for a queued editor or action."""

        return next((message for message in self._waiting if message.id == message_id), None)

    def edit(self, message_id: str, raw_text: str) -> bool:
        """Replace content without moving the message or changing its attachment snapshot."""

        message = self.find(message_id)
        if message is None:
            return False
        text = raw_text.strip()
        if not text and not message.attachments:
            raise EmptyMessage
        position = self._waiting.index(message)
        self._waiting[position] = replace(message, text=text, raw_text=raw_text)
        return True

    def take(self, message: QueuedMessage) -> int | None:
        """Take only this exact version, so an old editor or callback cannot claim an edit."""

        for position, current in enumerate(self._waiting):
            if current is message:
                del self._waiting[position]
                return position
        return None

    def restore(self, message: QueuedMessage, *, position: int) -> bool:
        """Return an unaccepted message without reviving a different version of the same id."""

        if self.find(message.id) is not None:
            return False
        self._waiting.insert(position, message)
        return True

    def clear(self) -> None:
        """Discard messages when the session caller explicitly closes them."""

        self._waiting.clear()

    def drain(self) -> list[tuple[str, Sequence[Attachment]]]:
        """Withdraw all waiting messages in order without keeping a second queue."""

        items = [(message.text, message.attachments) for message in self._waiting]
        self.clear()
        return items


def restored_draft(
    items: Sequence[tuple[str, Sequence[Attachment]]], current: Sequence[Attachment]
) -> tuple[str, list[Attachment]]:
    """Prepend returned attachments in message order and combine text in that same order."""

    return "\n\n".join(text for text, _ in items if text), [
        *(attachment for _, attachments in items for attachment in attachments),
        *current,
    ]
