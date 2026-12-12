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

import asyncio
import itertools
from collections.abc import Awaitable, Callable, Iterator, Sequence
from typing import Literal
from dataclasses import dataclass, replace
from weakref import WeakSet

from core.prompt.attachment import Attachment
from core.prompt.input import SubmittedInput
from core.session.state import SessionState, SteerOutcome
from core.session.turn.record import Turn, TurnStatus


@dataclass(frozen=True, slots=True, eq=False)
class QueuedMessage:
    """An immutable queued user message, with a stable identity until it is edited."""

    id: str
    text: str
    attachments: tuple[Attachment, ...] = ()
    raw_text: str | None = None


class EmptyMessage(ValueError):
    """An edit would turn a text-only message into an empty submission."""


class DeliveryRejected(ValueError):
    """The draft stays with the caller; do not automatically retry it."""


class DeliveryUncertain(RuntimeError):
    """A send raised before returning its receipt; inspect the transcript rather than replaying it."""


Steer = Callable[[str, Sequence[Attachment]], Awaitable[SteerOutcome]]


@dataclass(frozen=True)
class Submission:
    route: Literal["queued", "steered", "dispatch"]
    notice: str = ""


@dataclass(frozen=True)
class Delivery:
    status: Literal[
        "missing",
        "accepted",
        "first",
        "waiting",
        "detached",
        "unknown",
        "busy",
        "withdrawn",
        "offline",
    ]
    message: QueuedMessage | None = None
    reason: str = ""


DraftInput = tuple[str, Sequence[Attachment]]


@dataclass(frozen=True)
class Settlement:
    pending: DraftInput | None
    waiting: tuple[DraftInput, ...]
    ended: bool
    disconnected: bool
    was_running: bool

    @property
    def items(self) -> tuple[DraftInput, ...]:
        return ((self.pending,) if self.pending is not None else ()) + self.waiting


