# --------------------------------------------------------------------------
# Info      :   Restore execution for the published segments of an existing logical session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The reader keeps its binding and ledger until both linked history and the backend are ready.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from functools import partial

from core.session.binding.identity import SavedAddress
from core.session.binding.registry import ResumeError
from core.session.meter.token_count import UsageLedger


class SavedExecution:
    def __init__(self, sessions, engines, history, *, links, retire):
        self._sessions, self._engines, self._history = sessions, engines, history
        self._links, self._retire = links, retire

    async def activate(self, session, source, address: SavedAddress, *, keep_ledger: bool):
        def current():
            return (
                self._sessions.for_handle(source) is session
                and session.row == address.row
                and address.current(self._links())
            )

        if not current():
            raise ResumeError("session.binding.changed")
        if self._engines.get(source.engine) is None:
            raise ResumeError("session.resume.offline")
        history = ledger = None
        if address.predecessors:
            history = await asyncio.to_thread(
                self._history.require_linked, address.row, session.project
            )
            if not keep_ledger:
                ledger = UsageLedger.from_json(history["ledger"])
        target = await self._sessions.resume(
            session,
            source,
            partial(self._engines.open_saved, source.engine),
            self._retire,
            current=current,
        )
        if history is not None:
            session.history = history
        if ledger is not None:
            session.ledger = ledger
        return target

    def inspect(self, session, source):
        return self._sessions.inspect_saved(
            session, source, partial(self._engines.open_for_import, source.engine), self._retire
        )
