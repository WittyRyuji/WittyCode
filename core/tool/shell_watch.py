# --------------------------------------------------------------------------
# Info      :   Carry shell progress and a trusted cancellation verdict for one tool call.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   The shell reports elapsed time and output silence; only its caller judges health.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ShellStatus:
    """A snapshot while the foreground process is still running; no output is not a health verdict."""

    elapsed: float
    output_idle: float | None  # None when no output has been received at all.


@dataclass(slots=True)
class ShellWatch:
    """Internal only. A callback may return a trusted health failure, never a verdict inferred from output silence."""

    on_status: Callable[[ShellStatus], str | None]
    failure: str = ""
    tree_stopped: bool = False
    partial_output: str = ""

    def cleanup_note(self) -> str:
        return (
            "Process-tree termination confirmed."
            if self.tree_stopped
            else "Process-tree termination could not be confirmed."
        )
