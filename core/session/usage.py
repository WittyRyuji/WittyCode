# --------------------------------------------------------------------------
# Info      :   Count logical session use across resumptions and model changes.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Keep totals separate from per-model attribution and binding counters.
# Version   :   0.1 dev
# Changelog :   0.1 move the logical session ledger out of token value types
# --------------------------------------------------------------------------
"""Conversation usage ledger across model and provider bindings."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from core.session.tokens import Tokens, _count


def checkpoint_usage(usage: Mapping, models: Mapping) -> tuple[Tokens | None, dict[str, Tokens]]:
    """Read the same accounting snapshot for execution restore and local history inspection."""
    total = Tokens.of(usage) if usage else None
    by_model = {
        model: tokens for model, raw in models.items() if (tokens := Tokens.of(raw)) is not None
    }
    if total is not None and "cacheWrite" not in usage and by_model:
        attributed = Tokens()
        for tokens in by_model.values():
            attributed = attributed.plus(tokens)
        if (attributed.input_tokens, attributed.output_tokens, attributed.cache_read_tokens) == (
            total.input_tokens,
            total.output_tokens,
            total.cache_read_tokens,
        ):
            total = replace(total, cache_creation_tokens=attributed.cache_creation_tokens)
    return total, by_model


@dataclass(slots=True)
class UsageLedger:
    """The conversation's total, and what each series that feeds it last said."""

    total: Tokens | None = None
    seen: dict[str, Tokens] = field(default_factory=dict)
    by_model: dict[str, int] = field(default_factory=dict)
    model_seen: dict[str, Tokens] = field(default_factory=dict)
    """Known model attribution has its own series: legacy totals may have no attribution at all."""

    def feed(self, series: Mapping[str, Tokens]) -> bool:
        """Take the figures the engine reports now; ``True`` when the total changed."""
        before = self.total
        for key, now in series.items():
            earlier = self.seen.get(key)
            added = now if earlier is None else (now.since(earlier) or now)
            self.total = added if self.total is None else self.total.plus(added)
            self.seen[key] = now
        return self.total != before

    def feed_models(self, series: Mapping[str, tuple[str, Tokens]]) -> None:
        """Attribute known usage without changing the authoritative total or guessing a legacy session's model."""
        for key, (model, now) in series.items():
            if not model:
                continue
            earlier = self.model_seen.get(key)
            added = now if earlier is None else (now.since(earlier) or now)
            self.by_model[model] = self.by_model.get(model, 0) + added.total
            self.model_seen[key] = now

    def observe(self, source: Any, model_id: Callable[[str], str]) -> None:
        """Book reported cumulative counters, independent of whether a view is rendering."""
        series = getattr(source, "usage_series", None)
        if series is not None:
            self.feed(series())
        elif (counted := Tokens.of(getattr(source, "usage", None))) is not None:
            self.feed({"self": counted})
        models = getattr(source, "usage_model_series", None)
        if models is not None:
            self.feed_models({k: (model_id(m), t) for k, (m, t) in models().items()})

    def estimate(
        self, source: Any, model_id: Callable[[str], str]
    ) -> tuple[Tokens | None, dict[str, int]]:
        """Include unbooked native progress in a snapshot only; it can disappear on cancellation."""
        total, models = self.total, dict(self.by_model)
        pending = getattr(source, "usage_pending", None)
        if pending is not None and (extra := pending()) is not None:
            total = extra if total is None else total.plus(extra)
        pending_models = getattr(source, "usage_pending_models", None)
        if pending_models is not None:
            for native, tokens in pending_models().items():
                key = model_id(native)
                models[key] = models.get(key, 0) + tokens.total
        return total, models

    def restart(self) -> None:
        """The next figures belong to new sessions (the engine was changed): they are counted in full."""
        self.seen.clear()
        self.model_seen.clear()

    def to_json(self) -> dict[str, Any]:
        return {
            "total": self.total.to_json() if self.total else None,
            "seen": {key: value.to_json() for key, value in self.seen.items()},
            "byModel": dict(self.by_model),
            "modelSeen": {key: value.to_json() for key, value in self.model_seen.items()},
        }

    @classmethod
    def from_json(cls, raw: Any) -> UsageLedger:
        if not isinstance(raw, Mapping):
            return cls()
        seen_raw = raw.get("seen")
        seen = {}
        if isinstance(seen_raw, Mapping):
            for key, value in seen_raw.items():
                tokens = Tokens.of(value)
                if isinstance(key, str) and tokens is not None:
                    seen[key] = tokens
        models = raw.get("byModel")
        by_model = (
            {
                key: int(value)
                for key, value in models.items()
                if isinstance(key, str) and _count(value) is not None
            }
            if isinstance(models, Mapping)
            else {}
        )
        model_raw = raw.get("modelSeen")
        model_seen = {}
        if isinstance(model_raw, Mapping):
            for key, value in model_raw.items():
                tokens = Tokens.of(value)
                if isinstance(key, str) and tokens is not None:
                    model_seen[key] = tokens
        return cls(Tokens.of(raw.get("total")), seen, by_model, model_seen)
