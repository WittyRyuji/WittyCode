# --------------------------------------------------------------------------
# Info      :   Expose the terminal facts of an execution, not a live session.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Typed checkpoints shared by the model and native paths."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TurnEnd:
    reason: str
    """``done`` | ``incomplete`` | ``step_limit`` | ``plan`` | ``report``."""
    detail: str = ""
    steps: int = 0


@dataclass(frozen=True, slots=True)
class ExecutionFacts:
    """A settled Session checkpoint and runtime facts for the caller to interpret."""

    committed: bool
    end: TurnEnd | None
    step_limit: int | None
    retry_reason: str
