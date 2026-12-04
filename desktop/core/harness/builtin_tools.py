# --------------------------------------------------------------------------
# Info      :   Assemble the built-in tool catalog for a local model loop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   The registry holds only the capabilities installed by this assembly.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.tool.registry import ToolRegistry
from desktop.core.harness import fs_tools, outputs, shell, skill_tool, todo


def builtin_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for module in (outputs, fs_tools, shell, todo, skill_tool):
        module.register(registry)
    return registry
