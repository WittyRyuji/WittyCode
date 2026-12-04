# --------------------------------------------------------------------------
# Info      :   Resolve variable names against the supplied process or OS environment.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import os
from collections.abc import Mapping


def _lookup(mapping: Mapping[str, str], name: str) -> str | None:
    value = mapping.get(name)
    if value is None and os.name == "nt":
        folded = name.upper()
        value = next(
            (v for k, v in mapping.items() if isinstance(k, str) and k.upper() == folded), None
        )
    return value if isinstance(value, str) and value != "" else None


def _registry_environment() -> dict[str, str]:
    """The user's environment variables as stored in HKCU\\Environment: what a program started now would inherit."""
    if os.name != "nt":
        return {}
    import winreg

    out: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            index = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                if isinstance(value, str):
                    out[name] = value
                index += 1
    except OSError:
        return {}
    return out
