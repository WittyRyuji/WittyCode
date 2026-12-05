# --------------------------------------------------------------------------
# Info      :   Share primitive ACP decoding across adapters.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Bind to only the current native session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Safe primitive values shared across the ACP binding."""

from __future__ import annotations

from typing import Any

OUTPUT_KEEP_CHARS = 64 * 1024
METHOD_NOT_FOUND = -32601


def _text(value: Any) -> str:
    """Return only an actual string from the wire value."""

    return value if isinstance(value, str) else ""
