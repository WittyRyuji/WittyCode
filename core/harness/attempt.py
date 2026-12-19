# --------------------------------------------------------------------------
# Info      :   Own the lifetime and optional dispatch allowance of a single execution.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Execution receipts, events and limits belong to one attempt, not to the session."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

log = logging.getLogger(__name__)

_Result = TypeVar("_Result")
Status = tuple[int, str]
_OWNER: ContextVar[RunHandle[Any] | None] = ContextVar("harness_turn_owner", default=None)


@dataclass(frozen=True, slots=True)
class TurnEvent:
    """An ordered observation, not permission or proof of delivery."""

    kind: str
    value: object


class RunHandle(Generic[_Result]):
    """Observe, cancel, and wait for one task without starting another execution."""

    def __init__(
        self,
        *,
        status: Callable[[], Status] | None,
        cancel: Callable[[], None] | None,
        step_ceiling: int | None,
        on_accept: Callable[[], None] | None = None,
    ) -> None:
        """Bind status, cancellation and a durable receipt writer to this attempt only."""

        self.task: asyncio.Task[_Result]
        self._step_ceiling = step_ceiling
        self._status = status
        self._cancel = cancel
        self._cancel_sent = False
        self._started = False
        self._on_accept = on_accept
        self._acceptance: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._completion: asyncio.Future[Status] = asyncio.get_running_loop().create_future()
        self._subscribers: set[asyncio.Queue[TurnEvent]] = set()
        self._approval_waits = 0
        self._approval_since: float | None = None
        self._approval_seconds = 0.0
        self._deadlines: dict[asyncio.Timeout, float] = {}
        self.usage_known = True
        self.tokens_left: int | None = None
        self.time_expired = False
        self.budget_stop_at: float | None = None
        self.stop_prompt: Callable[[], None] | None = None

    def record_usage(self, tokens: int | None) -> None:
        """An unmeasured request cannot be made known by a later measured response."""
        self.usage_known = self.usage_known and tokens is not None
        if self.tokens_left is not None and tokens is not None:
            self.tokens_left -= tokens

    @property
    def token_limit_reached(self) -> bool:
        return self.tokens_left is not None and (not self.usage_known or self.tokens_left <= 0)

    @property
    def approval_seconds(self) -> float:
        return self._approval_seconds + (
            asyncio.get_running_loop().time() - self._approval_since
            if self._approval_since is not None
            else 0
        )

    @contextmanager
    def approval_wait(self):
        """Exclude the union of approval waits from this attempt's active-time deadlines."""
        if not self._approval_waits:
            self._approval_since = asyncio.get_running_loop().time()
        self._approval_waits += 1
        self._reschedule_deadlines()
        try:
            yield
        finally:
            self._approval_waits -= 1
            if not self._approval_waits:
                self._approval_seconds = self.approval_seconds
                self._approval_since = None
            self._reschedule_deadlines()

    def _reschedule_deadlines(self) -> None:
        for timeout, deadline in self._deadlines.items():
            # asyncio cannot reschedule a timer after its expiry has begun.
            if not timeout.expired():
                timeout.reschedule(
                    None if self._approval_waits else deadline + self.approval_seconds
                )

    @property
    def step_ceiling(self) -> int | None:
        """A caller may constrain this attempt; ordinary turns have no dispatch ceiling."""

        return self._step_ceiling

    def step_limit(self, session_limit: int) -> int:
        """Respect a live settings change without enlarging a fixed dispatch grant."""

        return session_limit if self.step_ceiling is None else min(session_limit, self.step_ceiling)

    @property
    def started(self) -> bool:
        """Tell whether the start task entered its body."""

        return self._started

    @property
    def cancellation_requested(self) -> bool:
        """Tell whether this handle issued a cancellation request."""

        return self._cancel_sent

    def done(self) -> bool:
        """Return whether the task has left its execution body."""

        return self.task.done()

    def cancel(self) -> bool:
        """Signal cancellation once; native adapters may wait for their own stop reply."""

        if self.done() or self._cancel_sent:
            return False
        self._cancel_sent = True
        if self.started:
            if self._cancel is None:
                self.task.cancel()
            else:
                self._cancel()
        return True

    @property
    def accepted(self) -> bool:
        """Expose positive evidence without treating an unknown turn as unsent."""

        return self._acceptance.done() and self._acceptance.result()

    async def wait_for_acceptance(self) -> bool:
        """Wait for provider evidence; False means an unconfirmed terminal, not proven absence."""

        return await asyncio.shield(self._acceptance)

    async def wait(self, *, deadline: float | None = None) -> Status:
        """Wait without cancelling the provider; an active-time deadline excludes approval waits."""
        if deadline is None:
            return await asyncio.shield(self._completion)
        async with asyncio.timeout_at(
            None if self._approval_waits else deadline + self.approval_seconds
        ) as timeout:
            self._deadlines[timeout] = deadline
            try:
                return await asyncio.shield(self._completion)
            finally:
                del self._deadlines[timeout]

    async def events(self) -> AsyncIterator[TurnEvent]:
        """Read live observations; if too slow, re-read the session instead of blocking it."""

        if self._completion.done():
            yield TurnEvent("terminal", self._completion.result())
            return
        queue: asyncio.Queue[TurnEvent] = asyncio.Queue(maxsize=256)
        self._subscribers.add(queue)
        try:
            while True:
                event = await queue.get()
                yield event
                if event.kind in ("terminal", "resync"):
                    return
        finally:
            self._subscribers.discard(queue)

    def emit(self, kind: str, value: object) -> None:
        """Publish a fact to active subscribers without awaiting them."""

        if not self._completion.done():
            self._publish(TurnEvent(kind, value))

    def _publish(self, event: TurnEvent) -> None:
        """Bound buffering independently for each observer."""

        for queue in tuple(self._subscribers):
            if queue.full():
                self._subscribers.discard(queue)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(TurnEvent("resync", None))
            else:
                queue.put_nowait(event)

    def _finish(self, task: asyncio.Task[_Result]) -> None:
        """Settle exactly once, even when cancelled before entering the body."""

        if task.cancelled():
            status = (2, "cancelled")
        elif task.exception() is not None:
            status = (1, "failed")
        else:
            try:
                status = self._status() if self._status is not None else (0, "done")
            except Exception:
                log.exception("Could not determine the settled turn status")
                status = (1, "failed")
        if not self._acceptance.done():
            self._acceptance.set_result(False)
        self._completion.set_result(status)
        self._publish(TurnEvent("terminal", status))


