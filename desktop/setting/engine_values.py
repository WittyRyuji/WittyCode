# --------------------------------------------------------------------------
# Info      :   Expose only the live execution values required by each desktop engine.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   The desktop owns edits and defaults. Engines read values without sharing mutable profile state.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from copy import deepcopy
from functools import partial


class EngineValues:
    __slots__ = ("__readers",)

    def __init__(self, profile, fields):
        self.__readers = {name: partial(getattr, profile, name) for name in fields}

    def __getattr__(self, name):
        read = self.__readers.get(name)
        if read is None:
            raise AttributeError(name)
        value = read()
        return deepcopy(value) if isinstance(value, (dict, list)) else value


def acp_values(profile):
    return EngineValues(profile, ("devin_enabled", "devin_path", "devin_autonomy"))


def factory_values(profile):
    return EngineValues(profile, ("factory_enabled", "factory_path"))


def antigravity_values(profile):
    return EngineValues(
        profile, ("antigravity_enabled", "antigravity_path", "antigravity_autonomy")
    )


def model_values(profile):
    return EngineValues(
        profile,
        (
            "chatgpt_enabled",
            "factory_enabled",
            "devin_enabled",
            "antigravity_enabled",
            "chatgpt_autonomy",
            "chatgpt_compact",
            "chatgpt_compact_at",
            "chatgpt_mask",
            "chatgpt_mask_keep",
            "chatgpt_mask_at",
            "reconnect_interval",
            "reconnect_limit",
            "max_steps",
            "think_chinese",
            "answer_language",
            "thinking_language",
            "fusion_gates",
            "fusion_main",
            "fusion_workers",
            "fusion_light",
            "fusion_lights",
            "fusion_preference",
            "fusion_reasoning",
            "fusion_affinities",
            "fusion_max_seconds",
            "fusion_max_seconds_adaptive",
            "fusion_steps_min",
            "fusion_steps_min_adaptive",
            "fusion_steps_max",
            "fusion_steps_max_adaptive",
            "fusion_drive_shared",
            "fusion_drive_warm",
            "fusion_drive_keep_days",
            "fusion_drive_qk",
        ),
    )
