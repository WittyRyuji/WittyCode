# --------------------------------------------------------------------------
# Info      :   Exercise shared ACP process ownership without a backend engine.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Only a synthetic stdio peer and this test's temporary paths are used.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.provider.acp.connection import AcpProcess
from core.provider.acp.ordered import OrderedRpcClient
from tests.devin_support import FAKE, fake_env


class ProcessOwner(AcpProcess):
    def __init__(self, create):
        super().__init__()
        self.session_profile = SimpleNamespace(name="Synthetic native agent")
        self.controllers = []
        self.open_url = None
        self.create_client = create

    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def test_shared_process_serializes_handshake_routes_by_generation_and_reaps_idle_clients(tmp_path):
    async def scenario():
        clients = []

        async def create(**handlers):
            client = OrderedRpcClient(
                [sys.executable, str(FAKE), "acp"],
                env=fake_env(tmp_path / "peer", FAKE_DEVIN_ACCOUNT="signed-in"),
                cwd=tmp_path,
                **handlers,
            )
            clients.append(client)
            return client

        owner = ProcessOwner(create)
        try:
            async with owner.keep_connection():
                first, same = await asyncio.gather(owner.connection(), owner.connection())
                assert first is same and len(clients) == 1 and owner.running
                assert owner.can_park and owner.capabilities["loadSession"] is True
                assert (await first.request("session/list", {"cwd": str(tmp_path)}))[
                    "sessions"
                ] == []
                received = []
                endpoint = SimpleNamespace(
                    session_id="native-session",
                    rpc_client=first,
                    _on_notification=lambda *args: received.append(args),
                )
                owner.endpoints.attach(endpoint)
                first.on_notification("session/update", {"sessionId": endpoint.session_id})
                assert len(received) == 1
                await owner.release_idle()
                assert first.running
            assert not first.running and not owner.running
            async with owner.keep_connection():
                second = await owner.connection()
                assert second is not first and len(clients) == 2
                # A current transport cannot deliver to an endpoint still bound to an earlier generation.
                second.on_notification("session/update", {"sessionId": endpoint.session_id})
                assert len(received) == 1
                endpoint.rpc_client = second
                owner.endpoints.attach(endpoint)
                second.on_notification("session/update", {"sessionId": endpoint.session_id})
                assert len(received) == 2
            assert not second.running
        finally:
            owner.closing = True
            await owner.close_processes()
        assert not any(client.running for client in clients)

    asyncio.run(scenario())


def test_cancelled_shared_handshake_closes_the_client_before_propagating_cancellation():
    async def scenario():
        entered = asyncio.Event()

        async def request(*_args, **_kwargs):
            entered.set()
            await asyncio.Event().wait()

        client = SimpleNamespace(start=AsyncMock(), close=AsyncMock(), request=request)
        owner = ProcessOwner(AsyncMock(return_value=client))
        opening = asyncio.create_task(owner.connection())
        await entered.wait()
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        client.close.assert_awaited_once()
        assert owner.active_client is None
        await owner.close_processes()

    asyncio.run(scenario())
