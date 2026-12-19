# --------------------------------------------------------------------------
# Info      :   A local, account-free Factory ACP v1 peer.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Exercise real stdio, multiplexed sessions and native replay without model calls.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(os.environ["FAKE_FACTORY_HOME"])
ROOT.mkdir(parents=True, exist_ok=True)
receipts = ROOT / "receipts"
receipts.mkdir(exist_ok=True)
peer_id = uuid.uuid4().hex
sessions = {}
pending = {}
questions = {}
WINDOW = int(os.environ.get("FAKE_FACTORY_WINDOW", "64000"))
MODELS = [
    {
        "id": "demo-model",
        "displayName": "Factory Demo",
        "contextWindow": 64000,
        "supportedReasoningEfforts": ["low", "medium", "high"],
        "defaultReasoningEffort": "medium",
    }
]


def write(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def update(sid, session_update, **data):
    if session_update == "usage_update":
        sessions[sid]["usage_update"] = data
    write(
        method="session/update",
        params={"sessionId": sid, "update": {"sessionUpdate": session_update, **data}},
    )


def options(session):
    values = session["settings"]
    return [
        {
            "id": key,
            "type": "select",
            "currentValue": values[key],
            "options": [{"value": value, "name": value} for value in offered],
        }
        for key, offered in (
            ("model", ["demo-model"]),
            ("reasoning_effort", ["low", "medium", "high"]),
            ("autonomy_level", ["normal", "spec", "auto-low", "auto-medium", "auto-high"]),
        )
    ]


def save(sid):
    (ROOT / (sid + ".json")).write_text(json.dumps(sessions[sid]), encoding="utf-8")


def finish(sid, *, reason="end_turn", text="Factory local answer."):
    session = sessions[sid]
    if reason == "end_turn":
        session["title"] = "Factory demo task"
        update(sid, "session_info_update", title=session["title"])
        update(sid, "agent_message_chunk", content={"type": "text", "text": text})
        session["messages"].append({"role": "assistant", "text": text})
        session["used"] += 130
        update(
            sid,
            "usage_update",
            used=session["used"],
            size=WINDOW,
            _meta={"factory": {"credits": 1.25, "contextUsageRatio": session["used"] / WINDOW}},
        )
    save(sid)
    for request in pending.pop(sid, []):
        write(id=request, result={"stopReason": reason})


def replay(sid):
    session = sessions[sid]
    for message in session["messages"]:
        if message["role"] == "user":
            for content in message["prompt"]:
                if content["type"] == "text":
                    update(sid, "user_message_chunk", content=content, messageId=message["id"])
        else:
            update(sid, "agent_message_chunk", content={"type": "text", "text": message["text"]})
    update(sid, "session_info_update", title=session.get("title", ""))
    if session["used"]:
        update(sid, "usage_update", used=session["used"], size=WINDOW)


sys.stdin.reconfigure(encoding="utf-8")
for sequence, line in enumerate(sys.stdin):
    message = json.loads(line)
    assert message.get("jsonrpc") == "2.0" and "factoryProtocolVersion" not in message
    method, params = message.get("method"), message.get("params", {})
    request = message.get("id")
    receipt = receipts / f"{peer_id}-{sequence:08}.json"
    draft = receipt.with_suffix(".tmp")
    draft.write_text(json.dumps({"method": method, "params": params}), encoding="utf-8")
    draft.replace(receipt)
    if method is None:
        sid, kind = questions.pop(request)
        result = message.get("result", {})
        if kind == "permission":
            outcome = result.get("outcome", {})
            if outcome.get("outcome") == "cancelled" or outcome.get("optionId") == "cancel":
                finish(sid, reason="cancelled")
            else:
                update(
                    sid,
                    "tool_call_update",
                    toolCallId="tool-demo",
                    status="completed",
                    content=[{"type": "content", "content": {"type": "text", "text": "done"}}],
                )
                finish(sid)
        else:
            assert result.get("action") in ("accept", "decline", "cancel")
            finish(sid)
        continue
    result = {}
    if method == "initialize":
        assert params["protocolVersion"] in (1, 2)
        result = {
            "protocolVersion": 1,
            "agentCapabilities": {
                "loadSession": True,
                "sessionCapabilities": {"list": {}, "close": {}},
                "_meta": {"factory": {"promptWhileRunning": True, "modelsList": True}},
            },
        }
    elif method == "auth/status":
        result = {
            "state": "unauthenticated"
            if os.environ.get("FAKE_FACTORY_SIGNED_OUT")
            else "authenticated"
        }
    elif method == "_factory/models/list":
        result = {"models": MODELS}
    elif method == "session/new":
        assert Path(params["cwd"]).is_absolute()
        for server in params["mcpServers"]:
            assert isinstance(server["env"], list)
        sid = "demo-" + uuid.uuid4().hex
        sessions[sid] = {
            "cwd": params["cwd"],
            "messages": [],
            "used": 0,
            "settings": {
                "model": "demo-model",
                "reasoning_effort": "medium",
                "autonomy_level": "normal",
            },
        }
        save(sid)
        result = {"sessionId": sid, "configOptions": options(sessions[sid])}
    elif method == "session/load":
        sid = params["sessionId"]
        sessions[sid] = json.loads((ROOT / (sid + ".json")).read_text("utf-8"))
        assert sessions[sid]["cwd"].casefold() == params["cwd"].casefold()
        replay(sid)
        result = {"configOptions": options(sessions[sid])}
    elif method in ("session/set_config_option", "session/set_mode"):
        sid = params["sessionId"]
        key = params.get("configId", "autonomy_level")
        value = params.get("value", params.get("modeId"))
        if value == "unavailable":
            write(id=request, error={"code": -32602, "message": "model unavailable"})
            continue
        sessions[sid]["settings"][key] = value
        save(sid)
        result = {"configOptions": options(sessions[sid])}
        update(sid, "config_option_update", configOptions=result["configOptions"])
    elif method == "session/prompt":
        sid = params["sessionId"]
        prompt = params["prompt"]
        text = "\n".join(block.get("text", "") for block in prompt if block["type"] == "text")
        if "[reject]" in text:
            write(id=request, error={"code": -32602, "message": "test prompt rejected"})
            continue
        mid = uuid.uuid4().hex
        sessions[sid]["messages"].append({"id": mid, "role": "user", "prompt": prompt})
        save(sid)
        pending.setdefault(sid, []).append(request)
        if "[disconnect]" in text:
            raise SystemExit(17)
        if "[error]" in text:
            pending.pop(sid)
            write(id=request, error={"code": -32000, "message": "model authentication failed"})
        elif "[hold]" in text:
            update(sid, "agent_thought_chunk", content={"type": "text", "text": "Working."})
            continue
        elif "[permission]" in text:
            questions["approve-" + sid] = sid, "permission"
            call = {
                "toolCallId": "tool-demo",
                "name": "Execute",
                "kind": "execute",
                "title": "Run echo local",
                "locations": [],
                "rawInput": {"command": "echo local"},
            }
            update(sid, "tool_call", **call, status="pending")
            write(
                id="approve-" + sid,
                method="session/request_permission",
                params={
                    "sessionId": sid,
                    "toolCall": call,
                    "options": [
                        {"optionId": "proceed_once", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "proceed_always", "name": "Always", "kind": "allow_always"},
                        {"optionId": "cancel", "name": "Cancel", "kind": "reject_once"},
                    ],
                },
            )
        elif "[question]" in text:
            questions["question-" + sid] = sid, "question"
            write(
                id="question-" + sid,
                method="elicitation/create",
                params={
                    "sessionId": sid,
                    "mode": "form",
                    "message": "Choose output style",
                    "requestedSchema": {
                        "type": "object",
                        "properties": {
                            "style": {
                                "type": "string",
                                "title": "Style",
                                "enum": ["Compact", "Detailed"],
                            }
                        },
                        "required": ["style"],
                    },
                },
            )
        else:
            if "[design]" in text:
                update(
                    sid,
                    "plan",
                    entries=[
                        {
                            "content": "Check inventory before saving the report.",
                            "status": "pending",
                        }
                    ],
                )
            finish(
                sid,
                text="Check inventory before saving the report."
                if "[design]" in text
                else "Factory local answer.",
            )
        continue
    elif method in ("session/cancel", "session/close"):
        sid = params["sessionId"]
        if method == "session/cancel" and any(
            "[stop-error]" in json.dumps(m) for m in sessions[sid]["messages"]
        ):
            raise SystemExit(18)
        if pending.get(sid):
            finish(sid, reason="cancelled")
    else:
        raise AssertionError(method)
    if request is not None:
        write(id=request, result=result)
