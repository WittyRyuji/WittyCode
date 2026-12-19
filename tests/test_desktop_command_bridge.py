# --------------------------------------------------------------------------
# Info      :   Match the Python command inventory to the restricted host and exercise refusal without side effects.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Use synthetic sessions only; an invalid reader action may not turn browsing into backend execution.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from pathlib import Path
import re
from unittest.mock import AsyncMock

import pytest

from core.session.input.messages import DeliveryUncertain
from desktop.ui.service.command_bridge import CommandBridge
from desktop.ui.service.errors import AppError


def test_every_service_command_has_one_named_renderer_entry(tmp_path):
    from tests.app_support import make_core

    async def check():
        core, *_ = make_core(tmp_path, projects=False, plan=False)
        try:
            contract = Path(__file__).resolve().parents[1] / "desktop/ui/host/commands.ts"
            named = set(re.findall(r'^  "([\w.]+)":', contract.read_text(encoding="utf-8"), re.M))
            window = {
                "window.minimize",
                "window.toggleMaximize",
                "window.close",
                "window.isMaximized",
            }
            assert core.bridge.names == named - window
        finally:
            await core.shutdown()

    asyncio.run(check())


def test_the_bridge_does_not_normalize_names_replace_owners_or_replay_uncertain_calls():
    async def check():
        send = AsyncMock(
            side_effect=DeliveryUncertain(
                "input.delivery.unknown", backend="devin", detail={"status": 502, "body": "private"}
            )
        )
        result = {"cursor": 5}
        read = AsyncMock(return_value=result)
        page = {"id": "fixture", "generation": 1, "before": "turn-5"}
        table = {"session.send": send, "session.olderTurns": read}
        with pytest.raises(ValueError, match="Duplicate"):
            CommandBridge(table, table, closing=lambda: False)
        bridge = CommandBridge(table, closing=lambda: False)
        with pytest.raises(AppError, match="没有这个操作"):
            await bridge.call("session_send")
        with pytest.raises(AppError, match="参数"):
            await bridge.call("session.send", [])
        assert await bridge.call("session.olderTurns", page) is result
        read.assert_awaited_once_with(page)
        send.assert_not_awaited()
        with pytest.raises(AppError, match="投递状态不明") as caught:
            await bridge.call("session.send", {"text": "hello"})
        send.assert_awaited_once_with({"text": "hello"})
        assert caught.value.sent == "unknown" and caught.value.backend == "devin"
        assert caught.value.detail == {"status": 502} and caught.value.code == 502

    asyncio.run(check())


def test_invalid_tab_controls_preserve_a_read_only_history_handle(tmp_path, monkeypatch):
    from tests.app_support import ready_core, save_conversation

    async def check():
        core, _, _, _, engine = await ready_core(tmp_path, projects=False)
        try:
            await core.call("project.add", {"path": str(tmp_path)})
            row = save_conversation(engine, tmp_path, "example", "Local history")
            await core.call("project.refresh")
            opened = await core.call("session.openSaved", {"id": row, "projectId": str(tmp_path)})
            tab = core.sessions[opened["id"]]
            reader = tab.controller
            activate = AsyncMock(side_effect=AssertionError("unexpected execution promotion"))
            monkeypatch.setattr(core.tabs, "activate", activate)
            for name, data in (
                ("session.choose", {"field": "model", "value": "example", "attachments": 1}),
                ("fusion.authorizeModel", {"model": None}),
                ("fusion.changeMain", {}),
                ("fusion.transferExpert", {"agentId": "x", "model": "m", "role": "bad"}),
            ):
                with pytest.raises(AppError):
                    await core.call(name, {**opened, **data})
            for name, data in (
                ("session.approvePlan", {"planId": ""}),
                ("session.goal", {"text": None}),
                ("fusion.resumeExpert", {"agentId": []}),
                ("session.answerPermission", {"promptId": "stale", "value": "deny"}),
                ("session.answerQuestion", {"promptId": "stale", "answers": []}),
            ):
                assert not (await core.call(name, {**opened, **data}))["ok"]
            activate.assert_not_awaited()
            assert tab.controller is reader and not engine.controllers
        finally:
            await core.shutdown()

    asyncio.run(check())


def test_command_failures_translate_at_the_boundary_without_replaying_private_text():
    from functools import partial
    from core.error.base import WittyError
    from desktop.localization.messages import message
    from desktop.ui.service.errors import error_payload

    nested = WittyError("api.setup.variable", params={"name": "EXAMPLE_VARIABLE"})
    failure = AppError(
        "input.title.provider", params={"attempts": 3, "failure": nested}, sent="no", backend="api"
    )
    assert "首条消息没有发出" in error_payload(failure)["ErrorMsg"]
    english = failure.to_payload(partial(message, language="en-US"))
    assert (
        "EXAMPLE_VARIABLE" in english["ErrorMsg"]
        and "first message was not sent" in english["ErrorMsg"]
    )
    unexpected = error_payload(OSError(5, "private supplier reply"))
    assert unexpected == {
        "ErrorCode": 500,
        "ErrorMsg": message("error.app.command.failed"),
        "ErrorDetail": '{"errno": 5}',
    }


def test_steer_without_a_receipt_is_neither_rejected_nor_queued():
    from core.prompt.input import SubmittedInput
    from core.session.input.messages import MessageQueue
    from core.session.state import SessionState

    queue = MessageQueue("sample")
    send = AsyncMock(side_effect=OSError("private"))
    with pytest.raises(DeliveryUncertain) as caught:
        asyncio.run(
            queue.submit(
                SubmittedInput("steer", ()),
                state=lambda: SessionState.RUNNING,
                prefer_steer=True,
                steer=send,
                current=lambda: True,
            )
        )
    assert not queue and send.await_count == 1
    assert caught.value.reason == "input.steer.unknown" and caught.value.sent == "unknown"
