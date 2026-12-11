# --------------------------------------------------------------------------
# Info      :   The Devin account as the page shows it, read from ``devin auth status``.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Authenticate through native CLI commands. Never read the CLI's credential file."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from core.provider.devin.locate import DevinCli
from core.provider.acp.errors import (
    DevinError,
    DevinNotFoundError,
    DevinProcessError,
    DevinSignedOutError,
    friendly_failure,
)

log = logging.getLogger(__name__)
SIGNED_IN_CACHE_SECONDS = 300.0
LOGIN_TIMEOUT_SECONDS = 300.0
_LOGGED_IN = re.compile(r"^\s*logged in\b", re.IGNORECASE | re.MULTILINE)
_FIELD = re.compile(r"^\s*(Email|Tier|Plan|Name):\s+(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True, slots=True)
class DevinStatus:
    signed_in: bool = False
    email: str = ""
    plan: str = ""
    """``Devin Pro`` (the tier), or the plan's name when there is no tier line."""


def parse_status(text: str) -> DevinStatus:
    """What ``devin auth status`` said."""
    if not _LOGGED_IN.search(text or ""):
        return DevinStatus()
    fields = {key.lower(): value for key, value in _FIELD.findall(text)}
    return DevinStatus(True, fields.get("email", ""), fields.get("tier") or fields.get("plan", ""))


def account_json(
    binary: Any,
    status: DevinStatus | None = None,
    *,
    signing_in: bool = False,
    error: str | None = None,
) -> dict[str, Any]:
    """``binary``: a ``DevinBinary`` (``None``: no CLI). ``status``: ``None`` while not asked yet."""
    if binary is None:
        return {"cli": "missing", "auth": "signed-out"}
    data: dict[str, Any] = {"cli": "found", "cliPath": str(binary.path), "version": binary.version}
    if signing_in:
        data["auth"] = "signing-in"
    elif status is None:
        data["auth"] = "checking"
    else:
        data["auth"] = "signed-in" if status.signed_in else "signed-out"
        if status.signed_in:
            if status.email:
                data["email"] = status.email
            if status.plan:
                data["plan"] = status.plan
    if error:
        data["error"] = error
    return data


class _Login:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.done: asyncio.Future[int | None] = asyncio.get_running_loop().create_future()

    def finish(self, code: int | None) -> None:
        if not self.done.done():
            self.done.set_result(code)


class DevinAccount:
    def __init__(
        self,
        cli: DevinCli,
        *,
        invalidate_models: Callable[[], None],
        release_idle: Callable[[], Awaitable[Any]],
        clock: Callable[[], float] = time.time,
        login_timeout: float = LOGIN_TIMEOUT_SECONDS,
    ):
        self.cli = cli
        self._invalidate = invalidate_models
        self._release_idle = release_idle
        self._clock = clock
        self.login_timeout = login_timeout
        self._account_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._account_lock = asyncio.Lock()
        self._login_lock = asyncio.Lock()
        self._login: _Login | None = None
        self._status: DevinStatus | None = None
        self._status_at = float("-inf")
        self._generation = 0

    def reset(self) -> None:
        self._generation += 1
        self._status = None
        self._status_at = float("-inf")

    async def close(self) -> None:
        if self._login is not None:
            await self._stop(self._login)

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """``callback(account_json)`` after a sign-in or a sign-out."""
        self._account_listeners.append(callback)

    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        if callback in self._account_listeners:
            self._account_listeners.remove(callback)

    def _emit_account(self, account: dict[str, Any]) -> None:
        for callback in list(self._account_listeners):
            try:
                callback(dict(account))
            except Exception:
                log.exception("devin account listener failed")

    def snapshot(self) -> dict[str, Any]:
        """The account as last read (no process started)."""
        return account_json(self.cli.last_binary, self._status, signing_in=self._login is not None)

    def available(self) -> bool:
        """Last confirmed catalog availability; actual execution still calls ensure_signed_in."""
        return (
            not self.cli.closing
            and self.cli.last_binary is not None
            and self._login is None
            and self._status is not None
            and self._status.signed_in
            and self._status_at != float("-inf")
        )

    async def account(self) -> dict[str, Any]:
        """The account for the page (without ``enabled``)."""
        async with self._account_lock:
            generation = self._generation
            binary = await self.cli.binary()
            if binary is None:
                if self._status is not None:
                    self.reset()
                    self._invalidate()
                return account_json(None)
            try:
                code, text = await self.cli.run("auth", "status")
                if code != 0:
                    raise DevinProcessError(
                        "Devin CLI could not check authentication", exit_code=code
                    )
            except (DevinError, OSError) as error:
                self._status_at = float(
                    "-inf"
                )  # Last known display status is not current authorization.
                return account_json(
                    binary,
                    self._status,
                    signing_in=self._login is not None,
                    error=friendly_failure(error, backend="Devin"),
                )
            if generation != self._generation:
                return {**self.snapshot(), "error": "Devin 的路径已改，请重新检查登录状态。"}
            status = parse_status(text)
            if status != self._status:
                self._invalidate()
            self._status = status
            self._status_at = self._clock()
        return account_json(binary, self._status, signing_in=self._login is not None)

    async def ensure_signed_in(self) -> None:
        """Refuse to open a session without credentials: its prompts would only fail, and ``session/new`` would only warn."""
        recent = (
            self._status is not None
            and self._status.signed_in
            and self._clock() - self._status_at < SIGNED_IN_CACHE_SECONDS
        )
        if not recent:
            latest = await self.account()
            if latest.get("error"):
                raise DevinProcessError(latest["error"])
            if latest["auth"] != "signed-in":
                raise DevinSignedOutError()
        if self._status is None or not self._status.signed_in:
            raise DevinSignedOutError()

    async def login(self) -> dict[str, Any]:
        """Use the CLI's interactive login picker, not a hidden process with closed stdin.

        On Windows the CLI needs a real console for its browser/manual/enterprise choice. The application never handles
        tokens or claims a browser opened before the CLI has even selected a login method.
        """
        async with self._login_lock:
            current = self._login
            if current is None:
                account = await self.account()
                if account.get("auth") == "signed-in":
                    self._emit_account(account)
                    return account
                binary = await self.cli.binary()
                if binary is None:
                    raise DevinNotFoundError()
                options: dict[str, Any] = (
                    {"creationflags": subprocess.CREATE_NEW_CONSOLE}
                    if sys.platform == "win32"
                    else {}
                )
                # No redirected standard handles: the native picker must receive real console input.
                process = await self.cli.start(
                    binary.argv("auth", "login"), stdin=None, stdout=None, stderr=None, **options
                )
                attempt = _Login(process)
                self._login = attempt
                self._emit_account(self.snapshot())
        if current is not None:
            await asyncio.shield(current.done)
            return await self.account()
        error = ""
        try:
            try:
                code = await asyncio.wait_for(process.wait(), self.login_timeout)
                if code:
                    error = "Devin 登录窗口已关闭，但 CLI 尚未完成登录。请重试。"
            except asyncio.TimeoutError:
                error = "Devin CLI 登录超时，请重试。"
        finally:
            # Keep ownership until termination AND pipe/handle disconnection, including cancellation by shutdown.
            await self._stop(attempt)
        if self.cli.closing:
            return self.snapshot()
        account = await self.account()
        if account.get("auth") != "signed-in" and error:
            account["error"] = error
        if account.get("auth") == "signed-in":
            self._invalidate()
            await self._release_idle()
        self._emit_account(account)
        return account

    async def _stop(self, attempt: _Login) -> None:
        await self.cli.reap(attempt.process)
        if self._login is attempt:
            self._login = None
        attempt.finish(attempt.process.returncode)

    async def cancel_login(self) -> dict[str, Any]:
        attempt = self._login
        if attempt is not None:
            await self._stop(attempt)
        account = await self.account()
        self._emit_account(account)
        return account

    async def sign_out(self, account_id: str | None = None) -> dict[str, Any]:
        await self.cli.run("auth", "logout")
        self._status = DevinStatus()
        account = await self.account()
        self._emit_account(account)
        return account
