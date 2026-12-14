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

from copy import deepcopy
from core.provider.sources import IMPORT_LABELS, OWN_ENGINE, native_model
from core.harness.attempt import RunHandle
from core.harness.permissions import normalize_level
from core.error.base import WittyError
from core.harness.errors import WittyHarnessError
from core.session.record import replay as saved_history
from core.session.checkpoint.repair import recover
from core.session.meter.context import ContextState
from core.session.lifecycle import HandleLifecycle
from core.session.binding.owned import require_public
from core.session.state import LiveSettings
from core.session.state import PLAN
from core.session.state import SessionState
from core.session.record.store import FIRST_PROMPT
from core.session.turn.record import Turn
from core.session.turn.lifetime import INTERRUPT_GRACE_SECONDS
from dataclasses import replace
from functools import partial
from pathlib import Path
import asyncio
import contextlib
import uuid
import logging
from core.harness.permissions import PendingAnswers
from core.prompt.interaction import answer_text
from core.session.input.delivery import SessionDelivery
from core.session.view.events import SessionEvents
from core.session.goal.execution import GoalExecution
from core.session.binding.lifetime import SessionLifetime
from core.session.input.outbox import SessionOutbox
from core.session.binding.registry import SessionRegistry
from core.session.turn.control import RunControl
from core.session.binding.saved import SavedExecution
from core.session.input.submission import SessionSubmission

log = logging.getLogger(__name__)
DEFAULT_LEVEL = "code"
"""The own loop's permission level when none was chosen (as in ``conversation``)."""
QUEUE_SECONDS = 180.0
"""How long a message typed while a session connects waits for it."""


class TurnQuestions(PendingAnswers):
    """The model's ask-user questions and the answers that belong to the same turn."""

    async def question(self, call, views, source):
        owner = self._current()
        if owner is None or owner is not self._log.active_turn:
            return None
        prompt = self._log.add_question_prompt(call.call_id, views, source=source)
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
        present: Callable[..., str],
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
            present=present,
            titled=recorded,
            released=self.outbox.released,
        )
        self.run_control = RunControl(
            sessions, spawn=spawn, pause_goal=self.goals.pause, present=present
        )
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


COMPACT_CLOSE_SECONDS = 180.0
"""How long closing waits for a running /compact before it stops it."""


async def _settled(task: Any) -> None:
    if isinstance(task, RunHandle):
        await task.wait()
    else:
        await asyncio.wait({task})


