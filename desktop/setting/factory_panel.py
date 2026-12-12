# --------------------------------------------------------------------------
# Info      :   Bind Factory account and CLI preferences to the settings page.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   The engine reads its account; changing its location also invalidates the model menu and saved listings.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from desktop.ui.service.platform import AppError


class FactoryPanel:
    def __init__(self, engine, settings, *, save, catalog, reload_projects):
        self._engine, self._settings = engine, settings
        self._save, self._catalog, self._reload_projects = save, catalog, reload_projects
        self.commands = {"factory.account": self.account, "factory.configure": self.configure}

    async def account(self, params: dict) -> dict:
        if self._engine is None:
            return {
                "cli": "missing",
                "cliPath": "",
                "enabled": False,
                "path": self._settings.factory_path,
            }
        account = await self._engine.account()
        if params.get("refresh") is True and account["enabled"]:
            self._catalog()
        return {**account, "path": self._settings.factory_path}

    async def configure(self, params: dict) -> dict:
        path = params.get("path", self._settings.factory_path)
        enabled = params.get("enabled", self._settings.factory_enabled)
        if (
            not ({"path", "enabled"} & params.keys())
            or not isinstance(path, str)
            or not isinstance(enabled, bool)
        ):
            raise AppError("Factory 路径或启用状态不合法。")
        self._settings.factory_path, self._settings.factory_enabled = path.strip(), enabled
        self._save()
        if self._engine is not None:
            await self._engine.path_changed()
        self._catalog()
        self._reload_projects()
        return await self.account({})
