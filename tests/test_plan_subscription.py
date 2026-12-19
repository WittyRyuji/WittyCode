# --------------------------------------------------------------------------
# Info      :   Verify account changes independently of the desktop, a browser and model execution.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Hold host preparation to exercise the part of login before a callback listener exists.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import threading

import pytest

from core.provider.chatgpt.account import AccountStore, TokenProvider
from core.provider.chatgpt.errors import GPTPlanError
from core.provider.common.http import HttpClient
from core.provider.chatgpt.auth import Endpoints
from core.provider.chatgpt.account import ChatGPTAccount


def test_cancel_during_host_preparation_preserves_the_selected_account(tmp_path, monkeypatch):
    async def scenario():
        store = AccountStore(tmp_path / "profile")
        http, endpoints = HttpClient(), Endpoints.for_issuer("http://127.0.0.1:9")
        loop, entered, resume = asyncio.get_running_loop(), asyncio.Event(), threading.Event()
        opened, changed, views = [], [], []
        plan = ChatGPTAccount(
            store,
            TokenProvider(store, http, endpoints),
            http,
            endpoints,
            app_name="Synthetic",
            timeout=1,
            open_browser=opened.append,
            changed=lambda: changed.append(True),
        )

        def hold_host():
            loop.call_soon_threadsafe(entered.set)
            assert resume.wait(5)
            return "synthetic-host"

        monkeypatch.setattr(store, "host_id", hold_host)
        plan.add_listener(views.append)
        assert not store.root.exists() and plan.snapshot()["auth"] == "signed-out"
        login = asyncio.create_task(plan.login())
        try:
            await asyncio.wait_for(entered.wait(), 5)
            assert views[-1]["signingIn"] and plan.snapshot()["accounts"] == []
            for change in (plan.login, plan.sign_out):
                with pytest.raises(GPTPlanError) as error:
                    await change()
                assert error.value.reason == "gpt.auth.busy"
            await plan.cancel_login()
        finally:
            resume.set()
        with pytest.raises(GPTPlanError) as error:
            await login
        assert error.value.reason == "gpt.auth.cancelled"
        assert "signingIn" not in views[-1] and views[-1] == plan.snapshot()
        assert not opened and not changed and not store.root.exists()

    asyncio.run(scenario())
