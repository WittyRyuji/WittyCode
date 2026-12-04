# --------------------------------------------------------------------------
# Info      :   Describe skill search roots and the profile decisions available to a tool.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Use the injected read-only port; discovery does not authorize an action.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class Source:
    label: str
    """``project`` | ``personal`` | ``plugin`` (shown to the user)."""
    folder: Path
    plugin: Path | None = None
    """The root of the plugin the folder belongs to (``${DROID_PLUGIN_ROOT}`` in its files)."""


class SkillSources(Protocol):
    def skill_sources(self, project: Path) -> Sequence[Source]: ...

    def skill_allowed(self, path: Path, project: Path, *, name: str, source: str) -> bool: ...
