# --------------------------------------------------------------------------
# Info      :   Factory's native ACP identity, options and advertised extensions.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Shared ACP owns sessions, turns, permissions and replay.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import asyncio
import base64
from dataclasses import dataclass
import inspect

from core.provider.acp.items import AcpExtensions, wire_value
from core.provider.acp.errors import ACPProcessError, ACPRpcError
from core.provider.acp.options import PermissionModes
from core.provider.factory import policy as factory_policy
from core.provider.sources import SOURCE_BY_ID, Source


@dataclass(frozen=True, slots=True)
class FactorySessionProfile:
    source: Source = SOURCE_BY_ID["factory"]
    policy: PermissionModes = factory_policy
    model_option: str = "model"
    thought_option: str = "reasoning_effort"
    mode_option: str = "autonomy_level"
    spec_mode: str = "spec"
    side_level: str = "off"
    account_field: str = ""
    extensions: AcpExtensions = AcpExtensions(
        tool_name=("name",),
        client_message=("messageId",),
        pdf_resources=True,
        steer_capability=source.steer_capability,
        terminal_exit_code=("_meta", "terminal_exit", "exit_code"),
    )

    @property
    def name(self) -> str:
        return self.source.memory_author


class FactoryWire:
    """Normalize the runtime's negotiated v2 wire; v1 traffic remains unchanged."""

    def __init__(self):
        self.version = 1
        self.turns = {}
        self.states = {}
        self.calls = {}
        self.messages = {}
        self.terminals = {}
        self.terminal_calls = {}
        self.tools = set()

    @property
    def request_cancellation(self):
        return self.version == SOURCE_BY_ID["factory"].retract_version

    def turn_active(self, session_id):
        if self.version != 2:
            return True
        future = self.turns.get(session_id)
        return not future.done() if future is not None else self.states.get(session_id) != "idle"

    @staticmethod
    def options(result):
        if not isinstance(result, dict) or "configOptions" not in result:
            return result
        return {
            **result,
            "configOptions": [
                {**option, "id": option["configId"]} for option in result["configOptions"]
            ],
        }

    async def request(self, send, method, params, *, timeout, request_id, on_admitted):
        outgoing, body = method, params
        if method == "initialize":
            body = {
                **params,
                "protocolVersion": 2,
                "info": params.get("clientInfo", {"name": "wittycode", "version": "1"}),
                "capabilities": {
                    "elicitation": params.get("clientCapabilities", {}).get("elicitation", {})
                },
            }
        elif self.version == 2:
            body = dict(params or {})
            if method in ("session/new", "session/load"):
                body["mcpServers"] = [
                    {"type": "stdio", **server} for server in body.get("mcpServers", [])
                ]
            if method == "session/load":
                outgoing = "session/resume"
                body["replayFrom"] = {"type": "start"}
                sid = body["sessionId"]
                self.tools = {key for key in self.tools if key[0] != sid}
                for snapshots in (self.messages, self.terminals, self.terminal_calls):
                    for key in tuple(snapshots):
                        if key[0] == sid:
                            del snapshots[key]
            elif method == "session/set_mode":
                outgoing = "session/set_config_option"
                body = {
                    "sessionId": body["sessionId"],
                    "configId": "autonomy_level",
                    "type": "id",
                    "value": body["modeId"],
                }
            elif method == "session/set_config_option":
                body["type"] = "boolean" if isinstance(body.get("value"), bool) else "id"
        future = None
        if self.version == 2 and method == "session/prompt":
            sid = body["sessionId"]
            future = self.turns.get(sid)
            if future is None or future.done():
                future = self.turns[sid] = asyncio.get_running_loop().create_future()
            self.calls[future] = self.calls.get(future, 0) + 1
        try:
            result = await send(outgoing, body, timeout=timeout, request_id=request_id)
            if method == "initialize":
                self.version = result.get("protocolVersion", 1)
                if self.version == 2:
                    capabilities = result.get("capabilities", {})
                    session = capabilities.get("session", {})
                    prompt = session.get("prompt", {})
                    delivery = wire_value(prompt, ("_meta", "factory", "delivery"), {})
                    result = {
                        **result,
                        "agentInfo": result.get("info", {}),
                        "agentCapabilities": {
                            "loadSession": True,
                            "sessionCapabilities": {"resume": {}, "close": {}, "list": {}},
                            "promptCapabilities": {
                                key: prompt.get(key) is not None
                                for key in ("image", "audio", "embeddedContext")
                            },
                            "mcpCapabilities": {
                                key: session.get("mcp", {}).get(key) is not None
                                for key in ("http", "sse")
                            },
                            "_meta": {
                                "factory": {
                                    "promptWhileRunning": delivery.get("steer") is not None,
                                    "modelsList": wire_value(
                                        capabilities, ("_meta", "factory", "modelsList")
                                    )
                                    is True,
                                }
                            },
                        },
                    }
                return result
            if self.version != 2:
                return result
            if future is not None and isinstance(result, dict) and "messageId" in result:
                if on_admitted is not None:
                    received = on_admitted(result["messageId"])
                    if inspect.isawaitable(received):
                        await received
                result = await asyncio.shield(future)
                if isinstance(result, ACPProcessError):
                    raise ACPProcessError(
                        backend="factory",
                        exit_code=result.exit_code,
                        closed=result.closed,
                        sent="yes",
                    ) from result
                if isinstance(result, BaseException):
                    raise result
                if isinstance(result.get("error"), dict):
                    error = result["error"]
                    raise ACPRpcError(
                        error["code"],
                        error["message"],
                        error.get("data"),
                        backend="factory",
                        sent="yes",
                    )
            return self.options(result)
        finally:
            if future is not None:
                self.calls[future] -= 1
                if self.calls[future] == 0:
                    del self.calls[future]
                    if self.turns.get(sid) is future:
                        del self.turns[sid]

    def fail(self, error):
        for future in self.turns.values():
            if not future.done():
                future.set_result(error)

    def server_request(self, message):
        if self.version != 2 or message.get("method") != "session/request_permission":
            return message
        params = message.get("params", {})
        subject = params.get("subject", {})
        if subject.get("type") == "command":
            call = {
                "toolCallId": subject.get("toolCallId"),
                "name": "Execute",
                "kind": "execute",
                "title": params.get("title", ""),
                "rawInput": {"command": subject.get("command", ""), "cwd": subject.get("cwd", "")},
            }
        else:
            call = subject.get("toolCall", {})
        return {**message, "params": {**params, "toolCall": call}}

    def notifications(self, message):
        if self.version != 2 or message.get("method") != "session/update":
            return [message]
        params = message["params"]
        update = params["update"]
        sid, kind = params["sessionId"], update.get("sessionUpdate")
        if kind == "state_update":
            self.states[sid] = update.get("state")
        if kind == "state_update" and update.get("state") == "idle" and "stopReason" in update:
            future = self.turns.get(sid)
            if future is not None and not future.done():
                future.set_result(update)
        if kind in ("agent_message_chunk", "agent_thought_chunk", "agent_message", "agent_thought"):
            whole = kind.removesuffix("_chunk")
            key = sid, whole, update["messageId"]
            if kind.endswith("_chunk"):
                text = self.messages.get(key, "") + update.get("content", {}).get("text", "")
            else:
                text = "\n".join(
                    item["text"] for item in update.get("content", []) if item.get("type") == "text"
                )
            self.messages[key] = text
            update = {
                **update,
                "sessionUpdate": whole,
                "content": [{"type": "text", "text": text}]
                if kind.endswith("_chunk")
                else update.get("content", []),
                "streaming": kind.endswith("_chunk"),
            }
        elif kind == "config_option_update":
            update = self.options(update)
        elif kind == "user_message":
            return [
                {
                    **message,
                    "params": {
                        **params,
                        "update": {
                            **update,
                            "sessionUpdate": "user_message_chunk",
                            "content": content,
                        },
                    },
                }
                for content in update.get("content", [])
            ]
        elif kind == "plan_update":
            update = {
                **update,
                "sessionUpdate": "plan",
                "entries": update["plan"].get("entries", []),
            }
        elif kind == "plan_removed":
            update = {**update, "sessionUpdate": "plan", "entries": []}
        elif kind in ("terminal_update", "terminal_output_chunk"):
            key = sid, update["terminalId"]
            terminal = self.terminals.setdefault(key, {"text": ""})
            output = (
                update.get("output", {}).get("data")
                if kind == "terminal_update"
                else update.get("data")
            )
            if output is not None:
                text = base64.b64decode(output).decode("utf-8", "replace")
                terminal["text"] = text if kind == "terminal_update" else terminal["text"] + text
            if "exitStatus" in update:
                terminal["exit"] = update["exitStatus"]
            call = self.terminal_calls.get(key)
            if call is not None:
                update = self.terminal_update(call, terminal)
        elif kind in ("tool_call_update", "tool_call_content_chunk"):
            content = update.get("content", [])
            if isinstance(content, dict):
                content = [content]
                update = {**update, "sessionUpdate": "tool_call_update", "content": content}
            for item in content:
                if item.get("type") == "terminal":
                    key = sid, item["terminalId"]
                    self.terminal_calls[key] = update["toolCallId"]
                    terminal = self.terminals.get(key)
                    if terminal is not None:
                        update = {**update, **self.terminal_update(update["toolCallId"], terminal)}
        normalized = {**message, "params": {**params, "update": update}}
        if update.get("sessionUpdate") == "tool_call_update":
            key = sid, update["toolCallId"]
            if key not in self.tools:
                self.tools.add(key)
                return [
                    {
                        **normalized,
                        "params": {**params, "update": {**update, "sessionUpdate": "tool_call"}},
                    },
                    normalized,
                ]
        return [normalized]

    @staticmethod
    def terminal_update(call, terminal):
        return {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call,
            "content": [{"type": "content", "content": {"type": "text", "text": terminal["text"]}}],
            "_meta": {"terminal_exit": {"exit_code": terminal.get("exit", {}).get("exitCode")}},
        }
