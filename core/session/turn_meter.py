# --------------------------------------------------------------------------
# Info      :   Attribute usage to the physical session and carry only matching context measurements.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Side requests count toward the ledger without replacing the main turn's context size.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field

from core.session.tokens import Tokens
from core.session.usage import checkpoint_usage


@dataclass(slots=True)
class TurnMeter:
    total: Tokens | None = None
    models: dict[str, Tokens] = field(default_factory=dict)
    speed_output: int = 0
    measure: tuple | None = None

    def restore(self, saved):
        self.total, self.models = checkpoint_usage(saved.usage, saved.usage_models)
        if self.total is not None and "cacheWrite" not in saved.usage:
            saved.usage = self.total.to_json()

    def record(self, saved, model: str, tokens: Tokens, *, counts_speed: bool):
        self.total = tokens if self.total is None else self.total.plus(tokens)
        if counts_speed:
            self.speed_output += tokens.output_tokens
        if model:
            self.models[model] = self.models.get(model, Tokens()).plus(tokens)
            saved.usage_models = {name: value.to_json() for name, value in self.models.items()}
        saved.usage = self.total.to_json()

    @staticmethod
    def _marker(record):
        return (record.get("at"), record.get("upto")) if record else ()

    def keep(self, model, record, measured):
        self.measure = (model, self._marker(record), *measured) if measured is not None else None

    def carry(self, model, record, context):
        kept = self.measure
        if kept is not None and kept[:2] == (model, self._marker(record)):
            return {"measured": kept[2:]}
        return {"floor": context.used} if context.used and not context.compacted else {}
