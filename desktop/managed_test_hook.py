# --------------------------------------------------------------------------
# Info      :   Describe the desktop managed test runner to a model before it receives a prompt.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from pathlib import Path

from core.extension.hooks import BuiltinPromptHook, PromptContext, PromptEvent


def managed_test_prompt(_event: PromptEvent) -> PromptContext:
    from core.python_process import console_python
    from desktop.core import test_runs

    def quote(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    runner = f"& {quote(console_python())} {quote(str(Path(test_runs.__file__).resolve()))} -- "
    return PromptContext(
        text=(
            "If you run tests, use the built-in managed test runner from this session's project root "
            f"(PowerShell: {runner}<executable> <args>), or a project test entry point that already manages its own run. "
            "Keep test processes in the foreground. Put disposable files in WITTYCODE_TEST_WORK and only selected evidence "
            "in WITTYCODE_TEST_EVIDENCE. Each session, thread, and delegated agent runs and cleans up only its own tests. "
            "Do not run another session inside this runner, pass it another run's directory, or clean up for a parent, child "
            "or sibling agent. Never scan or delete pre-existing files or session history. Report cleanup failures."
        )
    )


MANAGED_TEST_HOOK = BuiltinPromptHook(
    id="wittycode.test-cleanup",
    name="测试收尾",
    description="要求每个会话使用独立的测试入口，只清理本次测试的临时文件，保留证据和结论。不会代其他会话或子代理清理。",
    handler=managed_test_prompt,
)
