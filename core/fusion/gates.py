# --------------------------------------------------------------------------
# Info      :   Independently reversible Fusion stages.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-19
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Independently reversible Fusion stages."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol


class GatePreferences(Protocol):
    """The per-profile switches supplied to Fusion."""

    fusion_gates: dict[str, bool]


GATES = (
    "drive",
    "brief",
    "report",
    "route",
    "acceptance",
    "inject",
    "map",
    "observer",
    "v3",
    "unit_plan",
    "order_selection",
    "order_review",
    "order_adaptive",
)
DEFAULT: bool | frozenset[str] = True
"""What a gate is when the settings do not name it. Tests narrow this to the gates they exercise."""


def enabled(settings: GatePreferences, name: str) -> bool:
    """Check a registered feature flag without loading a profile."""

    if name not in GATES:
        raise ValueError(f"Unknown Fusion gate: {name}")
    return settings.fusion_gates.get(
        name, DEFAULT if isinstance(DEFAULT, bool) else name in DEFAULT
    )


class TeamGates:
    """One conversation's switches; a runtime restored only for inspection has every gate off."""

    def __init__(self, settings: Callable[[], GatePreferences | None]) -> None:
        self._settings = settings

    def on(self, name: str) -> bool:
        settings = self._settings()
        return settings is not None and enabled(settings, name)
