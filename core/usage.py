# --------------------------------------------------------------------------
# Info      :   Shared token counters for session metering and team receipts.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep checkpoint ownership and the running ledger in the session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


def token_count(value: Any) -> int | None:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return (
        int(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
        else None
    )


@dataclass(frozen=True, slots=True)
class Tokens:
    """Token counts in one shape for every engine (what ``viewmodel.usage_json`` reads).

    ``input_tokens`` is what was not served from the cache; ``cache_creation_tokens`` is ``None`` where the engine has
    no such figure (the Responses API)."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int | None = None
    cache_read_tokens: int = 0

    @classmethod
    def of(cls, usage: Any) -> Tokens | None:
        """From an engine's usage object (attributes ``input_tokens`` …), a page / cache JSON (``input``, ``output``,
        ``cacheWrite``, ``cacheRead``) or an engine's notification (``inputTokens``…)."""
        if usage is None:
            return None
        if isinstance(usage, Tokens):
            return usage
        if isinstance(usage, Mapping):
            get = usage.get

            def pick(*names: str) -> int | None:
                return next(
                    (n for name in names if (n := token_count(get(name))) is not None), None
                )

            fields = (
                pick("input", "inputTokens", "input_tokens"),
                pick("output", "outputTokens", "output_tokens"),
                pick("cacheWrite", "cacheCreationTokens", "cache_creation_tokens"),
                pick("cacheRead", "cacheReadTokens", "cache_read_tokens"),
            )
        else:
            fields = tuple(
                token_count(getattr(usage, name, None))
                for name in (
                    "input_tokens",
                    "output_tokens",
                    "cache_creation_tokens",
                    "cache_read_tokens",
                )
            )
        if all(value is None for value in fields):
            return None
        i, o, w, r = fields
        return cls(i or 0, o or 0, w, r or 0)

    @property
    def total(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + (self.cache_creation_tokens or 0)
            + self.cache_read_tokens
        )

    def peak(self, other: Tokens | None) -> Tokens:
        """Field by field the larger: one session's counters only grow, so the larger is the newer."""
        if other is None:
            return self
        write = (
            None
            if self.cache_creation_tokens is None and other.cache_creation_tokens is None
            else max(self.cache_creation_tokens or 0, other.cache_creation_tokens or 0)
        )
        return Tokens(
            max(self.input_tokens, other.input_tokens),
            max(self.output_tokens, other.output_tokens),
            write,
            max(self.cache_read_tokens, other.cache_read_tokens),
        )

    def plus(self, other: Tokens) -> Tokens:
        write = (
            None
            if self.cache_creation_tokens is None and other.cache_creation_tokens is None
            else (self.cache_creation_tokens or 0) + (other.cache_creation_tokens or 0)
        )
        return Tokens(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            write,
            self.cache_read_tokens + other.cache_read_tokens,
        )

    def since(self, earlier: Tokens) -> Tokens | None:
        """What was added after ``earlier``; ``None`` when a counter is lower than it was (the series started over)."""
        write = (
            None
            if self.cache_creation_tokens is None and earlier.cache_creation_tokens is None
            else (self.cache_creation_tokens or 0) - (earlier.cache_creation_tokens or 0)
        )
        parts = (
            self.input_tokens - earlier.input_tokens,
            self.output_tokens - earlier.output_tokens,
            self.cache_read_tokens - earlier.cache_read_tokens,
        )
        if min(parts) < 0 or (write is not None and write < 0):
            return None
        return Tokens(parts[0], parts[1], write, parts[2])

    def to_json(self) -> dict[str, Any]:
        return {
            "input": self.input_tokens,
            "output": self.output_tokens,
            "cacheWrite": self.cache_creation_tokens,
            "cacheRead": self.cache_read_tokens,
        }
