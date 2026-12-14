# --------------------------------------------------------------------------
# Info      :   Map WittyCode permission levels to Antigravity's reported ACP modes.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Preserve native tools and permission requests; never add a skip-permissions flag.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.provider.sources import SOURCE_BY_ID


MODE_OF_LEVEL = {"ask": "default", "code": "accept-edits", "full": "auto"}
LEVEL_OF_MODE = {mode: level for level, mode in MODE_OF_LEVEL.items()}
DEFAULT_LEVEL = SOURCE_BY_ID["antigravity"].default_permission


def normalize_level(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text in MODE_OF_LEVEL else LEVEL_OF_MODE.get(text)


def to_native(level):
    return MODE_OF_LEVEL[normalize_level(level) or DEFAULT_LEVEL]


def level_of(mode):
    return LEVEL_OF_MODE.get(mode) if isinstance(mode, str) else None


def option_label(option_id, name, *, present):
    return name


def levels():
    return SOURCE_BY_ID["antigravity"].permissions
