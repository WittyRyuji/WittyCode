# --------------------------------------------------------------------------
# Info      :   Present subscription device sign-in without owning its credentials or transport.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Device verification and model eligibility are validated by the provider.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from core.provider.grok.account import GrokAccount
from desktop.localization.messages import message
from desktop.ui.service.platform import AppError


class GrokPanel:
    def __init__(self, provider: GrokAccount | None) -> None:
        self.provider = provider
        self.commands = {
            "grok.account": self.account,
            "grok.login": self.login,
            "grok.reopen": self.reopen,
            "grok.cancelLogin": self.cancel,
            "grok.logout": self.logout,
        }

    def _require(self) -> GrokAccount:
        if self.provider is None:
            raise AppError("Grok 订阅登录在这个版本里不可用。")
        return self.provider

    @staticmethod
    def _state(provider: GrokAccount) -> dict:
        state = provider.snapshot()
        if error := provider.sign_in.error:
            payload = error.to_payload(message)
            state["error"] = f"[{payload['ErrorCode']}] {payload['ErrorMsg']}"
        return state

    async def account(self, params: dict) -> dict | None:
        return self._state(self.provider) if self.provider is not None else None

    async def login(self, params: dict) -> dict:
        provider = self._require()
        provider.login()
        return self._state(provider)

    async def reopen(self, params: dict) -> dict:
        provider = self._require()
        provider.sign_in.reopen()
        return self._state(provider)

    async def cancel(self, params: dict) -> dict:
        provider = self._require()
        await provider.cancel_login()
        return self._state(provider)

    async def logout(self, params: dict) -> dict:
        provider = self._require()
        return await provider.sign_out()
