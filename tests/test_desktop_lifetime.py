# --------------------------------------------------------------------------
# Info      :   Exercise startup and shutdown with a suspended desktop consumer.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Use synthetic components; never start an account or model process.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio

import pytest

from desktop.ui.service.platform import AppError
from desktop.ui.service.lifetime import ServiceLifetime
from tests.app_support import make_core


def test_closing_consumers_is_shared_and_engine_release_survives_a_failed_drain():
    async def run():
        log = []
        entered, release = asyncio.Event(), asyncio.Event()
        service = ServiceLifetime(log.append)

        async def background():
            try:
                await asyncio.Event().wait()
            finally:
                log.append("cancelled")

        async def drain():
            entered.set()
            await release.wait()
            raise OSError("synthetic write failure")

        async def close_engines():
            log.append("engines")

        async def late():
            log.append("late")

        service.spawn(background())
        options = dict(
            stop=(lambda: log.append("stopped"),), drain=(drain,), close_engines=close_engines
        )
        first = asyncio.create_task(service.shutdown(**options))
        await asyncio.wait_for(entered.wait(), 3)
        second = asyncio.create_task(service.shutdown(**options))
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(asyncio.CancelledError):
            await service.spawn(late())
        release.set()
        with pytest.raises(ExceptionGroup) as failed:
            await second
        assert isinstance(failed.value.exceptions[0], OSError)
        assert log == ["stopped", "cancelled", "engines"] and not service.tasks

    asyncio.run(run())


def test_inflight_page_mount_cannot_reply_after_the_service_has_closed(tmp_path, monkeypatch):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        core, *_ = make_core(tmp_path, plan=False, projects=False)

        async def memory():
            entered.set()
            await release.wait()
            return {}

        monkeypatch.setattr(core.memory_panel, "initialize", memory)
        opening = asyncio.create_task(core.call("app.init", {}))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            await core.shutdown()
            release.set()
            with pytest.raises(AppError, match="退出"):
                await opening
            assert not core.sessions and not core.service_lifetime.tasks
        finally:
            release.set()
            await core.shutdown()

    asyncio.run(run())
