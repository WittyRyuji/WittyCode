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
        self.auth = "unknown"
        self.error: ACPError | None = None
        self._listeners = []

    def snapshot(self) -> dict:
        binary = self.cli.binary()
        return {
            "cli": "found" if binary is not None else "missing",
            "cliPath": str(binary) if binary is not None else "",
            "enabled": self._enabled(),
            "version": self.version,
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
        self.version, self.auth, self.error = "", "unknown", None
        self._publish()

    def rpc_error(self, error) -> ACPError | None:
        if error.code != -32000:
            return None
        self.auth = "signed-out"
        self.error = ACPError("acp.auth.required", backend="antigravity", sent="no")
        self._publish()
        return self.error

    def observe(self, method: str, result) -> None:
        if not isinstance(result, Mapping):
            return
        if method == "initialize":
            info = result.get("agentInfo")
            version = info.get("version") if isinstance(info, Mapping) else None
            self.version = version if isinstance(version, str) else ""
            self._publish()
        elif method in ("session/new", "session/load", "session/resume") and self.error:
            self.auth, self.error = "unknown", None
            self._publish()
        elif method == "session/prompt":
            self.auth, self.error = "available", None
            self._publish()
