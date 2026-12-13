# --------------------------------------------------------------------------
# Info      :   Present native Devin account actions and desktop enablement preferences.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Status probes and CLI sign-in belong to Provider, not the desktop settings page.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import logging
from collections.abc import Callable

from core.provider.devin.account import DevinAccount
from core.provider.acp.errors import ACPError
from desktop.localization.messages import message
from desktop.setting.profile import AppSettings


class DevinPanel:
    def __init__(
        self,
        account: DevinAccount | None,
        settings: AppSettings,
        *,
        emit: Callable[[dict], None],
        save: Callable[[], None],
        catalog: Callable[[], None],
        reload_projects: Callable[[], None],
    ):
        self.provider, self.settings = account, settings
        self._emit, self._save, self._catalog, self._reload = emit, save, catalog, reload_projects
        self.commands = {
            "devin.account": self.account,
            "devin.login": lambda _: self._change("login"),
            "devin.cancelLogin": lambda _: self._change("cancel_login"),
            "devin.logout": lambda _: self._change("sign_out"),
            "devin.setEnabled": self.enable,
        }
        if account is not None:
            account.add_listener(self._changed)

    def close(self) -> None:
        if self.provider is not None:
            self.provider.remove_listener(self._changed)

    def _view(self, data: dict) -> dict:
        view = {**data, "enabled": self.settings.devin_enabled}
        if reason := data.get("error"):
            error = ACPError(reason, backend="devin")
            view.update(error=error.to_payload(message)["ErrorMsg"], errorCode=error.code)
        return view

    def _changed(self, data: dict) -> None:
        self._emit(self._view(data))

    async def account(self, params: dict) -> dict:
        if self.provider is None:
            return self._view({"cli": "missing", "auth": "signed-out"})
        try:
            data = await self.provider.account()
        except Exception:
            logging.getLogger(__name__).warning("could not refresh the native CLI account")
            data = {**self.provider.snapshot(), "error": "acp.internal"}
        return self._view(data)

    async def _change(self, name: str) -> dict:
        if self.provider is None:
            raise ACPError("acp.cli.missing", backend="devin", sent="no")
        data = await getattr(self.provider, name)()
        self._catalog()
        return self._view(data)

    async def enable(self, params: dict) -> dict:
        self.settings.devin_enabled = bool(params["on"])
        self._save()
        view = await self.account({})
        self._emit(view)
        self._catalog()
        self._reload()
        return view
