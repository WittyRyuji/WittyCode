# --------------------------------------------------------------------------
# Info      :   Discover Factory CLI without opening a native conversation.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   An explicit path is authoritative; discovery never changes PATH.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import sys


def _registered_path_dirs():
    """Read just the two persistent PATH values; never change the current process environment."""
    import winreg

    for hive, name in (
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
    ):
        try:
            with winreg.OpenKey(hive, name) as key:
                value, kind = winreg.QueryValueEx(key, "Path")
            if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                for entry in winreg.ExpandEnvironmentStrings(value).split(";"):
                    directory = Path(entry.strip().strip('"'))
                    if directory.is_absolute():
                        yield directory
        except OSError:
            continue


def _find_factory_cli(name):
    """Prefer the process PATH; then try known installs, never recurse through the user's disk."""
    if path := shutil.which(name):
        return path
    if sys.platform != "win32":
        binary = Path.home() / ".local" / "bin" / name
        return str(binary) if binary.is_file() and os.access(binary, os.X_OK) else None
    for directory in _registered_path_dirs():
        binary = directory / "droid.exe"
        if binary.is_file():
            return str(binary)
    standalone = Path.home() / "bin" / "droid.exe"
    if standalone.is_file():
        return str(standalone)
    local = os.environ.get("LOCALAPPDATA")
    if local and Path(local).is_absolute():
        bundles = []
        for folder in (Path(local) / "Factory").glob("app-*"):
            match = re.fullmatch(r"app-(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?", folder.name)
            if match:
                version = tuple(map(int, match[1].split(".")))
                bundles.append((version, not match[2], match[2] or "", folder))
        for *_, folder in sorted(bundles, reverse=True):
            binary = folder / "resources" / "bin" / "droid.exe"
            if binary.is_file():
                return str(binary)
    return None


def locate(configured: str = "", finder=None) -> Path | None:
    path = configured.strip()
    if path:
        chosen = Path(path)
        return chosen.resolve() if chosen.is_file() else None
    found = (finder or _find_factory_cli)("droid")
    return Path(found) if found else None
