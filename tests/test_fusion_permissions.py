# --------------------------------------------------------------------------
# Info      :   Exercise Fusion permissions through real tool execution with local scripted model…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Exercise Fusion permissions through real tool execution with local scripted model runners only."""

from __future__ import annotations

import asyncio


from desktop.core.harness.builtin_tools import builtin_registry
from desktop.core.harness.command_call import Call
from desktop.core.harness.runtime import AgentLoop, Observer
from core.tool.registry import ToolContext
from desktop.core.harness.toolset import HarnessTools
from tests.chatgpt_support import finish_turn
from tests.fake_responses import call, say
from tests.fakes import until
from tests.test_harness_toolset import StubClient, tool

MAINS = ("chatgpt:gpt-6.1-sol", "devin:swe-2-high")
WORKERS = ("chatgpt:gpt-6-luna", "devin:swe-2-high")
COMMAND = {"command": "New-Item marker.txt"}


async def new_main(core, tmp_path, main_model, worker, autonomy):
    await until(lambda: any(item["source"] == "devin" for item in core.catalog.models), timeout=20)
    core.settings.fusion_main = main_model
    core.settings.fusion_workers = [worker]
    core.settings.fusion_light = worker
    cid = (await core.call("session.new", {"projectId": str(tmp_path / "proj"), "fusion": True}))[
        "id"
    ]
    main = core.sessions[cid].controller
    assert await main.update_settings(autonomy=autonomy)
    assert main.model == main_model.removeprefix("chatgpt:")
    return main


def start_shell(model, main):
    if not main.model.startswith("devin:"):
        model.script(call("shell", COMMAND), say("Main command checked."))
    assert main.send_prompt("[fusion-shell] Create the marker with a command.")


def start_expert_shell(model, main, worker):
    task = {
        "scope": "src",
        "model": worker,
        "role": "worker",
        "task": "[fusion-shell] Create the marker with a command.",
    }
    script = []
    if not main.model.startswith("devin:"):
        script.append(call("delegate_task", task))
    if not worker.startswith("devin:"):
        script.extend([call("shell", COMMAND), say("Expert command checked.")])
    if not main.model.startswith("devin:"):
        script.append(say("Expert result reviewed."))
    if script:
        model.script(*script)
    action = "delegate-acp-shell" if worker.startswith("devin:") else "delegate-shell"
    assert main.send_prompt(f"[fusion-{action}] Delegate the command check.")


async def settle_command(main, *, expert=False, approval=None):
    prompts = main.agent_prompts if expert else main.transcript.pending_prompts
    await until(lambda: bool(prompts()) or main._turn is None, timeout=30)
    pending = prompts()
    if approval is None:
        assert not pending, "The inherited permission should not require another approval."
    else:
        assert len(pending) == 1, "The command should require explicit approval."
        controller = next(iter(main.agents.values())).controller if expert else main
        assert controller.answer_permission(pending[0].id, approval)
    await finish_turn(main, timeout=30)
    assert main.saved.turns[-1].status == "done", main.last_error
    if expert:
        assert next(iter(main.agents.values())).record.status == "done"


class Decline(Observer):
    def __init__(self):
        self.asked = []

    async def ask(self, tool_call, verdict):
        self.asked.append(tool_call.name)
        return "cancel"


def execution(tools, observer):
    return AgentLoop(None, tools, observer, model="scripted", reasoning=None, instructions="")


def test_inherited_mcp_approval_is_tool_specific_and_does_not_bypass_plan(tmp_path):
    async def go():
        parent_client = StubClient("demo", [tool("demo", "one"), tool("demo", "two")])
        child_client = StubClient("demo", parent_client.tools)
        registry = builtin_registry()
        parent = HarnessTools(registry, ToolContext(tmp_path), "code", [parent_client])
        child = HarnessTools(registry, ToolContext(tmp_path), "full", [child_client])
        child.permission_parent = parent
        approved = Call("one", "one", "mcp__demo__one", "{}", {})
        other = Call("two", "two", "mcp__demo__two", "{}", {})
        parent.remember(approved)
        observer = Decline()
        loop = execution(child, observer)
        assert not (await loop._execute(approved)).is_error
        assert (await loop._execute(other)).cancelled
        assert child_client.calls == [("one", {})] and observer.asked == [other.name]
        parent.plan = True
        assert (await loop._execute(approved)).cancelled
        assert child_client.calls == [
            ("one", {})
        ]  # Neither a remembered grant nor the child's full snapshot overrides Plan.
        assert not child.remembered and parent_client.calls == []

    asyncio.run(go())


def test_actual_file_execution_uses_the_main_live_level_and_plan_over_child_snapshots(tmp_path):
    async def go():
        registry = builtin_registry()
        parent = HarnessTools(registry, ToolContext(tmp_path), "full")
        child = HarnessTools(registry, ToolContext(tmp_path), "full")
        child.permission_parent = parent
        observer = Decline()
        loop = execution(child, observer)
        allowed = Call(
            "allow",
            "allow",
            "create_file",
            "{}",
            {"file_path": "allowed.txt", "content": "allowed"},
        )
        restricted = Call(
            "ask",
            "ask",
            "create_file",
            "{}",
            {"file_path": "restricted.txt", "content": "must not be written"},
        )
        assert not (await loop._execute(allowed)).is_error
        assert (tmp_path / "allowed.txt").read_text() == "allowed"
        parent.level = "ask"
        assert (await loop._execute(restricted)).cancelled
        assert not (tmp_path / "restricted.txt").exists() and observer.asked == ["create_file"]
        parent.level = "full"
        parent.plan = True
        parent.remember(restricted)
        assert (await loop._execute(restricted)).cancelled
        assert not (tmp_path / "restricted.txt").exists() and observer.asked == ["create_file"]

    asyncio.run(go())


def test_main_and_child_protected_paths_win_over_full_access_and_grants(tmp_path):
    async def go():
        registry = builtin_registry()
        parent_context = ToolContext(tmp_path, protected=(tmp_path / "main-private.txt",))
        child_context = ToolContext(tmp_path, protected=(tmp_path / "child-private.txt",))
        parent = HarnessTools(registry, parent_context, "full")
        child = HarnessTools(registry, child_context, "full")
        child.permission_parent = parent
        observer = Decline()
        loop = execution(child, observer)
        for name in ("main-private.txt", "child-private.txt"):
            tool_call = Call(
                name,
                name,
                "create_file",
                "{}",
                {"file_path": name, "content": "must not be written"},
            )
            parent.remember(tool_call)
            child.remember(tool_call)
            outcome = await loop._execute(tool_call)
            assert outcome.cancelled and "protected" in outcome.output
            assert not (tmp_path / name).exists()
        assert not observer.asked

    asyncio.run(go())
