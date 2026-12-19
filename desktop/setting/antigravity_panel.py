# --------------------------------------------------------------------------
# Info      :   Antigravity availability and preferences without credential handling.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   The native CLI handles terminal sign-in and its own permission rules.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.provider.acp.errors import ACPError
from desktop.ui.service.errors import AppError, error_payload


class AntigravityPanel:
    def __init__(self, engine, settings, *, save, catalog, reload_projects):
        self.engine, self.settings = engine, settings
        self._save, self._catalog, self._reload_projects = save, catalog, reload_projects
        self.commands = {
            "antigravity.account": self.account,
            "antigravity.configure": self.configure,
        }

    async def account(self, params):
        if self.engine is None:
            return {
                "cli": "missing",
                "cliPath": "",
                "version": "",
                "acp": None,
                "auth": "unknown",
                "enabled": False,
                "path": self.settings.antigravity_path,
                "loginCommand": "agy acp --login",
            }
        refresh = params.get("refresh") is True
        try:
            view = await self.engine.account(refresh=refresh)
            failure = self.engine.account_service.error
        except ACPError as error:
            view = self.engine.account_service.snapshot()
            failure = error
            refresh = refresh and error.reason == "acp.auth.required"
        if failure:
            view.pop("errorCode", None)
            view["error"] = error_payload(failure)
        if refresh and view["enabled"]:
            self._catalog()
        return {**view, "path": self.settings.antigravity_path}

    async def configure(self, params):
        path = params.get("path", self.settings.antigravity_path)
        enabled = params.get("enabled", self.settings.antigravity_enabled)
        if (
            not ({"path", "enabled"} & params.keys())
            or not isinstance(path, str)
            or not isinstance(enabled, bool)
        ):
            raise AppError("app.antigravity.settings")
        changed = path.strip() != self.settings.antigravity_path
        self.settings.antigravity_path, self.settings.antigravity_enabled = path.strip(), enabled
        self._save()
        if self.engine is not None and changed:
            await self.engine.path_changed()
        self._catalog()
        self._reload_projects()
        return await self.account({})
