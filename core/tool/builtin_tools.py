# --------------------------------------------------------------------------
# Info      :   Assemble the built-in tool catalog for a local model loop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   The registry holds only the capabilities installed by this assembly.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.tool import files, read_output, shell, skill_tool, todo
from core.tool.registry import ToolRegistry


def builtin_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for module in (read_output, files, shell, todo, skill_tool):
        module.register(registry)
    return registry
