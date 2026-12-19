# --------------------------------------------------------------------------
# Info      :   Offline Antigravity ACP peer with native-shaped configuration and lifecycle events.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Tests supply FAKE_AGY_HOME inside their managed work directory.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import urllib.request
import uuid


CAPABILITIES = {
    "loadSession": True,
    "load_session": True,
    "promptCapabilities": {"image": True, "audio": True, "embeddedContext": True},
    "sessionCapabilities": {
        "resume": {},
        "close": {},
        "load": {},
        "list": {},
        "additionalDirectories": {},
        "fork": {},
    },
    "mcpCapabilities": {"http": True},
    "auth": {"logout": {}},
    "_meta": {"antigravity": {"tier": True, "systemPrompt": {"append": True}, "autoReview": True}},
}
MODELS = (
    ("test-gemini", "Synthetic Gemini", ("low", "high")),
    ("test-other", "Synthetic Other", ("medium", "max")),
)
MODES = ("default", "accept-edits", "auto", "plan")


class RpcError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


class Fake:
    def __init__(self, home):
        self.home = home
        self.folder = home / "sessions"
        self.folder.mkdir(exist_ok=True)
        self.state = {"sessions": {}}
        self.bridges = {}
        self.waiting = {}
        self.running = {}
        self.followups = {}
        self.first_ids = {}
        self.finished = {}
        self.early = set()
        self.cancelled = set()
        self.tasks = set()
        self.server_ids = 0

    def send(self, message):
        print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

    def save(self):
        for ident, row in self.state["sessions"].items():
            (self.folder / (ident + ".json")).write_text(json.dumps(row), encoding="utf-8")

    async def http_mcp(self, server, message=None):
        def send():
            headers = {item["name"]: item["value"] for item in server["headers"]}
            if server.get("http_session"):
                headers["Mcp-Session-Id"] = server["http_session"]
            if server.get("http_version"):
                headers["MCP-Protocol-Version"] = server["http_version"]
            headers["Content-Type"] = "application/json"
            request = urllib.request.Request(
                server["url"],
                data=json.dumps(message).encode() if message is not None else None,
                headers=headers,
                method="POST" if message is not None else "DELETE",
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request) as response:
                if response.headers.get("Mcp-Session-Id"):
                    server["http_session"] = response.headers["Mcp-Session-Id"]
                if message is None or "id" not in message:
                    return None
                if "text/event-stream" in response.headers.get("Content-Type", ""):
                    for line in response:
                        if line.startswith(b"data:"):
                            answer = json.loads(line[5:])
                            if answer.get("id") == message["id"]:
                                break
                else:
                    answer = json.load(response)
                if message["method"] == "initialize":
                    server["http_version"] = answer["result"]["protocolVersion"]
                return answer

        return await asyncio.to_thread(send)

    async def mcp(self, session, name, method, params):
        child = self.bridges[session, name]
        ident = uuid.uuid4().hex
        if isinstance(child, dict):
            return await self.http_mcp(
                child, {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
            )
        child.stdin.write(
            (
                json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
                + "\n"
            ).encode()
        )
        await child.stdin.drain()
        return json.loads(await child.stdout.readline())

    async def bridge(self, session, servers):
        for server in servers:
            if server.get("type") == "http":
                self.bridges[session, server["name"]] = server
                await self.mcp(
                    session, server["name"], "initialize", {"protocolVersion": "2025-11-25"}
                )
                await self.http_mcp(
                    server, {"jsonrpc": "2.0", "method": "notifications/initialized"}
                )
                await self.mcp(session, server["name"], "tools/list", {})
                continue
            child = await asyncio.create_subprocess_exec(
                server["command"],
                *server["args"],
                env={**os.environ, **{item["name"]: item["value"] for item in server["env"]}},
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
            self.bridges[session, server["name"]] = child
            await self.mcp(session, server["name"], "initialize", {"protocolVersion": "2025-11-25"})
            await self.mcp(session, server["name"], "tools/list", {})

    async def plan(self, session):
        for name, arguments in (
            (
                "declare_topic",
                {
                    "kind": "simple",
                    "intent": "execute",
                    "topic": "Synthetic native write",
                    "discussion": False,
                },
            ),
            (
                "plan_init",
                {
                    "goal": "Synthetic native write",
                    "constraints": {
                        "tasks": [
                            {
                                "id": "native",
                                "goal": "Synthetic native write",
                                "paths": ["native.txt"],
                                "inputs": [],
                                "outputs": [
                                    {"artifact": "native.txt", "contract": "Synthetic content"}
                                ],
                                "risk": 0,
                                "checks": [],
                                "acceptance": "Check synthetic content",
                            }
                        ],
                        "complexity_detail": {
                            "files": [{"path": "native.txt"}],
                            "relations": [],
                            "acceptance": [
                                {"object": "native file", "condition": "Content written"}
                            ],
                        },
                    },
                },
            ),
        ):
            result = await self.mcp(
                session, "wittycode-fusion", "tools/call", {"name": name, "arguments": arguments}
            )
            assert not result.get("error") and not result["result"].get("isError"), result

    async def close_bridges(self, session=None):
        for key in tuple(self.bridges):
            if session is None or key[0] == session:
                child = self.bridges.pop(key)
                if isinstance(child, dict):
                    if child.get("http_session"):
                        await self.http_mcp(child)
                else:
                    child.stdin.close()
                    await child.wait()

    def update(self, session, update):
        self.send({"method": "session/update", "params": {"sessionId": session, "update": update}})

    def options(self, row):
        efforts = next(efforts for model, _, efforts in MODELS if model == row["model"])
        return [
            {
                "id": "model",
                "category": "model",
                "name": "Model",
                "type": "select",
                "currentValue": row["model"],
                "options": [{"value": model, "name": name} for model, name, _ in MODELS],
            },
            {
                "id": "thought_level",
                "category": "thought_level",
                "name": "Thinking Level",
                "type": "select",
                "currentValue": row["thought"],
                "options": [{"value": value, "name": value} for value in efforts],
            },
            {
                "id": "mode",
                "category": "mode",
                "name": "Mode",
                "type": "select",
                "currentValue": row["mode"],
                "options": [{"value": value, "name": value} for value in MODES],
            },
        ]

    def session(self, ident):
        if ident not in self.state["sessions"]:
            path = self.folder / (ident + ".json")
            if not path.exists():
                raise RpcError(-32602, "Unknown session")
            self.state["sessions"][ident] = json.loads(path.read_text("utf-8"))
        return self.state["sessions"][ident]

    async def permission(self, session):
        self.server_ids += 1
        ident = f"agy-permission-{self.server_ids}"
        future = asyncio.get_running_loop().create_future()
        self.waiting[ident] = future
        self.send(
            {
                "id": ident,
                "method": "session/request_permission",
                "params": {
                    "sessionId": session,
                    "toolCall": {
                        "toolCallId": "native-write",
                        "kind": "edit",
                        "title": "Write synthetic artifact",
                        "rawInput": {"file_path": "native.txt"},
                    },
                    "options": [
                        {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
                    ],
                },
            }
        )
        try:
            return await future
        finally:
            self.waiting.pop(ident, None)

    def conclude(self, session, result):
        self.finished[session].set_result(result)
        return result

    async def request(self, method, params, request_id=None):
        if method == "initialize":
            return {
                "protocolVersion": 1,
                "agentCapabilities": {
                    **CAPABILITIES,
                    "mcpCapabilities": {"http": os.environ.get("FAKE_AGY_HTTP_MCP") != "0"},
                },
                "agentInfo": {"name": "Antigravity ACP Server", "version": "1.5.28"},
                "authMethods": [{"id": "oauth-personal", "name": "Log in with Google"}],
            }
        if method == "session/new":
            if os.environ.get("FAKE_AGY_SIGNED_OUT") == "1":
                raise RpcError(-32000, "Authentication required")
            ident = "agy-" + uuid.uuid4().hex
            row = {
                "cwd": params["cwd"],
                "model": MODELS[0][0],
                "thought": "high",
                "mode": "default",
                "turns": [],
            }
            self.state["sessions"][ident] = row
            self.save()
            await self.bridge(ident, params.get("mcpServers", []))
            return {"sessionId": ident, "configOptions": self.options(row)}
        if method == "session/list":
            return {
                "sessions": [
                    {
                        "sessionId": ident,
                        "cwd": row["cwd"],
                        "title": row["turns"][0][0] if row["turns"] else "",
                        "updatedAt": "2026-12-12T00:00:00Z",
                    }
                    for path in self.folder.glob("*.json")
                    for ident, row in [(path.stem, json.loads(path.read_text("utf-8")))]
                    if row["cwd"] == params["cwd"]
                ]
            }
        session = params.get("sessionId")
        row = self.session(session)
        if method in ("session/load", "session/resume"):
            await self.close_bridges(session)
            await self.bridge(session, params.get("mcpServers", []))
            if method == "session/load":
                for *users, answer in row["turns"]:
                    for user in users:
                        self.update(
                            session,
                            {
                                "sessionUpdate": "user_message_chunk",
                                "content": {"type": "text", "text": user},
                            },
                        )
                    self.update(
                        session,
                        {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": answer},
                        },
                    )
            return {"configOptions": self.options(row)}
        if method == "session/close":
            await self.close_bridges(session)
            event = self.running.get(session)
            if event is not None:
                event.set()
            return {}
        if method == "session/set_mode":
            row["mode"] = params["modeId"]
            self.save()
            self.update(
                session, {"sessionUpdate": "current_mode_update", "currentModeId": row["mode"]}
            )
            return {}
        if method == "session/set_config_option":
            key, value = params["configId"], params["value"]
            if key == "model":
                row["model"] = value
                row["thought"] = next(efforts[-1] for model, _, efforts in MODELS if model == value)
            elif key == "thought_level":
                row["thought"] = value
            elif key == "mode":
                row["mode"] = value
            self.save()
            return {"configOptions": self.options(row)}
        if method == "session/cancel":
            self.cancelled.add(session)
            event = self.running.get(session)
            if event is not None:
                event.set()
            return {}
        if method == "session/prompt":
            text = "\n".join(
                block.get("text", "") for block in params["prompt"] if block.get("type") == "text"
            )
            title = text.startswith("Write a concise conversation title")
            if "[auth]" in text and not title:
                raise RpcError(-32000, "Authentication required")
            if session in self.running:
                if "[refuse]" in text:
                    raise RpcError(-32602, "Rejected before dispatch")
                self.followups[session].append(text)
                self.running[session].set()
                # Real agy: the prompt a steer joins is answered at once; the steer's own answer ends the turn.
                first = self.first_ids[session]
                if first not in self.early:
                    self.early.add(first)
                    (self.home / "early").touch()
                    self.send({"id": first, "result": {"stopReason": "end_turn"}})
                return await self.finished[session]
            event = self.running[session] = asyncio.Event()
            followups = self.followups[session] = []
            self.first_ids[session] = request_id
            self.finished[session] = asyncio.get_running_loop().create_future()
            try:
                answer = "合成原生验收" if title else "echo: " + text
                if "[hold]" in text and not title:
                    self.update(
                        session,
                        {
                            "sessionUpdate": "agent_thought_chunk",
                            "content": {"type": "text", "text": "Waiting"},
                        },
                    )
                    await event.wait()
                    if not followups:
                        return self.conclude(session, {"stopReason": "cancelled"})
                    answer = "got: " + followups[-1]
                if "[linger]" in text and not title:
                    while not (self.home / "release").exists():
                        if session in self.cancelled:
                            return self.conclude(session, {"stopReason": "cancelled"})
                        await asyncio.sleep(0.01)
                if "[mcp-read]" in text and not title:
                    result = await self.mcp(
                        session,
                        "wittycode-fusion",
                        "tools/call",
                        {
                            "name": "read_file",
                            "arguments": {"file_path": "evidence.txt"},
                        },
                    )
                    answer = json.dumps(result)
                if "[http]" in text and not title:
                    result = await self.mcp(
                        session, "remote", "tools/call", {"name": "echo", "arguments": {}}
                    )
                    answer = json.dumps(result)
                if "[memory]" in text and not title:
                    direct = (session, "wittycode-memory") in self.bridges
                    result = await self.mcp(
                        session,
                        "wittycode-memory" if direct else "wittycode-fusion",
                        "tools/call",
                        {
                            "name": "memory_search"
                            if direct
                            else "mcp__wittycode-memory__memory_search",
                            "arguments": {"query": "AG_MEMORY_EVIDENCE"},
                        },
                    )
                    answer = json.dumps(result)
                if "[approve]" in text and not title:
                    if (session, "wittycode-fusion") in self.bridges:
                        await self.plan(session)
                    result = await self.permission(session)
                    allowed = result.get("outcome", {}).get("optionId") == "allow"
                    if allowed:
                        Path(row["cwd"], "native.txt").write_text(
                            "NATIVE_AGY_ARTIFACT", encoding="utf-8"
                        )
                    answer = "allowed" if allowed else "denied"
                self.update(
                    session,
                    {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": answer},
                    },
                )
                self.update(
                    session,
                    {
                        "sessionUpdate": "usage_update",
                        "used": (len(row["turns"]) + 1) * 1234,
                        "size": 98765,
                    },
                )
                row["turns"].append([text, *followups, answer])
                self.save()
                return self.conclude(session, {"stopReason": "end_turn"})
            finally:
                self.running.pop(session, None)
                self.followups.pop(session, None)
                self.first_ids.pop(session, None)
                self.cancelled.discard(session)
                pending = self.finished.pop(session)
                if not pending.done():
                    pending.cancel()
        raise RpcError(-32601, "Method not found")

    async def serve(self, message):
        ident = message.get("id")
        try:
            result = await self.request(message["method"], message.get("params") or {}, ident)
            reply = {"result": result}
        except RpcError as error:
            reply = {"error": {"code": error.code, "message": error.message}}
        if ident is not None and ident not in self.early:
            self.send({"id": ident, **reply})
        self.early.discard(ident)

    async def run(self):
        with (self.home / "received.jsonl").open("a", encoding="utf-8") as received:
            while line := await asyncio.to_thread(sys.stdin.readline):
                message = json.loads(line)
                received.write(json.dumps(message) + "\n")
                received.flush()
                if "method" not in message:
                    future = self.waiting.get(message.get("id"))
                    if future is not None and not future.done():
                        future.set_result(message.get("result") or {})
                    continue
                task = asyncio.create_task(self.serve(message))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.close_bridges()


def main():
    home = Path(os.environ["FAKE_AGY_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] in (["--version"], ["acp", "--help"]):
        with (home / "checks.jsonl").open("a", encoding="utf-8") as checks:
            checks.write(json.dumps(sys.argv[1:]) + "\n")
        if sys.argv[1] == "--version":
            print("1.5.28")
            return
        if os.environ.get("FAKE_AGY_HELP_ERROR"):
            raise SystemExit(1)
        print("Usage: agy acp [flags]")
        return
    if os.environ.get("FAKE_AGY_START_ERROR"):
        raise SystemExit(1)
    (home / "startup.json").write_text(
        json.dumps({"cwd": str(Path.cwd()), "argv": sys.argv[1:]}), encoding="utf-8"
    )
    asyncio.run(Fake(home).run())
    (home / "closed").touch()


if __name__ == "__main__":
    main()
