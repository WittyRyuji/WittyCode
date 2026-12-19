# --------------------------------------------------------------------------
# Info      :   Read the model pool supplied by the calling Fusion profile.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Consume values only; do not look up a desktop profile file.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Fusion settings shared by desktop assembly and the executor."""

from __future__ import annotations

FUSION_SEAT_MODEL_LIMIT = 32
"""Guardrail for configured model lists, not a product target."""


def fusion_light_pool(settings: object) -> list[str]:
    """Return the L3 pool, tolerating runtime profiles that only carry the legacy scalar."""

    values = getattr(settings, "fusion_lights", [])
    lights = list(dict.fromkeys(item for item in values if isinstance(item, str) and item.strip()))
    legacy = getattr(settings, "fusion_light", "")
    if not lights and isinstance(legacy, str) and legacy.strip():
        lights = [legacy.strip()]
    return lights[:FUSION_SEAT_MODEL_LIMIT]