class MessageQueue:
    """Own waiting order without opening a connection, starting a turn, or emitting UI events."""

    def __init__(self, session_id: str) -> None:
        """Start with no waiting messages."""

        self._id = session_id
        self._sequence = itertools.count(1)
        self._waiting: list[QueuedMessage] = []
        self.preparing: QueuedMessage | None = None
        self._waiter: asyncio.Future | None = None
        self._claim: QueuedMessage | None = None
        self._checking: QueuedMessage | None = None
        self._withdrawal = 0
        self.ran = False
        self._inflight: tuple[object, Turn, str, tuple[Attachment, ...]] | None = None
        # Native turn ids can restart from t1 on a new binding of the same logical conversation.
        self.unsent: WeakSet[Turn] = WeakSet()

    def track(
        self, binding: object, turn: Turn, text: str, attachments: Sequence[Attachment]
    ) -> None:
        self._inflight = binding, turn, text, tuple(attachments)

    def retire(self, binding: object) -> None:
        if self._inflight is not None and self._inflight[0] is binding:
            self._inflight = None

    def failed_tail(self, state: SessionState, turns: Sequence[Turn]) -> Turn | None:
        if (
            self.ran
            and state is SessionState.READY
            and turns
            and turns[-1].status is TurnStatus.FAILED
        ):
            return turns[-1]
        return None

    def settle(
        self,
        binding: object,
        failed: Turn | None,
        *,
        submitted: Callable[[Turn], bool] | None,
        unsent_id: str | None,
    ) -> tuple[tuple[str, tuple[Attachment, ...]] | None, list[tuple[str, Sequence[Attachment]]]]:
        """Consume a matching terminal delivery once, before returning any following queued inputs."""
        pending = None
        if self._inflight is not None:
            owner, turn, text, attachments = self._inflight
            if owner is not binding or (failed is not None and failed is not turn):
                return None, []  # A late callback cannot withdraw the new binding's waiting inputs.
            if not turn.running:
                self._inflight = None
                if not (submitted and submitted(turn)):
                    if unsent_id == turn.id:
                        self.unsent.add(turn)
                    if turn in self.unsent or (attachments and turn.status is TurnStatus.FAILED):
                        pending = text, attachments
        return pending, self.drain() if failed is not None and self else []

    def reconcile(self, source, *, terminal: bool = False) -> Settlement:
        """Consume receipts before any page update. A disconnect is never a completed turn."""
        state, ran = source.state, self.ran
        pending, waiting = self.settle(
            source,
            self.failed_tail(state, source.transcript.turns),
            submitted=getattr(source, "prompt_submitted", None),
            unsent_id=getattr(source, "_unsent_prompt", None),
        )
        disconnected = terminal and state is SessionState.DEAD
        ended = terminal and ran and state is SessionState.READY
        if disconnected:
            waiting.extend(self.drain())
        if disconnected or ended:
            self.ran = False
        return Settlement(pending, tuple(waiting), ended, disconnected, ran)

    def _new(
        self, text: str, attachments: Sequence[Attachment], raw_text: str | None
    ) -> QueuedMessage:
        return QueuedMessage(
            f"{self._id}-q{next(self._sequence)}", text, tuple(attachments), raw_text
        )

    def enqueue(
        self, text: str, attachments: Sequence[Attachment], *, raw_text: str
    ) -> QueuedMessage:
        message = self._new(text, attachments, raw_text)
        self.append(message)
        return message

    async def submit(
        self,
        message: SubmittedInput,
        *,
        state: Callable[[], SessionState],
        prefer_steer: bool,
        steer: Steer | None,
        current: Callable[[], bool],
    ) -> Submission:
        """Order pending turns here. A definitely unaccepted steer can fall back; a lost receipt cannot."""
        if not message.text and not message.attachments:
            raise DeliveryRejected("现在不能发送：没有内容。")
        notice = ""
        if state() is SessionState.RUNNING and prefer_steer:
            try:
                outcome = (
                    await steer(message.text, message.attachments) if steer is not None else None
                )
            except Exception as error:
                raise DeliveryRejected("引导投递状态不明，请先核对记录，未自动重发。") from error
            if outcome is not None and outcome.ok:
                return Submission("steered")
            if not current():
                raise DeliveryRejected("会话绑定已改变，引导未被采纳，未自动重发。")
            if outcome is None or not outcome.over:
                reason = outcome.message if outcome is not None else "这个会话不支持"
                notice = f"没能引导本轮：{reason}。已改为排队，本轮结束后发出。"
        now = state()
        if now in (SessionState.OPENING, SessionState.RUNNING) or (
            now is SessionState.READY and (self or self.claiming or notice)
        ):
            self.enqueue(message.text, message.attachments, raw_text=message.raw)
            return Submission("queued", notice)
        return Submission("dispatch")

    def prepare(self, text: str, attachments: Sequence[Attachment]) -> QueuedMessage:
        if self.preparing is not None:
            raise RuntimeError("Another message is still being prepared")
        self.preparing = self._new(text, attachments, text)
        return self.preparing

    def finish_preparation(self, message: QueuedMessage) -> None:
        if self.preparing is message:
            self.preparing = None

    def wait_once(self, start: Callable[[], asyncio.Future]) -> None:
        if self._waiter is None or self._waiter.done():
            self._waiter = start()

    def stop_waiting(self) -> None:
        waiter, self._waiter = self._waiter, None
        if waiter is not None and not waiter.done() and waiter is not asyncio.current_task():
            waiter.cancel()

    @property
    def claiming(self) -> bool:
        return self._claim is not None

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

    async def dispatch_next(
        self,
        head: QueuedMessage,
        *,
        current: Callable[[], bool],
        prepare: Callable[[Callable[[], bool]], Awaitable[Callable[[], bool]]],
    ) -> bool:
        """Only the checked version at the front may start a turn. Edits stay possible while waiting."""

        def eligible() -> bool:
            return current() and bool(self) and self[0] is head and not self.claiming

        if self._checking is not None or not eligible():
            return False
        self._checking = head
        try:
            send = await prepare(eligible)
            if not eligible():
                return False
            try:
                accepted = send()
            except DeliveryRejected:
                raise  # The caller can return the unchanged queue, including the rejected head.
            except (Exception, asyncio.CancelledError) as error:
                self.take(head)
                raise DeliveryUncertain(
                    "排队消息投递状态不明，请先核对记录；未自动重发。"
                ) from error
            if not accepted:
                raise DeliveryRejected("会话没有就绪。")
            self.take(head)
            return True
        finally:
            self._checking = None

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

    def withdraw(self, message_id: str) -> QueuedMessage | None:
        item = self.find(message_id)
        if item is not None:
            self.take(item)
            if not self:
                self.stop_waiting()
        return item

    def prioritize(self, message_id: str) -> bool:
        item = self.find(message_id)
        if item is None:
            return False
        self.take(item)
        return self.restore(item, position=0)

    async def steer(
        self,
        message_id: str,
        send: Callable[[str, Sequence[Attachment]], Awaitable[SteerOutcome]] | None,
        *,
        current: Callable[[], bool],
    ) -> Delivery:
        """Claim before awaiting. Only a definite refusal on the same binding may re-enter the queue."""
        item = self.find(message_id)
        if item is None:
            return Delivery("missing")
        if self._claim is not None or self._checking is not None:
            return Delivery("busy")
        self._claim = item
        epoch = self._withdrawal
        index = self.take(item)
        assert index is not None
        try:
            result = await send(item.text, item.attachments) if send is not None else None
        except Exception:
            return Delivery("unknown", item)
        finally:
            self._claim = None
        if result is not None and result.ok:
            return Delivery("accepted")
        if not current():
            return Delivery("detached", item)
        if self._withdrawal != epoch:
            return Delivery("withdrawn", item)
        if result is not None and result.over:
            self.restore(item, position=0)
            return Delivery("first")
        self.restore(item, position=index)
        return Delivery("waiting", item, result.message if result is not None else "这个会话不支持")

    def clear(self) -> None:
        """Discard messages when the session caller explicitly closes them."""

        self._withdrawal += 1
        self._waiting.clear()
        self.stop_waiting()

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
