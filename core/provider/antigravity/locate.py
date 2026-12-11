# --------------------------------------------------------------------------
# Info      :   Discover and launch the unmodified Antigravity ACP runtime.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Use PATH or the official CLI install directory; ACP owns process cleanup.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from core.provider.acp.errors import ACPError
from core.provider.acp.ordered import OrderedRpcClient


def locate(
    configured: str = "",
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    home: Path | None = None,
    platform: str = sys.platform,
) -> Path | None:
    """An explicit path is authoritative; otherwise try PATH, then the official install location.

    The installer documents %LOCALAPPDATA%/agy/bin on Windows and ~/.local/bin elsewhere:
    https://antigravity.google/docs/get-started/
    """
    if explicit := configured.strip().strip('"'):
        path = Path(explicit).expanduser()
        return path.resolve() if path.is_file() else None
    environment = os.environ if env is None else env
    home = Path.home() if home is None else home
    candidates = []
    if on_path := which("agy"):
        candidates.append(Path(on_path))
    if platform == "win32":
        local = environment.get("LOCALAPPDATA", "").strip()
        directory = Path(local) if local else home / "AppData" / "Local"
        candidates.append(directory / "agy" / "bin" / "agy.exe")
    else:
        candidates.append(home / ".local" / "bin" / "agy")
    return next((path.resolve() for path in candidates if path.is_file()), None)


class AntigravityCli:
    def __init__(
        self,
        path: Callable[[], str],
        *,
        locator: Callable[[str], Path | None] = locate,
        env: Mapping[str, str] | None = None,
        client_factory=None,
    ) -> None:
        self._path, self._locate = path, locator
        self.env = dict(env) if env is not None else None
        self._transport = client_factory

    def binary(self) -> Path | None:
        return self._locate(self._path())

    def client(
        self,
        project: Path,
        *,
        additional_directories: Sequence[Path] = (),
        http_mcp: bool = False,
        acp_args: Sequence[str] = (),
        environment: Mapping[str, str] | None = None,
        **handlers: Any,
    ) -> OrderedRpcClient:
        binary = self.binary()
        if binary is None:
            raise ACPError("acp.connection.failed", backend="antigravity", sent="no")
        arguments = [str(binary.resolve()), "acp", *acp_args]
        for directory in additional_directories:
            arguments.extend(("--add-dir", str(directory.resolve())))
        if http_mcp:
            arguments.append("--process-per-session")
        return (self._transport or OrderedRpcClient)(
            arguments,
            cwd=project.resolve(),
            env=self.env if environment is None else environment,
            name="Antigravity CLI",
            **handlers,
        )