def report_acceptance() -> None:
    """Latch a correlated provider response in the owning turn, never on local scheduling alone."""

    owner = _OWNER.get()
    if owner is not None and owner.task is asyncio.current_task() and not owner._acceptance.done():
        if owner._on_accept is not None:
            owner._on_accept()
        owner._acceptance.set_result(True)


def report_event(kind: str, value: object) -> None:
    """Publish observations from the active execution and its tool callbacks."""

    if (handle := _OWNER.get()) is not None:
        handle.emit(kind, value)


async def execute_turn(work: Callable[[], Awaitable[_Result]]) -> _Result:
    """Execute the selected binding in the existing turn task, never in a second task."""

    owner = _OWNER.get()
    if owner is not None and owner.task is not asyncio.current_task():
        raise RuntimeError("Turn execution must run in its start task")
    return await work()


def start_turn(
    spawn: Callable[[Coroutine[Any, Any, _Result]], asyncio.Task[_Result]],
    work: Callable[[], Awaitable[_Result]],
    *,
    status: Callable[[], Status] | None = None,
    cancel: Callable[[], None] | None = None,
    discard: Callable[[], Awaitable[None]] | None = None,
    step_ceiling: int | None = None,
    on_accept: Callable[[], None] | None = None,
) -> RunHandle[_Result]:
    """Schedule one attempt and return its handle without awaiting the provider."""

    handle: RunHandle[_Result] = RunHandle(
        status=status, cancel=cancel, on_accept=on_accept, step_ceiling=step_ceiling
    )

    async def run() -> _Result:
        """Bind the executor to this task, including under inherited context."""

        if handle._cancel_sent:
            if discard is not None:
                await discard()
            raise asyncio.CancelledError
        handle._started = True
        token = _OWNER.set(handle)
        try:
            return await execute_turn(work)
        finally:
            _OWNER.reset(token)

    execution = run()
    try:
        handle.task = spawn(execution)
    except BaseException:
        execution.close()
        raise
    handle.task.add_done_callback(handle._finish)
    return handle
