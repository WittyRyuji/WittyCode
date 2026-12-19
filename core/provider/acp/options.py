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
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from core.provider.sources import Source

from core.provider.acp.errors import ACPError, ACPRpcError
from core.provider.acp.items import AcpExtensions
from core.provider.acp.values import _text


class PermissionModes(Protocol):
    DEFAULT_LEVEL: str

    def normalize_level(self, value: Any) -> str | None: ...
    def to_native(self, level: Any) -> str: ...
    def level_of(self, mode: Any) -> str | None: ...
    def option_label(self, option_id: str, name: str, *, present: Callable[..., str]) -> str: ...


class SessionProfile(Protocol):
    @property
    def source(self) -> Source: ...
    @property
    def policy(self) -> PermissionModes: ...
    @property
    def model_option(self) -> str: ...
    @property
    def thought_option(self) -> str: ...
    @property
    def mode_option(self) -> str: ...
    @property
    def spec_mode(self) -> str: ...
    @property
    def side_level(self) -> str: ...
    @property
    def account_field(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def extensions(self) -> AcpExtensions: ...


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
    profile: SessionProfile
    requested: str = ""
    model: str = ""
    reasoning: str = ""
    autonomy: str = ""
    mode: str = "auto"

    @property
    def native_mode(self) -> str:
        if self.mode == "spec" and self.profile.spec_mode:
            return self.profile.spec_mode
        return self.profile.policy.to_native(self.autonomy)

    def observe_mode(self, native: Any) -> None:
        if self.profile.spec_mode and native == self.profile.spec_mode:
            self.mode = "spec"
        elif level := self.profile.policy.level_of(native):
            self.autonomy, self.mode = level, "auto"

    def __post_init__(self) -> None:
        if not self.autonomy:
            self.autonomy = self.profile.policy.DEFAULT_LEVEL

    def observe(self, options: Any, *, adopt: bool = False) -> str:
        """Return the reported model so a running turn can disown ambiguous usage."""

        model = current_value(options, self.profile.model_option)
        if model:
            self.model = model
            if adopt:
                self.requested = model
            self.reasoning = thought_levels(options, self.profile.thought_option)[1]
        self.observe_mode(current_value(options, self.profile.mode_option))
        return model

    async def configure(
        self, client: Any, sid: str, options: Any, notice: Callable[[ACPError], None]
    ) -> Any:
        # Keep the requested selection even if a native options notification arrives between RPCs.
        wanted, effort, mode, level = (
            self.requested,
            self.reasoning,
            self.native_mode,
            self.autonomy,
        )
        if wanted and current_value(options, self.profile.model_option) != wanted:
            try:
                options = await _option(client, sid, self.profile.model_option, wanted, options)
            except ACPRpcError:
                notice(
                    ACPError(
                        "acp.settings.model",
                        backend=self.profile.source.id,
                        params={"model": wanted},
                    )
                )
                self.requested = ""
        levels, current = thought_levels(options, self.profile.thought_option)
        if effort and effort in levels and effort != current:
            with contextlib.suppress(ACPRpcError):
                options = await _option(client, sid, self.profile.thought_option, effort, options)
        if mode != current_value(options, self.profile.mode_option):
            try:
                await _mode(client, sid, mode)
            except ACPRpcError:
                notice(
                    ACPError(
                        "acp.settings.permission",
                        backend=self.profile.source.id,
                        params={"level": self.profile.policy.level_of(mode) or mode},
                    )
                )
            else:
                options = [
                    dict(o, currentValue=mode)
                    if isinstance(o, Mapping) and o.get("id") == self.profile.mode_option
                    else o
                    for o in options or ()
                ]
        if (
            mode == self.profile.spec_mode
            and current_value(options, self.profile.mode_option) == mode
        ):
            self.autonomy = level
        return options

    async def restore(self, client: Any, sid: str, options: Any) -> None:
        """Never fall back to native defaults on a wake that already has a pending message."""

        if self.model and current_value(options, self.profile.model_option) != self.model:
            options = await _option(client, sid, self.profile.model_option, self.model, options)
            if current_value(options, self.profile.model_option) != self.model:
                raise ACPError(
                    "acp.session.model_unconfirmed", backend=self.profile.source.id, sent="no"
                )
        if (
            self.reasoning
            and thought_levels(options, self.profile.thought_option)[1] != self.reasoning
        ):
            options = await _option(
                client, sid, self.profile.thought_option, self.reasoning, options
            )
            if thought_levels(options, self.profile.thought_option)[1] != self.reasoning:
                raise ACPError(
                    "acp.session.effort_unconfirmed", backend=self.profile.source.id, sent="no"
                )
        if current_value(options, self.profile.mode_option) != self.native_mode:
            await _mode(client, sid, self.native_mode)

    async def change(
        self,
        client: Any,
        sid: str,
        *,
        model: str | None,
        reasoning: Any,
        autonomy: Any,
        mode: Any = None,
        on_model: Callable[[str], None],
    ) -> None:
        """Apply each acknowledged change, including partial progress before a later refusal."""

        if autonomy is not None or mode is not None and self.profile.spec_mode:
            name = str(getattr(autonomy, "value", autonomy) or self.autonomy)
            level = self.profile.policy.normalize_level(name)
            if level is None:
                raise ACPError(
                    "acp.settings.invalid_level",
                    backend=self.profile.source.id,
                    sent="no",
                    params={"level": name},
                )
            interaction = str(getattr(mode, "value", mode) or self.mode)
            native = (
                self.profile.spec_mode
                if interaction == "spec" and self.profile.spec_mode
                else self.profile.policy.to_native(level)
            )
            await _mode(client, sid, native)
            self.autonomy, self.mode = level, interaction
        if model:
            options = await _option(client, sid, self.profile.model_option, model)
            self.model = self.requested = model
            self.observe(options)
            on_model(self.model)
        if reasoning:
            wanted = str(getattr(reasoning, "value", reasoning) or "")
            if wanted != self.reasoning:
                options = await _option(client, sid, self.profile.thought_option, wanted)
                self.reasoning = wanted
                if seen := self.observe(options):
                    on_model(seen)


def option_of(options: Any, option_id: str) -> Mapping[str, Any] | None:
    for option in options or ():
        if isinstance(option, Mapping) and option.get("id") == option_id:
            return option
    return None


def option_values(option: Mapping[str, Any] | None) -> list[str]:
    values = []
    for item in (option.get("options") if option else None) or ():
        if isinstance(item, Mapping) and _text(item.get("value")):
            values.append(item["value"])
    return values


def current_value(options: Any, option_id: str) -> str:
    option = option_of(options, option_id)
    return _text(option.get("currentValue")) if option else ""


def thought_levels(options: Any, option_id: str) -> tuple[tuple[str, ...], str]:
    """``(the levels offered, the current one)`` for whichever model is selected in ``options``."""
    option = option_of(options, option_id)
    if option is None:
        return (), ""
    return tuple(option_values(option)), _text(option.get("currentValue"))


def model_entries(
    options: Any,
    option_id: str,
    *,
    images_meta: str = "",
    excluded_prefixes: tuple[str, ...] = (),
) -> list[tuple[str, str, bool]]:
    """``(id, name, supports images)`` of a model select, in the agent's order."""
    entries = []
    for item in (option_of(options, option_id) or {}).get("options") or ():
        if (
            not isinstance(item, Mapping)
            or not _text(item.get("value"))
            or item["value"].startswith(excluded_prefixes)
        ):
            continue
        meta = item.get("_meta") if isinstance(item.get("_meta"), Mapping) else {}
        entries.append(
            (
                item["value"],
                _text(item.get("name")) or item["value"],
                not images_meta or meta.get(images_meta) is not False,
            )
        )
    return entries
