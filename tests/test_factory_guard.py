# --------------------------------------------------------------------------
# Info      :   Shared private bridge permission, checkpoint and replay ordering.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Model-free callbacks; all state belongs to this test.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from types import SimpleNamespace

import pytest

from core.fusion.native.guard import AcpRun
from core.harness.command_call import ToolDispatcher


def tool_manifest(name="echo"):
    return SimpleNamespace(
        known=lambda n: n == name,
        declarations=lambda: [
            {
                "name": name,
                "description": "Test tool",
                "parameters": {"type": "object", "properties": {}},
            }
        ],
    )


def bridge_for(host, tools, watcher):
    bridge = AcpRun(host)
    bridge.tools, bridge.watcher = tools, watcher
    bridge.dispatcher = ToolDispatcher(tools, watcher)
    bridge.active = True
    return bridge


def test_bridge_checks_permission_and_checkpoints_before_returning_output():
    from core.harness.command_call import ASK, Outcome, Verdict
    from core.harness.runtime import Observer

    events = []

    class Watcher(Observer):
        current = True
        answer = "cancel"

        async def before_tools(self):
            return True

        async def ask(self, call, verdict):
            events.append("asked")
            return self.answer

        async def retain_output(self, call, outcome):
            events.append("retained")

    async def execute(call):
        events.append("executed")
        return Outcome("inert result")

    async def save(*, required):
        assert required
        events.append("saved")

    async def go():
        tools, watcher = tool_manifest(), Watcher()
        tools.run, tools.check = execute, lambda call: Verdict(ASK)
        host = SimpleNamespace(
            model="demo", turn_step_limit=lambda: 4, checkpoints=SimpleNamespace(durable=save)
        )
        bridge = bridge_for(host, tools, watcher)
        params = {"name": "echo", "arguments": {}, "bridgeCallId": "first"}
        await bridge.dispatch("tools/call", params)
        assert events == ["asked", "retained", "saved"]
        watcher.answer = "proceed_once"
        params["bridgeCallId"] = "second"
        result = await bridge.dispatch("tools/call", params)
        assert result["content"] == [{"type": "text", "text": "inert result"}]
        assert events[3:] == ["asked", "executed", "retained", "saved"]
        assert await bridge.dispatch("tools/call", params) == result
        assert events.count("executed") == 1 and bridge.steps == 2

    asyncio.run(go())


@pytest.mark.parametrize(
    ("name", "status", "is_error"),
    [
        ("shell", "error", True),
        ("shell", "done", False),
        ("shell", "cancelled", False),
        ("echo", "error", False),
    ],
)
def test_bridge_preserves_shell_result_status_and_replay(name, status, is_error):
    from core.harness.command_call import ALLOW, Outcome, Verdict
    from core.harness.runtime import Observer

    events = []

    async def save(*, required):
        assert required
        events.append("saved")

    host = SimpleNamespace(
        model="demo",
        turn_step_limit=lambda: 4,
        saved=SimpleNamespace(tools={}),
        checkpoints=SimpleNamespace(durable=save),
    )

    class Watcher(Observer):
        current = True

        async def before_tools(self):
            return True

        def call_done(self, call, outcome):
            state = "cancelled" if outcome.cancelled else "error" if outcome.is_error else "done"
            host.saved.tools[call.call_id] = {"status": state}

    async def execute(call):
        events.append("executed")
        return Outcome("shell probe", is_error=status != "done", cancelled=status == "cancelled")

    async def go():
        tools = tool_manifest(name)
        tools.run, tools.check = execute, lambda call: Verdict(ALLOW)
        bridge = bridge_for(host, tools, Watcher())
        params = {"name": name, "arguments": {}, "bridgeCallId": "shell-probe"}
        reply = await bridge.dispatch("tools/call", params)
        assert reply == {
            "content": [{"type": "text", "text": "shell probe"}],
            **({"isError": True} if is_error else {}),
        }
        assert await bridge.dispatch("tools/call", params) == reply
        assert events == ["executed", "saved"]

    asyncio.run(go())
