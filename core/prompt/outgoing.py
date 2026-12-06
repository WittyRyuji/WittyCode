# --------------------------------------------------------------------------
# Info      :   Assemble model-bound input without consuming a handoff or changing the user's text.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The display gets a carry count; only the backend gets the prefixed text and selected files.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass

from core.prompt.attachment import Attachment
from core.prompt.context_envelope import wrap
from core.prompt.handoff import Handoff


@dataclass(frozen=True, slots=True)
class Outgoing:
    text: str
    attachments: tuple[Attachment, ...]
    carried: tuple[int, bool] | None
    handoff: Handoff | None
    preface: str
    recalled: frozenset[str]


def assemble(
    text, attachments, *, handoff, preface, hook, recalled, approved_plan="", resume=""
) -> Outgoing:
    carry = handoff if handoff is not None and not handoff.empty else None
    approved = (
        "The user explicitly approved this plan for execution:\n\n" + approved_plan
        if approved_plan
        else ""
    )
    suffix = wrap(preface, hook, approved, resume)
    return Outgoing(
        (carry.prefix if carry else "") + text + suffix,
        (carry.attachments if carry else ()) + tuple(attachments),
        (carry.carried, carry.truncated) if carry and carry.carried else None,
        carry,
        preface,
        frozenset(recalled),
    )
