# --------------------------------------------------------------------------
# Info      :   Own one cancellable browser authorization flow and parse token responses.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep Grok subscription credentials and billing separate from Console keys.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
import re
import time
from asyncio import sleep
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from core.provider.common.http import HttpClient
from core.provider.errors import classify as inference_facts
from core.provider.grok.errors import GrokPlanError
from core.provider.grok.models import _positive

AUTH_ORIGIN = "https://auth.x.ai"
DEVICE_URL = f"{AUTH_ORIGIN}/oauth2/device/code"
TOKEN_URL = f"{AUTH_ORIGIN}/oauth2/token"
# Public application identifier (not a client secret): the shared Grok Build device client used by OpenClaw.
CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
SCOPE = "openid profile email offline_access grok-cli:access api:access"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_CREDENTIAL = re.compile(r"[!-~]{16,16384}")


def _verification_url(value: object) -> str:
    if (
        isinstance(value, str)
        and len(value) <= 2048
        and not any(c.isspace() or c == "\\" for c in value)
    ):
        try:
            url = urlsplit(value)
            if (
                url.scheme == "https"
                and url.netloc in {"accounts.x.ai", "auth.x.ai"}
                and not url.fragment
            ):
                return value
        except ValueError:
            pass
    return ""


@dataclass(frozen=True)
class _Tokens:
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    expires: int


def _tokens(data: dict[str, Any], previous_refresh: str = "") -> _Tokens:
    access = data.get("access_token")
    refresh = data.get("refresh_token", previous_refresh)
    expires = _positive(data.get("expires_in"))
    if not (
        isinstance(access, str)
        and _CREDENTIAL.fullmatch(access)
        and isinstance(refresh, str)
        and _CREDENTIAL.fullmatch(refresh)
        and expires is not None
    ):
        raise GrokPlanError("grok.auth.failed")
    return _Tokens(access, refresh, int(time.time()) + expires)


async def _request(
    http: HttpClient, url: str, *, form: dict[str, str] | None = None, access: str = ""
) -> tuple[int, dict[str, Any]]:
    headers = {"Accept": "application/json"}
    if access:
        headers["Authorization"] = f"Bearer {access}"
    try:
        r = await http.request(
            "POST" if form is not None else "GET", url, form=form, headers=headers, timeout=12.0
        )
    except Exception as error:
        if inference_facts(error) is None:
            raise
        raise GrokPlanError("grok.network") from None
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status, data if isinstance(data, dict) else {}


class GrokSignIn:
    def __init__(
        self,
        http: HttpClient,
        open_browser: Callable[[str], None],
        complete: Callable[[_Tokens], Awaitable[None]],
    ) -> None:
        self.http = http
        self.open_browser = open_browser
        self.complete = complete
        self._task: asyncio.Task[None] | None = None
        self.code = self._verify = ""
        self.error: GrokPlanError | None = None

    @property
    def pending(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def can_open(self) -> bool:
        return bool(self._verify)

    def start(self) -> None:
        if not self.pending:
            self.error = None
            self._task = asyncio.create_task(self._device_login())

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()

    async def result(self) -> None:
        if self._task is not None:
            await self._task
        if self.error is not None:
            raise self.error

    def reopen(self) -> None:
        if self._verify:
            self.open_browser(self._verify)

    async def _device_login(self) -> None:
        try:
            status, data = await _request(
                self.http, DEVICE_URL, form={"client_id": CLIENT_ID, "scope": SCOPE}
            )
            if status != 200:
                raise GrokPlanError("grok.auth.failed", status=status)
            code, user_code = data.get("device_code"), data.get("user_code")
            verify = _verification_url(data.get("verification_uri"))
            if not (
                isinstance(code, str)
                and 0 < len(code) <= 2048
                and isinstance(user_code, str)
                and re.fullmatch(r"[A-Za-z0-9-]{4,32}", user_code)
                and verify
            ):
                raise GrokPlanError("grok.auth.failed")
            self.code = user_code
            self._verify = _verification_url(data.get("verification_uri_complete")) or verify
            with contextlib.suppress(OSError):  # the explicit browser button can be used again
                self.reopen()
            timeout = min(_positive(data.get("expires_in")) or 900, 1800)
            interval = _positive(data.get("interval")) or 5
            async with asyncio.timeout(timeout):
                tokens = await self._poll(code, interval)
            await self.complete(tokens)
        except TimeoutError:
            self.error = GrokPlanError("grok.auth.timeout")
        except GrokPlanError as error:
            self.error = error
        finally:
            self.code = self._verify = ""

    async def _poll(self, device_code: str, interval: int) -> _Tokens:
        while True:
            await sleep(interval)
            status, data = await _request(
                self.http,
                TOKEN_URL,
                form={
                    "grant_type": DEVICE_GRANT,
                    "client_id": CLIENT_ID,
                    "device_code": device_code,
                },
            )
            if status == 200:
                return _tokens(data)
            error = data.get("error")
            if error in ("authorization_pending", "slow_down"):
                interval += 5 if error == "slow_down" else 0
                continue
            if error == "expired_token":
                raise TimeoutError
            if error == "access_denied":
                raise GrokPlanError("grok.auth.denied")
            raise GrokPlanError("grok.auth.failed", status=status)
