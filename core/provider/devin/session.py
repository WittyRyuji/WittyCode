# --------------------------------------------------------------------------
# Info      :   Devin session identity and native ACP configuration keys.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   The shared session consumes this profile without importing the backend.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.provider.acp.items import AcpExtensions
from core.provider.inference import Usage

from core.provider.acp.options import PermissionModes
from core.provider.devin import policy as devin_policy
from core.provider.sources import SOURCE_BY_ID, Source


def _dimension(dimensions: Any, uid: str) -> float | None:
    for item in dimensions or ():
        if isinstance(item, Mapping) and item.get("uid") == uid:
            kind = item.get("kind")
            value = kind.get("value") if isinstance(kind, Mapping) else None
            return (
                float(value)
                if isinstance(value, (int, float)) and not isinstance(value, bool)
                else None
            )
    return None


def stats_usage(params: Mapping[str, Any]) -> Usage | None:
    """What one prompt cost, from ``_cognition.ai/turn_stats`` (``None`` when it carries no figures, as a stopped turn's
    does). ``input_tokens`` there is what was not read from the cache (verified: the call's ``inputTokens`` minus its
    ``cachedReadTokens``, summed over the turn's calls)."""
    dimensions = params.get("responseDimensions")
    read, write = _dimension(dimensions, "input_tokens"), _dimension(dimensions, "output_tokens")
    cached = _dimension(dimensions, "cached_input_tokens")
    if read is None and write is None and cached is None:
        return None
    return Usage(
        input_tokens=int(read or 0) + int(cached or 0),
        cached_tokens=int(cached or 0),
        output_tokens=int(write or 0),
    )


@dataclass(frozen=True, slots=True)
class DevinSessionProfile:
    source: Source = SOURCE_BY_ID["devin"]
    policy: PermissionModes = devin_policy
    model_option: str = "model"
    thought_option: str = "thought_level"
    mode_option: str = "mode"
    spec_mode: str = ""
    side_level: str = "ask"
    account_field: str = "email"
    extensions: AcpExtensions = AcpExtensions(
        tool_name=("_meta", "cognition.ai/inferenceToolName"),
        infer_tool_prefix=True,
        steer_capability=("_meta", "cognition.ai/midTurnPrompts"),
        timestamp=("_meta", "cognition.ai/timestamp"),
        client_message=("_meta", "cognition.ai/clientMessageId"),
        subagent=("_meta", "cognition.ai/subagent_context"),
        permission_rule=("_meta", "cognition.ai/permissionRule"),
        editable_command=("_meta", "cognition.ai/editableCommand"),
        terminal_exit_code=("_meta", "terminal_exit", "exit_code"),
        usage_input=("_meta", "cognition.ai/inputTokens"),
        usage_output=("_meta", "cognition.ai/outputTokens"),
        usage_cached=("_meta", "cognition.ai/cachedReadTokens"),
        thinking_complete_method="_cognition.ai/thinking_complete",
        thinking_milliseconds=("durationMs",),
        stats_method="_cognition.ai/turn_stats",
        stats_message=("turnClientMessageId",),
        decode_stats=stats_usage,
    )

    @property
    def name(self) -> str:
        return self.source.memory_author
