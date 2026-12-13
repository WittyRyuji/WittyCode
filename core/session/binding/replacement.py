# --------------------------------------------------------------------------
# Info      :   Stage closed history and publish one replacement execution binding.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A candidate checkpoint is not a committed binding. Keep the source until the receipt is published.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from contextlib import nullcontext

from core.provider.sources import runtime_engine
from core.session.record.history import HistoryUnavailable
from core.session.binding.identity import row_id
from core.session.state import SessionState
from workspace.project import same_folder


async def _settle(write):
    """A cancelled waiter may stop the next write, but it cannot abandon a writer already using the candidate."""
    task = asyncio.create_task(write)
    cancelled = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            cancelled = error
    task.result()
    if cancelled is not None:
        raise cancelled


class Replacement:
    def __init__(
        self,
        sessions,
        session,
        history,
        *,
        engine,
        model,
        old_row,
        title,
        prior,
        retained,
        identity,
        save_candidate=None,
    ):
        self._sessions, self._session, self._source = sessions, session, session.controller
        self._history, self._identity, self._save_candidate = history, identity, save_candidate
        self._engine, self._model, self._old_row = runtime_engine(engine), model, old_row
        self._stored, self._title = session.in_history, title
        self._prior, self._retained = tuple(prior), retained
        self._candidate, self._row, self._staged_ledger = None, "", None
        self._staged_history = None

    def current(self):
        return self._source if self._sessions.for_handle(self._source) is self._session else None

    def validate(self, candidate):
        if (
            self.current() is None
            or candidate is self._source
            or not self._sessions.available(candidate)
            or candidate.state is not SessionState.READY
            or runtime_engine(candidate.engine) != self._engine
            or candidate.model != self._model
            or not isinstance(candidate.session_id, str)
            or not candidate.session_id
            or not getattr(candidate, "project", None)
            or not same_folder(candidate.project, self._session.project)
        ):
            raise HistoryUnavailable("session.switch.identity")
        row = row_id(self._engine, candidate.session_id)
        if (
            row == self._old_row
            or self._candidate is not None
            and (candidate is not self._candidate or row != self._row)
        ):
            raise HistoryUnavailable("session.switch.rebound")
        self._candidate, self._row = candidate, row

    async def checkpoint(self, candidate, ledger, handoff, native):
        self.validate(candidate)
        session = self._session
        history = {
            "project": session.project,
            "title": self._title,
            "activeAt": self._source.active_at,
            "created": session.created_at,
            "turns": [*self._prior, *candidate.transcript.turns],
            "ledger": ledger.to_json(),
            "handoff": handoff,
        }
        if native is not None:
            history["nativeHandoff"] = native.evidence()
        if self._retained is not None:
            history["fusion"] = self._retained
        if self._stored:
            await _settle(asyncio.to_thread(session.selection.stage, self._old_row, self._row))
            self.validate(candidate)
            await _settle(asyncio.to_thread(self._history.save, self._row, history))
            self.validate(candidate)
            if self._save_candidate is not None:
                await _settle(self._save_candidate(candidate))
                self.validate(candidate)
        self._staged_ledger, self._staged_history = ledger, history
        return history

    def publish(self, candidate, ledger, enter_native):
        self.validate(candidate)
        if self._staged_ledger is None or self._staged_ledger is not ledger:
            raise HistoryUnavailable("session.switch.pending")
        session, source = self._session, self._source
        transcript = source.transcript

        def adopt():
            with self._identity(self._old_row, self._row) if self._stored else nullcontext():
                transcript.adopt_binding_draft(
                    candidate.transcript, candidate.model, commit=enter_native
                )

        if not self._sessions.bind(session, source, candidate, prepare=adopt):
            raise HistoryUnavailable("session.binding.foreign")
        candidate.transcript, candidate.active_at = transcript, source.active_at
        session.queue.retire(source)
        session.ledger = ledger
        if self._stored:
            session.history = self._staged_history
