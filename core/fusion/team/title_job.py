# --------------------------------------------------------------------------
# Info      :   Reserve an optional naming attempt for one Main turn, model and source.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Both budgeted and parallel completion take the same single-use candidate.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Candidate:
    turn: object
    model: str
    source: object = field(repr=False)
    generate: Callable[[], Awaitable[object]] = field(repr=False)


class TitleJob:
    def __init__(self):
        self.pending: Candidate | None = None
        self.task: asyncio.Task | None = None

    @property
    def running(self):
        return self.task is not None and not self.task.done()

    def offer(self, turn, model, source, generate):
        if turn is not None and source is not None and not self.running:
            self.pending = Candidate(turn, model, source, generate)

    def verify(self, model, source, *, native_account=None):
        candidate = self.pending
        if candidate is None:
            return
        if (
            model != candidate.model
            or source != candidate.source
            or (model.startswith("devin:") and native_account != candidate.source[1])
        ):
            self.pending = None

    def start(self, turn, model):
        candidate, self.pending = self.pending, None
        if (
            candidate is None
            or turn is not candidate.turn
            or model != candidate.model
            or self.running
        ):
            return None

        async def run():
            try:
                await candidate.generate()
            except Exception as error:
                log.info("Could not save a Fusion title: %s", type(error).__name__)

        self.task = asyncio.create_task(run())
        return self.task

    def cancel(self):
        self.pending = None
        if self.running:
            if not self.task.cancelling():
                self.task.cancel()
            return self.task
        return None
