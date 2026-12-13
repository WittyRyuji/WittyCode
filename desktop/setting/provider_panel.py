# --------------------------------------------------------------------------
# Info      :   Manage provider edits in the settings page, not authentication or network discovery.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Publish catalog changes only after the provider store has confirmed the edit.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from core.provider.api.account import ApiAccount
from desktop.setting.catalog import API_PREFIX
from desktop.setting.profile import AppSettings
from desktop.ui.service.errors import AppError, error_payload
from desktop.localization.messages import message


def probe_view(result: dict) -> dict:
    if not result["ok"]:
        payload = error_payload(result["error"])
        return {
            "ok": False,
            "ms": None,
            "models": None,
            "text": f"[{payload['ErrorCode']}] {payload['ErrorMsg']}",
            "error": payload,
        }
    ids = result["models"]
    text = (
        message("provider.connected", ms=result["ms"])
        if ids is None
        else message("provider.models", ms=result["ms"], count=len(ids))
    )
    return {**result, "text": text}


class ProviderPanel:
    def __init__(
        self,
        store: ApiAccount | None,
        settings: AppSettings,
        *,
        offline: bool,
        save_preferences: Callable[[], None],
        catalog_changed: Callable[[], None],
        new_models: Callable[[dict[str, str]], None],
        read_error: Callable[[Exception], None],
    ):
        self.store = store
        self._settings = settings
        self._offline = offline
        self._save_preferences = save_preferences
        self._changed = catalog_changed
        self._new_models = new_models
        self._read_error = read_error
        self._edits = asyncio.Lock()
        self.commands = {
            "providers.save": self.save,
            "providers.remove": self.remove,
            "providers.test": self.test,
            "providers.listModels": self.list_models,
            "providers.envStatus": self.environment,
        }

    def _require(self) -> ApiAccount:
        if self.store is None:
            raise AppError("app.api.unavailable")
        return self.store

    def rows(self) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        try:
            return list(self.store.list())
        except Exception as error:
            self._read_error(error)
            return []

    def _save(self, draft: dict[str, Any]) -> tuple[dict, dict[str, str]]:
        store = self._require()
        lister = None if self._offline else getattr(store, "api_models", None)
        before = (
            {(spec.provider_id, spec.native) for spec in lister()} if lister is not None else set()
        )
        saved = store.save(draft)
        provider = saved["id"]
        if lister is None or all((provider, row["id"]) in before for row in saved["models"]):
            return saved, {}
        return saved, {
            spec.id: spec.native
            for spec in lister()
            if spec.provider_id == provider and (provider, spec.native) not in before
        }

    async def save(self, params: dict) -> dict:
        async with self._edits:
            saved, added = await asyncio.to_thread(self._save, params["draft"])
            self._changed()
            if added:
                self._new_models(added)
            return saved

    async def remove(self, params: dict) -> None:
        provider = str(params["id"])
        async with self._edits:
            await asyncio.to_thread(self._require().remove, provider)
            if self._settings.default_model.startswith(f"{API_PREFIX}{provider}:"):
                self._settings.default_model = ""
                self._save_preferences()
            self._changed()

    async def test(self, params: dict) -> dict:
        return probe_view(await self._require().test(params["draft"]))

    async def list_models(self, params: dict) -> list[dict[str, Any]]:
        return await self._require().model_details(params["draft"])

    async def environment(self, params: dict) -> dict[str, str]:
        names = params.get("names", [])
        return (
            {name: "unset" for name in names}
            if self.store is None
            else self.store.env_status(names)
        )
