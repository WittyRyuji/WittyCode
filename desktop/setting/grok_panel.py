# --------------------------------------------------------------------------
# Info      :   Present subscription device sign-in without owning its credentials or transport.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Device verification and model eligibility are validated by the provider.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.provider.grok import GrokError, GrokSubscription
from desktop.ui.platform import AppError


class GrokPanel:
    def __init__(self, provider: GrokSubscription | None) -> None:
        self.provider = provider
        self.commands = {
            "grok.account": self.account,
            "grok.login": self.login,
            "grok.reopen": self.reopen,
            "grok.cancelLogin": self.cancel,
            "grok.logout": self.logout,
        }

    def _require(self) -> GrokSubscription:
        if self.provider is None:
            raise AppError("Grok 订阅登录在这个版本里不可用。")
        return self.provider

    async def account(self, params: dict) -> dict | None:
        return self.provider.account() if self.provider is not None else None

    async def login(self, params: dict) -> dict:
        provider = self._require()
        provider.login()
        return provider.account()

    async def reopen(self, params: dict) -> dict:
        provider = self._require()
        provider.reopen()
        return provider.account()

    async def cancel(self, params: dict) -> dict:
        provider = self._require()
        await provider.cancel_login()
        return provider.account()

    async def logout(self, params: dict) -> dict:
        provider = self._require()
        try:
            await provider.logout()
        except GrokError as error:
            raise AppError(error.message) from None
        return provider.account()
