# --------------------------------------------------------------------------
# Info      :   Drain waiting inputs one at a time on the binding that owns their delivery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A cancelled check returns its inputs. A lost acknowledgement is never authorization to send again.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Literal

from core.session.input.messages import DeliveryUncertain, DraftInput
from core.session.state import SessionState


@dataclass(frozen=True)
class Undelivered:
    reason: Literal["offline", "plan", "cancelled", "rejected", "unknown"]
    items: tuple[DraftInput, ...]
    error: Exception | None = None


class SessionOutbox:
    def __init__(
        self,
        sessions,
        delivery,
        *,
        timeout,
        spawn,
        returned,
        settled,
        recorded,
        changed,
        completed,
        advance_goal,
        activity,
        closing,
    ):
        self._sessions, self._delivery, self._timeout, self._spawn = (
            sessions,
            delivery,
            timeout,
            spawn,
        )
        self._returned, self._settled, self._recorded = returned, settled, recorded
        self._changed, self._closing = changed, closing
        self._completed, self._advance_goal, self._activity = completed, advance_goal, activity

    def follow(self, session, controller):
        def current():
            return not self._closing() and self._sessions.for_handle(controller) is session

        if not current():
            return
        settled = self._delivery.follow(session, controller)
        if settled is None:
            return
        had_goal = session.goals.active is not None
        self._settled(session, settled)
        if settled.disconnected or not current():
            return
        if settled.ended:
            self._completed(session)
        if not current():
            return
        if session.queue:
            self.pump(session)
        elif settled.ended:
            self._advance_goal(session)
        if current():
            self._activity(session, had_goal)

    def settle(self, session):
        self._settled(session, session.queue.reconcile(session.controller))

    def record(self, session, text, attachments):
        source = session.controller
        turn = source.transcript.turns[-1]
        session.queue.track(source, turn, text, attachments)
        self._recorded(session, text)
        if not turn.running:
            asyncio.get_running_loop().call_soon(self.follow, session, source)

    def released(self, session, source):
        """A fast turn may have ended before its preparation task released the session."""
        if (
            not self._closing()
            and self._sessions.for_handle(source) is session
            and (session.queue or session.queue.ran)
        ):
            self.follow(session, source)

    def queued(self, session, source):
        if source.state is SessionState.OPENING:
            session.queue.wait_once(lambda: self._spawn(self._connected(session, source)))
        elif source.state is SessionState.READY:
            self.pump(session)

    async def _connected(self, session, source):
        ready = await self._sessions.wait_connected(session, source, self._timeout)
        if not session.queue or self._sessions.for_handle(source) is not session:
            return
        if ready:
            self.pump(session)
        else:
            self._drain(session, "offline")

    def _drain(self, session, reason, error=None):
        if items := session.queue.drain():
            self._returned(session, Undelivered(reason, tuple(items), error))

    def pump(self, session):
        source, queue = session.controller, session.queue

        def bound():
            return self._sessions.for_handle(source) is session

        if (
            not bound()
            or self._closing()
            or session.preparation.task is not None
            or session.switching
            or not queue
            or queue.claiming
            or source.state is not SessionState.READY
        ):
            return
        if queue.failed_tail(source.state, source.transcript.turns):
            self.settle(session)
            return
        if getattr(source, "fusion_resume_waiting", False):
            return
        if self._delivery.awaiting_plan(source):
            self._drain(session, "plan")
            return
        head = queue[0]

        async def dispatch():
            try:
                accepted = await self._delivery.send_queued(
                    session, source, head, settle=self.settle
                )
            except DeliveryUncertain as error:
                if self._sessions.owns(session):
                    following = queue.drain() if bound() else []
                    self._returned(
                        session,
                        Undelivered("unknown", ((head.text, head.attachments), *following), error),
                    )
            except Exception as error:
                if bound() and queue and queue[0] is head:
                    self._delivery.discard_title(session)
                    self._drain(session, "rejected", error)
            else:
                if accepted and bound():
                    self.record(session, head.text, head.attachments)

        def finished(task):
            if not bound():
                return
            if task.cancelled():
                self._drain(session, "cancelled")
            self._changed(session)
            self.released(session, source)

        session.preparation.start(lambda: self._spawn(dispatch()), finished)
