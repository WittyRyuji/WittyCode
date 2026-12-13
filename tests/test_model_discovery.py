# --------------------------------------------------------------------------
# Info      :   Exercise model discovery and desktop publication without an application or live account.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Explicit gates hold one source open across a newer refresh or an entitlement change.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.provider.sources import GROK_PREFIX, speed_model_id
from desktop.ui.service.platform import AppError
from core.provider.discovery import ModelSources
from core.provider.model import ModelInfo
from desktop.setting.model_menu import ModelMenu
from desktop.setting.profile import AppSettings


def test_sources_isolate_failures_and_gate_native_discovery():
    api = SimpleNamespace(id="api:example:base")
    grok = SimpleNamespace(id=GROK_PREFIX + "demo")
    sources = ModelSources(
        SimpleNamespace(list_models=AsyncMock(side_effect=OSError)),
        SimpleNamespace(list_models=AsyncMock()),
        SimpleNamespace(list_models=AsyncMock()),
        SimpleNamespace(api_models=lambda: [grok, api]),
        SimpleNamespace(list_models=AsyncMock(return_value=[grok])),
    )
    signed_in = AsyncMock(return_value=False)
    rows = asyncio.run(
        sources.read(
            use_factory=True,
            use_devin=True,
            use_plan=True,
            refresh_native=True,
            devin_signed_in=signed_in,
            plan_entitled=AsyncMock(return_value=False),
        )
    )
    assert rows.factory == rows.devin == rows.plan == []
    assert not rows.speed_scope and rows.api == [api] and rows.grok == [grok]
    signed_in.assert_awaited_once()
    sources.plan.list_models.assert_not_awaited()
    sources.devin.list_models.assert_not_awaited()


def menu_for(sources, account):
    return ModelMenu(
        AppSettings(factory_enabled=True, chatgpt_enabled=True),
        sources,
        model_info=lambda _: None,
        devin_account=AsyncMock(return_value={}),
        plan_account=account,
        plan_snapshot=dict,
        spawn=asyncio.ensure_future,
        save=Mock(),
        emit=Mock(),
        changed=Mock(),
    )


def test_older_catalog_cannot_replace_newer_and_startup_obligations_are_kept():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        async def read(*, refresh=False):
            if not entered.is_set():
                entered.set()
                await release.wait()
                return [ModelInfo("old", "Old")]
            return [ModelInfo("new", "New")]

        menu = menu_for(
            ModelSources(SimpleNamespace(list_models=read), None, None, None, None), AsyncMock()
        )
        old = asyncio.create_task(menu.refresh(startup=True, refresh_profiles=True))
        await asyncio.wait_for(entered.wait(), 2)
        assert await menu.refresh()
        release.set()
        assert not await old
        assert [r["id"] for r in menu.catalog.models] == ["factory:new"]
        menu._changed.assert_called_once_with(True)
        assert len([args for args, _ in menu.emit.call_args_list if args[0] == "models"]) == 1

    asyncio.run(scenario())


def test_delayed_speed_check_cannot_replace_a_new_default():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        async def check(_):
            entered.set()
            await release.wait()

        plan = SimpleNamespace(configured_service_tier=check)
        menu = menu_for(ModelSources(None, None, plan, None, None), AsyncMock())
        old = asyncio.create_task(menu.set_default("model", speed_model_id("base", "priority")))
        await asyncio.wait_for(entered.wait(), 2)
        await menu.set_default("model", "factory:new")
        release.set()
        with pytest.raises(AppError, match="未应用先前的选择"):
            await old
        assert menu.settings.default_model == "factory:new"
        menu._save.assert_called_once_with()

    asyncio.run(scenario())


def test_plan_rows_cannot_cross_accounts_while_another_source_is_delayed():
    async def scenario():
        rows_read, release = asyncio.Event(), asyncio.Event()
        account = {"auth": "signed-in", "planEnabled": True, "clientId": "first"}

        async def plan_rows():
            rows_read.set()
            return [SimpleNamespace(id="account-only")]

        async def factory_rows(*, refresh=False):
            await release.wait()
            return [ModelInfo("native", "Native")]

        menu = menu_for(
            ModelSources(
                SimpleNamespace(list_models=factory_rows),
                None,
                SimpleNamespace(list_models=plan_rows),
                None,
                None,
            ),
            AsyncMock(side_effect=lambda: dict(account)),
        )
        refresh = asyncio.create_task(menu.refresh())
        await asyncio.wait_for(rows_read.wait(), 2)
        account["clientId"] = "second"
        release.set()
        assert await refresh
        assert [r["id"] for r in menu.catalog.models] == ["factory:native"]

    asyncio.run(scenario())
