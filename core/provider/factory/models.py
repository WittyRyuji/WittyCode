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
        self._models: list[dict] | None = None
        self._windows: dict[str, int] = {}
        self._version = 0
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._version += 1
        self._models = None
        self._windows.clear()

    async def list_models(self, *, refresh: bool = False) -> list[dict]:
        async with self._lock:
            if self._models is not None and not refresh:
                return list(self._models)
            version = self._version
            async with self._connect() as client:
                result = await client.request("_factory/models/list", {}, timeout=30)
            rows = result.get("models") if isinstance(result, Mapping) else None
            if version == self._version:
                self._models = [
                    dict(row)
                    for row in rows or ()
                    if isinstance(row, Mapping) and row.get("id") and not row.get("disabled")
                ]
            return list(self._models or ())

    def model_info(self, model: str) -> ModelInfo | None:
        raw = next((row for row in self._models or () if row["id"] == model), None)
        if raw is None:
            return None
        info = ModelInfo(
            id=model,
            display_name=raw.get("displayName") or model,
            efforts=tuple(raw.get("supportedReasoningEfforts") or ()),
            default_effort=raw.get("defaultReasoningEffort") or "",
            context_window=raw.get("contextWindow"),
            supports_images=not raw.get("noImageSupport", False),
        )
        return replace(info, context_window=self._windows.get(model, info.context_window))

    def model_window(self, model: str) -> int | None:
        info = self.model_info(model)
        return self._windows.get(model) or (info.context_window if info is not None else None)

    def learn_window(self, model: str, size: int) -> None:
        self._windows[model] = size
