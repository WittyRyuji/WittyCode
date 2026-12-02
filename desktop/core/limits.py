# --------------------------------------------------------------------------
# Info      :   Load the immutable execution bounds distributed with WittyCode.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Never consult a user's preference file when loading these bounds.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The shipped constraints are independent of the desktop profile."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_FILE = Path(__file__).resolve().parents[2] / "core" / "config.toml"


@dataclass(frozen=True, slots=True)
class ExecutionLimits:
    """Validated bounds shared by preference parsing and the request lifecycle."""

    default_steps: int
    maximum_steps: int
    default_reconnect_interval: int
    maximum_reconnect_interval: int
    maximum_reconnect_attempts: int
    maximum_recall_tokens: int


def load_limits(path: Path) -> ExecutionLimits:
    """Reject malformed limits rather than silently changing execution policy."""

    with path.open("rb") as file:
        config = tomllib.load(file)
    steps, reconnect = config["steps"], config["reconnect"]
    numbers = (
        steps["default"],
        steps["maximum"],
        reconnect["default_interval_seconds"],
        reconnect["maximum_interval_seconds"],
        reconnect["maximum_attempts"],
        config["recall"]["maximum_tokens_per_turn"],
    )
    if not all(type(value) is int and value >= 1 for value in numbers):
        raise ValueError("Execution limits must be positive integers")
    if numbers[0] > numbers[1] or numbers[2] > numbers[3]:
        raise ValueError("An execution default exceeds its maximum")
    if numbers[1] > 2**53 - 1:
        raise ValueError("The step bound must survive the JSON command boundary exactly")
    if numbers[5] > 8192:
        raise ValueError("Recall may not exceed 8192 tokens per user turn")
    return ExecutionLimits(*numbers)


LIMITS = load_limits(CONFIG_FILE)
DEFAULT_MAX_STEPS = LIMITS.default_steps
MAX_STEPS_RANGE = (1, LIMITS.maximum_steps)
DEFAULT_RECONNECT_INTERVAL = LIMITS.default_reconnect_interval
RECONNECT_INTERVAL_RANGE = (1, LIMITS.maximum_reconnect_interval)
DEFAULT_RECONNECT_LIMIT = LIMITS.maximum_reconnect_attempts
RECONNECT_LIMIT_RANGE = (0, LIMITS.maximum_reconnect_attempts)
