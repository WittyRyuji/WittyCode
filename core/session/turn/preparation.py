# --------------------------------------------------------------------------
# Info      :   Own interruptible pre-dispatch work for one logical session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Nested preparation shares its task; competing sends cannot take its place.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from core.error.base import WittyError


class PreparationBusy(WittyError, ValueError):
    """Another command already owns the session's preparation."""


class Preparation:
    def __init__(self) -> None:
        self._task: asyncio.Future | None = None

    @property
    def task(self) -> asyncio.Future | None:
        return self._task

    @contextmanager
    def current(self) -> Iterator[None]:
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("Preparation needs a running task")
        if self._task is task:
            yield
            return
        self.claim(task)
        try:
            yield
        finally:
            self.release(task)

    def start(
        self,
        spawn: Callable[[], asyncio.Future],
        finished: Callable[[asyncio.Future], None] | None = None,
    ) -> None:
        if self._task is not None:
            raise PreparationBusy("input.preparation.busy", sent="no")
        task = self._task = spawn()

        def done(task: asyncio.Future) -> None:
            if self.release(task) and finished is not None:
                finished(task)

        task.add_done_callback(done)

    def claim(self, task: asyncio.Future) -> None:
        if self._task is not None:
            raise PreparationBusy("input.preparation.busy", sent="no")
        self._task = task

    def release(self, task: asyncio.Future) -> bool:
        if self._task is not task:
            return False
        self._task = None
        return True

    def cancel(self) -> bool:
        if self._task is None:
            return False
        self._task.cancel()
        return True
