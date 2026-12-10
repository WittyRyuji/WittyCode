# --------------------------------------------------------------------------
# Info      :   Negotiate and restore one ACP session's model, effort and permission mode.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only acknowledged native selections become effective.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A new native session may fall back; a parked session must restore its previous binding."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from core.provider.acp.errors import DevinError, DevinRpcError
from core.provider.acp.models import current_value, thought_levels


class PermissionModes(Protocol):
    DEFAULT_LEVEL: str

    def normalize_level(self, value: Any) -> str | None: ...
    def to_native(self, level: Any) -> str: ...
    def level_of(self, mode: Any) -> str | None: ...
    def option_label(self, option_id: str, name: str) -> str: ...


CONFIG_SECONDS = 20.0


async def _option(client: Any, sid: str, key: str, value: str, before: Any = None) -> Any:
    result = await client.request(
        "session/set_config_option",
        {"sessionId": sid, "configId": key, "value": value},
        timeout=CONFIG_SECONDS,
    )
    after = result.get("configOptions") if isinstance(result, Mapping) else None
    return after or before


async def _mode(client: Any, sid: str, mode: str) -> None:
    await client.request(
        "session/set_mode", {"sessionId": sid, "modeId": mode}, timeout=CONFIG_SECONDS
    )


@dataclass(slots=True)
class SessionOptions:
    policy: PermissionModes
    requested: str = ""
    model: str = ""
    reasoning: str = ""
    autonomy: str = ""

    def __post_init__(self) -> None:
        if not self.autonomy:
            self.autonomy = self.policy.DEFAULT_LEVEL

    def observe(self, options: Any, *, adopt: bool = False) -> str:
        """Return the reported model so a running turn can disown ambiguous usage."""

        model = current_value(options, "model")
        if model:
            self.model = model
            if adopt:
                self.requested = model
            self.reasoning = thought_levels(options)[1]
        if mode := self.policy.level_of(current_value(options, "mode")):
            self.autonomy = mode
        return model

    async def configure(
        self, client: Any, sid: str, options: Any, notice: Callable[[str], None]
    ) -> Any:
        # Keep the requested selection even if a native options notification arrives between RPCs.
        wanted, effort, mode = self.requested, self.reasoning, self.policy.to_native(self.autonomy)
        if wanted and current_value(options, "model") != wanted:
            try:
                options = await _option(client, sid, "model", wanted, options)
            except DevinRpcError as error:
                notice(
                    f"Devin 不接受模型「{wanted}」（{error.message.strip() or error.code}），用默认模型。"
                )
                self.requested = ""
        levels, current = thought_levels(options)
        if effort and effort in levels and effort != current:
            with contextlib.suppress(DevinRpcError):
                options = await _option(client, sid, "thought_level", effort, options)
        if mode != current_value(options, "mode"):
            try:
                await _mode(client, sid, mode)
            except DevinRpcError as error:
                notice(
                    f"Devin 不接受权限档位「{self.policy.level_of(mode) or mode}」（{error.message.strip() or error.code}）。"
                )
            else:
                options = [
                    dict(o, currentValue=mode)
                    if isinstance(o, Mapping) and o.get("id") == "mode"
                    else o
                    for o in options or ()
                ]
        return options

    async def restore(self, client: Any, sid: str, options: Any) -> None:
        """Never fall back to native defaults on a wake that already has a pending message."""

        if self.model and current_value(options, "model") != self.model:
            options = await _option(client, sid, "model", self.model, options)
            if current_value(options, "model") != self.model:
                raise DevinError("Devin 未确认原模型，未发送消息。")
        if self.reasoning and thought_levels(options)[1] != self.reasoning:
            options = await _option(client, sid, "thought_level", self.reasoning, options)
            if thought_levels(options)[1] != self.reasoning:
                raise DevinError("Devin 未确认原推理档位，未发送消息。")
        if current_value(options, "mode") != self.policy.to_native(self.autonomy):
            await _mode(client, sid, self.policy.to_native(self.autonomy))

    async def change(
        self,
        client: Any,
        sid: str,
        *,
        model: str | None,
        reasoning: Any,
        autonomy: Any,
        on_model: Callable[[str], None],
    ) -> None:
        """Apply each acknowledged change, including partial progress before a later refusal."""

        if autonomy is not None:
            name = str(getattr(autonomy, "value", autonomy) or "")
            level = self.policy.normalize_level(name)
            if level is None:
                raise ValueError(f"Devin 没有「{name}」这个权限档位。")
            await _mode(client, sid, self.policy.to_native(level))
            self.autonomy = level
        if model:
            options = await _option(client, sid, "model", model)
            self.model = self.requested = model
            self.observe(options)
            on_model(self.model)
        if reasoning:
            wanted = str(getattr(reasoning, "value", reasoning) or "")
            if wanted != self.reasoning:
                options = await _option(client, sid, "thought_level", wanted)
                self.reasoning = wanted
                if seen := self.observe(options):
                    on_model(seen)
