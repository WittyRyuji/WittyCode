# --------------------------------------------------------------------------
# Info      :   Admit submitted input on its current Session binding before starting a user turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Settings, account and title checks can yield. Recheck the same intent immediately before dispatch.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from core.prompt.handoff import carried_attachments
from core.prompt.input import SubmittedInput
from core.session.input.messages import Delivery, DeliveryRejected, DeliveryUncertain
from core.session.state import SessionState
from core.session.binding.switch_intent import SelectionError
from core.session.title import TitleRefused


class InputRefused(DeliveryRejected):
    """The session or its binding definitely did not accept the input."""


def speed_choice(source):
    read = getattr(source, "speed_choice", None)
    return read() if read is not None else None


@dataclass
class DeliveryPermit:
    current: Callable[[], bool]
    _used: bool = False

    def dispatch(self, submit):
        if self._used or not self.current():
            raise InputRefused("input.delivery.changed", sent="no")
        self._used = True
        return submit()


class SessionDelivery:
    def __init__(
        self,
        sessions,
        title_sources,
        *,
        refresh,
        check_speed,
        title_started,
        title_ready,
        title_discarded,
    ):
        self._sessions, self._titles = sessions, title_sources
        self.refresh, self._check_speed = refresh, check_speed
        self._started, self._ready, self._discarded = title_started, title_ready, title_discarded

    def needs_title(self, session):
        return session.first_title.needed(
            retained=session.in_history, native_title=session.engine not in self._titles
        )

    def discard_title(self, session):
        if not session.in_history and session.first_title.discard():
            self._discarded(session)

    async def prepare(self, session, source, message, current) -> DeliveryPermit:
        session.selection.require_readable()
        revision = session.selection.revision

        def ready():
            return (
                current()
                and session.selection.current_choice(revision)
                and self._sessions.for_handle(source) is session
                and source.state is SessionState.READY
            )

        if not ready():
            raise InputRefused("input.delivery.not_ready", sent="no")
        await self.refresh(session)
        speed = speed_choice(source)
        if isinstance(speed, str) and ready():
            await self._check_speed(speed)
        if not ready():
            raise InputRefused("input.delivery.changed", sent="no")
        problem = source.attachment_problem(carried_attachments(source) + message.attachments)
        if problem:
            raise InputRefused(problem.reason, params=problem.params, sent="no")
        if self.needs_title(session):
            try:
                await session.first_title.resolve(
                    message.raw,
                    self._titles[session.engine](source),
                    current=ready,
                    started=lambda: self._started(session),
                )
            except TitleRefused as error:
                raise InputRefused(
                    error.reason,
                    params=error.params,
                    sent=error.sent,
                    detail=error.detail,
                    backend=error.backend,
                ) from error
            self._ready(session)

        def eligible():
            return ready() and session.first_title.current() and speed_choice(source) == speed

        if not eligible():
            self.discard_title(session)
            raise InputRefused("input.delivery.speed", sent="no")
        return DeliveryPermit(eligible)

    @staticmethod
    def awaiting_plan(source):
        plan = getattr(getattr(source, "saved", None), "plan", {})
        return isinstance(plan, dict) and plan.get("status") == "pending"

    def follow(self, session, source):
        """Consume one transition for this binding only, after pending input preparation releases it."""
        if (
            self._sessions.for_handle(source) is not session
            or session.switching
            or session.preparation.task is not None
        ):
            return None
        if source.state is SessionState.RUNNING:
            session.queue.ran = True
        elif source.state in (SessionState.READY, SessionState.DEAD):
            return session.queue.reconcile(source, terminal=True)
        return None

    async def expedite(self, session, item, *, wake) -> Delivery:
        source, queue = session.controller, session.queue

        def current():
            return self._sessions.for_handle(source) is session

        def wake_if_ready():
            if current() and queue and source.state is SessionState.READY:
                wake(session)

        if not current() or queue.find(item.id) is not item:
            return Delivery("missing")
        if source.state is SessionState.RUNNING:
            try:
                return await queue.steer(item.id, getattr(source, "steer", None), current=current)
            finally:
                # READY may precede the steer receipt. Recheck ownership when the scheduled callback runs.
                if queue and source.state is SessionState.READY:
                    asyncio.get_running_loop().call_soon(wake_if_ready)
        if source.state is SessionState.READY and queue.prioritize(item.id):
            wake_if_ready()
            return Delivery("first")
        return Delivery("offline")

    async def send_queued(self, session, source, head, *, settle):
        """A queued input cannot select a model, authorize a plan, or take over a resumed turn."""

        def current():
            return (
                self._sessions.for_handle(source) is session
                and source.state is SessionState.READY
                and not self.awaiting_plan(source)
                and not getattr(source, "fusion_resume_waiting", False)
            )

        async def prepare(eligible):
            if session.selection.target is not None:
                raise InputRefused("input.queue.switch", sent="no")
            message = SubmittedInput(
                head.raw_text if head.raw_text is not None else head.text, head.attachments
            )
            permit = await self.prepare(session, source, message, eligible)
            settle(session)
            return lambda: permit.dispatch(
                lambda: source.send_prompt(message.text, message.attachments)
            )

        accepted = await session.queue.dispatch_next(head, current=current, prepare=prepare)
        return accepted and not getattr(source, "fusion_resume_waiting", False)

    async def send(self, session, message, *, apply_pending, row, settle):
        if session.selection.target is not None:
            await apply_pending(session)
        source = session.controller
        permit = await self.prepare(session, source, message, lambda: True)
        settle(session)
        try:
            accepted = permit.dispatch(
                lambda: session.selection.dispatch(
                    row(session) if session.in_history else "",
                    lambda: source.send_prompt(message.text, message.attachments),
                )
            )
            if not accepted:
                raise InputRefused("input.delivery.not_ready", sent="no")
        except (SelectionError, DeliveryRejected, DeliveryUncertain):
            self.discard_title(session)
            raise
        # A local authorization card is a receipt, but not a new turn; its input remains in the composer.
        return not getattr(source, "fusion_resume_waiting", False)
