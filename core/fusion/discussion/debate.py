# --------------------------------------------------------------------------
# Info      :   The debate module.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-22
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Pre-Plan read-only L1–L2 debate coordinator for Fusion discussions.

A debate produces hypotheses and questions for evidence gathering, never verified
findings or an implementation plan. The caller injects a tool-free seat responder
and decides whether to discuss. The quality slider fixes the default and maximum
rounds of an enabled discussion. L2 challenges, L1 synthesizes; only a non-empty
*new* issue may extend discussion past the default, and the cap is a hard stop.
Responder errors and malformed replies propagate as failures.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from core.fusion.errors import WittyFusionError

__all__ = [
    "DEBATE_SEATS",
    "L1_INSTRUCTIONS",
    "L2_INSTRUCTIONS",
    "STATUS_CONCLUDED",
    "STATUS_SKIPPED",
    "STATUS_UNRESOLVED",
    "DebateError",
    "DebateResult",
    "debate_band",
    "run_debate",
]

SeatResponder = Callable[[str, str, str], Awaitable[str]]
"""The injected read-only model call: ``response(seat, instructions, input) -> str``."""

SEAT_L1 = "l1"
SEAT_L2 = "l2"
DEBATE_SEATS = (SEAT_L1, SEAT_L2)

STATUS_CONCLUDED = "concluded"
STATUS_UNRESOLVED = "unresolved"
STATUS_SKIPPED = "skipped"

MIN_SLIDER = 60  # An enabled discussion gets at most one round at or below this value.

L2_INSTRUCTIONS = (
    "You are the L2 adversarial seat of a read-only pre-plan debate. Do not call tools or change anything. "
    "Offer a plausible alternative explanation and the most useful question for distinguishing it from "
    "the current hypothesis. Do not claim verified findings or propose an implementation plan."
)
L1_INSTRUCTIONS = (
    "You are the L1 arbiter of a read-only pre-plan debate. Do not call tools or change anything. "
    "Weigh the topic and the challenges so far. Reply with exactly one JSON object and no other text: "
    '{"hypothesis": "<a provisional explanation or alternatives, or empty>", '
    '"open_issue": "<one concrete question for Get Detail to verify, or empty>"}. '
    "Do not repeat a question already raised, assert verified findings, or settle an implementation plan."
)

_FENCE = re.compile(r"```[a-zA-Z]*\s*(.*?)\s*```", re.DOTALL)


def debate_band(slider: int) -> tuple[int, int]:
    """Map the quality slider to ``(default rounds, hard cap)`` once discussion is enabled."""
    n = max(0, min(100, int(slider)))
    if n <= MIN_SLIDER:
        return (1, 1)
    if n <= 70:
        return (1, 2)
    if n <= 80:
        return (2, 3)
    if n <= 95:
        return (3, 4)
    return (3, 5)


class DebateError(WittyFusionError):
    """A seat reply broke the debate protocol (e.g. L1 returned no JSON decision)."""


@dataclass
class DebateResult:
    """What one discussion produced; even a concluded discussion only offers hypotheses."""

    status: str
    topic: str
    rounds: int = 0
    """Rounds completed by this call."""
    total_rounds: int = 0
    """``prior_rounds`` plus ``rounds`` — the per-request count a rename cannot reset."""
    hypothesis: str = ""
    open_issue: str = ""
    """A question to check with Get Detail."""
    transcript: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""
    """An explanation of an L2 fallback or why no discussion ran."""

    @property
    def concluded(self) -> bool:
        return self.status == STATUS_CONCLUDED

    @property
    def unresolved(self) -> bool:
        return self.status == STATUS_UNRESOLVED


def _normalize(text: str) -> str:
    return " ".join(text.split()).lower()


def _decision(text: str) -> tuple[str, str]:
    """Parse L1's provisional hypothesis and question; a malformed reply is a failure."""
    raw = text.strip()
    fenced = _FENCE.search(raw)
    if fenced is not None:
        raw = fenced.group(1)
    try:
        data = json.loads(raw)
    except ValueError:
        start, end = raw.find("{"), raw.rfind("}")
        if not 0 <= start < end:
            raise DebateError("fusion.debate.json", sent="yes") from None
        try:
            data = json.loads(raw[start : end + 1])
        except ValueError:
            raise DebateError("fusion.debate.json", sent="yes") from None
    if not isinstance(data, dict):
        raise DebateError("fusion.debate.object", sent="yes")
    if data.keys() != {"hypothesis", "open_issue"}:
        raise DebateError("fusion.debate.fields", sent="yes")
    hypothesis, issue = data["hypothesis"], data["open_issue"]
    if not isinstance(hypothesis, str) or not isinstance(issue, str):
        raise DebateError("fusion.debate.values", sent="yes")
    return hypothesis.strip(), issue.strip()


def _round_input(topic: str, transcript: list[dict[str, Any]], challenge: str | None = None) -> str:
    parts = ["Topic: " + topic]
    for entry in transcript:
        parts.append(f"L2 challenge, round {entry['round']}: {entry['challenge']}")
        parts.append(
            f"L1 decision, round {entry['round']}: "
            f"hypothesis={entry['hypothesis'] or '(none)'} open_issue={entry['open_issue'] or '(none)'}"
        )
    if challenge is not None:
        parts.append("L2 challenge, current round: " + challenge)
    return "\n\n".join(parts)


async def run_debate(
    slider: int,
    topic: str,
    response: SeatResponder,
    *,
    prior_rounds: int = 0,
    prior_issues: Iterable[str] = (),
    on_round: Callable[[int], None] | None = None,
) -> DebateResult:
    """Run an enabled discussion and return only provisional hypotheses and questions.

    ``response`` performs one controlled tool-free call per seat. Prior rounds and issues count toward
    the default and the cap; a rename cannot buy more rounds. ``on_round`` runs before each L2 request.
    An empty topic or a spent cap skips without touching the responder. A hypothesis without a new
    question may end the discussion early; only a new question extends it beyond the default.
    Responder and decision errors propagate.
    """
    default, cap = debate_band(slider)
    result = DebateResult(status=STATUS_SKIPPED, topic=topic, total_rounds=max(0, prior_rounds))
    if result.total_rounds >= cap:
        result.note = "The discussion round cap for this request is already spent."
        return result
    if not topic.strip():
        result.note = "No discussion topic was provided."
        return result

    seen = {_normalize(issue) for issue in prior_issues if _normalize(issue)}
    result.status = STATUS_UNRESOLVED
    while result.total_rounds < cap:
        round_no = result.total_rounds + 1
        if on_round is not None:
            on_round(round_no)
        challenge = await response(SEAT_L2, L2_INSTRUCTIONS, _round_input(topic, result.transcript))
        if not isinstance(challenge, str) or not challenge.strip():
            raise DebateError("fusion.debate.empty", sent="yes")
        hypothesis, issue = _decision(
            await response(
                SEAT_L1, L1_INSTRUCTIONS, _round_input(topic, result.transcript, challenge.strip())
            )
        )
        result.transcript.append(
            {
                "round": round_no,
                "challenge": challenge.strip(),
                "hypothesis": hypothesis,
                "open_issue": issue,
            }
        )
        result.rounds += 1
        result.total_rounds += 1
        if hypothesis:
            result.hypothesis = hypothesis
            if not issue:
                result.status = STATUS_CONCLUDED
                return result
        new_issue = bool(issue) and _normalize(issue) not in seen
        if issue:
            result.open_issue = issue
            seen.add(_normalize(issue))
        if result.total_rounds >= default and not new_issue:
            break  # Past the default only a non-empty new issue may extend the debate.
    return result
