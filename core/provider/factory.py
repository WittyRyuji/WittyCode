# --------------------------------------------------------------------------
# Info      :   Discover the Factory CLI and its models without opening a native conversation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any
import uuid

from core.provider.ordered_rpc import OrderedRpcClient

EXEC_ARGS = ("exec", "--input-format", "stream-jsonrpc", "--output-format", "stream-jsonrpc")


def _registered_path_dirs():
    """Read just the two persistent PATH values; never change the current process environment."""
    import winreg

    for hive, name in (
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
    ):
        try:
            with winreg.OpenKey(hive, name) as key:
                value, kind = winreg.QueryValueEx(key, "Path")
            if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                for entry in winreg.ExpandEnvironmentStrings(value).split(";"):
                    directory = Path(entry.strip().strip('"'))
                    if directory.is_absolute():
                        yield directory
        except OSError:
            continue


def _find_factory_cli(name):
    """Prefer the process PATH; then try known installs, never recurse through the user's disk."""
    if path := shutil.which(name):
        return path
    if sys.platform != "win32":
        binary = Path.home() / ".local" / "bin" / name
        return str(binary) if binary.is_file() and os.access(binary, os.X_OK) else None
    for directory in _registered_path_dirs():
        binary = directory / "droid.exe"
        if binary.is_file():
            return str(binary)
    standalone = Path.home() / "bin" / "droid.exe"  # Official standalone Windows installer.
    if standalone.is_file():
        return str(standalone)
    local = os.environ.get("LOCALAPPDATA")
    if local and Path(local).is_absolute():
        bundles = []
        for folder in (Path(local) / "Factory").glob("app-*"):
            match = re.fullmatch(r"app-(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?", folder.name)
            if match:
                version = tuple(map(int, match[1].split(".")))
                bundles.append((version, not match[2], match[2] or "", folder))
        for *_, folder in sorted(bundles, reverse=True):
            binary = folder / "resources" / "bin" / "droid.exe"
            if binary.is_file():
                return str(binary)
    return None


class FactoryLink:
    """Callbacks for one process generation; pending grants cannot cross a reconnect."""

    def __init__(self, *, current, notify, request, lost):
        self.current = current
        self._notify, self._request, self._lost = notify, request, lost

    def notification(self, method, params):
        if self.current():
            self._notify(method, params)

    async def request(self, method, params, request_id):
        if self.current():
            result = await self._request(method, params, request_id)
            if self.current():
                return result
        if method == "droid.request_permission":
            return {"selectedOption": "cancel"}
        if method == "droid.ask_user":
            return {"cancelled": True, "answers": []}
        from core.provider.process_errors import EngineRpcError

        raise EngineRpcError(-32601, "No active Factory session for this request")

    def exit(self, error):
        if self.current():
            self._lost(error)


class FactoryClient(OrderedRpcClient):
    """Ordered JSONL replies/notifications, with Factory's versioned JSON-RPC envelope."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ids = iter(lambda: str(uuid.uuid4()), None)

    async def _write(self, message):
        await super()._write(
            {
                "factoryApiVersion": "1.0.0",
                "factoryProtocolVersion": "1.221.0",
                "type": "request" if "method" in message else "response",
                **message,
            }
        )


class FactoryDirectory:
    """Executable selection and the advertised models of its current generation. No session-open port."""

    def __init__(self, locate: Callable[[str], str | None] | None = None) -> None:
        self._locate = locate or _find_factory_cli
        self._models: list[dict[str, Any]] = []
        self._version = 0

    def binary(self, configured: str) -> str | None:
        path = configured.strip()
        if path:
            binary = Path(path)
            return str(binary.resolve()) if binary.is_file() else None
        return self._locate("droid")

    async def account(self, configured: str, enabled: bool) -> dict:
        path = await asyncio.to_thread(self.binary, configured)
        return {"cli": "found" if path else "missing", "cliPath": path or "", "enabled": enabled}

    def invalidate(self) -> None:
        self._version += 1
        self._models.clear()

    async def refresh(self, root: Path, connect: Callable[[str], FactoryClient]) -> list[dict]:
        self._version += 1
        version = self._version
        root.mkdir(parents=True, exist_ok=True)
        peer = connect(str(root))
        try:
            await peer.start()
            raw = await peer.request("droid.list_models", {"includeDisabled": False}, timeout=30)
        finally:
            await peer.close()
        if version == self._version:
            rows = raw.get("models") if isinstance(raw, Mapping) else None
            self._models = (
                [
                    dict(row)
                    for row in rows
                    if isinstance(row, Mapping) and row.get("id") and not row.get("disabled")
                ]
                if isinstance(rows, list)
                else []
            )
        return list(self._models)

    def model_info(self, model: str) -> dict:
        return next((row for row in self._models if row["id"] == model), {})
