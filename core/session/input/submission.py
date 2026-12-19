# --------------------------------------------------------------------------
# Info      :   Route a submitted message to the current binding or its ordered input queue.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Queued input belongs to the next binding; a steer and its acknowledgement belong to the running turn.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from operator import attrgetter

from core.prompt.attachment import Overage
from core.prompt.handoff import carried_attachments
from core.session.input.delivery import InputRefused
from core.session.input.messages import DeliveryRejected
from core.session.state import SessionState, SteerOutcome


@dataclass(frozen=True)
class SendResult:
    route: str
    consumed: bool = False
    notice: SteerOutcome | None = None
    over: Overage | None = None


class SessionSubmission:
    def __init__(self, sessions, delivery, *, apply_pending, settle, dispatched, queued):
        self._sessions, self._delivery, self._apply = sessions, delivery, apply_pending
        self._settle, self._dispatched, self._queued = settle, dispatched, queued

    async def send(self, session, message, *, steer, confirmed, preview):
        source = session.controller
        if self._sessions.for_handle(source) is not session:
            raise InputRefused("session.closed", sent="no")
        if session.first_title.running:
            raise InputRefused("input.title.running", sent="no")
        if session.switching or session.preparation.task is not None:
            raise InputRefused("input.delivery.switching", sent="no")
        session.selection.require_readable()
        fusion = getattr(source, "active_team", None)
        changing = session.selection.target is not None or (
            fusion is not None and fusion.settings.pending() is not None
        )
        carried = carried_attachments(source)
        if not changing or (source.state is SessionState.RUNNING and steer):
            problem = source.attachment_problem(carried + message.attachments)
            if problem:
                raise InputRefused(problem.reason, params=problem.params, sent="no")
        if held := message.confirm_size(carried, confirmed=confirmed):
            return SendResult("over", over=held)
        if self._delivery.awaiting_plan(source) and getattr(source, "mode", "") != "spec":
            raise InputRefused("input.plan.pending", sent="no")
        try:
            result = await session.queue.submit(
                message,
                state=lambda: source.state,
                prefer_steer=steer,
                steer=getattr(source, "steer", None),
                current=lambda: self._sessions.for_handle(source) is session,
            )
        except DeliveryRejected as error:
            raise InputRefused(
                error.reason,
                params=error.params,
                sent=error.sent,
                detail=error.detail,
                backend=error.backend,
            ) from error
        if result.route != "dispatch":
            if self._sessions.for_handle(source) is not session:
                raise InputRefused("input.steer.rebound")
            if result.route == "queued":
                self._queued(session, source)
            return SendResult(result.route, consumed=True, notice=result.notice)

        preparing = source.state is SessionState.READY and (
            changing or self._delivery.needs_title(session)
        )
        with session.preparation.current():
            pending = session.queue.prepare(message.raw, message.attachments) if preparing else None
            try:
                with preview() if preparing else nullcontext():
                    consumed = await self._delivery.send(
                        session,
                        message,
                        apply_pending=self._apply,
                        row=attrgetter("row"),
                        settle=self._settle,
                    )
                    if consumed:
                        self._dispatched(session, message.text, message.attachments)
            finally:
                if pending is not None:
                    session.queue.finish_preparation(pending)
        return SendResult("prepared" if preparing else "sent", consumed=consumed)
