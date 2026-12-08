# --------------------------------------------------------------------------
# Info      :   Build the cached and native instructions for one model request.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Keep stable model prefixes; pass fresh instructions to native agents.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass

from core.prompt.instructions import build_instructions, instruction_snapshot


@dataclass(frozen=True, slots=True)
class TurnInstructions:
    cached: str
    current: str
    update: dict | None
    notes: tuple[str, ...]


def prepare(snapshot, project, *, visible, extra_sections, **options) -> TurnInstructions:
    notes, sections = [], {}
    current = build_instructions(project, notes=notes, sections=sections, **options)
    for key, value in extra_sections.items():
        sections[key] = value
        current += "\n\n" + value
    cached, update = instruction_snapshot(snapshot, current, sections, visible=visible)
    return TurnInstructions(cached, current, update, tuple(notes))
