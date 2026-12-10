# --------------------------------------------------------------------------
# Info      :   Locate and own short-lived native CLI processes independently of ACP sessions.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Shutdown and cancellation must reap only the subprocesses this client launched.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
import subprocess
import sys
from collections.abc import Callable, Mapping
from typing import Any

from core.provider.acp.jsonrpc import CREATE_NO_WINDOW
from core.provider.acp.errors import DevinNotFoundError, DevinProcessError
from core.provider.acp.locate import DevinBinary, locate_devin

STATUS_SECONDS = 60.0
Locate = Callable[[str | None], DevinBinary | None]


class DevinCli:
    def __init__(
        self,
        path: Callable[[], str],
        *,
        locate: Locate | None = None,
        env: Mapping[str, str] | None = None,
    ):
        self._path = path
        self._locate = locate if locate is not None else locate_devin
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
            raise DevinNotFoundError()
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
            raise DevinProcessError(
                f"devin {' '.join(arguments)} did not finish within {timeout:g} s"
            ) from None
        except BaseException:
            # (cancelled, e.g. at shutdown: a process left running keeps its pipes open past the end of the event loop)
            await self.reap(process)
            raise
        return process.returncode or 0, out.decode("utf-8", "replace")

    async def start(self, argv: list[str], **options: Any) -> asyncio.subprocess.Process:
        if self.closing:
            raise DevinProcessError("Devin is shutting down", closed=True)
        # Windows can launch the child before create_subprocess_exec returns. Cancellation must still acquire it.
        starting = asyncio.create_task(
            asyncio.create_subprocess_exec(*argv, env=self.env, **options)
        )
        try:
            return await asyncio.shield(starting)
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
