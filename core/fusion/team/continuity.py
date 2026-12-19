# --------------------------------------------------------------------------
# Info      :   Retain a team's registry and expert usage across conversation bindings.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Decoding validates a detached registry. It neither opens an engine nor starts work.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from core.fusion.errors import WittyFusionRestoreError
from core.fusion.team.registry import FusionRegistry
from core.usage import Tokens


class UsageSeries(Protocol):
    seen: dict[str, Tokens]
    model_seen: dict[str, Tokens]


def _expert_key(key, registry: FusionRegistry) -> bool:
    if not isinstance(key, str):
        return False
    source, _, suffix = key.partition(":")
    return source == "agent" and suffix.partition(":")[0] in registry.agents


def snapshot(
    registry: FusionRegistry, *, owner: str, main_tokens: int, settings: dict, ledger: UsageSeries
) -> dict:
    def series(values):
        return {key: value.to_json() for key, value in values.items() if _expert_key(key, registry)}

    return {
        "owner": owner,
        "registry": registry.to_json(),
        "settings": dict(settings),
        "mainTokens": main_tokens,
        "seen": series(ledger.seen),
        "modelSeen": series(ledger.model_seen),
    }


@dataclass(frozen=True)
class RetainedTeam:
    owner: str
    registry: FusionRegistry
    main_tokens: int
    settings: dict | None
    seen: dict[str, Tokens]
    model_seen: dict[str, Tokens]

    @classmethod
    def decode(cls, project: Path, data: dict) -> RetainedTeam:
        if not isinstance(data, dict) or not (
            isinstance(owner := data.get("owner"), str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", owner)
            and type(total := data.get("mainTokens", 0)) is int
            and 0 <= total <= 2**63 - 1
            and (data.get("settings") is None or isinstance(data["settings"], dict))
        ):
            raise WittyFusionRestoreError("fusion.restore.state")
        registry = FusionRegistry.from_json(project, data.get("registry"))

        def series(name):
            result = {}
            values = data.get(name, {})
            if not isinstance(values, dict):
                raise WittyFusionRestoreError("fusion.restore.ledger")
            for key, raw in values.items():
                value = Tokens.of(raw)
                if value is None or not _expert_key(key, registry):
                    raise WittyFusionRestoreError("fusion.restore.ledger")
                result[key] = value
            return result

        return cls(
            owner, registry, total, data.get("settings"), series("seen"), series("modelSeen")
        )

    def restore_usage(self, ledger: UsageSeries) -> None:
        ledger.seen.update(self.seen)
        ledger.model_seen.update(self.model_seen)
