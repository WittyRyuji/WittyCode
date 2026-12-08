# --------------------------------------------------------------------------
# Info      :   Bind one expert instance to its backend session; a same-named role is not a match.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Fusion owns identities and handoff; this module only verifies the current binding.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bind one expert instance to its backend session; a same-named role is not a match.

``InstanceBinding`` is the durable pin from a logical expert to the physical session that holds its
context. ``load_bound`` reads that session back only while the caller still owns the binding and the
saved record belongs to the same project folder, so a stale or foreign checkpoint never starts work.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class BindingError(Exception):
    """The saved context is missing or no longer belongs to this binding."""


@dataclass(frozen=True, slots=True)
class InstanceBinding:
    """Pin the physical checkpoint to a logical expert; legacy rows used the logical id as sid."""

    owner: str
    expert: str
    session: str = ""
    generation: int = 0

    @property
    def session_id(self) -> str:
        return self.session or self.expert

    def matches(self, sid, origin) -> bool:
        if (
            not self.owner
            or not self.expert
            or sid != self.session_id
            or not isinstance(origin, dict)
            or origin.get("app") != "fusion"
            or origin.get("parent") != self.owner
            or type(self.generation) is not int
        ):
            return False
        name, generation = origin.get("expert"), origin.get("generation")
        if self.session:
            return name == self.expert and type(generation) is int and generation == self.generation
        return (
            self.generation == 0
            and name in (None, "", self.expert)
            and (generation is None or type(generation) is int and generation == 0)
        )


async def load_bound(
    binding: InstanceBinding,
    *,
    load: Callable[[str], Any],
    project: Path | None,
    current: Callable[[InstanceBinding], bool],
) -> Any:
    """Read the bound session; refuse a missing, replaced or foreign checkpoint."""
    from workspace.project import same_folder

    saved = await asyncio.to_thread(load, binding.session_id)
    if (
        saved is None
        or not current(binding)
        or not binding.matches(saved.id, saved.origin)
        or not same_folder(saved.project, project)
    ):
        raise BindingError(
            "The expert's saved context is unavailable or does not belong to this conversation."
        )
    return saved
