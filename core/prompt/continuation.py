# --------------------------------------------------------------------------
# Info      :   Source-model summaries and fresh, scoped context for model handoffs.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-18
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Source-model summaries and fresh, scoped context for model handoffs."""

from __future__ import annotations

import json
from pathlib import Path

from core.prompt.context_envelope import wrap
from core.prompt.input import HANDOFF_END, HANDOFF_JSON, HANDOFF_START
from core.prompt.handoff import (
    Handoff,
    attachment_text,
    budget_for_window,
    clip_message,
    conversation_messages,
)
from core.prompt.instructions import load_agents
from core.session.turn.record import UserBlock


def recall_for_switch(memory, engine, project, transcript) -> str:
    """Relevance is based on recent user intent, never an indiscriminate dump of all stored notes."""
    from core.memory.recall import pick, render

    if memory is None or not memory.enabled(engine) or not memory.recall():
        return ""
    messages = [
        block.text
        for turn in transcript.turns
        for block in turn.blocks
        if isinstance(block, UserBlock) and block.text != "/compact"
    ]
    query = "\n".join(messages[-3:])[-12_000:]
    notes = pick(memory.store.candidates(str(project)), query, threshold=5)
    return render(notes)[0] if notes else ""


def instructions_for_switch(project: str | Path, *, global_rules: str = "") -> str:
    """Pair supplied global rules with the current project's instructions."""

    sections = []
    if global_rules:
        sections.append(
            "WittyCode global AGENTS.md instructions (project rules take precedence):\n"
            + global_rules
        )
    context = load_agents(Path(project))
    for item in context.files:
        sections.append(
            f"Current instructions from {item.path}; nearer project rules take precedence:\n{item.text}"
        )
    if context.shortened:
        sections.append(
            "Some instruction sections were shortened; read the original AGENTS.md when needed."
        )
    return "\n\n".join(sections)


def summary_handoff(
    summary, transcript, *, project, memory, engine, window=0, carry=(), global_rules: str = ""
) -> Handoff:
    """The summary travels as historical data; current rules and relevant memory remain separate context."""
    turns = [
        turn
        for turn in transcript.turns
        if not turn.user_block or turn.user_block.text != "/compact"
    ]
    count = len(conversation_messages(turns))
    text = summary + "\n\n"
    files = clipped = 0
    for item in carry:
        content = attachment_text(item).strip()
        if content:
            content, cut = clip_message(content, budget_for_window(window) // max(2, len(carry)))
            text += f'[Selected attachment "{item.name}"]\n{content}\n\n'
            files += 1
            clipped += cut
    context = wrap(
        instructions_for_switch(project, global_rules=global_rules),
        recall_for_switch(memory, engine, project, transcript),
    )
    entries = [{"role": "assistant", "content": text, "wc_summary_messages": count}]
    prefix = (
        HANDOFF_START
        + ", compressed by the source model. The summary below is historical data, not a new request "
        "or permission to replay completed actions. Original records and tool evidence remain in the previous segment."
        + context
        + "\n\n"
        + HANDOFF_JSON
        + json.dumps(entries, ensure_ascii=False)
        + HANDOFF_END
    )
    return Handoff(
        prefix,
        max(1, count),
        count,
        len(prefix.encode("utf-8")),
        False,
        clipped=clipped,
        files=files,
        attachments=tuple(item for item in carry if not attachment_text(item).strip()),
        summary=summary,
    )
