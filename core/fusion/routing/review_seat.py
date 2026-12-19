# --------------------------------------------------------------------------
# Info      :   Who checks a work order's delivery: never its author's model, preferably another vendor.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-08
# Guide     :   Pure; the work policy supplies the configured seats and their profiles.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Choose an independent Runner or QualitySampler for a work order.

Neither check can use the author or an L2 model reserved for another identity. Runner keeps the
index-first ordering. QS selects a vendor and identity tier in L2, falling back to L1 or L3 by
preference before considering index tolerance. Both indices are included in the verdict.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from core.fusion.routing.affinity import CHECK_IDENTITIES, SeatAffinity, eligible
from core.provider.sources import GROK_PREFIX, split_speed_model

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
        speed = split_speed_model(self.model)
        return (self.actual or (speed[0] if speed else self.model.rsplit(":", 1)[-1])).casefold()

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


def _by_preference(pool: Sequence[Candidate], preference: int) -> Candidate:
    if preference >= QUALITY_LEAN:
        return _strongest(pool)
    return min(
        pool, key=lambda c: (c.cost if c.cost is not None else float("inf"), -(c.iindex or 0))
    )


def choose(
    author: Candidate,
    candidates: Sequence[Candidate],
    preference: int,
    *,
    kind: str = "runner",
    affinities: Mapping[str, SeatAffinity] | None = None,
) -> Choice | None:
    """Runner ranks comparable peers first; QS chooses its vendor and identity tier first."""
    items = affinities or {}
    identity = CHECK_IDENTITIES[kind]
    pool = [
        c
        for c in candidates
        if c.key != author.key and (c.seat != "L2" or eligible(c.model, identity, items))
    ]
    if not pool:
        return None
    preferred = "L1" if preference >= QUALITY_LEAN else "L3"

    def matching(group):
        return [
            c
            for c in group
            if c.seat == "L2" and c.model in items and items[c.model].identity == identity
        ]

    def peers(group):
        if author.iindex is None:
            return group
        return [c for c in group if c.iindex is not None and c.iindex >= author.iindex - TOLERANCE]

    if kind == "qs":
        workers = [c for c in pool if c.seat == "L2"]
        different = [c for c in workers if author.vendor and c.vendor and c.vendor != author.vendor]
        group = matching(different) or different or matching(workers)
        reason = "another vendor in L2" if different else "L2 QualitySampler affinity"
        if not group:
            for seat in (preferred, "L3" if preferred == "L1" else "L1"):
                group = [c for c in pool if c.seat == seat]
                if group:
                    group = [
                        c for c in group if author.vendor and c.vendor and c.vendor != author.vendor
                    ] or group
                    reason = f"independent {seat} at preference {preference}"
                    break
            else:
                return None
        picked = _by_preference(peers(group) or group, preference)
        weaker = (
            author.iindex is not None
            and picked.iindex is not None
            and picked.iindex < author.iindex - TOLERANCE
        )
        return Choice(picked, reason, weaker)

    comparable = peers(pool)
    others = [c for c in comparable if c.vendor and c.vendor != author.vendor]
    if others:
        return Choice(
            _by_preference(matching(others) or others, preference),
            "another vendor at a comparable index",
            False,
        )
    if comparable:
        group = [c for c in comparable if c.seat == preferred] or comparable
        return Choice(
            _by_preference(matching(group) or group, preference),
            f"same vendor only: another model, {preferred} preferred at preference {preference}",
            False,
        )
    return Choice(
        _strongest(matching(pool) or pool), "no comparable model: the strongest other model", True
    )
