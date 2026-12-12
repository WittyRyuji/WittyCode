# --------------------------------------------------------------------------
# Info      :   Antigravity runtime availability and authentication facts without credential I/O.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Sign in in the user's terminal; only native replies establish authentication facts.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Mapping

from core.provider.acp.errors import ACPError


class AntigravityAccount:
    def __init__(self, cli, enabled) -> None:
        self.cli, self._enabled = cli, enabled
        self.version = ""
        self.acp: bool | None = None
        self.auth = "unknown"
        self.error: ACPError | None = None
        self._listeners = []
        self._revision = 0

    async def refresh_cli(self) -> bool:
        self._revision += 1
        revision = self._revision
        result = await self.cli.probe()
        if revision != self._revision:
            return False
        self.version, self.acp = result.version, result.acp
        self._publish()
        return True

    def snapshot(self) -> dict:
        binary = self.cli.binary()
        return {
            "cli": "found" if binary is not None else "missing",
            "cliPath": str(binary) if binary is not None else "",
            "enabled": self._enabled(),
            "version": self.version,
            "acp": self.acp,
            "auth": self.auth,
            "loginCommand": "agy acp --login",
            **({"error": self.error.reason, "errorCode": self.error.code} if self.error else {}),
        }

    def add_listener(self, callback) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _publish(self) -> None:
        view = self.snapshot()
        for callback in tuple(self._listeners):
            callback(view)

    def reset(self) -> None:
        self._revision += 1
        self.version, self.acp, self.auth, self.error = "", None, "unknown", None
        self._publish()

    def rpc_error(self, error) -> ACPError | None:
        if error.rpc_code != -32000:
            return None
        self.auth = "signed-out"
        self.error = ACPError("acp.auth.required", backend="antigravity", sent="no")
        self._publish()
        return self.error

    def observe(self, method: str, result) -> None:
        if not isinstance(result, Mapping):
            return
        if method == "initialize" and not self.version:
            info = result.get("agentInfo")
            version = info.get("version") if isinstance(info, Mapping) else None
            if isinstance(version, str):
                self.version = version
                self._publish()
        elif method in ("session/new", "session/load", "session/resume") and self.error:
            self.auth, self.error = "unknown", None
            self._publish()
        elif method == "session/prompt":
            self.auth, self.error = "available", None
            self._publish()
