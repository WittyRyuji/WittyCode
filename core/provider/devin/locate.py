# --------------------------------------------------------------------------
# Info      :   Find the Devin command line: settings, PATH, the Devin desktop app's own copy.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Find the Devin command line: settings, PATH, the Devin desktop app's own copy.

Order (the first one that answers ``--version`` wins): the path in the settings (and nothing else when one is set, so a
wrong path shows up as "missing" instead of silently running another Devin), ``devin`` on PATH, then the desktop app's
copy: ``%LOCALAPPDATA%\\Programs\\devin\\resources\\app\\extensions\\windsurf\\devin\\bin\\devin.exe`` (seen on this machine,
3000.11.238; ``devin acp`` is its Agent Client Protocol server, ``devin auth status`` its sign-in check).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.provider.acp.jsonrpc import CREATE_NO_WINDOW
from core.provider.acp.errors import ACPError, ACPProcessError, ACPTimeoutError

VERSION_SECONDS = 15.0
_VERSION = re.compile(r"\d+(?:\.\d+)+[0-9A-Za-z.+-]*")
DESKTOP_BIN = (
    Path("Programs") / "devin" / "resources" / "app" / "extensions" / "windsurf" / "devin" / "bin"
)


@dataclass(frozen=True, slots=True)
class DevinBinary:
    path: Path
    version: str
    """From ``devin --version`` (``devin 3000.11.238 (9e593c73d4ca)`` -> ``3000.11.238``)."""
    source: str = "path"
    """``settings`` | ``path`` | ``desktop``."""
    command: tuple[str, ...] = ()
    """The command line that runs it (the executable itself, unless a test points at a script)."""

    def argv(self, *arguments: str) -> list[str]:
        # New CLIs default to a shared daemon. ACP connections owned by this application must also own their process,
        # rather than reuse a daemon with stale authentication or leave it alive after the window has closed.
        numbers = tuple(int(n) for n in re.findall(r"\d+", self.version)[:3])
        local = (
            ["--process-model", "in-process"]
            if arguments[:1] == ("acp",) and numbers >= (3000, 13, 4)
            else []
        )
        return [*(self.command or (str(self.path),)), *local, *arguments]


Runner = Callable[..., Any]


def devin_candidates(
    explicit: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    home: Path | None = None,
) -> list[tuple[Path, str]]:
    """``(path, source)`` in the order they are tried; only the explicit one when it is set."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if explicit and explicit.strip():
        return [(Path(explicit.strip().strip('"')).expanduser(), "settings")]
    found: list[tuple[Path, str]] = []
    on_path = which("devin")
    if on_path:
        found.append((Path(on_path), "path"))
    local = Path(env.get("LOCALAPPDATA", "").strip() or home / "AppData" / "Local")
    found.append((local / DESKTOP_BIN / "devin.exe", "desktop"))
    unique: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for path, source in found:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            unique.append((path, source))
    return unique


def probe_version(
    argv: list[str], *, timeout: float = VERSION_SECONDS, run: Runner = subprocess.run
) -> str | None:
    """``devin --version`` -> ``3000.11.238``; ``None`` when it does not run or says nothing usable."""
    options: dict[str, Any] = {}
    if sys.platform == "win32":
        options["creationflags"] = CREATE_NO_WINDOW
    try:
        completed = run(
            [*argv, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
            **options,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if completed.returncode != 0:
        return None
    output = (completed.stdout or "").strip()
    match = _VERSION.search(output)
    if match:
        return match.group(0)
    return output.splitlines()[0] if output else None


def _resolve(
    explicit: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    home: Path | None = None,
    run: Runner = subprocess.run,
    timeout: float = VERSION_SECONDS,
) -> DevinBinary | None:
    """The first Devin that runs (see the module docstring for the order), or ``None``."""
    for path, source in devin_candidates(explicit, env=env, which=which, home=home):
        if not path.is_file():
            continue
        version = probe_version([str(path)], timeout=timeout, run=run)
        if version is not None:
            return DevinBinary(path=path, version=version, source=source, command=(str(path),))
    return None


def locate(configured: str | None = None, **options: Any) -> Path | None:
    binary = _resolve(configured, **options)
    return binary.path.resolve() if binary is not None else None


STATUS_SECONDS = 60.0
Locate = Callable[[str | None], DevinBinary | None]


class DevinCli:
    def __init__(
        self,
        path: Callable[[], str],
        *,
        locator: Locate | None = None,
        env: Mapping[str, str] | None = None,
    ):
        self._path = path
        self._locate = locator if locator is not None else _resolve
        self.env = dict(env) if env is not None else None
        self.closing = False
        self.last_binary: DevinBinary | None = None
        self._binary_for: str | None = None
        self._located = False

    async def binary(self, *, refresh: bool = False) -> DevinBinary | None:
        """The Devin CLI in use (located once per ``devin_path`` setting; ``refresh`` looks again)."""
        explicit = (self._path() or "").strip() or None
        if refresh or not self._located or self._binary_for != explicit or self.last_binary is None:
            self.last_binary = await asyncio.to_thread(self._locate, explicit)
            self._binary_for = explicit
            self._located = True
        return self.last_binary

    async def run(self, *arguments: str, timeout: float = STATUS_SECONDS) -> tuple[int, str]:
        """Run the CLI to the end: ``(exit code, what it printed)``."""
        binary = await self.binary()
        if binary is None:
            raise ACPError("acp.cli.missing", backend="devin", sent="no")
        options: dict[str, Any] = (
            {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        )
        process = await self.start(
            binary.argv(*arguments),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            **options,
        )
        try:
            out, _ = await asyncio.wait_for(process.communicate(), timeout)
        except asyncio.TimeoutError:
            await self.reap(process)
            raise ACPTimeoutError(backend="devin") from None
        except OSError as error:
            await self.reap(process)
            raise ACPProcessError(backend="devin") from error
        except BaseException:
            # (cancelled, e.g. at shutdown: a process left running keeps its pipes open past the end of the event loop)
            await self.reap(process)
            raise
        return process.returncode or 0, out.decode("utf-8", "replace")

    async def start(self, argv: list[str], **options: Any) -> asyncio.subprocess.Process:
        if self.closing:
            raise ACPProcessError(backend="devin", closed=True, sent="no")
        # Windows can launch the child before create_subprocess_exec returns. Cancellation must still acquire it.
        starting = asyncio.create_task(
            asyncio.create_subprocess_exec(*argv, env=self.env, **options)
        )
        try:
            return await asyncio.shield(starting)
        except (OSError, ValueError) as error:
            raise ACPProcessError(backend="devin", sent="no") from error
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await self.reap(await starting)
            raise

    @staticmethod
    async def reap(process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError, OSError):
                process.kill()
        transport = process._transport
        transport.close()  # Disconnect pipes even if a descendant inherited an output handle.
        await asyncio.wait_for(process.wait(), 5.0)

        # Process.wait() may return as soon as returncode is known, before the pipe callbacks have run.
        async def disconnected() -> None:
            while transport._loop is not None:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(disconnected(), 5.0)
