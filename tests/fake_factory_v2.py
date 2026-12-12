# --------------------------------------------------------------------------
# Info      :   Offline Factory v2 peer: SDK admission is independent of turn completion.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   The caller owns FAKE_FACTORY_HOME; this peer never opens a native account.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(os.environ["FAKE_FACTORY_HOME"])
ROOT.mkdir(parents=True, exist_ok=True)
(ROOT / "receipts").mkdir(exist_ok=True)
PEER = uuid.uuid4().hex
sessions, queued, bridges, questions = {}, {}, {}, {}
CAPABILITIES = {
    "session": {
        "mcp": {"stdio": {}, "http": {}},
        "prompt": {
            "image": {},
            "embeddedContext": {},
            "_meta": {"factory": {"delivery": {"steer": {}, "queue": {}}}},
        },
        "delete": {},
        "fork": {},
    },
    "auth": {"status": {}},
    "_meta": {"factory": {"modelsList": True}},
}


def write(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def update(sid, session_update, **values):
    if session_update not in ("state_update", "config_option_update", "replay_complete", "notice"):
        sessions[sid].setdefault("events", []).append({"sessionUpdate": session_update, **values})
    write(
        method="session/update",
        params={"sessionId": sid, "update": {"sessionUpdate": session_update, **values}},
    )


def options(row):
    return [
        {
            "configId": key,
            "name": key,
            "type": "select",
            "currentValue": row["settings"][key],
            "options": [{"value": value, "name": value} for value in values],
        }
        for key, values in (
            ("model", ["demo-model"]),
            ("reasoning_effort", ["low", "medium", "high"]),
            ("autonomy_level", ["normal", "spec", "auto-low", "auto-medium", "auto-high"]),
        )
    ]


def save(sid):
    (ROOT / (sid + ".json")).write_text(json.dumps(sessions[sid]), encoding="utf-8")


def admit(request, params):
    sid = params["sessionId"]
    mid = "message-" + uuid.uuid4().hex
    sessions[sid]["messages"].append({"id": mid, "role": "user", "content": params["prompt"]})
    update(sid, "user_message", messageId=mid, content=params["prompt"])
    save(sid)
    write(id=request, result={"messageId": mid})


def thought(sid, mid):
    update(
        sid, "agent_thought_chunk", messageId=mid, content={"type": "text", "text": "draft thought"}
    )
    update(
        sid,
        "agent_thought",
        messageId=mid,
        content=[{"type": "text", "text": "Factory v2 reasoning"}],
    )


def finish(sid, reason="end_turn", *, answer="Factory v2 answer"):
    if reason == "end_turn":
        mid = sessions[sid].pop("provisionalId", None)
        if mid is None:
            mid = "answer-" + uuid.uuid4().hex
            thought(sid, mid)
        update(
            sid, "agent_message_chunk", messageId=mid, content={"type": "text", "text": "obsolete"}
        )
        update(sid, "agent_message", messageId=mid, content=[])
        update(
            sid,
            "agent_message",
            messageId=mid,
            content=[{"type": "text", "text": answer}],
        )
        sessions[sid]["messages"].append(
            {
                "id": mid,
                "role": "assistant",
                "content": [{"type": "text", "text": answer}],
            }
        )
        update(sid, "usage_update", used=1234, size=98765)
    save(sid)
    update(sid, "state_update", state="idle", stopReason=reason)


def close_bridges(sid):
    for key in tuple(bridges):
        if key[0] == sid:
            child = bridges.pop(key)
            child.stdin.close()
            child.wait()


def open_bridges(sid, servers):
    for server in servers:
        assert server["type"] == "stdio"
        child = subprocess.Popen(
            [server["command"], *server["args"]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={**os.environ, **{entry["name"]: entry["value"] for entry in server["env"]}},
        )
        bridges[sid, server["name"]] = child
        for method, params in (
            ("initialize", {"protocolVersion": "2025-11-25"}),
            ("tools/list", {}),
        ):
            ident = uuid.uuid4().hex
            child.stdin.write(
                (
                    json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
                    + "\n"
                ).encode()
            )
            child.stdin.flush()
            answer = json.loads(child.stdout.readline())
            assert answer["id"] == ident and "result" in answer, answer


sys.stdin.reconfigure(encoding="utf-8")
try:
    for sequence, line in enumerate(sys.stdin):
        message = json.loads(line)
        method, params, request = (
            message.get("method"),
            message.get("params", {}),
            message.get("id"),
        )
        path = ROOT / "receipts" / f"{PEER}-{sequence:08}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(message), encoding="utf-8")
        temporary.replace(path)
        if method is None:
            sid = questions.pop(request)
            outcome = message["result"]["outcome"]
            update(
                sid,
                "terminal_update",
                terminalId="native-terminal",
                output={"data": "c3ludGhldGljIHN0ZG91dA=="},
                exitStatus={"exitCode": 0},
            )
            update(sid, "tool_call_update", toolCallId="native-command", status="completed")
            finish(sid, "end_turn" if outcome.get("outcome") == "selected" else "cancelled")
            continue
        result = {}
        if method == "initialize":
            assert params["protocolVersion"] == 2 and params["info"]["name"]
            result = {
                "protocolVersion": 2,
                "info": {"name": "Synthetic Factory", "version": "1.31.0"},
                "capabilities": CAPABILITIES,
            }
        elif method == "auth/status":
            result = {"state": "authenticated"}
        elif method == "_factory/models/list":
            result = {
                "models": [
                    {
                        "id": "demo-model",
                        "displayName": "Factory V2 Demo",
                        "contextWindow": 64000,
                        "supportedReasoningEfforts": ["low", "medium", "high"],
                        "defaultReasoningEffort": "medium",
                    }
                ]
            }
        elif method == "session/new":
            sid = "factory-v2-" + uuid.uuid4().hex
            sessions[sid] = {
                "cwd": params["cwd"],
                "messages": [],
                "settings": {
                    "model": "demo-model",
                    "reasoning_effort": "medium",
                    "autonomy_level": "normal",
                },
            }
            save(sid)
            open_bridges(sid, params["mcpServers"])
            result = {"sessionId": sid, "configOptions": options(sessions[sid])}
        elif method == "session/resume":
            assert params["replayFrom"] == {"type": "start"}
            sid = params["sessionId"]
            sessions[sid] = json.loads((ROOT / (sid + ".json")).read_text("utf-8"))
            open_bridges(sid, params["mcpServers"])
            for event in sessions[sid].get("events", []):
                write(method="session/update", params={"sessionId": sid, "update": event})
            update(sid, "replay_complete")
            result = {"configOptions": options(sessions[sid])}
        elif method == "session/set_config_option":
            assert params["type"] == "id"
            sid = params["sessionId"]
            sessions[sid]["settings"][params["configId"]] = params["value"]
            save(sid)
            result = {"configOptions": options(sessions[sid])}
            update(sid, "config_option_update", **result)
        elif method == "session/prompt":
            sid = params["sessionId"]
            text = "\n".join(
                part.get("text", "") for part in params["prompt"] if part["type"] == "text"
            )
            text = text.rsplit("\n\nCurrent request:\n", 1)[-1]
            if text.startswith("Write a concise conversation title "):
                update(sid, "state_update", state="running")
                admit(request, params)
                finish(sid, answer="SDK撤回验收")
                continue
            if "[queued]" in text:
                queued[request] = params
                continue
            update(sid, "state_update", state="running")
            admit(request, params)
            if "[notice]" in text:
                update(
                    sid,
                    "notice",
                    severity="info",
                    title="Synthetic native notice",
                    description="The native turn is still running.",
                )
            if "[admit]" in text:
                for ident, pending in tuple(queued.items()):
                    if pending["sessionId"] == sid:
                        del queued[ident]
                        admit(ident, pending)
                continue
            if "[hold]" in text:
                continue
            if "[partial-output]" in text:
                mid = sessions[sid]["provisionalId"] = "answer-" + uuid.uuid4().hex
                thought(sid, mid)
                update(
                    sid,
                    "agent_message",
                    messageId=mid,
                    content=[{"type": "text", "text": "obsolete"}],
                )
                save(sid)
                continue
            if "[permission]" in text:
                ident = "permission-" + uuid.uuid4().hex
                questions[ident] = sid
                update(
                    sid,
                    "tool_call_update",
                    toolCallId="native-command",
                    name="Execute",
                    kind="execute",
                    status="pending",
                    rawInput={"command": "echo synthetic", "cwd": sessions[sid]["cwd"]},
                    content=[{"type": "terminal", "terminalId": "native-terminal"}],
                )
                write(
                    id=ident,
                    method="session/request_permission",
                    params={
                        "sessionId": sid,
                        "title": "Synthetic command",
                        "subject": {
                            "type": "command",
                            "toolCallId": "native-command",
                            "command": "echo synthetic",
                            "cwd": sessions[sid]["cwd"],
                        },
                        "options": [
                            {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                            {"optionId": "cancel", "name": "Cancel", "kind": "reject_once"},
                        ],
                    },
                )
                continue
            for ident, pending in tuple(queued.items()):
                if pending["sessionId"] == sid:
                    del queued[ident]
                    admit(ident, pending)
            if "[fail]" in text:
                update(
                    sid,
                    "state_update",
                    state="idle",
                    stopReason="error",
                    error={"code": -32603, "message": "Internal error: synthetic native failure"},
                )
                continue
            if "[tool-output]" in text:
                update(
                    sid,
                    "tool_call_update",
                    toolCallId="native-output",
                    name="SyntheticTool",
                    kind="other",
                    status="in_progress",
                    rawInput={"query": "synthetic"},
                    rawOutput={"text": "obsolete tool output"},
                )
                update(sid, "tool_call_update", toolCallId="native-output", rawOutput=None)
                update(
                    sid,
                    "tool_call_update",
                    toolCallId="native-output",
                    status="cancelled" if "[cancel-output]" in text else "completed",
                    rawOutput=None if "[clear-output]" in text else {"text": "native tool result"},
                )
            finish(sid)
            continue
        elif method == "$/cancel_request":
            ident = params["requestId"]
            if ident in queued:
                pending = queued.pop(ident)
                if "[cancel-race]" in str(pending["prompt"]):
                    admit(ident, pending)
                else:
                    write(id=ident, error={"code": -32800, "message": "Request cancelled"})
            continue
        elif method == "session/cancel":
            sid = params["sessionId"]
            for ident, pending in tuple(queued.items()):
                if pending["sessionId"] == sid:
                    del queued[ident]
                    write(id=ident, error={"code": -32800, "message": "Request cancelled"})
            finish(sid, "cancelled")
            continue
        elif method in ("session/close", "session/delete"):
            close_bridges(params["sessionId"])
            if method == "session/delete":
                sessions.pop(params["sessionId"], None)
                (ROOT / (params["sessionId"] + ".json")).unlink(missing_ok=True)
        elif method == "session/list":
            result = {"sessions": []}
        else:
            raise AssertionError((method, params))
        if request is not None:
            write(id=request, result=result)
finally:
    for sid, _ in tuple(bridges):
        close_bridges(sid)
