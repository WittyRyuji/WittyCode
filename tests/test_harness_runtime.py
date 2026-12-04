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

from core.harness.command_call import ALLOW, ASK, Call, Outcome, ToolDispatcher, Verdict
from core.harness.attempt import TurnEvent, execute_turn, report_event, start_turn
from core.harness.result import TurnEnd
from core.harness.runtime import AgentLoop, BoundTurn, Observer
from core.provider.inference import Finished, Started, TextDone


def test_harness_does_not_import_specific_providers() -> None:
    """Both absolute and package imports must point toward the neutral inference contract."""

    core = Path(__file__).resolve().parents[1] / "desktop" / "core"
    prefixes = tuple(
        f"desktop.core.{part}"
        for part in (
            "chatgpt",
            "devin",
            "factory",
            "factory_guard",
            "llm",
            "providers",
            "provider.openai",
        )
    )
    for file in [*(core / "harness").glob("*.py"), *(core / "provider").glob("*.py")]:
        for node in ast.walk(ast.parse(file.read_bytes())):
            modules = []
            if isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module)
                modules.extend(f"{node.module}.{alias.name}" for alias in node.names)
            assert not any(
                name == prefix or name.startswith(prefix + ".")
                for name in modules
                for prefix in prefixes
            ), (file.name, modules)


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
        a = start_turn(
            asyncio.create_task, lambda: first.run_calls(history_a, [Call("a", "a", "demo", "{}")])
        )
        await asyncio.wait_for(approval.waiting.wait(), 5)
        b = start_turn(
            asyncio.create_task, lambda: second.run_calls(history_b, [Call("b", "b", "demo", "{}")])
        )
        try:
            assert await asyncio.wait_for(b.wait(), 5) == (0, "done")
            assert other.calls == ["b"] and not a.done()
        finally:
            assert a.cancel()
            assert not a.cancel()
            assert await asyncio.wait_for(a.wait(), 5) == (2, "cancelled")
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
        assert await handle.wait() == (0, "done")
        assert handle.task.result() is handle.task

    asyncio.run(scenario())


def test_native_binding_runs_in_owner_without_constructing_a_model_loop() -> None:
    """Choose the native capability before allocating any local model-loop state."""

    async def scenario() -> None:
        """Collect a native result from the same task created by start."""

        async def native(history, text, attachments, *, steps_used):
            assert history == [] and text == "request" and attachments == () and steps_used == 0
            assert asyncio.current_task() is handle.task
            return TurnEnd("done", steps=1)

        bound = BoundTurn(lambda: pytest.fail("native must not create a loop"), native=native)
        handle = start_turn(asyncio.create_task, lambda: bound.run([], native_input="request"))
        assert await handle.wait() == (0, "done")
        assert handle.task.result() == TurnEnd("done", steps=1)

    asyncio.run(scenario())


@pytest.mark.parametrize("first", [Started(), TextDone("item", "Answer")])
def test_provider_acceptance_is_distinct_from_scheduling_and_completion(first: object) -> None:
    async def scenario() -> None:
        sent, accept, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def stream(_request):
            sent.set()
            await accept.wait()
            yield first
            await finish.wait()
            yield TextDone("item", "Answer")
            yield Finished(None)

        loop = AgentLoop(
            stream,
            _Tools(approval=False),
            Observer(),
            model="fixture",
            reasoning=None,
            instructions="Reply",
        )
        handle = start_turn(asyncio.create_task, lambda: loop.run([]))
        waiter = asyncio.create_task(handle.wait_for_acceptance())
        try:
            await asyncio.wait_for(sent.wait(), 2)
            assert handle.started and not waiter.done()
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            accept.set()
            assert await asyncio.wait_for(handle.wait_for_acceptance(), 2)
            assert not handle.done()
        finally:
            accept.set()
            finish.set()
        assert await asyncio.wait_for(handle.wait(), 2) == (0, "done")
        assert await handle.wait_for_acceptance()

    asyncio.run(scenario())


def test_a_local_failure_never_fabricates_provider_acceptance() -> None:
    async def scenario() -> None:
        async def refused() -> None:
            raise RuntimeError("No provider response")

        handle = start_turn(asyncio.create_task, refused)
        assert not await asyncio.wait_for(handle.wait_for_acceptance(), 2)
        assert await handle.wait() == (1, "failed")

    asyncio.run(scenario())


def test_cancelled_waiter_does_not_stop_execution_or_duplicate_terminal() -> None:
    """Publish ordered events and one terminal even when a separate waiter is cancelled."""

    async def scenario() -> None:
        """Drive the provider with barriers, without wall-clock sleeps."""

        release, started = asyncio.Event(), asyncio.Event()

        async def run() -> None:
            """Emit two facts in the same execution."""

            started.set()
            await release.wait()
            report_event("text_delta", "A")
            report_event("usage", 4)

        handle = start_turn(asyncio.create_task, run)
        await started.wait()
        reading, waiting = asyncio.Event(), asyncio.Event()

        async def collect() -> list[TurnEvent]:
            """Register before releasing the producer."""

            reading.set()
            return [event async for event in handle.events()]

        async def wait_for_terminal() -> tuple[int, str]:
            """Make sure the cancelled observer was actually waiting."""

            waiting.set()
            return await handle.wait()

        reader = asyncio.create_task(collect())
        waiter = asyncio.create_task(wait_for_terminal())
        await reading.wait()
        await waiting.wait()
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert not handle.done()
        release.set()
        assert await reader == [
            TurnEvent("text_delta", "A"),
            TurnEvent("usage", 4),
            TurnEvent("terminal", (0, "done")),
        ]
        assert await handle.wait() == (0, "done")
        assert not handle.cancel()

    asyncio.run(scenario())
