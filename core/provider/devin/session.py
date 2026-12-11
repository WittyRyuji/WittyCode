# --------------------------------------------------------------------------
# Info      :   Devin session identity and native ACP configuration keys.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   The shared session consumes this profile without importing the backend.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass

from core.provider.acp.options import PermissionModes
from core.provider.devin import policy as devin_policy
from core.provider.sources import SOURCE_BY_ID, Source


@dataclass(frozen=True, slots=True)
class DevinSessionProfile:
    source: Source = SOURCE_BY_ID["devin"]
    policy: PermissionModes = devin_policy
    model_option: str = "model"
    thought_option: str = "thought_level"
    mode_option: str = "mode"
    side_level: str = "ask"
    account_field: str = "email"

    @property
    def name(self) -> str:
        return self.source.memory_author
