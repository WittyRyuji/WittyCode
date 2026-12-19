# --------------------------------------------------------------------------
# Info      :   Select an identity tier before ranking eligible L2 models.
# Author    :   WittyCode contributors
# Date      :   2026-12-13
# Guide     :   Retain stale references for settings; only enabled catalog ids affect routing.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Seat preferences never change utility scores or seat thresholds."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.fusion.catalog.expert_catalog import valid_stable_id
from core.provider.sources import backend_for

CHECK_IDENTITIES = {"runner": "Runner", "qs": "QualitySampler"}


@dataclass(frozen=True, slots=True)
class SeatAffinity:
    identity: str
    exclusive: bool = False

    def __post_init__(self):
        if not valid_stable_id(self.identity) or type(self.exclusive) is not bool:
            raise ValueError("Invalid expert affinity")


def affinity_map(raw: Any) -> dict[str, SeatAffinity]:
    if not isinstance(raw, Mapping):
        raise ValueError("Expected affinities by model id")
    result = {}
    for model, value in raw.items():
        if not isinstance(model, str) or backend_for(model) is None:
            raise ValueError("Invalid affinity model id")
        if isinstance(value, Mapping):
            value = SeatAffinity(value.get("identity"), value.get("exclusive", False))
        if not isinstance(value, SeatAffinity):
            raise ValueError("Expected an expert affinity")
        result[model] = value
    return result


def affinity_json(items: Mapping[str, SeatAffinity]) -> dict[str, dict[str, Any]]:
    return {
        model: {"identity": entry.identity, "exclusive": entry.exclusive}
        for model, entry in items.items()
    }


def active(
    workers: Sequence[str], items: Mapping[str, SeatAffinity], enabled: Collection[str] | None
) -> dict[str, SeatAffinity]:
    return {
        model: item
        for model in workers
        if (item := items.get(model)) is not None and (enabled is None or item.identity in enabled)
    }


def eligible(model: str, identity: str, items: Mapping[str, SeatAffinity]) -> bool:
    entry = items.get(model)
    return entry is None or not entry.exclusive or entry.identity == identity


def tier(models: Sequence[str], identity: str, items: Mapping[str, SeatAffinity]) -> list[str]:
    """Preserve configured order inside each tier; never promote an unavailable offer."""
    matching, neutral, other = [], [], []
    for model in models:
        entry = items.get(model)
        if entry is None:
            neutral.append(model)
        elif entry.identity == identity:
            matching.append(model)
        elif not entry.exclusive:
            other.append(model)
    return matching or neutral or other
