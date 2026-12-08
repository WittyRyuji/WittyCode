# --------------------------------------------------------------------------
# Info      :   Backend-neutral model output: assistant items, tool names and command results.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-12
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Backend-neutral model output: assistant items, tool names and command results.

Engines decode their own wire events; what they write into a conversation the same way lives here: the
assistant message item, the shared tool names, and the exit-code marker after a command's output.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


EXECUTE = "Execute"


EDIT = "Edit"


CREATE = "Create"


APPLY_PATCH = "ApplyPatch"


def assistant_item(text: str) -> dict[str, object]:
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def command_result(item: Mapping[str, Any], output: str = "") -> str:
    """The output, followed by Droid's exit-code marker so the page shows a non-zero code the same way."""
    aggregated = item.get("aggregatedOutput")
    text = aggregated if isinstance(aggregated, str) else output
    code = item.get("exitCode")
    if isinstance(code, int) and not isinstance(code, bool):
        marker = f"[Process exited with code {code}]"
        return f"{text.rstrip()}\n\n{marker}" if text.strip() else marker
    return text
