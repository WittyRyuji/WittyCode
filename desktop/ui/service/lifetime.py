# --------------------------------------------------------------------------
# Info      :   Own desktop background work and the ordered shutdown of the service.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Closing the page service is independent of any single model or session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import logging

from desktop.ui.service.errors import error_text

log = logging.getLogger(__name__)


class ServiceLifetime:
    def __init__(self, notice):
        self.closing = False
        self.tasks = set()
        self._shutdown = None
        self._notice = notice

    def spawn(self, work, *, quiet=False):
        task = asyncio.ensure_future(work)
        if self.closing:
            task.cancel()
            return task
        self.tasks.add(task)

        def done(finished):
            self.tasks.discard(finished)
            if not finished.cancelled() and (error := finished.exception()) is not None:
                log.error("background task failed", exc_info=error)
                if not quiet and not self.closing:
                    self._notice(f"操作失败：{error_text(error)}")

        task.add_done_callback(done)
        return task

    async def shutdown(self, *, stop, drain, close_engines):
        if self._shutdown is None:
            self.closing = True
            self._shutdown = asyncio.create_task(self._close(stop, drain, close_engines))
        await asyncio.shield(self._shutdown)

    async def _close(self, stop, drain, close_engines):
        failures = []
        try:
            for action in stop:
                try:
                    action()
                except Exception as error:
                    failures.append(error)
            for action in drain:
                try:
                    await action()
                except Exception as error:
                    failures.append(error)
        finally:
            pending = tuple(self.tasks)
            for task in pending:
                task.cancel()
            try:
                if pending:
                    _, left = await asyncio.wait(pending, timeout=10)
                    if left:
                        log.warning(
                            "%d application tasks did not finish during shutdown", len(left)
                        )
            finally:
                await close_engines()
        if failures:
            raise ExceptionGroup("could not close desktop consumers", failures)