class SessionLifecycle:
    """One own-loop session's lifecycle (F5.01): open, reopen, ready, abandon, close and reconnect.

    The session object keeps its transcript, state and listeners; this owner moves it between states
    and notifies the owners of its resources when it closes. Nothing here schedules a turn.
    """

    def __init__(self, host: Any) -> None:
        self.host = host
        self.states = HandleLifecycle(host)

    async def open_new(self) -> None:
        host = self.host
        host.checkpoints.claim()
        memory = host.manager.memory
        host.preface = memory.brief_for(OWN_ENGINE, host.project) if memory is not None else ""
        # An engine with a session root archives; one without (a bare fake manager) is never even asked to.
        host.archive_mirror.pending = (
            host.fusion_parent is None or "all" in getattr(host.fusion_identity, "tools", ())
        ) and isinstance(getattr(host.manager, "root", None), Path)
        self.ready()

    async def open_saved(self, *, worker_checkpoint=None) -> None:
        host = self.host
        host.checkpoints.claim()
        host.notify(
            "state"
        )  # announce the opening tab so its cached history can be shown before reading the archive
        saved = await asyncio.to_thread(host.manager.sessions.load, host.session_id)
        if saved is None:
            raise WittyHarnessError("harness.session.missing", sent="no")
        if worker_checkpoint is None:
            require_public(host.project, saved.project, saved.origin)
        elif host.fusion_parent is None or not worker_checkpoint(saved):
            raise WittyHarnessError("harness.checkpoint.changed", sent="no")
        recovered = await asyncio.to_thread(recover, saved)
        if worker_checkpoint is not None and recovered:
            raise WittyHarnessError("harness.checkpoint.unsettled", sent="no")
        if saved.origin.pop(FIRST_PROMPT, None) is True:
            # The process died before it could tell whether the first dispatch reached the model. Preserve it.
            recovered = True
        recovered_plan = (
            saved.plan.get("status") == "approved" and saved.plan.get("execution") == "starting"
        )
        if recovered_plan:
            saved.plan = {
                "id": uuid.uuid4().hex,
                "text": saved.plan["text"],
                "status": "pending",
                "warning": host.manager.present("session.plan_interrupted"),
            }
            saved.mode = PLAN
        host.saved = saved
        if worker_checkpoint is None or "all" in getattr(host.fusion_identity, "tools", ()):
            host.archive_mirror.reopen()
        host.checkpoints.written = True
        host.requested_model = (
            native_model(saved.model)
            if not saved.fusion and saved.origin.get("app") in IMPORT_LABELS
            else saved.model
        )
        host.reasoning = saved.reasoning
        host.autonomy = normalize_level(saved.autonomy) or DEFAULT_LEVEL
        host.mode = PLAN if saved.mode == PLAN else "auto"
        host.saved_title = saved.title or host.saved_title
        host.transcript.model = host.requested_model or None
        builder, outputs, registry = (
            host.transcript.history_builder(),
            host.outputs,
            host.manager.registry,
        )

        def replay() -> list[Turn]:
            shown_items = outputs.expand(saved.items, strict=False)
            return saved_history.build_turns(builder, registry, replace(saved, items=shown_items))

        host.transcript.adopt_history(builder, await asyncio.to_thread(replay))
        host.meter.restore(saved)
        host.context = ContextState(
            used=saved.context_used or None,
            window=host.manager.model_window(host.model),
            model=host.model,
        )
        host.saved_settings = LiveSettings(
            model=host.model, reasoning=host.reasoning, autonomy=host.autonomy, mode=host.mode
        )
        if saved.fusion:
            from core.fusion.errors import WittyFusionRestoreError

            try:
                await host.team.restore(saved)
            except WittyFusionRestoreError:
                log.exception(
                    "Fusion restore failed",
                    extra={"session_id": host.session_id, "stage": "fusion.restore"},
                )
                raise
        if recovered_plan:
            await host.checkpoints.durable(required=True)
            host.transcript.add_notice(saved.plan["warning"])
        if recovered:
            log.warning(
                "the WittyHarness conversation %s was saved in the middle of a turn (the application closed or crashed); repaired",
                host.session_id,
            )
            writing = asyncio.create_task(
                asyncio.to_thread(host.manager.sessions.save, deepcopy(saved))
            )
            try:
                await asyncio.shield(writing)
            except asyncio.CancelledError:
                with contextlib.suppress(OSError):
                    await asyncio.shield(writing)
                raise
            except OSError:
                log.warning("could not save the repaired conversation", exc_info=True)
        if saved.goal:
            host.transcript.add_notice(host.manager.present("goal.retained"))
        self.ready()

    def ready(self) -> None:
        host = self.host
        memory = host.manager.memory
        host.servers.begin(
            partial(memory.hosted_server, OWN_ENGINE) if memory is not None else None,
            getattr(host.manager, "connections", None),
            host.run,
            host.saved.prompt.setdefault("mcp", {}),
        )
        host.state = SessionState.READY
        host.refresh_context()
        host.notify("state")
        host.changed()
        host.schedule_fusion_recovery()

    def abandon(self, error: BaseException) -> None:
        host = self.host
        self.states.abandoned(
            host.manager.present(
                "session.failure",
                failure=error
                if isinstance(error, WittyError)
                else WittyHarnessError("harness.loop.internal"),
            ),
            before=host.checkpoints.release,
            release=lambda: host.manager.owned.release(host),
        )

    async def close(self) -> None:
        await self.states.close(self.do_close, first=self.host.servers.retire)

    async def do_close(self) -> None:
        host = self.host
        title_task = host.team.title.cancel()
        task = host.slot.task
        if task is not None and not task.done() and getattr(host.slot, "compacting", False):
            # A /compact the user asked for finishes before the session closes; it is not lost.
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError, Exception):
                await asyncio.wait_for(asyncio.shield(_settled(task)), COMPACT_CLOSE_SECONDS)
        if task is not None and not task.done():
            host.approvals.expire()
            host.questions.expire()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                settlement = task.wait() if isinstance(task, RunHandle) else asyncio.shield(task)
                await asyncio.wait_for(settlement, INTERRUPT_GRACE_SECONDS)
        auxiliary = tuple(host._rating_tasks)
        for rating_task in auxiliary:
            rating_task.cancel()
        if title_task is not None:
            auxiliary += (title_task,)
        if auxiliary:
            # Settle usage and release independent transports before releasing the archive lock.
            await asyncio.gather(*auxiliary, return_exceptions=True)
        runtime = host.active_team or host.paused_team
        if runtime is not None:
            await runtime.close()
        await host.native_seat.close()
        await host.servers.close()
        with contextlib.suppress(Exception):
            await host.hook_context.end(
                getattr(host.manager, "connections", None), host.project, host.session_id
            )
        try:
            await host.checkpoints.durable()
        finally:
            host.checkpoints.release()
        self.states.closed(release=lambda: host.manager.owned.release(host))

    async def reconnect(self) -> None:
        """There is no process to lose; a conversation that was marked dead simply goes on."""
        await self.states.reconnect()
