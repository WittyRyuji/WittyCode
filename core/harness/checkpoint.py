# --------------------------------------------------------------------------
# Info      :   Checkpoints Harness requires to be durable before execution continues.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Refusal can retract a provisional first record; uncertainty retains the submitted input.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Checkpoints Harness requires to be durable before execution continues.

``TurnDispatch`` binds a transport dispatch and its write-ahead checkpoint to one physical turn: a
refusal can retract a provisional first record, while an uncertain delivery keeps the submitted
input. ``StateCheckpoint`` persists a state transaction before the next tool or model request.
Session storage performs the ordered writes and reports their failure.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import aclosing
from typing import Any

from core.error.base import WittyError
from core.provider.inference import Started
from core.session.record.store import FIRST_PROMPT

log = logging.getLogger(__name__)


class TurnDispatch:
    def __init__(self, record, writer, *, current, discard_first, publish):
        self.record, self.writer = record, writer
        self._current, self._discard, self._publish = current, discard_first, publish
        self.attempted = self.retained = False

    def ensure_current(self):
        if not self._current():
            raise asyncio.CancelledError

    def enter(self):
        self.ensure_current()
        if not self.writer.written:
            self.record.origin[FIRST_PROMPT] = True
            try:
                self.writer.now(required=True)
            except BaseException:
                self.record.origin.pop(FIRST_PROMPT, None)
                raise
        self.attempted = True

    def keep(self):
        if not self._current():
            return
        provisional = self.record.origin.pop(FIRST_PROMPT, None) is True
        self.retained |= provisional or self.attempted
        if provisional:
            self._publish()

    def refuse(self):
        if not self._current() or self.retained:
            return
        self.attempted = False
        if self.record.origin.get(FIRST_PROMPT) is not True:
            return
        self.writer.flush()
        try:
            self._discard(self.record.id)
        except OSError:
            # If storage is unavailable, do not overwrite the recovery record with an empty history.
            log.warning("could not retract a rejected first prompt", exc_info=True)
            self.keep()
            return
        self.record.origin.pop(FIRST_PROMPT, None)
        self.writer.written = False

    async def stream(self, request, *, open_stream, before_send, refused):
        self.ensure_current()
        before_send()
        self.enter()
        started = False
        try:
            async with aclosing(open_stream(request)) as events:
                async for event in events:
                    if not self._current():
                        raise asyncio.CancelledError
                    if isinstance(event, Started):
                        started = True
                    else:
                        self.keep()
                    yield event
        except Exception as error:
            rejected = (
                error.sent == "no"
                if isinstance(error, WittyError)
                else refused(error, started=started)
            )
            if rejected:
                self.refuse()
            else:
                self.keep()
            raise


class StateCheckpoint:
    """A state transaction that must be durable before any further tool or model request runs."""

    def __init__(self, capture: Callable[[], None], writer: Callable[[], Any]) -> None:
        self._capture, self._writer = capture, writer

    def __call__(self) -> None:
        self._capture()
        self._writer().now(required=True)
