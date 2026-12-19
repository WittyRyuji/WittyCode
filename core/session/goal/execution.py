# --------------------------------------------------------------------------
# Info      :   Drive an explicitly started goal on the current logical session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Each continuation needs a committed turn and a fresh delivery permit; browsing never starts work.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.error.base import WittyError
from core.prompt.input import SubmittedInput
from core.session.goal.goal import GoalCheckpoint, GoalRefused, GoalRun, ROUNDS, opening
from core.session.input.messages import DeliveryUncertain
from core.session.state import SessionState


OPEN_WAIT = 180.0
"""How long a goal sent as the first message waits for its new session to connect."""


class GoalExecution:
    def __init__(
        self,
        sessions,
        delivery,
        *,
        apply_pending,
        mode,
        spawn,
        changed,
        unconfirmed,
        titled,
        released,
        present,
    ):
        self._present = present
        self._released = released
        self._sessions, self._delivery, self._apply, self._mode = (
            sessions,
            delivery,
            apply_pending,
            mode,
        )
        self._spawn, self._changed, self._unconfirmed, self._titled = (
            spawn,
            changed,
            unconfirmed,
            titled,
        )

    @staticmethod
    def checkpoint(session):
        store = getattr(session.controller, "goal_checkpoint", None)
        return store(lambda: session.in_history) if store else GoalCheckpoint(None, lambda: True)

    def clear(self, session):
        try:
            return session.goals.clear(self.checkpoint(session))
        finally:
            self._changed(session)

    def _allowed(self, session, source):
        return (
            self._sessions.for_handle(source) is session
            and source.state is SessionState.READY
            and not session.queue
            and not session.switching
            and self._mode(session) != "spec"
            and not self._delivery.awaiting_plan(source)
        )

    async def _dispatch(self, session, source, goal, prompt, current):
        def allowed():
            return current() and self._allowed(session, source)

        if not allowed():
            raise GoalRefused("goal.changed", sent="no")
        permit = await self._delivery.prepare(
            session, source, SubmittedInput(goal.text, ()), allowed
        )
        return permit.dispatch(
            lambda: session.selection.dispatch(
                session.row if session.in_history else "",
                lambda: session.goals.dispatch(
                    goal, self.checkpoint(session), lambda: source.send_prompt(prompt)
                ),
            )
        )

    async def _opened(self, session, source):
        """Wait for a new session to connect; a closed, replaced or failed one refuses the goal."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + OPEN_WAIT
        while source.state is SessionState.OPENING:
            if self._sessions.for_handle(source) is not session or loop.time() > deadline:
                raise GoalRefused("goal.offline", sent="no")
            await asyncio.sleep(0.05)
        if self._sessions.for_handle(source) is not session:
            raise GoalRefused("goal.closed", sent="no")
        return source

    async def start(self, session, text):
        if not isinstance(text, str) or not text.strip():
            raise GoalRefused("goal.usage", sent="no")
        text = text.strip()
        source = session.controller
        if self._sessions.for_handle(source) is not session:
            raise GoalRefused("goal.closed", sent="no")
        if source.state is SessionState.OPENING and session.preparation.task is None:
            source = await self._opened(session, source)  # A goal can be the first message.
        if source.state is not SessionState.READY or session.preparation.task is not None:
            raise GoalRefused("goal.busy", sent="no")
        if session.queue:
            raise GoalRefused("goal.queued", sent="no")
        if self._mode(session) == "spec":
            raise GoalRefused("goal.plan", sent="no")
        resuming, accepted = text.lower() == "resume", False
        try:
            goal = GoalRun.requested(text, self.checkpoint(session))
            with session.preparation.current(), session.goals.preparing() as current:
                if session.selection.target is not None:
                    await self._apply(session)
                source = session.controller
                accepted = await self._dispatch(
                    session,
                    source,
                    goal,
                    goal.next_message() if resuming else opening(goal.text),
                    current,
                )
                if not accepted:
                    raise GoalRefused("input.delivery.not_ready", sent="no")
        finally:
            if not accepted:
                self._delivery.discard_title(session)
            self._changed(session)
        if not resuming or getattr(source, "active_team", None) is None:
            self._titled(session, goal.text)
        source.transcript.add_notice(
            self._present(
                "goal.resumed" if resuming else "goal.started", text=goal.text, rounds=ROUNDS
            )
        )
        self._changed(session)

    def pause(self, session, notice, *, finished=False, failure: WittyError | None = None):
        try:
            session.goals.pause(self.checkpoint(session), finished=finished)
        except GoalRefused as error:
            self._unconfirmed(session)
            failure = error
            notice = self._present("goal.unconfirmed", failure=error)
        session.controller.transcript.add_notice(notice, failure=failure)
        self._changed(session)

    def advance(self, session):
        source, goal = session.controller, session.goals.active
        if (
            goal is None
            or self._sessions.for_handle(source) is not session
            or session.preparation.task is not None
        ):
            return
        outcome = session.goals.after_turn(
            source, require_receipt=hasattr(source, "goal_checkpoint")
        )
        if outcome.notice:
            self.pause(session, outcome.notice, finished=outcome.finished)
        elif outcome.note:
            source.transcript.add_notice(outcome.note)
        if not outcome.prompt:
            return
        turn = source.transcript.turns[-1]

        def owns():
            return session.goals.active is goal and self._sessions.for_handle(source) is session

        def current():
            return (
                owns()
                and source.transcript.turns
                and source.transcript.turns[-1] is turn
                and session.selection.target is None
            )

        async def follow():
            try:
                if not await self._dispatch(session, source, goal, outcome.prompt, current):
                    self.pause(session, self._present("goal.not_ready"))
            except DeliveryUncertain as error:
                # GoalRun retains an uncertain checkpoint. Pausing would replace it with a retryable one.
                if self._sessions.for_handle(source) is session:
                    source.transcript.add_notice(
                        self._present("session.failure", failure=error), failure=error
                    )
            except Exception as error:
                if owns():
                    failure = (
                        error if isinstance(error, WittyError) else WittyError("app.command.failed")
                    )
                    self.pause(
                        session,
                        self._present("goal.failed", failure=failure),
                        failure=failure,
                    )
            finally:
                if self._sessions.for_handle(source) is session:
                    self._changed(session)

        def finished(task):
            if self._sessions.for_handle(source) is not session:
                session.goals.detach(goal)
            else:
                if task.cancelled() and owns():
                    self.pause(session, self._present("goal.preparation_stopped"))
                self._released(session, source)

        session.preparation.start(lambda: self._spawn(follow()), finished)
