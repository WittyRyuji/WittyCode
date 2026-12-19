# --------------------------------------------------------------------------
# Info      :   Verify optional turn operations cannot revive an old binding or override a denied write.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Exercise the production catalog with no desktop, Fusion runtime, real provider or account.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace


def test_cold_ordinary_tool_catalog_and_turn_bindings(tmp_path):
    subprocess.run(
        [sys.executable, "-IB", str(Path(__file__).resolve())], cwd=tmp_path, check=True, timeout=20
    )


async def exercise():
    class Isolate:
        def find_spec(self, fullname, path, target=None):
            if fullname.split(".")[0] in {"desktop", "tests"} or fullname.startswith(
                ("core.fusion", "core.provider.api", "core.provider.chatgpt", "core.provider.acp")
            ):
                raise AssertionError(fullname)

    sys.meta_path.insert(0, Isolate())
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.harness.command_call import Call, Outcome
    from core.harness.toolset import HarnessTools
    from core.harness.turn_operations import TurnOperations
    from core.tool.builtin_tools import builtin_registry
    from core.tool.registry import ToolContext

    def action(name, **args):
        return Call("item", "call", name, "{}", args)

    tools = HarnessTools(builtin_registry(), ToolContext(project=Path.cwd()), "full")
    names = {schema["name"] for schema in tools.declarations()}
    assert "read_file" in names and "task_push" not in names and "declare_topic" not in names
    path = Path("stock.txt")
    path.write_text("seven", encoding="utf-8")
    read = await tools.run(action("read_file", file_path=path.name))
    assert not read.is_error and "seven" in read.output
    edit = action("edit_file", file_path=path.name, old_str="seven", new_str="three")
    tools.plan = True
    assert (await tools.run(edit)).is_error and path.read_text(encoding="utf-8") == "seven"
    calls = []

    async def receipt(call):
        calls.append(call.name)
        return Outcome("recorded")

    schema = {"name": "receive", "parameters": {"type": "object"}}
    tools.turn_operations.add(schema, receipt, allow_plan=False)
    tools.turn_operations.declarations()[0]["parameters"].clear()
    assert tools.turn_operations.declarations()[0] == schema
    receive = action("receive")
    assert tools.known("receive") and (await tools.run(receive)).is_error and not calls
    tools.plan = False
    assert (await tools.run(receive)).output == "recorded" and calls == ["receive"]

    async def rebind(event, project, payload):
        if event == "PreToolUse":
            tools.turn_operations = TurnOperations()
            tools.turn_operations.add(schema, receipt, allow_plan=False)

    tools.connections = SimpleNamespace(hooks=rebind)
    assert (await tools.run(receive)).is_error and calls == ["receive"]
    tools.connections = None
    tools.turn_operations.add({**schema, "name": "edit_file"}, receipt)
    assert (await tools.run(edit)).is_error and calls == ["receive"]
    assert path.read_text(encoding="utf-8") == "seven"
    try:
        tools.declarations()
    except ValueError as error:
        assert "edit_file" in str(error)
    else:
        raise AssertionError("a duplicate tool was advertised")


if __name__ == "__main__":
    asyncio.run(exercise())
