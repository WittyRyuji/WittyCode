# --------------------------------------------------------------------------
# Info      :   Present the ChatGPT Plan account and desktop preferences without owning credentials.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   The account port owns authentication; this panel only projects receipts and refreshes menus.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from core.provider.openai.errors import ChatGPTError, friendly_failure
from core.provider.chatgpt.account import ChatGPTAccount
from desktop.setting.profile import AppSettings
from desktop.ui.service.platform import AppError


class PlanPanel:
    def __init__(
        self,
        plan: ChatGPTAccount | None,
        settings: AppSettings,
        *,
        emit: Callable[[dict], None],
        save: Callable[[], None],
        catalog: Callable[[], None],
        invalidate: Callable[[], None],
        prune: Callable[[], None],
        reload_projects: Callable[[], None],
    ):
        self.plan, self.settings = plan, settings
        self._emit, self._save, self._catalog = emit, save, catalog
        self._invalidate, self._prune, self._reload = invalidate, prune, reload_projects
        self.commands = {
            "chatgpt.account": self.account,
            "chatgpt.login": self.login,
            "chatgpt.cancelLogin": self.cancel,
            "chatgpt.logout": self.logout,
            "chatgpt.use": self.use,
            "chatgpt.setEnabled": self.enable,
            "chatgpt.welcomed": self.welcomed,
        }
        if plan is not None:
            plan.add_listener(self._changed)

    def close(self) -> None:
        if self.plan is not None:
            self.plan.remove_listener(self._changed)

    def _view(self, data: dict) -> dict:
        return {
            **data,
            "enabled": self.settings.chatgpt_enabled,
            "welcomed": self.settings.chatgpt_welcomed,
        }

    def _changed(self, data: dict) -> None:
        self._prune()
        self._emit(self._view(data))

    def _data(self) -> dict:
        if self.plan is not None:
            try:
                return self.plan.snapshot()
            except OSError:
                logging.getLogger(__name__).warning("could not read the saved ChatGPT account")
        return {"auth": "signed-out", "email": "", "planEnabled": False, "accounts": []}

    def snapshot(self) -> dict:
        if self.plan is None:
            return {**self._data(), "available": False, "enabled": False, "welcomed": True}
        return {**self._view(self._data()), "available": True}

    async def account(self, params: dict) -> dict:
        if self.plan is None:
            return self.snapshot()
        return {**self._view(await asyncio.to_thread(self._data)), "available": True}

    def _require(self) -> ChatGPTAccount:
        if self.plan is None:
            raise AppError("ChatGPT Plan 在这个版本里不可用。")
        return self.plan

    async def _change(self, request: Awaitable[dict]) -> dict:
        try:
            await request
        except ChatGPTError as error:
            self._emit(await self.account({}))
            raise AppError(friendly_failure(error)) from error
        result = await self.account({})
        self._emit(result)
        self._catalog()
        return result

    async def login(self, params: dict) -> dict:
        return await self._change(
            self._require().login(
                add=bool(params.get("add")), force_consent=bool(params.get("forceConsent"))
            )
        )

    async def cancel(self, params: dict) -> dict:
        return await self._change(self._require().cancel_login())

    async def logout(self, params: dict) -> dict:
        return await self._change(self._require().sign_out(params.get("clientId") or None))

    async def use(self, params: dict) -> dict:
        return await self._change(self._require().use_account(str(params["clientId"])))

    async def enable(self, params: dict) -> dict:
        enabled = bool(params["on"])
        if self.settings.chatgpt_enabled != enabled:
            self.settings.chatgpt_enabled = enabled
            self._invalidate()
            self._prune()
        self._save()
        result = await self.account({})
        self._emit(result)
        self._catalog()
        self._reload()
        return result

    async def welcomed(self, params: dict) -> dict:
        self.settings.chatgpt_welcomed = True
        self._save()
        result = await self.account({})
        self._emit(result)
        return result
