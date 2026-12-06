# --------------------------------------------------------------------------
# Info      :   The Session service: one entry that owns logical sessions, their queues and answers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   A client supplies ports (spawn, notices, page updates); Session imports no window.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The Session service: one entry that owns logical sessions, their queues and answers.

``SessionService`` builds the Session's owners and keeps them together: the registry of live
sessions, their lifetime (open, evict, close), first-turn naming and delivery, the outbox that
queues, returns and follows turns, saved-execution recovery, engine events, goals, run control and
submission. A desktop or a future CLI passes ports for what only it can do; the service never
starts a turn by itself and never reaches into a page.

``TurnQuestions`` keeps the model's ask-user questions with the turn that asked them. Tool approvals
are Harness's (``core/harness/permissions.py``); an answer to a question never authorizes a call.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from core.harness.permissions import PendingAnswers
from core.prompt.interaction import answer_text
from core.session.delivery import SessionDelivery
from core.session.events import SessionEvents
from core.session.goal_execution import GoalExecution
from core.session.lifetime import SessionLifetime
from core.session.outbox import SessionOutbox
from core.session.registry import SessionRegistry
from core.session.run_control import RunControl
from core.session.saved_execution import SavedExecution
from core.session.submission import SessionSubmission

QUEUE_SECONDS = 180.0
"""How long a message typed while a session connects waits for it."""


class TurnQuestions(PendingAnswers):
    """The model's ask-user questions and the answers that belong to the same turn."""

    async def question(self, call, views, who):
        owner = self._current()
        if owner is None or owner is not self._log.active_turn:
            return None
        prompt = self._log.add_question_prompt(call.call_id, views, who=who)
        return await self._wait(owner, prompt)

    def answer_question(self, prompt_id, answers) -> bool:
        future = self._future(prompt_id)
        if future is None:
            return False
        texts = None if answers is None else [answer_text(answer) for answer in answers]
        if not self._log.answer_question(prompt_id, texts):
            return False
        future.set_result(
            None if answers is None else [a if isinstance(a, str) else list(a) for a in answers]
        )
        return True


class SessionService:
    def __init__(
        self,
        engines: Any,
        history: Any,
        title_sources: Mapping[str, Callable[[Any], Any]],
        *,
        spawn: Callable[..., Any],
        closing: Callable[[], bool],
        limit: Callable[[], int],
        evictable: Callable[[Any], bool],
        evicted: Callable[[str], None],
        detached: Callable[..., Any],
        links: Callable[[], Mapping[str, str]],
        retire: Callable[..., Any],
        refresh: Callable[..., Any],
        check_speed: Callable[..., Any],
        title_started: Callable[..., Any],
        title_ready: Callable[..., Any],
        title_discarded: Callable[..., Any],
        returned: Callable[..., Any],
        settled: Callable[..., Any],
        recorded: Callable[..., Any],
        changed: Callable[..., Any],
        completed: Callable[..., Any],
        activity: Callable[..., Any],
        adopt: Callable[..., Any],
        candidates: Any,
        model_id: Callable[..., str],
        apply_pending: Callable[..., Any],
        mode: Callable[[Any], Any],
        unconfirmed: Callable[[Any], Any],
        queue_seconds: float = QUEUE_SECONDS,
    ) -> None:
        def quiet(work):
            return spawn(work, quiet=True)

        self.registry = sessions = SessionRegistry()
        self.delivery = SessionDelivery(
            sessions,
            title_sources,
            refresh=refresh,
            check_speed=check_speed,
            title_started=title_started,
            title_ready=title_ready,
            title_discarded=title_discarded,
        )
        self.outbox = SessionOutbox(
            sessions,
            self.delivery,
            timeout=queue_seconds,
            spawn=quiet,
            returned=returned,
            settled=settled,
            recorded=recorded,
            changed=changed,
            completed=completed,
            advance_goal=lambda session: self.goals.advance(session),
            activity=activity,
            closing=closing,
        )
        self.lifetime = SessionLifetime(
            sessions,
            engines,
            limit=limit,
            evictable=evictable,
            evicted=evicted,
            detached=detached,
            closing=closing,
        )
        self.saved_execution = SavedExecution(
            sessions, engines, history, links=links, retire=retire
        )
        self.events = SessionEvents(
            sessions,
            adopt=adopt,
            candidates=candidates,
            model_id=model_id,
            follow=self.outbox.follow,
        )
        self.goals = GoalExecution(
            sessions,
            self.delivery,
            apply_pending=apply_pending,
            mode=mode,
            spawn=quiet,
            changed=changed,
            unconfirmed=unconfirmed,
            titled=recorded,
            released=self.outbox.released,
        )
        self.run_control = RunControl(sessions, spawn=spawn, pause_goal=self.goals.pause)
        self.submission = SessionSubmission(
            sessions,
            self.delivery,
            apply_pending=apply_pending,
            settle=self.outbox.settle,
            dispatched=self.outbox.record,
            queued=self.outbox.queued,
        )

    def find(self, cid: str) -> Any:
        """A live session by its conversation id, or ``None`` once it is closed."""
        return self.registry.get(cid)

    def busy(self) -> list[Any]:
        return [session for session in self.registry.values() if session.controller.busy]
