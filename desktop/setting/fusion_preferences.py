# --------------------------------------------------------------------------
# Info      :   Validate and display Fusion-only desktop preferences.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Seat selection and work-order bounds are independent of the single-chat step limit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Writing a preference does not grant a work order or start a turn."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from core.provider.sources import PREFIXES
from core.fusion.team.continuity import RetainedTeam
from core.fusion.team.policy import FusionError, Policy
from core.fusion.team.preferences import FUSION_SEAT_MODEL_LIMIT, fusion_light_pool
from desktop.setting.profile import AppSettings, STEP_BUDGET_RANGE
from desktop.ui.service.platform import AppError


def session_policy(settings: AppSettings) -> Policy:
    """Take a new session's seat snapshot; legacy global call/token defaults are not grants."""
    lights = tuple(fusion_light_pool(settings))
    return Policy(
        main=settings.fusion_main,
        workers=tuple(settings.fusion_workers),
        lights=lights,
        light=lights[0] if lights else "",
        max_calls=0,
        max_tokens=0,
        max_seconds=settings.fusion_max_seconds,
        preference=settings.fusion_preference,
        reasoning=settings.fusion_reasoning,
        max_seconds_adaptive=settings.fusion_max_seconds_adaptive,
    )


def retained_snapshot(session) -> dict | None:
    capture = getattr(getattr(session.controller, "team", None), "snapshot", None)
    live = capture(session.ledger) if capture is not None else None
    return live if live is not None else (session.history or {}).get("fusion")


def selected_team(session, settings: AppSettings) -> tuple[Policy, RetainedTeam | None]:
    try:
        raw = retained_snapshot(session)
        if raw is None:
            return session_policy(settings), None
        team = RetainedTeam.decode(Path(session.project), raw)
        return team.registry.policy, team
    except FusionError as error:
        raise AppError("Fusion 配置不可用；请检查设置或保留的专家配置，原会话未改变。") from error


def view(settings: AppSettings) -> dict:
    lights = fusion_light_pool(settings)
    return {
        "fusionMain": settings.fusion_main,
        "fusionWorkers": list(settings.fusion_workers),
        "fusionLights": lights,
        "fusionLight": lights[0] if lights else "",
        "fusionReasoning": dict(settings.fusion_reasoning),
        "fusionPreference": settings.fusion_preference,
        "fusionMaxCalls": settings.fusion_max_calls,
        "fusionMaxTokens": settings.fusion_max_tokens,
        "fusionMaxSeconds": settings.fusion_max_seconds,
        "fusionMaxSecondsAdaptive": settings.fusion_max_seconds_adaptive,
        "fusionStepsMin": settings.fusion_steps_min,
        "fusionStepsMinAdaptive": settings.fusion_steps_min_adaptive,
        "fusionStepsMax": settings.fusion_steps_max,
        "fusionStepsMaxAdaptive": settings.fusion_steps_max_adaptive,
    }


async def apply(
    s: AppSettings,
    key: str,
    value: Any,
    *,
    check_speed: Callable[[str], Awaitable[None]],
    find_model: Callable[[str], Mapping[str, Any] | None],
) -> None:
    if (
        key == "fusionMain"
        and isinstance(value, str)
        and len(value) <= 512
        and (not value or value.startswith(PREFIXES))
    ):
        await check_speed(value)
        s.fusion_main = value
    elif (
        key == "fusionLight"
        and isinstance(value, str)
        and len(value) <= 512
        and (not value or value.startswith(PREFIXES))
    ):
        # Legacy single-choice bridge: it replaces the whole L3 pool, and the scalar mirror stays the first item.
        await check_speed(value)
        s.fusion_lights = [value] if value else []
        s.fusion_light = value
    elif (
        key in ("fusionWorkers", "fusionLights")
        and isinstance(value, list)
        and len(value) <= FUSION_SEAT_MODEL_LIMIT
        and all(
            isinstance(item, str) and len(item) <= 512 and item.startswith(PREFIXES)
            for item in value
        )
    ):
        chosen = list(dict.fromkeys(value))
        previous = s.fusion_workers if key == "fusionWorkers" else fusion_light_pool(s)
        for model in chosen:
            if model not in previous:
                await check_speed(model)
        if key == "fusionWorkers":
            s.fusion_workers = chosen
        else:
            s.fusion_lights = chosen
            s.fusion_light = chosen[0] if chosen else ""
    elif key == "fusionReasoning":
        from core.fusion.team.reasoning import reasoning_map, reasoning_model

        try:
            levels = reasoning_map(value)
        except ValueError as error:
            raise AppError("Fusion 思考等级设置不合法。") from error
        for key, effort in levels.items():
            model = reasoning_model(key)
            if s.fusion_reasoning.get(key, s.fusion_reasoning.get(model)) == effort:
                continue  # Keep older selections even if their model is temporarily unavailable.
            chosen = find_model(model)
            if chosen is None or effort not in chosen.get("efforts", ()):
                raise AppError("所选模型不支持这个思考等级。")
        s.fusion_reasoning = levels
    elif key == "fusionPreference" and type(value) is int and 0 <= value <= 100:
        s.fusion_preference = value
    elif key == "fusionMaxCalls" and type(value) is int and 1 <= value <= 1000:
        s.fusion_max_calls = value
    elif key == "fusionMaxTokens" and type(value) is int and 1 <= value <= 2**53 - 1:
        s.fusion_max_tokens = value
    elif key == "fusionMaxSeconds":
        pair = {"seconds": value, "adaptive": False} if type(value) is int else value
        if not (
            isinstance(pair, Mapping)
            and set(pair) == {"seconds", "adaptive"}
            and type(pair["adaptive"]) is bool
            and type(pair["seconds"]) is int
            and 1 <= pair["seconds"] <= 86_400
        ):
            raise AppError("这个设置的值不合法。")
        s.fusion_max_seconds, s.fusion_max_seconds_adaptive = pair["seconds"], pair["adaptive"]
    elif key == "fusionSteps":
        pair = value if isinstance(value, Mapping) else {}
        low, high = pair.get("min"), pair.get("max")
        low_adaptive, high_adaptive = pair.get("minAdaptive"), pair.get("maxAdaptive")
        valid = (
            set(pair) == {"min", "minAdaptive", "max", "maxAdaptive"}
            and type(low) is int
            and type(high) is int
            and STEP_BUDGET_RANGE[0] <= low <= STEP_BUDGET_RANGE[1]
            and STEP_BUDGET_RANGE[0] <= high <= STEP_BUDGET_RANGE[1]
            and type(low_adaptive) is bool
            and type(high_adaptive) is bool
            # A disabled input never counts as inverted; a both-manual inversion is refused whole.
            and (low_adaptive or high_adaptive or low <= high)
        )
        if not valid:
            raise AppError("这个设置的值不合法。")
        s.fusion_steps_min, s.fusion_steps_min_adaptive = low, low_adaptive
        s.fusion_steps_max, s.fusion_steps_max_adaptive = high, high_adaptive
    else:
        raise AppError("这个设置的值不合法。")
