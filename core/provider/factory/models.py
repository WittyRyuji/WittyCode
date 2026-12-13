# --------------------------------------------------------------------------
# Info      :   Factory models over the advertised ACP model-list extension.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Metadata queries never allocate a conversation or send a prompt.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace

from core.provider.model import ModelInfo


class FactoryModels:
    def __init__(self, connect) -> None:
        self._connect = connect
        self._models: dict[str, ModelInfo] | None = None
        self._windows: dict[str, int] = {}
        self._version = 0
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._version += 1
        self._models = None
        self._windows.clear()

    async def list_models(self, *, refresh: bool = False) -> list[ModelInfo]:
        async with self._lock:
            if self._models is None or refresh:
                version = self._version
                async with self._connect() as client:
                    result = await client.request("_factory/models/list", {}, timeout=30)
                if version != self._version:
                    return []
                rows = result.get("models") if isinstance(result, Mapping) else None
                self._models = {
                    row["id"]: ModelInfo(
                        id=row["id"],
                        display_name=row.get("displayName") or row["id"],
                        efforts=tuple(row.get("supportedReasoningEfforts") or ()),
                        default_effort=row.get("defaultReasoningEffort") or "",
                        context_window=row.get("contextWindow"),
                        supports_images=not row.get("noImageSupport", False),
                    )
                    for row in rows or ()
                    if isinstance(row, Mapping) and row.get("id") and not row.get("disabled")
                }
            return [self._with_window(info) for info in self._models.values()]

    def _with_window(self, info: ModelInfo) -> ModelInfo:
        if info.id in self._windows:
            return replace(info, context_window=self._windows[info.id])
        return info

    def model_info(self, model: str) -> ModelInfo | None:
        info = (self._models or {}).get(model)
        return self._with_window(info) if info is not None else None

    def model_window(self, model: str) -> int | None:
        info = self.model_info(model)
        return self._windows.get(model) or (info.context_window if info is not None else None)

    def learn_window(self, model: str, size: int) -> None:
        self._windows[model] = size
