# --------------------------------------------------------------------------
# Info      :   Who checks a work order's delivery: never its author's model, preferably another vendor.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Pure; the work policy supplies the configured seats and their profiles.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Who checks a work order's delivery (a Runner or a QualitySampler): never its author's model, preferably another
vendor, and not one far weaker than the author by the Artificial Analysis intelligence index (``iindex``).

The order: drop the author's own model; keep the candidates whose index is at most ``TOLERANCE`` below the author's;
among them another vendor first, at any seat; with none, a different model of the same vendor, L1 on a
quality-leaning session and L3 otherwise; when no candidate is close enough, the strongest one still checks, and its
receipt shows both indices so Main can weigh the verdict. With no other model there is no independent check.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from core.provider.sources import GROK_PREFIX

TOLERANCE = 5
"""Index points a reviewer may lie below the author and still count as its peer."""
QUALITY_LEAN = 50
"""At or above this cost-quality preference the stronger and the L1 seat are preferred."""

_VENDORS: tuple[tuple[str, str], ...] = (
    (r"\bgpt|\bo[134]\b|o[134]-|codex|chatgpt", "OpenAI"),
    (r"claude|opus|sonnet|haiku", "Anthropic"),
    (r"gemini", "Google"),
    (r"deepseek", "DeepSeek"),
    (r"grok", "xAI"),
    (r"qwen", "Alibaba"),
    (r"kimi|moonshot", "Moonshot"),
    (r"glm|zhipu", "Zhipu"),
    (r"mistral|codestral|devstral", "Mistral"),
    (r"llama", "Meta"),
    (r"\bswe-", "Cognition"),
)


def vendor(model: str, actual: str = "") -> str:
    """The vendor of a configured model: by its route, else by the keywords of its model name; ``""`` unknown."""
    if model.startswith("chatgpt:"):
        return "OpenAI"
    if model.startswith(GROK_PREFIX):
        return "xAI"
    name = (actual or model.rsplit(":", 1)[-1]).casefold()
    for pattern, who in _VENDORS:
        if re.search(pattern, name):
            return who
    return "Cognition" if model.startswith("devin:") else ""


@dataclass(frozen=True, slots=True)
class Candidate:
    model: str
    """The configured page id (``chatgpt:…``, ``api:…``, ``devin:…``)."""
    seat: str
    iindex: float | None = None
    cost: float | None = None
    actual: str = ""
    """The provider's own model name, when it differs from the page id's (an API route)."""

    @property
    def key(self) -> str:
        return (self.actual or self.model.rsplit(":", 1)[-1]).casefold()

    @property
    def vendor(self) -> str:
        return vendor(self.model, self.actual)


@dataclass(frozen=True, slots=True)
class Choice:
    candidate: Candidate
    reason: str
    weaker: bool
    """The reviewer's index is more than ``TOLERANCE`` below the author's."""


def _strongest(pool: Sequence[Candidate]) -> Candidate:
    return max(pool, key=lambda c: (c.iindex if c.iindex is not None else -1.0, -(c.cost or 0)))


def _by_preference(pool: Sequence[Candidate], preference: int, seat: str) -> Candidate:
    seated = [c for c in pool if c.seat == seat] or list(pool)
    if preference >= QUALITY_LEAN:
        return _strongest(seated)
    return min(
        seated, key=lambda c: (c.cost if c.cost is not None else float("inf"), -(c.iindex or 0))
    )


def choose(author: Candidate, candidates: Sequence[Candidate], preference: int) -> Choice | None:
    """The reviewer for ``author``'s delivery among ``candidates`` (every configured seat), or ``None``."""
    pool = [c for c in candidates if c.key != author.key]
    if not pool:
        return None
    if author.iindex is None:
        peers = list(pool)
    else:
        peers = [c for c in pool if c.iindex is not None and c.iindex >= author.iindex - TOLERANCE]
    others = [c for c in peers if c.vendor and c.vendor != author.vendor]
    if others:
        return Choice(
            _by_preference(others, preference, ""), "another vendor at a comparable index", False
        )
    if peers:
        seat = "L1" if preference >= QUALITY_LEAN else "L3"
        return Choice(
            _by_preference(peers, preference, seat),
            f"same vendor only: another model, {seat} preferred at preference {preference}",
            False,
        )
    return Choice(_strongest(pool), "no comparable model: the strongest other model", True)
