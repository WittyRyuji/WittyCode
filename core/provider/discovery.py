# --------------------------------------------------------------------------
# Info      :   Read registered model sources concurrently without opening an execution handle.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Each source supplies its own native descriptors. A broken source cannot hide the others.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from core.provider.contracts import Models
from core.provider.model import ModelInfo
from core.provider.sources import GROK_PREFIX

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DiscoveredModels:
    factory: list[ModelInfo]
    devin: list[Any]
    plan: list[Any]
    speed_scope: str
    api: list[Any]
    antigravity: list[Any] = field(default_factory=list)
    grok: list[ModelInfo] = field(default_factory=list)


class ModelSources:
    def __init__(
        self,
        factory,
        devin,
        plan: Models | None,
        providers,
        grok: Models | None,
        *,
        antigravity=None,
    ) -> None:
        self.factory, self.devin, self.plan = factory, devin, plan
        self.providers, self.grok = providers, grok
        self.antigravity = antigravity

    def api_native_names(self) -> dict[str, str]:
        read = getattr(self.providers, "api_models", None)
        return {row.id: row.native for row in read()} if read is not None else {}

    async def read(
        self,
        *,
        use_factory: bool,
        use_devin: bool,
        use_plan: bool,
        refresh_native: bool,
        devin_signed_in: Callable[[], Awaitable[bool]],
        plan_entitled: Callable[[], Awaitable[bool]],
    ) -> DiscoveredModels:
        async def factory():
            if self.factory is not None and use_factory:
                return list(await self.factory.list_models(refresh=refresh_native))
            return []

        async def devin():
            if (
                refresh_native or (use_devin and self.devin is not None)
            ) and await devin_signed_in():
                if self.devin is not None and use_devin:
                    return list(await self.devin.list_models(refresh=refresh_native))
            return []

        async def antigravity():
            if self.antigravity is not None and self.antigravity.enabled:
                return list(await self.antigravity.list_models(refresh=refresh_native))
            return []

        async def plan():
            if self.plan is not None and use_plan and await plan_entitled():
                rows = list(await self.plan.list_models())
                return rows, getattr(self.plan, "service_tier_scope", lambda: "")()
            return [], ""

        async def api():
            read = getattr(self.providers, "api_models", None)
            if self.plan is not None and read is not None:
                return [
                    row
                    for row in await asyncio.to_thread(read)
                    if not row.id.startswith(GROK_PREFIX)
                ]
            return []

        async def available(name, read, empty):
            try:
                return await read()
            except Exception:
                log.warning("could not read the %s model list", name)
                return empty

        f, d, (p, scope), a, ag = await asyncio.gather(
            available("Factory", factory, []),
            available("Devin", devin, []),
            available("Plan", plan, ([], "")),
            available("API", api, []),
            available("Antigravity", antigravity, []),
        )
        subscriptions = (
            await available("Grok", self.grok.list_models, []) if self.grok is not None else []
        )
        return DiscoveredModels(f, d, p, scope, a, ag, subscriptions)
