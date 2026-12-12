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

import hashlib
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
