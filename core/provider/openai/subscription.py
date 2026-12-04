# --------------------------------------------------------------------------
# Info      :   Own ChatGPT registration selection and interactive account changes, independent of sessions.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   A status query never connects, activates a registration or returns credentials.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from core.provider.openai.accounts import AccountRecord, AccountStore, TokenProvider
from core.provider.openai.errors import AuthError, ChatGPTError, PlanNotEnabled
from core.provider.openai.http import HttpClient
from core.provider.openai.oauth import Endpoints, SignIn

log = logging.getLogger(__name__)


@dataclass
class Attempt:
    flow: SignIn | None = None
    cancelled: bool = False


class PlanSubscription:
    def __init__(
        self,
        accounts: AccountStore,
        tokens: TokenProvider,
        http: HttpClient,
        endpoints: Endpoints,
        *,
        open_browser: Callable[[str], Any],
        app_name: str,
        timeout: float,
        changed: Callable[[], None],
    ) -> None:
        self.accounts, self.tokens = accounts, tokens
        self.http, self.endpoints = http, endpoints
        self.open_browser, self.app_name, self.timeout = open_browser, app_name, timeout
        self._changed = changed
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._busy = False
        self._attempt: Attempt | None = None

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def publish(self) -> None:
        if not self._listeners:
            return
        view = self.snapshot()
        for callback in list(self._listeners):
            try:
                callback(dict(view))
            except Exception:
                log.exception("ChatGPT subscription listener failed")

    def snapshot(self) -> dict[str, Any]:
        records = self.accounts.accounts()
        active_id = self.accounts.active_id()
        active = next((r for r in records if r.client_id == active_id), None)
        signed = active is not None and active.signed_in
        view = {
            "auth": "signed-in" if signed else "signed-out",
            "email": active.email if active else "",
            "planEnabled": bool(signed and active.plan_enabled),
            "clientId": active.client_id if active else "",
            "accounts": [
                {
                    "clientId": r.client_id,
                    "label": r.label,
                    "signedIn": r.signed_in,
                    "planEnabled": r.plan_enabled,
                    "active": r.client_id == active_id,
                }
                for r in records
            ],
        }
        if self._attempt is not None:
            view["signingIn"] = True
        return view

    async def require_ready(self) -> None:
        view = await asyncio.to_thread(self.snapshot)
        if view["auth"] != "signed-in":
            raise AuthError("not signed in to ChatGPT", terminal=True)
        if not view["planEnabled"]:
            raise PlanNotEnabled("the ChatGPT plan is not allowed for this app", terminal=False)

    @contextmanager
    def _change(self) -> Iterator[None]:
        if self._busy:
            raise ChatGPTError("An account change is already in progress.", code="busy")
        self._busy = True
        try:
            yield
        finally:
            self._busy = False

    async def login(self, *, add: bool = False, force_consent: bool = False) -> dict[str, Any]:
        with self._change():
            attempt = self._attempt = Attempt()
            try:
                self.publish()
                current = None if add else self.accounts.get(self.accounts.active_id())
                host = await asyncio.to_thread(self.accounts.host_id)
                if attempt.cancelled:
                    raise AuthError("Sign-in cancelled.", code="cancelled")
                flow = attempt.flow = SignIn(
                    self.http,
                    self.endpoints,
                    host_id=host,
                    app_name=self.app_name,
                    client_id=current.client_id if current else None,
                    id_token_hint=(current.id_token or None) if current else None,
                    login_hint=(current.email or None) if current else None,
                    open_browser=self.open_browser,
                    force_consent=force_consent,
                )
                record = await flow.run(self.timeout)
                if attempt.cancelled:
                    raise AuthError("Sign-in cancelled.", code="cancelled")
                if current and current.subject and record.subject != current.subject:
                    raise AuthError(
                        "Reauthorization returned another account.", code="account_mismatch"
                    )
                # Keep the receipt and active selection together on this event loop. Cancellation
                # cannot arrive between publication and a detached background write.
                self._keep(record)
                self._changed()
            finally:
                self._attempt = None
                self.publish()
        return self.snapshot()

    def _keep(self, record: AccountRecord) -> None:
        self.accounts.save(record)
        self.accounts.set_active(record.client_id)

    def cancel(self) -> None:
        attempt = self._attempt
        if attempt is not None:
            attempt.cancelled = True
            if attempt.flow is not None:
                attempt.flow.cancel()

    async def cancel_login(self) -> dict[str, Any]:
        self.cancel()
        return self.snapshot()

    async def use_account(self, client_id: str) -> dict[str, Any]:
        with self._change():
            if self.accounts.get(client_id) is None:
                raise ChatGPTError("That account is not saved.", code="unknown_account")
            self.accounts.set_active(client_id)
            self._changed()
            self.publish()
        return self.snapshot()

    async def logout(self, client_id: str | None = None) -> dict[str, Any]:
        with self._change():
            target = client_id or self.accounts.active_id()
            if (
                target
                and self.accounts.get(target) is not None
                and not await self.tokens.sign_out(target)
            ):
                log.warning("Revocation was not confirmed; credentials were cleared locally")
            self._changed()
            self.publish()
        return self.snapshot()
