# --------------------------------------------------------------------------
# Info      :   Scripted ACP process that really starts the private MCP child and execution guard…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   Imported by tests only; product code never imports it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Scripted ACP process that really starts the private MCP child and execution guard, never a model."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import sys
from pathlib import Path

from core.fusion.native.tool_bridge import MCP_CALL, MCP_LIST, MCP_WRAPPERS, PREFIX, SERVER
from core.session.title import FIRST_SYSTEM, SYSTEM
from tests.fake_devin import HOME, Fake, RpcError


class GuardedFake(Fake):
    def __init__(self, loop):
        super().__init__(loop)
        self.bridges = {}
        self.ids = 0
        self.replayed = {}

    def m_initialize(self, params):
        result = super().m_initialize(params)
        if os.environ.get("FAKE_HANDOFF_RESULT") == "revoked" and self.state["sessions"]:
            result["agentCapabilities"].pop("_meta", None)
        return result

    async def bridge(self, sid, params):
        if not params["mcpServers"]:
            return
        command = params["mcpServers"][0]
        if os.environ.get("FAKE_FUSION_CACHE_MCP") == "1":
            cache = HOME / "mcp-description-cache.json"
            seen = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else []
            if command in seen:
                return  # The real CLI can reuse a cached description without starting the MCP child.
            cache.write_text(json.dumps([*seen, command]), encoding="utf-8")
        env = {**os.environ, **{item["name"]: item["value"] for item in command["env"]}}
        child = await asyncio.create_subprocess_exec(
            command["command"],
            *command["args"],
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        self.bridges[sid] = child
        await self.mcp(sid, "initialize", {"protocolVersion": "2025-11-25"})
        await self.mcp(sid, "tools/list", {})

    async def mcp(self, sid, method, params, identifier=None):
        self.ids += 1
        child = self.bridges[sid]
        child.stdin.write(
            (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": self.ids if identifier is None else identifier,
                        "method": method,
                        "params": params,
                    }
                )
                + "\n"
            ).encode()
        )
        await child.stdin.drain()
        return json.loads(await child.stdout.readline())

    async def approve_tool(self, sid, name, arguments):
        call = {
            "toolCallId": name + ":0#1",
            "title": "Private MCP call",
            "kind": "other",
            "rawInput": arguments,
        }
        if os.environ.get("FAKE_FUSION_BRIDGE_NOTICE") != "id-only":
            call["_meta"] = {"cognition.ai/inferenceToolName": name}
        if os.environ.get("FAKE_FUSION_STAGED") == "1":
            # A pending wrapper call is reported first; a later update completes its input.
            pending = {
                "sessionUpdate": "tool_call",
                "toolCallId": call["toolCallId"],
                "title": call["title"],
                "kind": "other",
                "status": "pending",
            }
            if "_meta" in call:
                pending["_meta"] = call["_meta"]
            self.update(sid, pending)
            self.update(
                sid,
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call["toolCallId"],
                    "status": "in_progress",
                    "rawInput": arguments,
                },
            )
        else:
            self.update(sid, {"sessionUpdate": "tool_call", **call})
        # The real CLI repeats only the call id and approval meta here, never the raw input.
        answer = await self.ask(
            "session/request_permission",
            {
                "sessionId": sid,
                "options": [
                    {"optionId": "always", "kind": "allow_always"},
                    {"optionId": "once", "kind": "allow_once"},
                ],
                "toolCall": {
                    "toolCallId": call["toolCallId"],
                    "_meta": {"cognition.ai/permissionRule": "MCP"},
                },
            },
        )
        assert answer == {"outcome": {"outcome": "selected", "optionId": "once"}}, answer

    async def m_session_new(self, params):
        result = super().m_session_new(params)
        await self.bridge(result["sessionId"], params)
        return result

    async def m_session_load(self, params):
        if os.environ.get("FAKE_FUSION_MISSING_SESSION") == "1":
            raise RpcError(-32016, "Session not found")
        result = super().m_session_load(params)
        await self.bridge(params["sessionId"], params)
        return result

    async def m_prompt(self, request_id, params):
        if (choice := params.get("_meta", {}).get("test.invalid/force")) is not None:
            if choice != {"server": SERVER, "tool": "budget_handoff", "exclusive": True}:
                raise RpcError(-32602, "Wrong forced tool selection")
            sid = params["sessionId"]
            manifest = await self.mcp(sid, "tools/list", {})
            assert [d["name"] for d in manifest["result"]["tools"]] == ["budget_handoff"]
        if any(
            "[fusion-refuse]" in text.rsplit("Current request:\n", 1)[-1]
            for text in self.texts(params)
        ):
            raise RpcError(-32602, "Rejected before dispatch")
        return await super().m_prompt(request_id, params)

    async def run_turn(self, sid, session, turn, text):
        stop = "end_turn"
        try:
            current = text.rsplit("Current request:\n", 1)[-1]
            match = re.search(r"\[fusion-([a-z-]+)\]", current)
            summary = (
                (
                    "--agent-type" in sys.argv
                    and sys.argv[sys.argv.index("--agent-type") + 1] == "summarizer"
                )
                or "Do not call any tools. Return only the summary." in text
                or "Do not call any tools. Respect the response format above." in text
            )
            advisory = summary and text.startswith("Assess the finished deliverable")
            assert summary == (
                advisory
                or "Assess whether the expert is stuck" in text
                or "Do not call any tools. Return only the summary." in text
            )
            if summary:
                assert sid not in self.bridges
            title = summary and text.startswith((FIRST_SYSTEM, SYSTEM))
            action = "summary" if summary else match[1] if match else "report"
            if (
                not summary
                and not match
                and "请执行我刚批准的方案。" in current
                and "[fusion-batch-run]" in text
            ):
                action = "batch-run"
            if not summary and (
                "[fusion-v12-matrix] " in current
                or "[fusion-v12-batch] " in current
                or "Fusion work-order notification" in current
            ):
                action = "v12-main"
            elif not summary and "Work order task." in current:
                action = "v12-expert"
            if not summary and "@@FPACK v1" in current:
                if "[fusion-matrix-evidence]" in current:
                    action = (
                        "matrix-evidence"  # The packet's goal may contain the Main marker as data.
                    )
                elif "[fusion-frozen-recheck]" in current:
                    action = "frozen-recheck"
            if current.startswith("Your work allowance has ended."):
                mode = os.environ.get("FAKE_HANDOFF_RESULT")
                args = {
                    "completed": [],
                    "remaining": ["Compare the saved count"],
                    "next": "Verify the report",
                    "reason": "budget.steps",
                    "need_steps": 2,
                    "evidence": [],
                }
                if mode == "other":
                    denied = await self.ask(
                        "session/request_permission",
                        {
                            "sessionId": sid,
                            "toolCall": {
                                "toolCallId": "extra",
                                "kind": "edit",
                                "rawInput": {"file_path": "other.txt"},
                            },
                            "options": [{"kind": "allow_once", "optionId": "once"}],
                        },
                    )
                    assert denied["outcome"]["outcome"] == "cancelled"
                    bad = await self.mcp(
                        sid,
                        "tools/call",
                        {
                            "name": "create_file",
                            "arguments": {"file_path": "other.txt", "content": "bad"},
                        },
                    )
                    assert "error" in bad
                if mode != "text":
                    await self.approve_tool(sid, PREFIX + "budget_handoff", args)
                    result = await self.mcp(
                        sid, "tools/call", {"name": "budget_handoff", "arguments": args}
                    )
                    assert "result" in result
                else:
                    self.update(
                        sid,
                        {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": json.dumps(args)},
                        },
                    )
                self.call(sid, session, turn, 30, 4, 0)
                return
            budget = "[fusion-budget]" in current and "Previous formal result:" not in current
            if (
                action == "v12-expert"
                and (budget or "[fusion-observe]" in current or "[fusion-stall]" in current)
                and "Changed approach from Main:" not in current
            ):
                stalled = "[fusion-stall]" in current
                for n in range(1 if budget else 4 if stalled else 3):
                    ident = f"native-read-{n}"
                    self.update(
                        sid,
                        {
                            "sessionUpdate": "tool_call",
                            "toolCallId": ident,
                            "kind": "read",
                            "title": "Read evidence",
                            "status": "in_progress",
                            "rawInput": {
                                "file_path": "evidence.txt",
                                "offset": n + 1 if stalled else 1,
                            },
                            "_meta": {"cognition.ai/inferenceToolName": "read"},
                        },
                    )
                    completed = {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": ident,
                        "status": "failed" if stalled else "completed",
                        "rawOutput": {"text": "Missing input" if stalled else "Matrix evidence"},
                    }
                    self.update(sid, completed)
                    self.update(sid, completed)
                await asyncio.wait_for(turn["cancel"].wait(), 10)
                if "[silent-stop]" in current:
                    await asyncio.Event().wait()
                stop = "cancelled"
                return
            if action == "token-limit":
                stop = "max_tokens"
            if action == "steer":
                while not turn["merged"].is_set() and not turn["cancel"].is_set():
                    await asyncio.sleep(0.01)
                if turn["cancel"].is_set():
                    stop = "cancelled"
                    return
                self.update(
                    sid,
                    {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "got: " + turn["prompts"][-1][2]},
                    },
                )
                self.call(sid, session, turn, 1200, 20, 400)
                return
            expert_write = action == "v12-expert" and match and match[1] == "native-write"
            if expert_write:
                action = "native-write"
            if action in ("native-write", "native-read", "native-shell", "native-custom"):
                native_args = json.loads(current[match.end() :].strip().splitlines()[0])
                planned = Path(native_args.get("file_path", action + ".txt")).name
                if action != "native-read" and not expert_write:
                    arguments = {
                        "kind": "simple",
                        "intent": "execute",
                        "topic": "Native fixture operation",
                        "discussion": False,
                    }
                    await self.approve_tool(sid, PREFIX + "declare_topic", arguments)
                    await self.mcp(
                        sid, "tools/call", {"name": "declare_topic", "arguments": arguments}
                    )
                    plan = {
                        "goal": "Native fixture operation",
                        "constraints": {
                            "tasks": [
                                {
                                    "id": "native",
                                    "goal": "Native fixture operation",
                                    "paths": [planned],
                                    "inputs": [],
                                    "outputs": [
                                        {"artifact": planned, "contract": "Native fixture content"}
                                    ],
                                    "risk": 0,
                                    "checks": [],
                                    "acceptance": "Verify the native fixture",
                                }
                            ],
                            "complexity_detail": {
                                "files": [{"path": planned}],
                                "relations": [],
                                "acceptance": [
                                    {
                                        "object": "native fixture",
                                        "condition": "Native operation completes",
                                    }
                                ],
                            },
                        },
                    }
                    await self.approve_tool(sid, PREFIX + "plan_init", plan)
                    receipt = await self.mcp(
                        sid, "tools/call", {"name": "plan_init", "arguments": plan}
                    )
                    assert json.loads(receipt["result"]["content"][0]["text"])[0] == 0, receipt
                arguments = native_args
                name, kind = {
                    "native-write": ("write", "edit"),
                    "native-read": ("read", "read"),
                    "native-shell": ("exec", "execute"),
                    "native-custom": ("mcp__other__fixture", "other"),
                }[action]
                call_id = "opaque-" + str(len(session["log"]))
                self.update(
                    sid,
                    {
                        "sessionUpdate": "tool_call",
                        "toolCallId": call_id,
                        "title": "Native fixture operation",
                        "kind": kind,
                        "status": "pending",
                        "_meta": {"cognition.ai/inferenceToolName": name},
                    },
                )
                self.update(
                    sid,
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": call_id,
                        "rawInput": arguments,
                        "status": "in_progress",
                    },
                )
                reply = await self.ask(
                    "session/request_permission",
                    {
                        "sessionId": sid,
                        "toolCall": {"toolCallId": call_id},
                        "options": [
                            {"kind": "allow_always", "optionId": "always"},
                            {"kind": "allow_once", "optionId": "once"},
                        ],
                    },
                )
                output = "Native operation not approved."
                status = "cancelled"
                if reply.get("outcome", {}).get("outcome") == "selected":
                    assert reply["outcome"]["optionId"] == "once"
                    if action == "native-read":
                        output = Path(arguments["file_path"]).read_text(encoding="utf-8")
                    elif action == "native-shell":
                        child = await asyncio.create_subprocess_exec(
                            "powershell.exe",
                            "-NoProfile",
                            "-NonInteractive",
                            "-Command",
                            arguments["command"],
                            cwd=arguments["cwd"],
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.STDOUT,
                        )
                        data, _ = await child.communicate()
                        assert child.returncode == 0, data
                        output = data.decode("utf-8").strip()
                    else:
                        path = Path(arguments["file_path"])
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_text(arguments["content"], encoding="utf-8")
                        output = "Native fixture written."
                    status = "completed"
                self.update(
                    sid,
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": call_id,
                        "status": status,
                        "content": [
                            {"type": "content", "content": {"type": "text", "text": output}}
                        ],
                    },
                )
                self.update(
                    sid,
                    {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {
                            "type": "text",
                            "text": "Native fixture operation settled.\n" + output,
                        },
                    },
                )
                self.call(sid, session, turn, 1200, 20, 400)
                return
            if action in ("shell-results", "shell-repeat"):
                target = {"server_name": SERVER, "tool_name": "shell"}
                # The model flattened command; Devin forwards only the nested arguments object.
                flattened = {**target, "command": "echo unexpected > unexpected.txt"}
                empty = flattened.get("arguments", {})
                inputs = (
                    [empty] * 3
                    if action == "shell-repeat"
                    else [empty, {"command": "exit 7"}, {"command": "echo wrapped-shell-ok"}]
                )
                replies = []
                for arguments in inputs:
                    await self.approve_tool(sid, MCP_CALL, {**target, "arguments": arguments})
                    reply = await self.mcp(
                        sid, "tools/call", {"name": "shell", "arguments": arguments}
                    )
                    replies.append(reply["result"])
                (HOME / "shell-replies.json").write_text(json.dumps(replies), encoding="utf-8")
                if action == "shell-repeat":
                    await asyncio.wait_for(turn["cancel"].wait(), 10)
                    stop = "cancelled"
                    return
            tool, arguments = "", {}
            if action in (
                "frozen-matrix",
                "matrix-evidence",
                "frozen-recheck",
                "batch-plan",
                "batch-run",
                "v12-main",
                "v12-expert",
            ):

                async def invoke(name, arguments):
                    manifest = (await self.mcp(sid, "tools/list", {}))["result"]["tools"]
                    assert any(item["name"] == name for item in manifest), name
                    if os.environ.get("FAKE_FUSION_MCP_WRAPPERS") == "1":
                        await self.approve_tool(
                            sid,
                            MCP_CALL,
                            {"server_name": SERVER, "tool_name": name, "arguments": arguments},
                        )
                    else:
                        await self.approve_tool(sid, PREFIX + name, arguments)
                    return (
                        await self.mcp(sid, "tools/call", {"name": name, "arguments": arguments})
                    )["result"]

                async def text_of(name, arguments):
                    text = (await invoke(name, arguments))["content"][0]["text"]
                    ref = re.search(r"\[Full tool output retained as (o-[0-9a-f]+);", text)
                    if name == "plan_init" and ref:
                        chunks = []
                        for offset in range(1, 64001, 1600):
                            page = (
                                await invoke(
                                    "read_output",
                                    {"reference": ref[1], "offset": offset, "limit": 1600},
                                )
                            )["content"][0]["text"]
                            chunks.append(page.split("\n", 1)[1].rsplit("\n[", 1)[0])
                            if "\n[End of retained output." in page:
                                return "".join(chunks)
                        raise AssertionError("Oversized fixture plan")
                    return text

                if action == "v12-expert":
                    evidence = await text_of("read_file", {"file_path": "evidence.txt"})
                    word = re.search(r"The code word is ([A-Z0-9-]+)", evidence)
                    if word:  # The live Fusion pair scenario: deliver the code word to the file.
                        await text_of(
                            "create_file",
                            {"file_path": "notes/status.txt", "content": word.group(1)},
                        )
                        answer = "Wrote the code word."
                    else:
                        assert "Matrix evidence" in evidence
                        answer = "Matrix evidence from the worktree."
                elif action == "v12-main" and "Fusion work-order notification" in current:
                    notice = json.loads(current.split("): ", 1)[1].splitlines()[0])
                    answer = "Reviewed: " + await text_of(
                        "task_get_result",
                        {"task_id": notice["task_id"], "run_turn": notice["run_turn"]},
                    )
                elif action == "v12-main":
                    marker = (
                        "[fusion-v12-batch] "
                        if "[fusion-v12-batch] " in current
                        else "[fusion-v12-matrix] "
                    )
                    goal = current.split(marker, 1)[1].splitlines()[0]
                    await invoke(
                        "declare_topic",
                        {"kind": "simple", "intent": "execute", "topic": "Check matrix evidence."},
                    )
                    from tests.fusion_verified_support import detail_question, native_constraints

                    await text_of("get_detail", detail_question())
                    await invoke("plan_init", {"goal": goal, "preview": True})
                    receipt = json.loads(
                        await text_of(
                            "plan_init",
                            {"goal": goal, "constraints": native_constraints(current, goal)},
                        )
                    )
                    if receipt[0] != 0:
                        answer = "Planning refused: " + json.dumps(receipt)
                    else:
                        tasks = [item["task_id"] for item in receipt[1]["tasks"]]
                        for task in tasks:
                            await invoke("task_join", {"task_id": task})
                            await invoke("task_budget", {"task_id": task, "is_newrun": 1})
                        answer = "Pushed: " + " ".join(
                            [await text_of("task_push", {"task_id": task}) for task in tasks]
                        )
                if action in ("v12-main", "v12-expert"):
                    self.update(
                        sid,
                        {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": answer},
                        },
                    )
                    self.call(sid, session, turn, 1200, 20, 400)
                    return
                if action == "batch-plan":
                    units = json.loads(current.split("[fusion-batch-plan] ", 1)[1].splitlines()[0])
                    await invoke(
                        "declare_topic",
                        {"kind": "simple", "intent": "plan", "topic": "Plan two deliverables."},
                    )
                    await invoke("submit_work_plan", {"data": {"units": units}})
                    await invoke(
                        "submit_plan",
                        {"plan": "[fusion-batch-run] Deliver and check both modules."},
                    )
                    return
                if action == "batch-run":
                    result = await invoke(
                        "delegate_tasks", {"tasks": [{"unit": "login"}, {"unit": "icons"}]}
                    )
                    answer = json.dumps(result)
                elif action == "frozen-matrix":
                    unit = json.loads(
                        current.split("[fusion-frozen-matrix] ", 1)[1].splitlines()[0]
                    )
                    await invoke(
                        "declare_topic",
                        {"kind": "simple", "intent": "execute", "topic": "Check matrix evidence."},
                    )
                    result = await invoke("delegate_task", unit)
                    answer = "Reviewed both expert reports. " + json.dumps(result)
                else:
                    recheck = action == "frozen-recheck"
                    supplement = recheck and "Supplement the missing evidence only" in current
                    evidence = (
                        "Counted 7 units." if recheck else "Matrix evidence from the worktree."
                    )
                    if not supplement:
                        read = await invoke("read_file", {"file_path": "evidence.txt"})
                        assert evidence in json.dumps(read)
                    result = await invoke(
                        "submit_report",
                        {
                            "status": "done",
                            "summary": "File checked.",
                            "evidence": [evidence] if not recheck or supplement else [],
                        },
                    )
                    answer = json.dumps(result)
                self.update(
                    sid,
                    {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": answer},
                    },
                )
                self.call(sid, session, turn, 1200, 20, 400)
                return
            if action == "warm-checkpoint":
                tool, arguments = (
                    "submit_report",
                    {"status": "needs_context", "summary": "Waiting on stock inputs."},
                )
            elif action == "write":
                tool, arguments = (
                    "create_file",
                    {"file_path": "marker.txt", "content": "guarded ACP write"},
                )
            elif action == "shell":
                tool, arguments = "shell", {"command": "New-Item marker.txt"}
            elif action == "matrix":
                tool, arguments = (
                    "delegate_tasks",
                    json.loads(current.splitlines()[0].removeprefix("[fusion-matrix] ")),
                )
            elif action == "delegate-parallel":
                tool, arguments = (
                    "delegate_tasks",
                    {
                        "tasks": [
                            {
                                "workstream": name,
                                "paths": paths,
                                "model": "chatgpt:gpt-6-luna",
                                "role": "worker",
                                "task": "Report on the independent workstream.",
                            }
                            for name, paths in (
                                ("Login flow", ["frontend/auth", "desktop/auth.py"]),
                                ("Icon design", ["assets/icons"]),
                            )
                        ]
                    },
                )
            elif action == "delegate-shell":
                tool, arguments = (
                    "delegate_task",
                    {
                        "scope": "src",
                        "model": "chatgpt:gpt-6-luna",
                        "role": "worker",
                        "task": "Create the marker with a command.",
                    },
                )
            elif action == "delegate-acp-shell":
                tool, arguments = (
                    "delegate_task",
                    {
                        "scope": "src",
                        "model": "devin:swe-2-high",
                        "role": "worker",
                        "task": "[fusion-shell] Create the marker with a command.",
                    },
                )
            elif action == "delegate-acp-slow":
                tool, arguments = (
                    "delegate_task",
                    {
                        "scope": "src",
                        "model": "devin:swe-2-high",
                        "role": "worker",
                        "task": "[fusion-slow] Wait for cancellation.",
                    },
                )
            elif action == "recheck" and "Continue only this incomplete check." in current:
                tool, arguments = (
                    "submit_report",
                    {
                        "status": "done",
                        "summary": "Count confirmed.",
                        "evidence": ["evidence.txt: Counted 7 units."],
                    },
                )
            elif action in ("read", "recheck", "truncated-tools"):
                tool, arguments = "read_file", {"file_path": "evidence.txt"}
            elif action == "plan":
                manifest = (await self.mcp(sid, "tools/list", {}))["result"]["tools"]
                if any(item["name"] == "declare_topic" for item in manifest):
                    for name, pre_arguments in (
                        (
                            "declare_topic",
                            {"kind": "simple", "intent": "plan", "topic": "Inspect module."},
                        ),
                        ("submit_work_plan", {"data": {"units": []}}),
                    ):
                        await self.approve_tool(sid, PREFIX + name, pre_arguments)
                        await self.mcp(
                            sid, "tools/call", {"name": name, "arguments": pre_arguments}
                        )
                tool, arguments = (
                    "submit_plan",
                    {"plan": "Inspect the module, implement the change, and run tests."},
                )
            elif action == "delegate":
                tool, arguments = (
                    "delegate_task",
                    {
                        "scope": "src",
                        "model": "chatgpt:gpt-6-luna",
                        "role": "worker",
                        "task": "Review the module.",
                    },
                )
            elif action == "delegate-acp":
                tool, arguments = (
                    "delegate_task",
                    {
                        "scope": "src",
                        "model": "devin:swe-2-high",
                        "role": "worker",
                        "task": "[fusion-write] Create the marker.",
                    },
                )
            elif action in ("duplicate", "picture"):
                params = {
                    "name": "read_file",
                    "arguments": {
                        "file_path": "picture.png" if action == "picture" else "evidence.txt"
                    },
                }
                key = sid, action
                if key not in self.replayed:
                    first = await self.mcp(sid, "tools/call", params)
                    self.replayed[key] = (self.ids, first["result"])
                identifier, original = self.replayed[key]
                repeated = await self.mcp(sid, "tools/call", params, identifier)
                assert repeated["result"] == original
                if action == "picture":
                    (HOME / "picture-replies.json").write_text(
                        json.dumps([original, repeated["result"]]), encoding="utf-8"
                    )
                changed = await self.mcp(
                    sid,
                    "tools/call",
                    {
                        "name": "create_file",
                        "arguments": {"file_path": "forbidden.txt", "content": "not run"},
                    },
                    identifier,
                )
                assert "error" in changed
            elif action in ("native", "unknown-bridge"):
                self.update(
                    sid,
                    {
                        "sessionUpdate": "agent_thought_chunk",
                        "content": {"type": "text", "text": "Private reasoning"},
                    },
                )
                name = "write" if action == "native" else PREFIX + "unregistered"
                self.tool(
                    sid,
                    name + ":0#1",
                    "Attempted unguarded write",
                    "edit",
                    {"file_path": "forbidden.txt"},
                    name,
                )
                await turn["cancel"].wait()
                stop = "cancelled"
                return
            elif action == "slow":
                await turn["cancel"].wait()
                stop = "cancelled"
            elif action == "unresolved":
                # A pending wrapper call that never completes its input; the turn must not pass unverified.
                self.update(
                    sid,
                    {
                        "sessionUpdate": "tool_call",
                        "toolCallId": MCP_CALL + ":0#9",
                        "title": "Private MCP call",
                        "kind": "other",
                        "status": "pending",
                        "_meta": {"cognition.ai/inferenceToolName": MCP_CALL},
                    },
                )
            if tool:
                if os.environ.get("FAKE_FUSION_MCP_WRAPPERS") == "1":
                    await self.approve_tool(sid, MCP_LIST, {"server_name": SERVER})
                    manifest = (await self.mcp(sid, "tools/list", {}))["result"]["tools"]
                    assert any(item["name"] == tool for item in manifest)
                    if action == "truncated-tools":
                        # Simulate a CLI that replaces the schemas with a preview and a native output reference.
                        assert len(json.dumps(manifest)) > 256
                        header = "Private tool index (tool name, required arguments, optional arguments):\n"
                        if header not in text:
                            self.update(
                                sid,
                                {
                                    "sessionUpdate": "agent_message_chunk",
                                    "content": {
                                        "type": "text",
                                        "text": "The tool list was truncated.",
                                    },
                                },
                            )
                            self.tool(
                                sid,
                                "get_output:0#1",
                                "Retrieve truncated tool list",
                                "read",
                                {"id": "preview"},
                                "get_output",
                            )
                            await turn["cancel"].wait()
                            stop = "cancelled"
                            return
                        index = {
                            name: (required, optional)
                            for name, required, optional in json.loads(
                                text.split(header, 1)[1].splitlines()[0]
                            )
                        }
                        assert index[tool][0] == ["file_path"]
                        assert "get_output" not in index and set(index) == {
                            item["name"] for item in manifest
                        }
                    await self.approve_tool(
                        sid,
                        MCP_CALL,
                        {"server_name": SERVER, "tool_name": tool, "arguments": arguments},
                    )
                else:
                    await self.approve_tool(sid, PREFIX + tool, arguments)
                result = await self.mcp(sid, "tools/call", {"name": tool, "arguments": arguments})
                answer = json.dumps(result)
            elif advisory:
                answer = json.dumps(
                    {"goal": 8, "evidence": 0, "citations": [], "reason": "No tool evidence."}
                )
            elif title:
                answer = "库存事务与去重"
            else:
                answer = (
                    "ACP summary: earlier work and evidence are retained; continue from the checkpoint."
                    if summary
                    else "ACP report."
                )
            self.update(
                sid,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": answer},
                },
            )
            self.call(sid, session, turn, 1200, 20, 400)
            if not summary and (release := os.environ.get("FAKE_FUSION_MAIN_RELEASE")):
                while not Path(release).exists() and not turn["cancel"].is_set():
                    await asyncio.sleep(0.02)
                if turn["cancel"].is_set():
                    stop = "cancelled"
        finally:
            await self.finish(sid, session, turn, stop)

    async def run(self):
        try:
            await super().run()
        finally:
            for child in self.bridges.values():
                if child.returncode is None:
                    child.terminate()
                await child.wait()


if __name__ == "__main__":
    loop = asyncio.new_event_loop()
    loop.run_until_complete(GuardedFake(loop).run())
