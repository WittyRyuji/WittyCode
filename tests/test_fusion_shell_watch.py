# --------------------------------------------------------------------------
# Info      :   Runner heartbeats stay local; only a final result or the enclosing deadline goes…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-26
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Runner heartbeats stay local; only a final result or the enclosing deadline goes to the model."""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from desktop.core.harness.builtin_tools import builtin_registry
from desktop.core.harness import shell
from desktop.core.harness.command_call import Call
from core.tool.registry import ToolContext
from desktop.core.harness.toolset import HarnessTools

pytestmark = pytest.mark.fusion_gates


def python_command(monkeypatch, source):
    monkeypatch.setattr(shell, "HEARTBEAT_SECONDS", 0.03)
    monkeypatch.setattr(
        shell, "_launch", lambda *_: ([sys.executable, "-u", "-c", source], dict(os.environ))
    )


def test_explicit_local_health_failure_returns_one_result_and_cleans_up(tmp_path, monkeypatch):
    python_command(monkeypatch, "import time; print('last checkpoint'); time.sleep(30)")

    async def go():
        tools = HarnessTools(builtin_registry(), ToolContext(tmp_path), "full")
        tools.runner_shell = True
        snapshots = []
        watch = None

        def check(_call, status):
            nonlocal watch
            snapshots.append(status)
            watch = tools.active_shell
            return (
                "test worker missed its required acknowledgement"
                if status.output_idle is not None
                else None
            )

        tools.shell_health_check = check
        check_call = Call(
            "item", "check", "shell", '{"command":"run tests"}', {"command": "run tests"}
        )
        result = await asyncio.wait_for(tools.run(check_call), 8)
        assert result.is_error and "last checkpoint" in result.output
        assert result.output.count("Stopped after a local health check failed") == 1
        assert "missed its required acknowledgement" in result.output
        assert "Process-tree termination confirmed." in result.output
        assert snapshots[-1].output_idle is not None
        assert watch is not None and watch.tree_stopped and tools.active_shell is None

    asyncio.run(go())
