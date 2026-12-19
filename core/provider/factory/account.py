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

from core.provider.acp.errors import ACPError
from core.provider.contracts import AccountEvents


class FactoryAccount(AccountEvents):
    def __init__(self, binary, enabled, connect, disconnect) -> None:
        super().__init__()
        self._binary, self._enabled = binary, enabled
        self._connect, self._disconnect = connect, disconnect

    def snapshot(self) -> dict:
        path = self._binary()
        return {
            "cli": "found" if path else "missing",
            "cliPath": path or "",
            "enabled": self._enabled(),
            "auth": "external",
            "externallyManaged": True,
        }

    async def sign_out(self, account_id: str | None = None) -> dict:
        await self._disconnect()
        return self._publish(await asyncio.to_thread(self.snapshot))

    async def status(self) -> dict:
        async with self._connect() as client:
            return await client.request("auth/status", {}, timeout=30)

    async def ensure_signed_in(self) -> None:
        if (await self.status()).get("state") == "unauthenticated":
            raise ACPError("acp.auth.required", backend="factory", sent="no")
