# --------------------------------------------------------------------------
# Info      :   Wire details that are easy to confuse with ACP or Python SDK field names, without…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Wire details that are easy to confuse with ACP or Python SDK field names, without importing either SDK."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from core.prompt.attachment import Attachment
from core.provider.factory.engine import FactoryEngine
from core.prompt.handoff import Handoff
from core.extension.stdio import McpCommand
from core.session.state import SessionState
from core.session.turn import TurnStatus
from tests.fakes import until
from tests.support import tiny_png
from tests.test_factory import engine_for, peer_requests


def test_native_mcp_and_attachments_use_wire_aliases_and_handover_is_once(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        engine.connections = SimpleNamespace(
            mcp_commands=lambda _project: [
                McpCommand("local-tools", "python", ("-m", "demo_mcp"), {})
            ]
        )
        image = Attachment("image", "preview.png", tiny_png(), "image/png")
        pdf = Attachment("pdf", "guide.pdf", b"%PDF-1.7\n", "application/pdf")
        prefix = "carry the previous exchange"
        carried = Handoff(prefix, 2, 2, len(prefix), False, attachments=(image,))
        controller = await engine.open_new(project, model="demo-model", handoff=carried)
        try:
            assert controller.send_prompt("first", (pdf,))
            await until(lambda: controller.state is SessionState.READY)
            assert controller.handoff is None
            assert controller.send_prompt("second")
            await until(lambda: controller.state is SessionState.READY)
            rows = peer_requests(tmp_path / "peer")
            start = next(row["params"] for row in rows if row["method"] == "session/new")
            assert start["mcpServers"] == [
                {"name": "local-tools", "command": "python", "args": ["-m", "demo_mcp"], "env": []}
            ]
            messages = [
                row["params"]["prompt"] for row in rows if row["method"] == "session/prompt"
            ]
            assert messages[0][0]["text"].startswith(prefix)
            assert messages[0][1]["type"] == "image" and messages[0][1]["mimeType"] == "image/png"
            assert messages[0][2]["resource"]["mimeType"] == "application/pdf"
            assert prefix not in messages[1][0]["text"] and len(messages[1]) == 1
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_native_error_completion_is_not_presented_as_a_success(tmp_path):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        controller = await engine.open_new(project, model="demo-model")
        try:
            assert controller.send_prompt("[error] fail this turn")
            await controller.execution.wait()
            assert controller.state is SessionState.READY
            assert controller.transcript.turns[-1].status is TurnStatus.FAILED
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_an_unconfirmed_stop_cannot_make_the_connection_ready_again(tmp_path, monkeypatch):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        controller = await engine.open_new(project, model="demo-model")
        try:
            assert controller.send_prompt("[hold] wait")
            turn = controller.transcript.active_turn
            await until(lambda: controller.history_ready)
            assert (
                turn is not None
                and controller.execution is not None
                and not controller.execution.done()
            )
            notify = controller.rpc_client.notify

            async def fail_stop(method, params, **kwargs):
                from core.provider.acp.errors import DevinProcessError

                if method == "session/cancel":
                    raise DevinProcessError("local peer disconnected before stop")
                return await notify(method, params, **kwargs)

            monkeypatch.setattr(controller.rpc_client, "notify", fail_stop)
            await controller.interrupt()
            assert controller.state is SessionState.DEAD
            assert not controller.send_prompt("must wait for reconnect")
            assert any(
                block.kind == "error" and block.recoverable
                for block in controller.transcript.turns[-1].blocks
            )
        finally:
            await engine.close_all()

    asyncio.run(scenario())


def test_an_unknown_send_result_requires_reconnect_instead_of_reusing_the_cli(
    tmp_path, monkeypatch
):
    async def scenario():
        engine, _, project = engine_for(tmp_path)
        controller = await engine.open_new(project, model="demo-model")
        try:
            assert controller.send_prompt("[disconnect] uncertain")
            await controller.execution.wait()
            assert controller.state is SessionState.DEAD
            assert not controller.send_prompt("must wait for reconnect")
        finally:
            await engine.close_all()

    asyncio.run(scenario())
