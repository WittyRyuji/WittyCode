# --------------------------------------------------------------------------
# Info      :   Validate configured Fusion seats and their execution ceilings.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Construction and archive hydration validate the same policy and never start a session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from core.provider.sources import backend_for
from core.fusion.routing.affinity import SeatAffinity, affinity_json, affinity_map
from core.fusion.team import SEAT_ROLES
from core.fusion.team.reasoning import reasoning_map


class FusionError(ValueError):
    """A Fusion action cannot be performed under the session's policy."""


def valid_model(value: Any) -> bool:
    return isinstance(value, str) and backend_for(value) is not None


@dataclass(frozen=True, slots=True)
class Policy:
    main: str
    workers: tuple[str, ...]
    light: str
    max_seconds: int = 900
    preference: int = 50  # 0 favours cost, 100 favours quality
    reasoning: Mapping[str, str] = field(default_factory=dict)
    max_seconds_adaptive: bool = (
        False  # Legacy/session-specific policies have an explicit hard limit.
    )

    lights: tuple[
        str, ...
    ] = ()  # The L3 pool; when given it is authoritative and ``light`` mirrors its first entry.

    affinities: Mapping[str, SeatAffinity] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.lights, (list, tuple)) or not all(
            valid_model(model) for model in self.lights
        ):
            raise FusionError("Choose valid lightweight models.")
        # An explicit pool replaces the scalar: a model the user removed must not come back from a stale ``light``.
        lights = tuple(dict.fromkeys(self.lights)) or (self.light,)
        object.__setattr__(self, "lights", lights)
        object.__setattr__(self, "light", lights[0])
        try:
            object.__setattr__(self, "reasoning", reasoning_map(self.reasoning))
            object.__setattr__(self, "affinities", affinity_map(self.affinities))
        except ValueError as error:
            raise FusionError(str(error)) from error
        if not valid_model(self.main):
            raise FusionError("Choose a valid Fusion main model.")
        if not self.workers or not all(valid_model(model) for model in self.workers):
            raise FusionError("Choose at least one valid worker model.")
        if not valid_model(self.light):
            raise FusionError("Choose a valid lightweight model.")
        if (
            type(self.max_seconds_adaptive) is not bool
            or isinstance(self.max_seconds, bool)
            or not isinstance(self.max_seconds, int)
            or not 1 <= self.max_seconds <= 86_400
            or isinstance(self.preference, bool)
            or not isinstance(self.preference, int)
            or not 0 <= self.preference <= 100
        ):
            raise FusionError("The Fusion policy is invalid.")

    def seat_pool(self, seat: str) -> tuple[str, ...]:
        return {"L1": (self.main,), "L2": self.workers, "L3": self.lights}.get(seat, ())

    def seat_model(self, seat: str) -> str:
        """Legacy routes use the first model in a seat's pool."""
        if pool := self.seat_pool(seat):
            return pool[0]
        raise FusionError("The Fusion seat is invalid.")

    def allows_order(self, model: str, role: str, seat: str) -> bool:
        """Work orders bind one exact member of a configured pool, not just its first member."""
        return role == SEAT_ROLES.get(seat) and model in self.seat_pool(seat)

    def allowed(self, model: str, role: str, seat: str = "") -> bool:
        """A seated expert may only run its seat's policy model; tool permissions stay with the role."""
        if seat:
            return (
                seat in SEAT_ROLES
                and role in SEAT_ROLES.values()
                and model == self.seat_model(seat)
            )
        return (
            model in self.workers if role == "worker" else role == "light" and model == self.light
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "main": self.main,
            "workers": list(self.workers),
            "light": self.light,
            "maxCalls": 0,  # The 0.4.0 reader requires this integer.
            "maxTokens": 0,
            "maxSeconds": self.max_seconds,
            "maxSecondsAdaptive": self.max_seconds_adaptive,
            "preference": self.preference,
            "lights": list(self.lights),
            "reasoning": dict(self.reasoning),
            "affinities": affinity_json(self.affinities),
        }

    @classmethod
    def from_json(cls, raw: Any) -> Policy:
        if not isinstance(raw, Mapping) or not isinstance(raw.get("workers"), list):
            raise FusionError("The Fusion policy is missing or damaged.")
        if "lights" in raw and not raw["lights"]:
            raise FusionError("Choose at least one lightweight model.")
        return cls(
            raw.get("main"),
            tuple(raw["workers"]),
            raw.get("light"),
            raw.get("maxSeconds", 900),
            raw.get("preference", 50),
            raw.get("reasoning", {}),
            raw.get("maxSecondsAdaptive", "maxSeconds" not in raw),
            raw.get("lights", ()),
            raw.get("affinities", {}),
        )
