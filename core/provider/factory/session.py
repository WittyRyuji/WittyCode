# --------------------------------------------------------------------------
# Info      :   Factory's native ACP identity, options and advertised extensions.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Shared ACP owns sessions, turns, permissions and replay.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from dataclasses import dataclass

from core.provider.acp.items import AcpExtensions
from core.provider.acp.options import PermissionModes
from core.provider.factory import policy as factory_policy
from core.provider.sources import SOURCE_BY_ID, Source


@dataclass(frozen=True, slots=True)
class FactorySessionProfile:
    source: Source = SOURCE_BY_ID["factory"]
    policy: PermissionModes = factory_policy
    model_option: str = "model"
    thought_option: str = "reasoning_effort"
    mode_option: str = "autonomy_level"
    spec_mode: str = "spec"
    side_level: str = "off"
    account_field: str = ""
    extensions: AcpExtensions = AcpExtensions(
        tool_name=("name",),
        client_message=("messageId",),
        pdf_resources=True,
        steer_capability=("_meta", "factory", "promptWhileRunning"),
        terminal_exit_code=("_meta", "terminal_exit", "exit_code"),
    )

    @property
    def name(self) -> str:
        return self.source.memory_author
