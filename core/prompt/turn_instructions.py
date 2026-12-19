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
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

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


def native_snapshot(
    previous: Mapping[str, Any] | None,
    session: str,
    *,
    instructions: str,
    sections: Mapping[str, str],
    bridge: str,
    tool_index: str,
) -> tuple[str, dict[str, Any]]:
    """Prepare an uncommitted native instruction delta; the caller retains it only after delivery."""
    current = {**sections, "native_mcp": bridge, "native_tool_index": tool_index}
    hashes = {key: sha256(value.encode("utf-8")).hexdigest() for key, value in current.items()}
    state = {"session": session, "sections": hashes}
    if previous is None or previous.get("session") != session:
        return "\n\n".join((instructions, bridge, tool_index)), state
    before = previous["sections"]
    updates = [
        f"[{key}]\n{value}" for key, value in current.items() if before.get(key) != hashes[key]
    ]
    updates.extend(
        f"[{key}]\nThis section is removed; its earlier instructions no longer apply."
        for key in before
        if key not in current
    )
    if not updates:
        return "", state
    return (
        "WittyCode context update: replace only the named sections below. All other current sections stay in force. "
        "Apply these current rules rather than an older snapshot.\n\n" + "\n\n".join(updates),
        state,
    )
