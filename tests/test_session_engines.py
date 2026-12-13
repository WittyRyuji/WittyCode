# --------------------------------------------------------------------------
# Info      :   Verify session engine admission, event lifetime and disposal without a desktop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   An explicit target may fail; neither opening nor cleanup substitutes an engine.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.session.binding.engines import EngineUnavailable, SessionEngines, SessionLaunch
from core.session.binding.registry import ResumeError
from core.session.state import SessionState


def test_launch_uses_only_the_selected_engine_and_its_options():
    async def scenario():
        own, native = AsyncMock(), AsyncMock()
        engines = SessionEngines({"own": own, "native": native})
        transcript, handoff = object(), object()
        launch = SessionLaunch("native", "light", "low", "ask", None)
        handle = await engines.open_new(launch, "project", transcript, handoff)
        assert handle is native.open_new.return_value
        native.open_new.assert_awaited_once_with(
            "project",
            model="light",
            reasoning="low",
            autonomy="ask",
            transcript=transcript,
            handoff=handoff,
        )
        own.open_new.assert_not_called()
        with pytest.raises(EngineUnavailable):
            await engines.open_saved("unknown", "project", "saved", title="one", modified=1)
        own.open_saved.assert_not_called()
        native.open_saved.assert_not_called()

    asyncio.run(scenario())


def test_legacy_and_current_keys_share_one_listener_and_one_shutdown():
    async def scenario():
        engine = Mock(close_all=AsyncMock(), open_new=AsyncMock())
        engines = SessionEngines({"wittyharness": engine, "chatgpt": engine})
        assert engines.require("chatgpt") is engines.require("wittyharness") is engine
        launch = SessionLaunch("chatgpt", "api:chatgpt:model", "", "ask", None)
        assert launch.engine == "wittyharness" and launch.model == "api:chatgpt:model"
        listener = Mock()
        engines.listen(listener)
        engine.add_listener.assert_called_once()
        event = engine.add_listener.call_args.args[0]
        handle = await engines.open_new(launch, "project", object())
        event(handle, "ready")
        listener.assert_called_once_with(handle, "ready")
        await engines.close()
        engine.remove_listener.assert_called_once_with(event)
        engine.close_all.assert_awaited_once()

    asyncio.run(scenario())


def test_explicit_import_will_not_take_an_existing_native_handle():
    handle = SimpleNamespace(session_id="saved", close=AsyncMock())
    engine = SimpleNamespace(controllers=[handle], open_saved=AsyncMock())
    engines = SessionEngines({"native": engine})
    with pytest.raises(ResumeError, match="session.import.in_use"):
        asyncio.run(engines.open_for_import("native", "project", "saved", title="one", modified=1))
    engine.open_saved.assert_not_called()
    handle.close.assert_not_called()


@pytest.mark.parametrize("resume", [True, False])
def test_shutdown_revokes_events_and_waits_for_late_handles(resume):
    async def scenario():
        entered, release, closing = asyncio.Event(), asyncio.Event(), asyncio.Event()
        handle = SimpleNamespace(state=SessionState.READY, close=AsyncMock())

        async def open_handle(*args, **kwargs):
            entered.set()
            await release.wait()
            return handle

        engine = SimpleNamespace(
            open_new=open_handle,
            open_saved=open_handle,
            add_listener=Mock(),
            remove_listener=Mock(),
            stop_starting=Mock(),
            close_all=AsyncMock(side_effect=closing.set),
        )
        engines = SessionEngines({"selected": engine})
        seen = Mock()
        engines.listen(seen)
        event = engine.add_listener.call_args.args[0]
        event(handle, "opening")
        launch = SessionLaunch("selected", "main", "", "ask", "auto")
        pending = asyncio.create_task(
            engines.open_saved("selected", "project", "saved", title="", modified=0)
            if resume
            else engines.open_new(launch, "project", object())
        )
        await entered.wait()
        stop = asyncio.create_task(engines.close())
        await closing.wait()
        assert not stop.done()
        engine.remove_listener.assert_called_once_with(event)
        event(handle, "state")  # A callback that had already been copied before disconnect.
        seen.assert_called_once_with(handle, "opening")
        with pytest.raises(EngineUnavailable):
            await engines.open_new(launch, "project", object())
        stop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stop
        release.set()
        with pytest.raises(EngineUnavailable):
            await pending
        await engines.close()
        handle.close.assert_awaited_once()
        engine.close_all.assert_awaited_once()
        engine.stop_starting.assert_called_once()

    asyncio.run(scenario())
