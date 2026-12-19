# --------------------------------------------------------------------------
# Info      :   Antigravity identity and native configuration keys for the shared ACP session.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Config keys were observed in agy 1.5.28; model choices come from each session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from dataclasses import dataclass

from core.provider.acp.items import AcpExtensions
from core.provider.acp.options import PermissionModes
from core.provider.antigravity import policy
from core.provider.sources import SOURCE_BY_ID, Source


@dataclass(frozen=True, slots=True)
class AntigravitySessionProfile:
    source: Source = SOURCE_BY_ID["antigravity"]
    policy: PermissionModes = policy
    model_option: str = "model"
    thought_option: str = "thought_level"
    mode_option: str = "mode"
    spec_mode: str = "plan"
    side_level: str = "ask"
    account_field: str = ""
    extensions: AcpExtensions = AcpExtensions(
        pdf_resources=True,
        steer_capability=source.steer_capability,
        steer_documented=source.steer_documented,
    )

    @property
    def name(self) -> str:
        return self.source.memory_author
