# --------------------------------------------------------------------------
# Info      :   Private stdio MCP bridge and native-tool guard for a Fusion ACP process.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Private stdio MCP bridge and native-tool guard for a Fusion ACP process.

The address and ephemeral credential exist only in the child environment. This server never executes tools itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import sys
import urllib.request
import uuid
from typing import Any

ADDRESS = "WITTYCODE_FUSION_ADDRESS"
AUTH = "WITTYCODE_FUSION_AUTH"
SERVER = "wittycode-fusion"
PREFIX = "mcp__" + SERVER + "__"
MCP_LIST = "mcp_list_tools"
MCP_CALL = "mcp_call_tool"
MCP_WRAPPERS = (MCP_LIST, MCP_CALL)


def bridge_prompt(declarations: list[dict[str, Any]]) -> tuple[str, str]:
    index = []
    for declaration in declarations:
        schema = declaration["parameters"]
        required = schema.get("required", [])
        optional = [key for key in schema.get("properties", {}) if key not in required]
        index.append([declaration["name"], required, optional])
    shell_example = ""
    if any(name == "shell" for name, _, _ in index):
        wrapper = {
            "server_name": SERVER,
            "tool_name": "shell",
            "arguments": {"command": "git --version"},
        }
        shell_example = f"{MCP_CALL} example: {json.dumps(wrapper)}\n"
    rules = (
        f"Prefer the {SERVER} MCP tools for filesystem access, commands, questions, plans and delegation. "
        f"Use {MCP_CALL} with server_name={SERVER} and the tool_name from the index below. "
        "Put all tool-specific parameters inside the arguments object, not alongside server_name or tool_name.\n"
        f"{shell_example}If exposed directly, use {PREFIX}<tool_name>. You do not need to list the tools before calling them. "
        f"If you need details, {MCP_LIST} with server_name={SERVER} can show schemas. "
        "If that list is truncated, use the index below. Native output references belong to native tools; "
        "WittyCode's read_output accepts only WittyCode output references. "
        "Native tools remain available under Main's current permissions. WittyCode owns approval and Plan decisions; "
        "do not change ACP modes to obtain broader permissions."
    )
    tools = (
        "Private tool index (tool name, required arguments, optional arguments):\n"
        + json.dumps(index)
        + "\nTool schema revision: "
        + hashlib.sha256(json.dumps(declarations, sort_keys=True).encode("utf-8")).hexdigest()
    )
    return rules, tools


def private_mcp_name(name: Any, arguments: Any) -> str:
    """Resolve only an explicitly targeted private MCP discovery or invocation."""
    if not isinstance(name, str):
        return ""
    if name.startswith(PREFIX):
        return name
    if name.startswith(SERVER + "___"):
        return PREFIX + name.removeprefix(SERVER + "___")
    if not isinstance(arguments, dict) or arguments.get("server_name") != SERVER:
        return ""
    if name == MCP_LIST and arguments.keys() == {"server_name"}:
        return MCP_LIST
    if name == MCP_CALL and arguments.keys() == {"server_name", "tool_name", "arguments"}:
        tool = arguments["tool_name"]
        if isinstance(tool, str) and isinstance(arguments["arguments"], dict):
            return PREFIX + tool
    return ""


class HandoffBridge:
    """Collect one named MCP call without forwarding it to any executable tool."""

    def __init__(self, declaration):
        self.name = declaration["name"]
        self.manifest = {
            "name": self.name,
            "description": declaration["description"],
            "inputSchema": declaration["parameters"],
        }
        self.call = None
        self.invalid = False
        self.calls = {}

    def dispatch(self, method, params, *, active):
        if method == "tools/list":
            return {"tools": [self.manifest]}
        if active and method == "tools/call" and isinstance(params, dict):
            ident, args = params.get("bridgeCallId"), params.get("arguments")
            if (
                params.get("name") == self.name
                and isinstance(ident, str)
                and isinstance(args, dict)
            ):
                if self.call is None or self.call == (ident, args):
                    self.call = ident, args
                    return {"content": [{"type": "text", "text": "Handoff received."}]}
        self.invalid = True
        raise ValueError("Only the requested handoff can be submitted.")

    def target(self, runner, update):
        ident = update.get("toolCallId")
        if not isinstance(ident, str):
            return False
        merged = runner.merge_call(self.calls.get(ident, {}), update)
        self.calls[ident] = merged
        name = runner.describe_call(merged).wire_name
        return private_mcp_name(name, merged.get("rawInput")) == PREFIX + self.name


async def open_bridge(credential: str, dispatch, connections: set[asyncio.Task]) -> asyncio.Server:
    async def receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        connections.add(task)
        try:
            header = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)).decode("ascii")
            lines = header.split("\r\n")
            headers = {
                key.lower(): value.strip()
                for line in lines[1:]
                if ":" in line
                for key, value in [line.split(":", 1)]
            }
            if lines[0] != "POST / HTTP/1.1" or not hmac.compare_digest(
                headers.get("authorization", ""), "Bearer " + credential
            ):
                raise ValueError("Unauthorised bridge request.")
            length = int(headers.get("content-length", "0"))
            body = json.loads(await asyncio.wait_for(reader.readexactly(length), 10))
            result = await dispatch(body.get("method"), body.get("params", {}))
            reply = {"result": result}
        except asyncio.CancelledError:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            raise
        except Exception:
            reply = {"error": "The Fusion bridge refused the request."}
        finally:
            connections.discard(task)
        try:
            data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                + str(len(data)).encode()
                + b"\r\nConnection: close\r\n\r\n"
                + data
            )
            await writer.drain()
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    return await asyncio.start_server(receive, "127.0.0.1", 0, limit=16_384)


def request(method: str, params: Any = None) -> Any:
    address, credential = os.environ[ADDRESS], os.environ[AUTH]
    if not address.startswith("http://127.0.0.1:"):
        raise ValueError("The Fusion bridge must be local.")
    data = json.dumps({"method": method, "params": params or {}}, ensure_ascii=False).encode(
        "utf-8"
    )
    call = urllib.request.Request(
        address,
        data=data,
        headers={"Authorization": "Bearer " + credential, "Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(call, timeout=None) as response:
        result = json.load(response)
    if "error" in result:
        raise ValueError(result["error"])
    return result.get("result")


def main() -> int:
    generation = uuid.uuid4().hex
    for line in sys.stdin:
        identifier = None
        try:
            message = json.loads(line)
            identifier = message.get("id")
            if identifier is None:
                continue
            method, params = message.get("method"), message.get("params", {})
            if method == "initialize":
                request(
                    "tools/list"
                )  # Verify inherited bridge access before advertising a usable MCP server.
                result = {
                    "protocolVersion": params.get("protocolVersion", "2025-11-25"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER, "version": "1.0.0"},
                    "instructions": "Prefer WittyCode tools for Fusion work. Native tools remain available under Main's current permissions and Plan mode.",
                }
            elif method == "ping":
                result = {}
            elif method in ("tools/list", "tools/call"):
                if method == "tools/call":
                    params = {**params, "bridgeCallId": generation + ":" + str(identifier)}
                result = request(method, params)
            else:
                raise ValueError("Unsupported bridge method.")
            reply = {"jsonrpc": "2.0", "id": identifier, "result": result}
        except BaseException:
            reply = {
                "jsonrpc": "2.0",
                "id": identifier,
                "error": {"code": -32603, "message": "The Fusion bridge request failed."},
            }
        print(json.dumps(reply, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    # Factory launches the isolated interpreter (-I), which ignores PYTHONIOENCODING.
    # MCP JSONL is UTF-8 even when the Windows pipe code page isn't.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
