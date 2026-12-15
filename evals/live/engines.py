# --------------------------------------------------------------------------
# Info      :   Real engines for the approved backends, every request on the metered wire.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-07
# Guide     :   Sign-ins and keys are read from the profile; only token renewals are saved back.
# Version   :   0.2 dev
# Changelog :   0.2 Terra, DeepSeek, Grok and Devin at Low; 0.1 first
# --------------------------------------------------------------------------
"""Real engines for the approved backends, every request on the metered wire.

The round's backends and models: the GPT plan's ``gpt-6.1-terra``, Devin SWE 2.1, the DeepSeek
Flash API and the Grok subscription's ``grok-4.7``, all at Low. Plan and Grok renew their tokens
and save them back to their own sign-in records (approved); keys and other user data are only
read. Devin runs its own loop: ordinary and guarded requests use the same metered ACP client.
"""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from urllib.parse import urlparse

from core.provider.sources import native_model
from core.provider.chatgpt.account import AccountStore
from core.provider.common.http import HttpClient
from core.provider.chatgpt.models import models_from_result
from core.provider.chatgpt.auth import Endpoints
from core.provider.common.responses import BASE_URL
from evals.live.ledger import MeterBlocked
from evals.live.wire import MeteredWire

BACKENDS = ("plan", "devin", "api", "grok")
EFFORT = "low"
PLAN, API, GROK, DEVIN = "gpt-6.1-terra", "deepseek-flash", "grok-4.7", "swe-2-1"
PLAN_MODELS = {"plan": PLAN, "astra": "gpt-6.2-astra"}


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


async def build(
    profile: Path,
    work: Path,
    campaign,
    need: set[str],
    *,
    resources,
    native_receipts,
    settings=None,
):
    """(engine, devin, wire, pages, efforts, missing) for the backends in ``need``."""
    from core.provider.devin.engine import DevinEngine
    from core.provider.api.transport import ApiTransport
    from core.provider.api.account import ApiAccount
    from core.provider.grok.auth import AUTH_ORIGIN
    from core.provider.grok.account import SUBSCRIPTION_URL, GrokAccount
    from core.provider.grok.transport import GrokTransport
    from core.provider.sources import GROK_PREFIX
    from core.session.harness_engine import ModelSessionEngine
    from desktop.setting.profile import AppSettings

    settings = settings or AppSettings(think_chinese=False)
    hosts = {urlparse(BASE_URL).netloc, urlparse(Endpoints.default().token).netloc}
    hosts |= {urlparse(AUTH_ORIGIN).netloc, urlparse(SUBSCRIPTION_URL).netloc}
    providers = ApiAccount(profile / "models.json", profile / "providers.json")
    pages, efforts, missing = {}, {}, []
    plans = need.intersection(PLAN_MODELS)
    if "api" in need:
        found = [s for s in providers.api_models() if s.native == API]
        if len(found) == 1:
            pages["api"] = found[0].id
            hosts.add(urlparse(found[0].base_url or "").netloc)
        else:
            missing.append("api")
    wire = MeteredWire(HttpClient(), campaign, hosts=hosts, cap=200)
    grok = None
    if "grok" in need:
        grok = GrokAccount(
            profile / "grok-subscription.bin", open_browser=lambda _: None, http=wire
        )
        pages["grok"] = GROK_PREFIX + GROK
    engine = ModelSessionEngine(
        settings,
        work / "app" / "store",
        profile_root=work / "app",
        http=wire,
        accounts=ActiveSignIn(profile / "chatgpt") if plans else None,
        api=ApiTransport(providers, http=wire),
        grok=GrokTransport(grok) if grok is not None else None,
    )
    resources.push_async_callback(engine.close_all)
    if plans:
        token = await engine.tokens.access_token()
        listed = await wire.request(
            "GET", BASE_URL + "/models", headers={"Authorization": "Bearer " + token}, timeout=30
        )
        if listed.status == 200:
            directory = engine.plan_directory
            directory._models = models_from_result(listed.json())
            # As list_models does: the listed context windows are the ones the switch compacts to.
            directory.windows = {
                m.id: m.context_window for m in directory._models if m.context_window
            }
            ids = {model.id for model in directory._models}
            for name in plans:
                if PLAN_MODELS[name] in ids:
                    pages[name] = "chatgpt:" + PLAN_MODELS[name]
        missing.extend(plans - pages.keys())
    devin = None
    if "devin" in need:
        data = json.loads((profile / "settings.json").read_text(encoding="utf-8-sig"))
        settings.devin_path = data.get("devin_path", "")
        from evals.live.devin_meter import MeteredDevin

        devin = DevinEngine(
            settings,
            profile_root=work / "app",
            client_factory=partial(MeteredDevin, campaign=campaign, receipts=native_receipts),
        )
        resources.push_async_callback(devin.close_all)
        engine.devin = devin
        ids = [m.id for m in await devin.list_models()]
        chosen = next(
            (
                i
                for i in (f"{DEVIN}-low", DEVIN, *ids)
                if i in ids and (i == DEVIN or i.startswith(DEVIN + "-"))
            ),
            None,
        )
        if chosen is None:
            missing.append("devin")
        else:
            pages["devin"] = "devin:" + chosen
    for name in sorted(need - set(missing)):
        info = engine.model_info(native_model(pages[name]))
        choices = tuple(getattr(info, "efforts", ()) or ())
        if info is None:
            missing.append(name)
        elif EFFORT in choices or not choices:
            efforts[name] = EFFORT if choices else ""
        else:
            missing.append(name)  # Low is required for this round; no other level is chosen.
    return engine, devin, wire, pages, efforts, sorted(set(missing))
