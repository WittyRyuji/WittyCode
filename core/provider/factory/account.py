# --------------------------------------------------------------------------
# Info      :   Factory CLI availability and its ACP-owned authentication state.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Credentials remain with Factory; never read or copy them.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio

from core.provider.acp.errors import DevinRpcError


class FactoryAccount:
    def __init__(self, binary, enabled, connect) -> None:
        self._binary, self._enabled, self._connect = binary, enabled, connect

    async def account(self) -> dict:
        path = await asyncio.to_thread(self._binary)
        return {
            "cli": "found" if path else "missing",
            "cliPath": path or "",
            "enabled": self._enabled(),
        }

    async def status(self) -> dict:
        async with self._connect() as client:
            return await client.request("auth/status", {}, timeout=30)

    async def ensure_signed_in(self) -> None:
        if (await self.status()).get("state") == "unauthenticated":
            raise DevinRpcError(-32000, "Factory CLI 尚未登录，请先在终端运行 droid 登录。")
