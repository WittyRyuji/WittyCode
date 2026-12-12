# --------------------------------------------------------------------------
# Info      :   Discover and launch the unmodified Antigravity ACP runtime.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Use PATH or the official CLI install directory; ACP owns process cleanup.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.provider.acp.errors import ACPError
from core.provider.acp.jsonrpc import CREATE_NO_WINDOW
from core.provider.acp.ordered import OrderedRpcClient


@dataclass(frozen=True, slots=True)
class CliProbe:
    version: str = ""
    acp: bool | None = None


async def _run(
    command: Sequence[str], *, env: Mapping[str, str] | None, timeout: float
) -> tuple[int | None, str]:
    starting = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            **({"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}),
        )
    )
    try:
        process = await asyncio.shield(starting)
    except asyncio.CancelledError as cancelled:
        try:
            process = await starting
        except OSError:
            raise cancelled from None
        await _reap(process)
        raise
    except OSError:
        return None, ""
    try:
        async with asyncio.timeout(timeout):
            output, errors = await process.communicate()
    except (TimeoutError, OSError):
        await _reap(process)
        return None, ""
    except BaseException:
        await _reap(process)
        raise
    return process.returncode, (output.strip() or errors.strip()).decode("utf-8", "replace")


async def _reap(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    await process.communicate()


async def probe(
    command: Sequence[str], *, env: Mapping[str, str] | None = None, timeout: float = 15.0
) -> CliProbe:
    """Inspect version and ACP help without opening a session or claiming authentication."""
    code, output = await _run([*command, "--version"], env=env, timeout=timeout)
    version = output.splitlines()[0] if code == 0 and output else ""
    help_code, _ = await _run([*command, "acp", "--help"], env=env, timeout=timeout)
    return CliProbe(version, help_code == 0)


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
        self._probes: set[asyncio.Task[CliProbe]] = set()

    def binary(self) -> Path | None:
        return self._locate(self._path())

    def command(self) -> list[str]:
        binary = self.binary()
        return [str(binary.resolve())] if binary is not None else []

    async def probe(self) -> CliProbe:
        command = self.command()
        if not command:
            return CliProbe()
        task = asyncio.create_task(probe(command, env=self.env))
        self._probes.add(task)
        try:
            return await task
        finally:
            self._probes.discard(task)

    async def cancel_probes(self) -> None:
        tasks = tuple(self._probes)
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                raise result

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
        command = self.command()
        if not command:
            raise ACPError("acp.connection.failed", backend="antigravity", sent="no")
        arguments = [*command, "acp", *acp_args]
        for directory in additional_directories:
            arguments.extend(("--add-dir", str(directory.resolve())))
        if http_mcp:
            arguments.append("--process-per-session")
        return (self._transport or OrderedRpcClient)(
            arguments,
            cwd=project.resolve(),
            env=self.env if environment is None else environment,
            name="Antigravity CLI",
            backend="antigravity",
            **handlers,
        )
