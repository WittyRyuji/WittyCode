# --------------------------------------------------------------------------
# Info      :   Discover Antigravity models and thinking levels from native ACP configuration.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   No fixed model list, inferred entitlement or fabricated context window.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from dataclasses import replace

from core.provider.acp.options import model_entries, thought_levels
from core.provider.model import ModelInfo


class AntigravityModels:
    def __init__(self, profile, connect, project, mark_draft) -> None:
        self.profile, self._connect, self._project = profile, connect, project
        self._mark_draft = mark_draft
        self._models: list[ModelInfo] | None = None
        self._windows: dict[str, int] = {}
        self._version = 0
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._version += 1
        self._models = None
        self._windows.clear()

    def entries(self, options):
        return model_entries(options, self.profile.model_option)

    async def list_models(self, *, refresh=False) -> list[ModelInfo]:
        async with self._lock:
            if self._models is not None and not refresh:
                return [self.model_info(model.id) for model in self._models]
            version = self._version
            models = []
            async with self._connect() as client:
                created = await client.request(
                    "session/new", {"cwd": str(self._project()), "mcpServers": []}, timeout=120
                )
                session = created["sessionId"]
                try:
                    self._mark_draft(session, True)
                    for model, name, images in self.entries(created.get("configOptions")):
                        result = await client.request(
                            "session/set_config_option",
                            {
                                "sessionId": session,
                                "configId": self.profile.model_option,
                                "value": model,
                            },
                            timeout=30,
                        )
                        efforts, default = thought_levels(
                            result.get("configOptions"), self.profile.thought_option
                        )
                        models.append(
                            ModelInfo(model, name, efforts, default, supports_images=images)
                        )
                finally:
                    await client.request("session/close", {"sessionId": session}, timeout=30)
            if version != self._version:
                return []
            self._models = models
            return [replace(model, context_window=self._windows.get(model.id)) for model in models]

    def model_info(self, model):
        info = next((row for row in self._models or () if row.id == model), None)
        return replace(info, context_window=self._windows.get(model)) if info is not None else None

    def model_window(self, model):
        return self._windows.get(model)

    def learn_window(self, model, size):
        self._windows[model] = size
