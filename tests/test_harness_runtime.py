# --------------------------------------------------------------------------
# Info      :   Verify independent turn owners and the native tool dispatcher.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Use event barriers and in-memory tools; never contact a model.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Turn start owns a single task, even when another binding is awaiting approval."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from typing import Any

import pytest

from desktop.core.harness.runtime import (
    ALLOW,
    ASK,
    Call,
    Observer,
    Outcome,
    ToolDispatcher,
    Verdict,
    execute_turn,
    start_turn,
)


def test_harness_does_not_import_specific_providers() -> None:
    """Both absolute and package imports must point toward the neutral inference contract."""

    core = Path(__file__).resolve().parents[1] / "desktop" / "core"
    prefixes = tuple(f"desktop.core.{part}" for part in (
        "chatgpt", "devin", "factory", "factory_guard", "llm", "providers", "provider.openai",
    ))
    for file in [*(core / "harness").glob("*.py"), *(core / "provider").glob("*.py")]:
        for node in ast.walk(ast.parse(file.read_bytes())):
            modules = []
            if isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module)
                modules.extend(f"{node.module}.{alias.name}" for alias in node.names)
            assert not any(name == prefix or name.startswith(prefix + ".")
                           for name in modules for prefix in prefixes), (file.name, modules)


class _Tools:
    """Expose one counted operation without a model or shell."""

    def __init__(self, *, approval: bool) -> None:
        """Set the policy independently for each session."""

        self.approval = approval
        self.calls: list[str] = []

    def declarations(self) -> list[dict[str, Any]]:
        """Describe the only tool permitted by this fixture."""

        return [{"name": "demo"}]

    def known(self, name: str) -> bool:
        """Reject other tool names."""

        return name == "demo"

    def check(self, call: Call) -> Verdict:
        """Ask only in the binding whose policy requires confirmation."""

        return Verdict(ASK if self.approval else ALLOW)

    def remember(self, call: Call) -> None:
        """The fixture never grants persistent approval."""

        raise AssertionError("unexpected persistent approval")

    async def run(self, call: Call) -> Outcome:
        """Record a tool execution only after its policy allows it."""

        self.calls.append(call.call_id)
        return Outcome("done")


class _Approval(Observer):
    """Hold a prompt until only its owning test task is cancelled."""

    def __init__(self) -> None:
        """Create deterministic barriers for the pending approval."""

        self.waiting = asyncio.Event()
        self.release = asyncio.Event()

    async def ask(self, call: Call, verdict: Verdict) -> str:
        """Record pending state and hold the approval without using a timer."""

        self.waiting.set()
        await self.release.wait()
        return "proceed_once"


def test_one_binding_waits_while_another_finishes_and_cancel_never_dispatches() -> None:
    """Running a second binding and cancelling a prompt leaves both histories paired."""

    async def scenario() -> None:
        """Submit the two bindings into separate start tasks."""

        waiting, other = _Tools(approval=True), _Tools(approval=False)
        approval = _Approval()
        first = ToolDispatcher(waiting, approval)
        second = ToolDispatcher(other, Observer())
        history_a: list[dict[str, Any]] = []
        history_b: list[dict[str, Any]] = []
        a = start_turn(asyncio.create_task, lambda: first.run_calls(history_a, [Call("a", "a", "demo", "{}")]))
        await asyncio.wait_for(approval.waiting.wait(), 5)
        b = start_turn(asyncio.create_task, lambda: second.run_calls(history_b, [Call("b", "b", "demo", "{}")]))
        try:
            await asyncio.wait_for(b, 5)
            assert other.calls == ["b"] and not a.done()
        finally:
            a.cancel()
            with pytest.raises(asyncio.CancelledError):
                await a
        approval.release.set()  # A late answer cannot revive the already cancelled call.
        assert waiting.calls == []
        assert [item["call_id"] for item in history_a] == ["a"]
        assert [item["call_id"] for item in history_b] == ["b"]

    asyncio.run(scenario())


def test_execute_reuses_start_task_and_refuses_an_inherited_child_task() -> None:
    """An inherited context cannot start another execution of the same turn."""

    async def scenario() -> None:
        """Record the identity at the binding execution boundary."""

        async def invoke() -> asyncio.Task[Any] | None:
            """Run directly, but also exercise accidental child-task execution."""

            with pytest.raises(RuntimeError, match="start task"):
                await asyncio.create_task(execute_turn(bound))
            return await execute_turn(bound)

        async def bound() -> asyncio.Task[Any] | None:
            """Return the current task instead of running inference."""

            return asyncio.current_task()

        handle = start_turn(asyncio.create_task, invoke)
        assert await handle is handle

    asyncio.run(scenario())
