# --------------------------------------------------------------------------
# Info      :   Direct MCP configuration and a real loopback Streamable HTTP peer, behind the…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-15
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Direct MCP configuration and a real loopback Streamable HTTP peer, behind the bundled stdio adapter."""

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

import pytest

from desktop.ui.service.errors import error_payload

from core.extension.local_sources import ConnectionError
from core.extension.connections import ConnectionStore
from core.extension.mcp import McpClient
from core.extension.http_mcp import HttpMcp, validate_http_config
from core.extension.plugin_http import PluginError, PluginHttp, checked_json
from core.http_response import HttpResponse
from tests.test_connections import mcp_script


def test_direct_codex_toml_and_json_addition_survives_restart_without_external_config(tmp_path):
    project, profile = tmp_path / "project", tmp_path / "profile"
    project.mkdir()
    store = ConnectionStore(profile / "connections.json", home=tmp_path / "home")
    text = '[mcp_servers.local]\ncommand = "python"\nargs = ["-m", "demo_tools"]\nenv_vars = ["DEMO_SERVICE_VALUE"]\n'
    with pytest.raises(ConnectionError) as caught:
        store.add_mcp("", text, str(project))
    assert "确认" in error_payload(caught.value)["ErrorMsg"]
    assert not store.file.exists()
    added = store.add_mcp("", text, str(project), confirmed=True)
    restarted = ConnectionStore(store.file, home=store.home)
    assert restarted.active("mcp", project)[0]["id"] == added["id"]
    assert restarted.active("mcp", "") == []
    source = restarted.active("mcp", project)[0]["source"]
    assert source.startswith(str(profile))
    with pytest.raises(ConnectionError) as caught:
        restarted.add_mcp("", text, str(project), confirmed=True)
    assert "同名" in error_payload(caught.value)["ErrorMsg"]
    restarted.add_mcp(
        "global-tools",
        json.dumps({"command": "python", "args": ["-m", "demo_global"]}),
        confirmed=True,
    )
    assert [e["name"] for e in restarted.active("mcp", "")] == ["global-tools"]
    assert not (tmp_path / "home/.codex/config.toml").exists()


@pytest.mark.parametrize(
    "config",
    [
        {"url": "http://example.com/mcp"},
        {"url": "https://user:password@example.com/mcp"},
        {"url": "https://example.com/mcp?access_token=demo"},
        {"url": "https://example.com/mcp", "command": "python"},
        {"url": "https://example.com/mcp", "http_headers": {"Authorization": "demo"}},
        {"url": "https://example.com/mcp", "http_headers": {"X-Service-Token": "demo"}},
        {"url": "https://example.com/mcp", "env_http_headers": {"Host": "DEMO_HOST"}},
        {"url": "https://example.com/mcp", "env_http_headers": {"X-Value": "${BAD}"}},
        {"url": "https://example.com/mcp", "tool_timeout_sec": 20},
        {"command": "python", "enabled": False},
    ],
)
def test_unsupported_or_unsafe_settings_are_not_silently_enabled(tmp_path, config):
    store = ConnectionStore(tmp_path / "connections.json", home=tmp_path / "home")
    with pytest.raises(ConnectionError):
        store.create_mcp("demo", config, confirmed=True)
    assert not store.file.exists()


def test_complete_addition_really_starts_a_local_stdio_peer(tmp_path):
    store = ConnectionStore(tmp_path / "profile/connections.json", home=tmp_path / "home")
    import sys

    peer = mcp_script(tmp_path)
    result = store.create_mcp(
        "local", {"command": sys.executable, "args": [str(peer)]}, confirmed=True
    )
    assert asyncio.run(store.test(result["id"], "")) == ["echo"]


@pytest.mark.parametrize("route", ["stdio", "native-http", "native-stdio"])
def test_real_http_mcp_handshake_session_headers_tool_call_and_close(tmp_path, monkeypatch, route):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((message, dict(self.headers)))
            if "id" not in message:
                self.send_response(202)
                self.end_headers()
                return
            method = message["method"]
            result = (
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "demo-http", "version": "1"},
                }
                if method == "initialize"
                else {
                    "tools": [
                        {
                            "name": "echo",
                            "description": "A local echo",
                            "inputSchema": {"type": "object"},
                            "annotations": {"readOnlyHint": True},
                        }
                    ]
                }
                if method == "tools/list"
                else {"content": [{"type": "text", "text": "local HTTP answer"}]}
            )
            answer = {"jsonrpc": "2.0", "id": message["id"], "result": result}
            body = ("event: message\ndata: " + json.dumps(answer) + "\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Mcp-Session-Id", "demo-http-session")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_DELETE(self):
            requests.append(({"method": "delete"}, dict(self.headers)))
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.delenv("DEMO_HTTP_AUTH", raising=False)
    monkeypatch.setenv("DEMO_HTTP_SOURCE", "demo-" + "bearer")
    store = ConnectionStore(tmp_path / "profile/connections.json", home=tmp_path / "home")
    store.create_mcp(
        "remote",
        {
            "url": f"http://127.0.0.1:{server.server_port}/mcp",
            "bearer_token_env_var": "DEMO_HTTP_AUTH",
            "env": {"DEMO_HTTP_AUTH": "${DEMO_HTTP_SOURCE}"},
        },
        confirmed=True,
    )

    async def scenario():
        if route != "stdio":
            from tests.antigravity_support import make_engine, received

            harness = make_engine(
                tmp_path, FAKE_AGY_HTTP_MCP="1" if route == "native-http" else "0"
            )
            engine = harness.engine
            engine.connections = store
            try:
                controller = await engine.open_new(harness.project, model="test-gemini")
                assert controller.send_prompt("[http] call synthetic external MCP")
                await controller.execution.wait()
                turn = controller.transcript.turns[-1]
                assert turn.status.value == "done"
                assert "local HTTP answer" in str(turn.blocks)
                definitions = [
                    server
                    for call in received(harness)
                    if call.get("method") == "session/new"
                    for server in call["params"]["mcpServers"]
                ]
                (definition,) = definitions
                if route == "native-http":
                    assert definition["type"] == "http" and "command" not in definition
                    assert definition["url"].endswith("/mcp")
                else:
                    assert "command" in definition and "type" not in definition
                startup = json.loads((harness.home / "startup.json").read_text("utf-8"))
                assert "--process-per-session" in startup["argv"]
                session = controller.session_id
                await controller.close()
                restored = await engine.open_saved(harness.project, session)
                assert restored.send_prompt("[http] call again after native restore")
                await restored.execution.wait()
                turn = restored.transcript.turns[-1]
                assert turn.status.value == "done" and "local HTTP answer" in str(turn.blocks)
                load = next(
                    call for call in received(harness) if call.get("method") == "session/load"
                )
                assert load["params"]["mcpServers"] == [definition]
                await restored.close()
            finally:
                await engine.close_all()
            assert not any(client.running for client in harness.clients)
            return
        (command,) = store.mcp_commands("")
        assert not command.trusted_annotations
        client = McpClient(
            command.name, command.command, command.args, command.env, cwd=str(tmp_path)
        )
        try:
            await client.start()
            assert [t.name for t in client.tools] == ["echo"]
            answer = await client.call("echo", {})
            assert "local HTTP answer" in str(answer)
        finally:
            await client.close()

    try:
        asyncio.run(scenario())
        initialized = next(
            headers for message, headers in requests if message["method"] == "tools/list"
        )
        initialized = {name.lower(): value for name, value in initialized.items()}
        assert initialized["mcp-session-id"] == "demo-http-session"
        assert initialized["authorization"] == "Bearer demo-" + "bearer"
        assert initialized["mcp-protocol-version"] == "2025-06-18"
        assert any(message["method"] == "tools/call" for message, _ in requests)
        assert any(message["method"] == "delete" for message, _ in requests)
        assert "demo-" + "bearer" not in store.file.read_text("utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_http_sse_result_finishes_before_the_peer_closes_its_connection():
    release, finished = threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            progress = {
                "jsonrpc": "2.0",
                "method": "notifications/progress",
                "params": {"progress": 1},
            }
            answer = {"jsonrpc": "2.0", "id": message["id"], "result": {"tools": []}}
            self.wfile.write(
                (
                    "data: "
                    + json.dumps(progress)
                    + "\r\n\r\ndata: "
                    + json.dumps(answer)
                    + "\r\n\r\n"
                ).encode()
            )
            self.wfile.flush()
            release.wait(5)
            finished.set()

        def do_DELETE(self):
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def scenario():
        remote = HttpMcp({"url": f"http://127.0.0.1:{server.server_port}/mcp"})
        try:
            result = await asyncio.wait_for(
                remote.forward({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}), 2
            )
            assert result["result"] == {"tools": []}
            assert not finished.is_set(), "a complete RPC must not wait for the SSE socket's EOF"
        finally:
            release.set()
            await remote.close()

    try:
        asyncio.run(scenario())
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_concurrent_custom_mcp_additions_preserve_both_registry_transactions(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import time

    store = ConnectionStore(tmp_path / "profile/connections.json", home=tmp_path / "home")
    original = store._load

    def slow_load():
        result = original()
        time.sleep(0.03)  # amplify the formerly unprotected read/modify/write window
        return result

    monkeypatch.setattr(store, "_load", slow_load)
    with ThreadPoolExecutor(max_workers=4) as pool:
        result = list(
            pool.map(
                lambda name: store.create_mcp(name, {"command": "python"}, confirmed=True),
                ["demo-one", "demo-two", "demo-three", "demo-four"],
            )
        )
    assert len({item["id"] for item in result}) == 4
    restarted = ConnectionStore(store.file, home=store.home)
    assert {item["name"] for item in restarted.active("mcp", "")} == {
        "demo-one",
        "demo-two",
        "demo-three",
        "demo-four",
    }


def test_http_credentials_stay_in_environment_and_cannot_inject_headers(monkeypatch):
    config = {"url": "https://example.com/mcp", "bearer_token_env_var": "DEMO_HTTP_AUTH"}
    validate_http_config(config)
    with pytest.raises(PluginError) as caught:
        HttpMcp(config).headers()
    assert "未设置" in error_payload(caught.value)["ErrorMsg"]
    monkeypatch.setenv("DEMO_HTTP_AUTH", "demo\r\nX-Value: bad")
    with pytest.raises(PluginError) as caught:
        HttpMcp(config).headers()
    assert "不合法" in error_payload(caught.value)["ErrorMsg"]
    with pytest.raises(PluginError):
        asyncio.run(PluginHttp().request("GET", "http://example.com"))


def test_plugin_errors_distinguish_preflight_from_a_response_and_unknown_delivery(monkeypatch):
    import urllib.error
    import urllib.request
    from io import BytesIO

    with pytest.raises(PluginError) as invalid:
        asyncio.run(PluginHttp().request("GET", "http://example.invalid"))
    assert (invalid.value.reason, invalid.value.sent) == ("plugin.http.scheme", "no")

    class Opener:
        def open(self, request, timeout):
            raise urllib.error.URLError(TimeoutError("private error"))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: Opener())
    with pytest.raises(PluginError) as timed_out:
        asyncio.run(PluginHttp().request("POST", "https://example.invalid"))
    assert (timed_out.value.code, timed_out.value.sent) == (504, "unknown")

    class Response(BytesIO):
        headers = {}

        def read(self, n):
            raise TimeoutError("private error")

    monkeypatch.setattr(Opener, "open", lambda *args, **kwargs: Response())
    with pytest.raises(PluginError) as interrupted:
        asyncio.run(PluginHttp().request("POST", "https://example.invalid"))
    assert (interrupted.value.code, interrupted.value.sent) == (504, "yes")
    with pytest.raises(PluginError) as malformed:
        checked_json(HttpResponse(200, {}, b"private error"))
    assert (malformed.value.reason, malformed.value.sent) == ("plugin.http.json", "yes")
    for error in (timed_out, interrupted, malformed):
        assert "private error" not in str(error.value.to_payload())
