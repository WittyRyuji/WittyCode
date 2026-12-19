# --------------------------------------------------------------------------
# Info      :   Execute a source-bound backend handoff using the installed session engines.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Prepare on the source, open exactly one destination, then let Session commit its identity.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.harness.switcher import BackendSwitcher, SwitchError, Transfer
from core.session.archive.binding import archive_sid_of
from core.session.binding.engines import SessionEngines, SessionLaunch
from core.session.binding.replacement import Replacement
from core.session.meter.token_count import UsageLedger


@dataclass(frozen=True)
class Destination:
    launch: SessionLaunch
    transfer: Transfer
    configure: Callable[[Any, UsageLedger], None]
    retained: dict | None
    local_checkpoint: bool


class BackendChange:
    def __init__(
        self, sessions, engines: SessionEngines, switcher: BackendSwitcher, history, meter
    ):
        self.sessions, self.engines, self._switcher = sessions, engines, switcher
        self._history, self._meter = history, meter

    async def run(self, session, *, old_row, title, prepare, identity, window_of):
        source = session.controller

        def require_source():
            if self.sessions.for_handle(source) is not session:
                raise SwitchError("session.switch.changed")

        require_source()
        sid = await archive_sid_of(self._meter.root, source)
        require_source()
        dest = await prepare()
        require_source()
        transfer = dest.transfer
        replacement = Replacement(
            self.sessions,
            session,
            self._history,
            engine=dest.launch.engine,
            model=dest.launch.model,
            old_row=old_row,
            title=title,
            prior=transfer.prior,
            retained=dest.retained,
            identity=identity,
            save_candidate=(lambda handle: handle.checkpoints.replacement())
            if dest.local_checkpoint
            else None,
        )
        return await self._switcher.replace(
            source,
            session.ledger,
            transfer,
            replacement=replacement,
            open_target=lambda draft: self.engines.open_new(
                dest.launch, session.project, draft, transfer.payload
            ),
            configure=dest.configure,
            window_of=window_of,
            archive_meter=self._meter,
            sid=sid,
        )
