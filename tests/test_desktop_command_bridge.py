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
from desktop.ui.service.platform import AppError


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
        send = AsyncMock(side_effect=DeliveryUncertain("未确认"))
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
        with pytest.raises(AppError, match="未确认"):
            await bridge.call("session.send", {"text": "hello"})
        send.assert_awaited_once_with({"text": "hello"})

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
                ("fusion.updateBudget", {"maxTokens": "wrong", "maxCalls": 1}),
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
