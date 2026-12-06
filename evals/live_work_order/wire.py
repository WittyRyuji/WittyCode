# --------------------------------------------------------------------------
# Info      :   Restrict a work-order trial to one metered Plan model and the active sign-in.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Every generation, including planning and auxiliary calls, uses this same wire.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
from contextlib import aclosing

from core.provider.openai.accounts import AccountStore
from core.provider.openai.oauth import Endpoints
from evals.inventory_resume_case.plan_meter import MeterBlocked, OFFICIAL_MODELS, _MeteredHttp

MODEL = "gpt-6-luna"
EFFORT = "low"


class ActiveSignIn(AccountStore):
    """Do not discover a different account, repair state or sign out on a rejected token."""

    def __init__(self, root):
        super().__init__(root)
        self._selected = self._read_state().get("active")
        if not isinstance(self._selected, str) or not self._selected:
            raise MeterBlocked("No previously selected Plan sign-in")

    def active_id(self):
        if self._read_state().get("active") != self._selected:
            raise MeterBlocked("The active Plan sign-in changed during the trial")
        return self._selected

    def accounts(self):
        record = self.get(self.active_id())
        return [record] if record is not None else []

    def save(self, record):
        if record.client_id != self.active_id():
            raise MeterBlocked("Only a refresh of the selected sign-in may be saved")
        super().save(record)

    def set_active(self, client_id):
        raise MeterBlocked("A trial cannot switch accounts")

    def remove(self, client_id):
        raise MeterBlocked("A trial cannot remove accounts")

    def host_id(self):
        raise MeterBlocked("A trial cannot register a new host")

    def clear_tokens(self, client_id, **kwargs):
        raise MeterBlocked("A rejected refresh cannot clear the saved sign-in")


class WorkOrderWire:
    """Exact endpoints only. Serialize Main and expert streams until terminal usage has settled."""

    def __init__(self, inner, ledger):
        self.inner, self.ledger = inner, ledger
        self.meter = None
        self.lock = asyncio.Lock()

    async def request(self, method, url, **options):
        if method == "GET" and url == OFFICIAL_MODELS:
            self.meter = None
            meter = _MeteredHttp(self.inner, self.ledger, model=MODEL, effort=EFFORT)
            response = await meter.request(method, url, **options)
            if response.status == 200:
                self.meter = meter
            return response
        if (
            method == "POST"
            and url == Endpoints.default().token
            and (options.get("form") or {}).get("grant_type") == "refresh_token"
            and not (options.keys() - {"headers", "timeout", "form"})
        ):
            return await self.inner.request(method, url, **options)
        raise MeterBlocked("Destination or method is outside the work-order trial")

    async def stream_lines(self, method, url, **options):
        async with self.lock:
            if self.meter is None or options.get("body") is not None:
                raise MeterBlocked("No verified model catalog or an unverified request body")
            async with aclosing(self.meter.stream_lines(method, url, **options)) as stream:
                async for line in stream:
                    yield line
