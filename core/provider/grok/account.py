# --------------------------------------------------------------------------
# Info      :   Manage the app-owned encrypted subscription and publish account changes.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep Grok subscription credentials and billing separate from Console keys.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core import protection as secret_protection
from core.provider.common.http import HttpClient
from core.provider.grok.auth import CLIENT_ID, TOKEN_URL, GrokSignIn, _Tokens, _request, _tokens
from core.provider.grok.errors import GrokPlanError
from core.provider.grok.models import GrokModels, _Model, _models
from core.provider.model import ModelInfo
from core.session.archive import io as archive_io

SUBSCRIPTION_URL = "https://cli-chat-proxy.grok.com/v1"
_ENTROPY = b"WittyCode/GrokSubscription/v1"


class GrokAccount:
    def __init__(
        self, path: Path, *, open_browser: Callable[[str], None], http: HttpClient | None = None
    ) -> None:
        self.path = path
        self.http = http if http is not None else HttpClient()
        self._tokens: _Tokens | None = None
        self.identity = object()
        self._refresh_lock = asyncio.Lock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self.directory = GrokModels(self._reload)
        self.sign_in = GrokSignIn(self.http, open_browser, self._complete)
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(
                secret_protection.crypt(self.path.read_bytes(), decrypt=True, entropy=_ENTROPY)
            )
            tokens = _Tokens(**data["tokens"])
            models = tuple(_Model(**row) for row in data["models"])
            self._tokens = tokens
            self.directory.replace(models)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, secret_protection.ProtectionError):
            self.sign_in.error = GrokPlanError("grok.auth.read")

    def _save(self, tokens: _Tokens, models: tuple[_Model, ...]) -> None:
        data = {"tokens": vars(tokens), "models": [vars(model) for model in models]}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            archive_io.atomic_write(
                self.path,
                secret_protection.crypt(json.dumps(data).encode("utf-8"), entropy=_ENTROPY),
            )
        except (OSError, secret_protection.ProtectionError):
            raise GrokPlanError("grok.auth.write") from None
        self._tokens = tokens
        if self.directory.rows is not models:
            self.directory.replace(models)

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _publish(self) -> None:
        for callback in tuple(self._listeners):
            callback(self.snapshot())

    async def authorize(self, model_id: str) -> tuple[ModelInfo, str]:
        identity = self.identity
        if self._tokens is None:
            raise GrokPlanError("grok.auth.required")
        if self.directory.model_info(model_id) is None:
            raise GrokPlanError("grok.model.unavailable")
        token = await self.access_token()
        if self.identity is not identity:
            raise GrokPlanError("grok.auth.changed")
        model = self.directory.model_info(model_id)
        if model is None:
            raise GrokPlanError("grok.model.unavailable")
        return model, token

    def snapshot(self) -> dict[str, Any]:
        auth = (
            "signed-in"
            if self._tokens is not None
            else "signing-in"
            if self.sign_in.pending
            else "signed-out"
        )
        return {
            "auth": auth,
            "code": self.sign_in.code if auth == "signing-in" else "",
            "canOpen": auth == "signing-in" and self.sign_in.can_open,
            "error": self.sign_in.error.reason if self.sign_in.error else "",
        }

    def login(self) -> None:
        if self._tokens is None:
            self.sign_in.start()

    async def cancel_login(self) -> None:
        if self.sign_in.pending:
            self.sign_in.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.sign_in.result()

    async def sign_out(self, account_id: str | None = None) -> dict[str, Any]:
        await self.cancel_login()
        self.sign_in.error = None
        self._forget()
        return self.snapshot()

    def _forget(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            raise GrokPlanError("grok.auth.remove") from None
        self._tokens = None
        self.identity = object()
        self.directory.replace(())
        self._publish()

    async def _catalog(self, token: str) -> tuple[_Model, ...]:
        status, data = await _request(self.http, SUBSCRIPTION_URL + "/models", access=token)
        if status == 401:
            raise GrokPlanError("grok.auth.invalid", status=status)
        if status == 403:
            raise GrokPlanError("grok.plan.denied", status=status)
        if status != 200:
            raise GrokPlanError("grok.models.failed", status=status)
        rows = _models(data, token)
        if not rows:
            raise GrokPlanError("grok.models.empty")
        return rows

    async def _complete(self, tokens: _Tokens) -> None:
        rows = await self._catalog(tokens.access)
        self._save(tokens, rows)
        self._publish()

    async def _reload(self) -> None:
        if self._tokens is None:
            return
        access = await self.access_token()
        current = self._tokens
        rows = await self._catalog(access)
        if self._tokens is current and current is not None:
            self._save(current, rows)

    async def access_token(self) -> str:
        async with self._refresh_lock:
            old = self._tokens
            if old is None:
                raise GrokPlanError("grok.auth.required")
            if old.expires > time.time() + 60:
                return old.access
            status, data = await _request(
                self.http,
                TOKEN_URL,
                form={
                    "grant_type": "refresh_token",
                    "client_id": CLIENT_ID,
                    "refresh_token": old.refresh,
                },
            )
            if (
                self._tokens is not old
            ):  # a sign-out or new login happened while the request was on the wire
                raise GrokPlanError("grok.auth.changed")
            if status == 400 and data.get("error") == "invalid_grant":
                self.sign_in.error = GrokPlanError("grok.auth.invalid", status=status)
                self._forget()
                raise self.sign_in.error
            if status != 200:
                raise GrokPlanError("grok.auth.refresh", status=status)
            tokens = _tokens(data, old.refresh)
            self._save(tokens, self.directory.rows)
            return tokens.access
