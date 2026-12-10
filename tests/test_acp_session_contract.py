# --------------------------------------------------------------------------
# Info      :   Exercise ACP session boundaries without an engine, account or desktop.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Only synthetic RPC replies are used.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Native settings, connection leases and submission receipts have independent lifetimes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.provider.contracts import Account
from core.provider.acp.errors import DevinError, DevinProcessError, DevinRpcError
from core.provider.acp.turn import PromptDelivery
from core.provider.acp.options import SessionOptions
from core.provider.acp.connection import WarmConnection


def test_devin_account_uses_the_neutral_contract_and_owns_its_listeners(tmp_path):
    from tests.devin_support import make_engine, run

    async def scenario():
        harness = make_engine(tmp_path)
        account = harness.engine.account_service
        assert isinstance(account, Account)
        changes = []
        account.add_listener(changes.append)
        await account.account()
        result = await account.sign_out()
        assert result["auth"] == account.snapshot()["auth"] == "signed-out"
        assert changes == [result]
        assert harness.state()["account"] == "signed-out"
        account.remove_listener(changes.append)
        await account.sign_out()
        assert changes == [result]
        assert harness.clients == []

    run(scenario())


def test_rejected_first_prompt_is_a_draft_but_unknown_delivery_never_is():
    async def scenario():
        changes = []
        delivery = PromptDelivery(
            lambda sid, draft: changes.append((sid, draft)), lambda: changes.append("visible")
        )
        client = SimpleNamespace(
            running=True,
            request=AsyncMock(
                side_effect=[DevinRpcError(-1, "refused"), DevinProcessError("lost reply")]
            ),
        )
        with pytest.raises(DevinRpcError):
            await delivery.submit(client, "native", [])
        assert changes == [("native", False), ("native", True)] and not delivery.history_ready
        with pytest.raises(DevinProcessError):
            await delivery.submit(client, "native", [])
        delivery.keep_possible_delivery()
        assert changes[2:] == [("native", False), "visible"] and delivery.history_ready
        assert client.request.await_count == 2 and delivery.pending == 0

    asyncio.run(scenario())


def test_park_racing_two_wakes_restores_once_after_detaching_the_old_client():
    async def scenario():
        called, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def close(method, params, *, timeout):
            assert (method, params) == ("session/close", {"sessionId": "original"})
            called.set()
            await release.wait()

        lease = WarmConnection(
            quiet=lambda: True,
            session_id=lambda: "original",
            schedule=asyncio.create_task,
            detach=lambda: seen.append("detached"),
            release=AsyncMock(),
        )
        lease.client = SimpleNamespace(running=True, request=close)
        parked = asyncio.create_task(lease.park())
        await called.wait()

        async def restore():
            assert lease.client is None
            seen.append("restored")
            lease.client = object()

        wakes = [asyncio.create_task(lease.wake(restore)) for _ in range(2)]
        await asyncio.sleep(0)
        assert lease.parked and seen == []
        release.set()
        await asyncio.gather(parked, *wakes)
        assert seen == ["detached", "restored"] and not lease.parked

    asyncio.run(scenario())


def test_unconfirmed_model_or_effort_refuses_restore_before_the_prompt():
    async def scenario():
        selection = SessionOptions(model="kept", reasoning="high")
        current = [{"id": "model", "currentValue": "other"}]
        client = SimpleNamespace(request=AsyncMock(return_value={}))
        with pytest.raises(DevinError, match="未确认原模型"):
            await selection.restore(client, "original", current)
        current[0]["currentValue"] = "kept"
        with pytest.raises(DevinError, match="未确认原推理档位"):
            await selection.restore(client, "original", current)
        assert [
            (call.args[0], call.args[1]["configId"]) for call in client.request.await_args_list
        ] == [
            ("session/set_config_option", "model"),
            ("session/set_config_option", "thought_level"),
        ]
        assert (selection.model, selection.reasoning) == ("kept", "high")

    asyncio.run(scenario())
