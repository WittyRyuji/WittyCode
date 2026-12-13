# --------------------------------------------------------------------------
# Info      :   The ACP client: every message names the protocol, answers arrive in order with the…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The ACP client: every message names the protocol, answers arrive in order with the notifications, a process that exits
leaves no answer behind."""

from __future__ import annotations

import asyncio
import sys
import textwrap

import pytest

from core.provider.acp.errors import ACPError, ACPProcessError, ACPRpcError, ACPTimeoutError
from core.provider.acp.jsonrpc import JsonRpcClient
from core.provider.acp.ordered import OrderedRpcClient

ECHO = textwrap.dedent(
    """
    import json, sys
    for raw in sys.stdin:
        message = json.loads(raw)
        if message.get("method") == "ask":
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "note", "params": {"seen": message}}) + "\\n")
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"seen": message}}) + "\\n")
            sys.stdout.flush()
    """
)
ANSWER_AND_LEAVE = textwrap.dedent(
    """
    import json, sys
    message = json.loads(sys.stdin.readline())
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "note", "params": {}}) + "\\n")
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"fine": True}}) + "\\n")
    sys.stdout.flush()
    """
)


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.mark.parametrize("transport", [JsonRpcClient, OrderedRpcClient])
def test_acp_errors_keep_wire_identity_and_delivery_separate_from_safe_status(transport):
    peer = textwrap.dedent("""
        import json, sys
        for line in sys.stdin:
            request = json.loads(line)
            if request['method'] == 'wait':
                continue
            if request['method'] == 'exit':
                sys.exit(7)
            if request['method'] == 'reject':
                response = {'error': {'code': -32602, 'message': 'peer text', 'data': {'raw': 'private body'}}}
            else:
                response = {'result': request['method']}
            print(json.dumps({'id': request['id'], **response}), flush=True)
    """)

    async def scenario():
        client = transport([sys.executable, "-c", peer], backend="example")
        await client.start()
        try:
            with pytest.raises(ACPRpcError) as refused:
                await client.request("reject", timeout=10)
            rpc = refused.value
            assert (rpc.backend, rpc.code, rpc.rpc_code) == ("example", 502, -32602)
            assert rpc.sent == "no"
            assert rpc.data == {"raw": "private body"} and rpc.message == "peer text"
            assert rpc.to_payload()["ErrorDetail"] == "" and str(rpc) == "acp.rpc.failed"
            with pytest.raises(ACPTimeoutError) as late:
                await client.request("wait", timeout=0.05)
            assert isinstance(late.value, TimeoutError)
            assert (late.value.sent, late.value.code, late.value.backend) == (
                "unknown",
                504,
                "example",
            )
            assert await client.request("again", timeout=10) == "again"
            with pytest.raises(ACPProcessError) as lost:
                await client.request("exit", timeout=10)
            assert (lost.value.sent, lost.value.backend, lost.value.detail) == (
                "unknown",
                "example",
                {"exit_code": 7},
            )
            with pytest.raises(ACPError) as gone:
                await client.request("no longer running", timeout=10)
            assert gone.value.sent == "no" and gone.value.backend == "example"
        finally:
            await client.close()

    run(scenario())


def test_reverse_rpc_internal_error_does_not_echo_request_or_exception(monkeypatch, caplog):
    from unittest.mock import AsyncMock

    async def scenario():
        async def fail(method, params, request_id):
            raise ValueError("private diagnostic")

        rpc = JsonRpcClient([], backend="devin", on_request=fail)
        write = AsyncMock()
        monkeypatch.setattr(rpc, "_write", write)
        await rpc._serve({"method": "private method", "id": 1})
        write.assert_awaited_once_with(
            {"id": 1, "error": {"code": -32603, "message": "Internal error"}}
        )
        assert "private" not in caplog.text

    run(scenario())


def test_every_message_carries_the_protocol_version():
    async def scenario():
        seen: list[dict] = []
        client = OrderedRpcClient(
            [sys.executable, "-c", ECHO], on_notification=lambda method, params: seen.append(params)
        )
        await client.start()
        try:
            result = await client.request("ask", {"x": 1}, timeout=10)
            assert result["seen"]["jsonrpc"] == "2.0" and result["seen"]["params"] == {"x": 1}
            await client.notify("ask-not", None)
        finally:
            await client.close()

    run(scenario())


def test_an_answer_is_handled_after_the_notifications_that_came_before_it():
    async def scenario():
        order: list[str] = []

        async def slow(method, params):
            await asyncio.sleep(0.1)
            order.append("note")

        client = OrderedRpcClient([sys.executable, "-c", ECHO], on_notification=slow)
        await client.start()
        try:
            await client.request("ask", None, timeout=10)
            order.append("answer")
            assert order == ["note", "answer"], (
                "the turn's last words must be in before the end of the turn is known"
            )
        finally:
            await client.close()

    run(scenario())


def test_what_a_process_said_before_it_left_is_delivered_and_only_then_are_the_waiting_failed():
    async def scenario():
        notes: list[str] = []
        exits: list[object] = []

        async def slow(method, params):
            await asyncio.sleep(0.3)  # (the answer sits behind this one when the stream ends)
            notes.append(method)

        client = OrderedRpcClient(
            [sys.executable, "-c", ANSWER_AND_LEAVE], on_notification=slow, on_exit=exits.append
        )
        await client.start()
        try:
            first = asyncio.ensure_future(client.request("ask", None, timeout=10))
            assert await first == {"fine": True}, (
                "its answer was written before it left: it is the answer"
            )
            assert notes == ["note"]
            try:
                await client.request("ask", None, timeout=10)
            except ACPProcessError:
                pass
            else:
                raise AssertionError("a process that is gone answers nothing")
            deadline = asyncio.get_running_loop().time() + 5
            while not exits and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            assert len(exits) == 1
        finally:
            await client.close()

    run(scenario())
