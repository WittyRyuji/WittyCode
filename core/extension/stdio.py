# --------------------------------------------------------------------------
# Info      :   Describe an MCP launch and optional direct HTTP config without importing a model provider.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Bundled servers receive the application module root explicitly; a configured server name does not confer trust.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.extension.mcp import McpTool

from core.python_process import PACKAGE_ROOT, console_python


@dataclass(frozen=True, slots=True)
class McpCommand:
    name: str
    command: str
    args: tuple[str, ...]
    env: dict[str, str]
    trusted_annotations: bool = False
    http_config: dict | None = None

    @classmethod
    def bundled(
        cls,
        name,
        module,
        *args,
        env=None,
        executable=None,
        trusted_annotations=False,
        http_config=None,
    ):
        return cls(
            name,
            executable or console_python(),
            ("-m", module, *args),
            {
                **(env or {}),
                "PYTHONPATH": str(PACKAGE_ROOT),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            },
            trusted_annotations=trusted_annotations,
            http_config=http_config,
        )


@dataclass(frozen=True, slots=True)
class HostedServer:
    """Contract supplied by the bundled implementation, never inferred from a configured name."""

    command: McpCommand
    instructions: str
    tools: tuple[McpTool, ...]
    retry_label_key: str
