# --------------------------------------------------------------------------
# Info      :   Bind shared ACP execution to a persistent Fusion session and its tool policy.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-16
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Bind native ACP tools and the private MCP bridge to Main's live permission policy.

WittyCode tools retain their evidence and protected-path checks. Native tools execute in the CLI;
their ACP permission requests use Main's policy, while delivery verification uses file fingerprints.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import secrets
import uuid
from typing import Any

from core.provider.openai.errors import ChatGPTError
from core.provider.acp.items import (
    AcpExtensions,
    message_text,
    native_name,
    notice_text,
    wire_value,
)
from core.provider.contracts import GuardedState, GuardedSessionError, GuardedToolCall
from core.provider.sources import source_for
from core.provider.acp.values import CANCELLED
from core.session.state import SteerOutcome
from core.fusion.acp_server import (
    ADDRESS,
    AUTH,
    MCP_LIST,
    MCP_WRAPPERS,
    PREFIX,
    SERVER,
    bridge_prompt,
    private_mcp_name,
)
from core.prompt.history import NativeMessages
from core.fusion.tool.declarations import (
    CHOOSE_MAP,
    RATE_RECORDS,
    READ_MAP,
    READ_RECORD,
    SUBMIT_REPORT,
    SUBMIT_ROUTE,
    UPDATE_MAP,
)
from core.harness.command_call import ALLOW, ASK, DENY, Call, Outcome, ToolDispatcher
from core.prompt.interaction import ActionView
from core.tool.registry import ToolSpec
from core.harness.attempt import report_acceptance
from core.harness.result import TurnEnd
from core.python_process import PACKAGE_ROOT, console_python

log = logging.getLogger(__name__)
ACP_WARM_SECONDS = 300.0


class AcpRun(GuardedState):
    acp_args: tuple[str, ...] = ()
    tool_free = False
    persist_session = True

    def __init__(self, host: Any, *, extensions: AcpExtensions = AcpExtensions()) -> None:
        super().__init__(extensions=extensions)
        self.runner: Any = None
        self.host = host
        self.server: asyncio.Server | None = None
        self.credential = secrets.token_urlsafe(32)
        self.watcher: Any = None
        self.tools: Any = None
        self.dispatcher: ToolDispatcher | None = None
        self.history: list[dict[str, Any]] = []
        self.lock = asyncio.Lock()
        self.steps = 0
        self.boundary = ""
        self.violation = ""
        self.active = False
        self.reported = False
        self._block = ""
        self._text = ""
        self._item = ""
        self._connections: set[asyncio.Task[Any]] = set()
        self._cancel: asyncio.Task[Any] | None = None
        self._idle_timer: asyncio.TimerHandle | None = None
        self._closing_task: asyncio.Task[None] | None = None
        self._prompt_turn_id = ""
        self._usage: dict[str, Any] = {}
        self._replies: dict[str, tuple[str, Any]] = {}
        self._native_calls: dict[str, dict[str, Any]] = {}
        self._native_tools: dict[str, Call] = {}
        self._native_finished: set[str] = set()
        self._native_messages = NativeMessages()
        self._steering_tasks: set[asyncio.Task[Any]] = set()

    @property
    def can_steer(self) -> bool:
        return (
            self.client is not None
            and self.client.running
            and self.runner is not None
            and self.runner.can_steer
        )

    def steer(self, text, attachments=(), *, encode):
        turn, watcher = self.host._turn, self.watcher
        if not self.active or watcher is None or not watcher.current:
            return SteerOutcome(False, over=True)
        if not self.can_steer:
            return SteerOutcome(False, message="当前 ACP 未声明运行中引导能力。")
        outcome = self.host.steering.submit(
            turn,
            text,
            attachments,
            transcript=self.host.transcript,
            encode=encode,
            changed=self.host._changed,
            retractable=self.runner.can_retract_inputs,
        )
        if not outcome.ok:
            return outcome
        (steer,) = self.host.steering.take(turn)

        adopted = False

        async def admitted(_message_id=None):
            nonlocal adopted
            if not adopted and watcher.current:
                adopted = True
                self._flush_snapshots()
                self.history.append(steer.item)
                watcher.history_grew([steer.item])
                watcher.steer_given(steer)
                await self.host.checkpoints.durable(required=True)

        async def received(result):
            if not isinstance(result, dict) or not isinstance(result.get("stopReason"), str):
                raise ChatGPTError("ACP 引导投递状态不明，未自动重发。", code="fusion_acp")
            await admitted()

        def rejected(message):
            self.host.steering.return_input(turn, steer, self.host.transcript)
            self.host.transcript.add_notice(
                "引导已撤回，内容已放回输入框。" if message is None else "引导未被采纳：" + message
            )
            self.host._notify("steer")

        def retracting():
            self.host.transcript.mark_steer_retracting(turn, steer.ref)
            self.host._changed()

        request = self.runner.steer(
            sent=steer.text,
            attachments=steer.ref.attachments,
            after_reply=received,
            on_rejected=rejected,
            input_id=steer.ref.id,
            on_admitted=admitted,
            on_retracting=retracting,
        )
        if request is None:
            self.host.transcript.remove_steer(turn, steer.ref)
            self.host._changed()
            return SteerOutcome(False, over=True)

        async def deliver():
            try:
                await request
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.violation = "引导投递状态不明，未自动重发：" + str(error)
                self._stop()
                self.host.transcript.add_notice(self.violation)
                self.host._changed()

        task = self.host._spawn(deliver())
        self._steering_tasks.add(task)
        task.add_done_callback(self._steering_tasks.discard)
        return outcome

    async def retract_input(self, input_id):
        return await self.runner.retract_input(input_id) if self.runner is not None else False

    async def _http(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._connections.add(task)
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
                headers.get("authorization", ""), "Bearer " + self.credential
            ):
                raise ValueError("Unauthorised bridge request.")
            length = int(headers.get("content-length", "0"))
            body = json.loads(await asyncio.wait_for(reader.readexactly(length), 10))
            result = await self.dispatch(body.get("method"), body.get("params", {}))
            reply = {"result": result}
        except asyncio.CancelledError:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            raise
        except Exception:
            reply = {"error": "The Fusion bridge refused the request."}
        finally:
            self._connections.discard(task)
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

    async def dispatch(self, method: str, params: Any) -> Any:
        if method == "tools/list":
            if self.tools is None:
                raise ValueError("No active tool manifest.")
            manifest = [
                {
                    "name": item["name"],
                    "description": item["description"],
                    "inputSchema": item["parameters"],
                }
                for item in self.tools.declarations()
            ]
            return {"tools": manifest}
        if method != "tools/call" or not isinstance(params, dict):
            raise ValueError("Unsupported bridge request.")
        async with self.lock:
            dispatcher = self.dispatcher
            if (
                not self.active
                or self.watcher is None
                or not self.watcher.current
                or dispatcher is None
                or self.boundary
                or self.violation
            ):
                raise ValueError("No active ACP turn.")
            self._flush()
            self._flush_snapshots()
            invocation = params.get("bridgeCallId")
            signature = hashlib.sha256(
                json.dumps(
                    {key: value for key, value in params.items() if key != "bridgeCallId"},
                    sort_keys=True,
                ).encode()
            ).hexdigest()
            if not isinstance(invocation, str):
                raise ValueError("A bridge invocation id is required.")
            if invocation in self._replies:
                original, reply = self._replies[invocation]
                if original != signature:
                    raise ValueError("A bridge invocation id was reused with other arguments.")
                return reply
            name, args = params.get("name"), params.get("arguments", {})
            if (
                not isinstance(name, str)
                or not isinstance(args, dict)
                or not self.tools.known(name)
            ):
                raise ValueError("Unknown Fusion tool.")
            if self.steps >= self.host.turn_step_limit():
                self.boundary = "step_limit"
                self._stop()
                raise ValueError("The turn reached its step limit.")
            self.steps += 1
            if not await self.watcher.before_tools():
                await self.watcher._refresh_fusion_context(self.history)
                await self.host.checkpoints.durable(required=True)
                return {
                    "isError": True,
                    "content": [
                        {
                            "type": "text",
                            "text": "Not run: the session rules changed. Review the current instructions before retrying:\n"
                            + self.host.saved.prompt.get("current", ""),
                        }
                    ],
                }
            ident = uuid.uuid4().hex
            call = Call(ident, ident, name, json.dumps(args), args)
            self.watcher.call_begun(ident, ident, name)
            self.watcher.call_ready(call)
            item = {
                "type": "function_call",
                "id": ident,
                "call_id": ident,
                "name": name,
                "arguments": call.raw,
            }
            self.history.append(item)
            self.watcher.history_grew([item])
            try:
                await dispatcher.run_calls(self.history, [call])
                await self.host.checkpoints.durable(
                    required=True
                )  # Retain the result before it is returned to ACP.
            except Exception:
                self.violation = (
                    "The Fusion tool or evidence checkpoint failed; the ACP turn was stopped."
                )
                self._stop()
                raise
            result = next(
                item
                for item in reversed(self.history)
                if item.get("type") == "function_call_output" and item.get("call_id") == ident
            )
            if reason := self.watcher.finish_requested():
                self.boundary = reason
                self._stop()
            content = [{"type": "text", "text": result["output"]}]
            content.extend(
                {"type": "image", "data": image["data"], "mimeType": image["media_type"]}
                for image in result.get("wc_images", ())
            )
            reply = {"content": content}
            # Some other tools use error status to carry a Fusion pause or handoff, not a failed execution.
            if (
                name
                in (
                    "shell",
                    READ_RECORD,
                    SUBMIT_REPORT,
                    SUBMIT_ROUTE,
                    RATE_RECORDS,
                    READ_MAP,
                    CHOOSE_MAP,
                    UPDATE_MAP,
                )
                and self.host.saved.tools.get(ident, {}).get("status") == "error"
            ):
                reply["isError"] = True
            self._replies[invocation] = (signature, reply)
            return reply

    def _stop(self) -> None:
        if (
            self.client is not None
            and self.session
            and (self._cancel is None or self._cancel.done())
        ):
            self._cancel = asyncio.create_task(
                self.client.notify("session/cancel", {"sessionId": self.session})
            )

    def _flush(self) -> None:
        if not self._text or self.watcher is None:
            self._block = self._text = ""
            return
        if self._block == "text":
            self.watcher.text_done(self._item, self._text)
            item = {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": self._text}],
            }
        else:
            self.watcher.thinking_done(self._item, self._text)
            item = {"type": "reasoning", "summary": [{"type": "summary_text", "text": self._text}]}
        self.history.append(item)
        self.watcher.history_grew([item])
        self._block = self._text = ""

    def _flush_snapshots(self):
        revisions = self._native_messages.flush()
        if revisions and self.watcher is not None:
            self.watcher.history_grew(revisions)

    def _allows_target(self, target: str) -> bool:
        return (
            not self.tool_free
            and self.tools is not None
            and (
                target == MCP_LIST
                or (target.startswith(PREFIX) and self.tools.known(target.removeprefix(PREFIX)))
            )
        )

    def _native_row(self, update: dict[str, Any]) -> tuple[Call, GuardedToolCall]:
        described = self.runner.describe_call(update)
        call = self._native_tools.get(described.call_id)
        if call is None:
            self._flush()
            self._flush_snapshots()
            ident = "native-" + uuid.uuid4().hex
            call = Call(ident, ident, described.name, json.dumps(described.args), described.args)
            self._native_tools[described.call_id] = call
            self.watcher.call_begun(ident, ident, call.name)
            item = {
                "type": "function_call",
                "id": ident,
                "call_id": ident,
                "name": call.name,
                "arguments": call.raw,
                "wc_native": {
                    "session": self.session,
                    "call": described.call_id,
                    "name": described.wire_name,
                },
            }
            self.history.append(item)
            self.watcher.history_grew([item])
        else:
            call.name, call.args, call.raw = (
                described.name,
                described.args,
                json.dumps(described.args),
            )
            item = next(item for item in self.history if item.get("call_id") == call.call_id)
            item.update(name=call.name, arguments=call.raw)
            item["wc_native"]["name"] = described.wire_name
        self.watcher.call_ready(call)
        if described.status and described.call_id not in self._native_finished:
            self._native_finished.add(described.call_id)
            outcome = Outcome(
                described.output,
                described.status == "error",
                cancelled=described.status == "cancelled",
            )
            self.watcher.call_done(call, outcome)
            item = {
                "type": "function_call_output",
                "call_id": call.call_id,
                "output": outcome.output,
            }
            self.history.append(item)
            self.watcher.history_grew([item])
        return call, described

    def _notify(self, method: str, params: Any) -> None:
        if (
            not self.active
            or not isinstance(params, dict)
            or params.get("sessionId") != self.session
        ):
            return
        decoder = self.extensions.decode_stats
        if decoder is not None and method == self.extensions.stats_method:
            key = wire_value(params, self.extensions.stats_message)
            if isinstance(key, str) and (usage := decoder(params)) is not None:
                self._usage[key] = usage.tokens()
            return
        if method != "session/update":
            return
        update = params.get("update", {})
        kind = update.get("sessionUpdate")
        if kind in ("agent_message", "agent_thought"):
            self._flush()
            text = message_text(update)
            block = "text" if kind == "agent_message" else "thinking"
            item, present = self._native_messages.update(block, update["messageId"], text)
            self.watcher.message_snapshot(
                item["id"], block, text, streaming=bool(update.get("streaming"))
            )
            if not text and present:
                self.history.remove(item)
            elif text and not present:
                self.history.append(item)
            if not update.get("streaming"):
                self._flush_snapshots()
            self.reported = self._native_messages.reported
        elif kind == "notice":
            self.watcher.notice(notice_text(update))
        elif kind in ("agent_message_chunk", "agent_thought_chunk"):
            text = update.get("content", {}).get("text", "")
            self.append_chunk("text" if kind == "agent_message_chunk" else "thinking", text)
        elif kind in ("tool_call", "tool_call_update"):
            call_id = update.get("toolCallId")
            if isinstance(call_id, str):
                merged = self.runner.merge_call(self._native_calls.get(call_id, {}), update)
                self._native_calls[call_id] = merged
                name = native_name(merged, extensions=self.extensions)
                if private_mcp_name(name, merged.get("rawInput")):
                    return
                if name in MCP_WRAPPERS and merged.get("rawInput") is None:
                    return
                self._native_row(merged)
        elif kind == "usage_update":
            from core.session.meter.context import ContextState

            used, size = update.get("used"), update.get("size")
            if isinstance(used, int) and isinstance(size, int):
                self.host.context = ContextState(used=used, window=size, model=self.host.model)
                self.host._notify("context")

    def append_chunk(self, block: str, text: str) -> None:
        if not isinstance(text, str):
            return
        if block != self._block:
            self._flush()
            self._block, self._item = block, uuid.uuid4().hex
        self._text += text
        if block == "text":
            self.reported = self.reported or bool(text.strip())
            self.watcher.text_delta(self._item, text)
        else:
            self.watcher.thinking_delta(self._item, text)

    async def _request(self, method: str, params: Any, request_id: Any) -> Any:
        if not (
            method == "session/request_permission"
            and self.active
            and not self.tool_free
            and not self.violation
            and not self.boundary
            and isinstance(params, dict)
            and params.get("sessionId") == self.session
        ):
            return CANCELLED
        incoming = params.get("toolCall")
        if not isinstance(incoming, dict) or not isinstance(incoming.get("toolCallId"), str):
            return CANCELLED
        call_id = incoming["toolCallId"]
        info = self.runner.merge_call(self._native_calls.get(call_id, {}), incoming)
        self._native_calls[call_id] = info
        name = native_name(info, extensions=self.extensions)
        private = self._allows_target(private_mcp_name(name, info.get("rawInput")))
        if not private:
            if self.watcher is None or not self.watcher.current:
                return CANCELLED
            call, described = self._native_row(info)
            spec = ToolSpec(call.name, "", {}, described.title, described.kind)
            verdict = self.tools.native_check(call, spec)
            if verdict.verdict == ASK:
                action = ActionView(
                    kind="execute"
                    if spec.kind == "exec"
                    else "create"
                    if call.name == "create_file"
                    else "edit"
                    if spec.kind == "edit"
                    else "other",
                    tool_use_id=call.call_id,
                    tool_name=described.wire_name or call.name,
                    title=described.title or call.name,
                    command=call.args.get("command"),
                    path=call.args.get("file_path") or call.args.get("path"),
                    reason=verdict.reason or None,
                )
                answer = await self.watcher.ask(call, verdict, action=action)
                if answer not in ("proceed_once", "proceed_always"):
                    return CANCELLED
                if self.tools.native_check(call, spec).verdict == DENY:
                    return CANCELLED
                if answer == "proceed_always":
                    self.tools.remember_native(call, spec)
            elif verdict.verdict != ALLOW:
                return CANCELLED
            await self.host.checkpoints.durable(required=True)
        options = [option for option in params.get("options", []) if isinstance(option, dict)]
        allowed = next((option for option in options if option.get("kind") == "allow_once"), None)
        if allowed is None:
            allowed = next(
                (option for option in options if option.get("kind") == "allow_always"), None
            )
        return (
            {"outcome": {"outcome": "selected", "optionId": allowed["optionId"]}}
            if allowed is not None
            else CANCELLED
        )

    def _never_prompted(self, saved: dict[str, Any]) -> bool:
        if type(saved.get("upto", 0)) is not int or saved.get("upto", 0) != 0:
            return False
        if "promptAttempted" in saved:
            return saved["promptAttempted"] is False
        # Older failed guard handshakes predate the durable prompt-attempt marker.
        turns = getattr(self.host.saved, "turns", [])
        if (
            getattr(self.host, "_turn", None) is not None
            and turns
            and turns[-1].status == "running"
        ):
            turns = turns[:-1]  # This call has not reached session/prompt yet.
        if any(not turn.model for turn in turns):
            return False
        native = [turn for turn in turns if turn.model.startswith("devin:")]
        safe_errors = {
            "Devin 未确认加载 Fusion 执行前保护；未发送模型请求。请更新兼容的 CLI。",
            "Devin 未确认加载 Fusion 执行前保护；未发送模型请求。请检查 Hook/Python 启动配置及 CLI 兼容性。",
            "Fusion ACP 工具桥未就绪；未发送模型请求。请检查 Python/MCP 启动配置。",
        }
        return bool(native) and all(
            turn.status == "failed" and turn.error in safe_errors for turn in native
        )

    def arm_idle(self) -> None:
        if (
            self.persist_session
            and self.can_load
            and self._idle_timer is None
            and self.client is not None
            and self.client.running
            and not self.active
            and not self.host._close_requested
        ):
            self._idle_timer = asyncio.get_running_loop().call_later(
                ACP_WARM_SECONDS, self._idle_due
            )

    def _cancel_idle(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _idle_due(self) -> None:
        self._idle_timer = None
        if not self.active and not self.host.busy and not self.host._close_requested:
            self._start_close()

    def _exited(self, client: Any, error: BaseException) -> None:
        if self.client is client and not self.active:
            log.warning("Fusion ACP disconnected (pid %s); releasing its bridge", client.pid)
            self._start_close()

    async def _open(self) -> None:
        self._cancel_idle()
        if self._closing_task is not None:
            await asyncio.shield(self._closing_task)
        source = source_for(getattr(self.host, "running_model", "") or self.host.model)
        engine = getattr(self.host.manager, source.engine, None) if source is not None else None
        if engine is None or not engine.enabled:
            raise ChatGPTError("ACP 当前不可用；未选择替代模型。", code="fusion_acp")
        if self.client is not None and self.client.running:
            return
        profile = engine.guarded_profile
        self.runner = profile.create_runner(self)
        root = self.host.manager.root.resolve() / "fusion-acp" / self.host.session_id
        cwd = self.host.project if profile.project_directory else root
        if self.server is None:
            self.credential = secrets.token_urlsafe(32)
            self.server = await asyncio.start_server(self._http, "127.0.0.1", 0, limit=16_384)
        port = self.server.sockets[0].getsockname()[1]
        env = profile.environment
        env.update(
            {
                ADDRESS: f"http://127.0.0.1:{port}/",
                AUTH: self.credential,
                "PYTHONPATH": str(PACKAGE_ROOT),
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        try:
            await self.runner.start_process(
                profile,
                root=root,
                cwd=cwd,
                environment=env,
                configuration=profile.configuration(tool_free=self.tool_free),
                acp_args=profile.summary_args if self.tool_free else self.acp_args,
                on_notification=self._notify,
                on_request=self._request,
                on_exit=self._exited if self.persist_session else None,
            )
        except GuardedSessionError as error:
            if error.reason == "config_path":
                raise ChatGPTError(
                    "ACP 受控配置路径包含链接，已拒绝启动。", code="fusion_acp_guard"
                ) from error
            if error.reason == "binary":
                raise ChatGPTError(
                    "找不到 Devin CLI；未选择替代模型。", code="fusion_acp"
                ) from error
            if error.reason == "closing":
                raise ChatGPTError("应用正在退出，未启动 ACP。", code="fusion_acp") from error
            raise
        # The private address/credential are inherited from the ACP process, never sent in persistable MCP config.
        bridge_env = {key: env[key] for key in ("PYTHONPATH", "PYTHONUTF8", "PYTHONIOENCODING")}
        # A public generation defeats the CLI's cached MCP description: each process must prove live bridge access.
        mcp = [
            {
                "name": SERVER,
                "command": console_python(),
                "args": ["-m", "core.fusion.acp_server", "--generation", uuid.uuid4().hex],
                "env": [{"name": key, "value": value} for key, value in bridge_env.items()],
            }
        ]
        saved = self.host.saved.origin.get("fusionAcp", {})
        if not isinstance(saved, dict):
            raise ChatGPTError("ACP 原生会话记录损坏，未重新创建。", code="fusion_acp")
        if "promptAttempted" in saved and not isinstance(saved["promptAttempted"], bool):
            raise ChatGPTError("ACP 请求检查点损坏，未继续。", code="fusion_acp")
        try:
            state = await self.runner.open_session(
                cwd, mcp, saved, replace_empty=self._never_prompted(saved)
            )
        except GuardedSessionError as error:
            if error.reason == "lost":
                raise ChatGPTError(
                    "Devin 原生会话已不可用，可能有请求已执行；原记录保留，未自动重放。请先检查执行证据。",
                    code="fusion_acp_context",
                ) from error
            if error.reason == "session":
                raise ChatGPTError(
                    "ACP 原生会话记录损坏，未重新创建。", code="fusion_acp"
                ) from error
            if error.reason == "empty_session":
                raise ChatGPTError(
                    "ACP 没有返回原生会话，未自动重试。", code="fusion_acp"
                ) from error
            raise
        if self.persist_session:
            self.host.saved.origin["fusionAcp"] = state
            # Bind the real native session id before any retained-text write.
            self.host.archive_mirror.require_synced("交接")
            await self.host.checkpoints.durable(required=True)

    async def run(
        self,
        tools: Any,
        watcher: Any,
        history: list[dict[str, Any]],
        sent: str,
        attachments: Any,
        instructions: str,
        *,
        steps_used: int = 0,
    ) -> TurnEnd:
        from core.session.meter.token_count import Tokens
        from core.provider.inference import Usage

        self.tools, self.watcher, self.history = tools, watcher, history
        self.dispatcher = ToolDispatcher(tools, watcher, instructions=instructions)
        self.steps, self.boundary, self.violation = steps_used, "", ""
        self.reported = False
        watcher.begin_step()  # A new prompt: per-request answer staging resets (item ids are per run).
        self._usage.clear()
        self._native_calls.clear()
        self._native_tools.clear()
        self._native_finished.clear()
        self._native_messages.clear()
        requested = False
        turn = self.host._turn
        receipt = self.host.slot.dispatch
        previous = self.host.saved.origin.get("fusionAcp", {})
        resuming = (
            isinstance(previous, dict)
            and bool(previous.get("session"))
            and (
                self.client is None
                or not self.client.running
                or self._closing_task is not None
                and not self._closing_task.done()
            )
        )
        fusion = self.host.active_team or getattr(self.host._fusion_parent, "active_team", None)
        if fusion is not None and fusion.registry.policy.max_tokens:
            raise ChatGPTError(
                "旧会话的 Token 上限无法约束 ACP；请新建无固定 Token 上限的 Fusion 会话。",
                code="fusion_acp",
            )
        selected = self.host.slot.model or self.host.model
        source = source_for(selected)
        model = selected.removeprefix(source.prefix) if source is not None else selected
        reasoning = self.host.slot.reasoning if self.host.slot.model else self.host.reasoning
        try:
            await self._open()
            try:
                await self.runner.configure(model, reasoning, mode=self.runner.profile.mode)
            except GuardedSessionError as error:
                if error.reason == "model":
                    raise ChatGPTError(
                        "ACP 未确认所选模型；未使用默认模型继续。", code="fusion_acp"
                    ) from error
                if error.reason == "reasoning":
                    raise ChatGPTError("ACP 未确认推理档位。", code="fusion_acp") from error
                raise
            saved = self.host.saved.origin["fusionAcp"]
            upto = saved.get("upto", 0)
            if (
                isinstance(upto, bool)
                or not isinstance(upto, int)
                or not 0 <= upto <= len(self.host.saved.items)
            ):
                raise ChatGPTError("ACP 上下文检查点损坏，未继续。", code="fusion_acp")
            from core.harness import compact

            record = self.host.saved.compaction
            # Checkpoints are log offsets, not offsets into the compacted view. Never serialize image data or
            # encrypted reasoning into a tool-output file, and never bypass the summary when crossing its boundary.
            prior = (
                compact.view_of(self.host.saved.items[:-1], record)
                if record and upto < int(record.get("upto") or 0)
                else self.host.saved.items[upto:-1]
            )
            carried = "\n\n".join(
                compact.render_parts(
                    [
                        item
                        for item in prior
                        if not item.get("wc_context_update") and not item.get("wc_context_refresh")
                    ]
                )
            )
            if len(carried) > 60_000:
                references = []
                try:
                    for piece in compact.pieces(carried, 200_000):
                        references.append(await asyncio.to_thread(self.host._outputs.put, piece))
                except OSError as error:
                    raise ChatGPTError(
                        "上下文交接证据无法保存，未发送请求；原历史保留，请先压缩后重试。",
                        code="fusion_acp_context",
                    ) from error
                carried = (
                    "Read these retained prior-conversation parts in order with read_output:\n"
                    + "\n".join(references)
                )
            bridge_rules, tool_index = bridge_prompt(tools.declarations())
            compact_prompt = (
                turn is not None
                and turn.user_block is not None
                and turn.user_block.text.strip() == "/compact"
            )

            async def before_send():
                nonlocal requested
                receipt.ensure_current()
                saved["promptAttempted"] = True
                await self.host.checkpoints.durable(required=True)
                receipt.enter()
                self.host._unsent_prompt = ""
                self.host._check_fusion_title_source(native_account=self.account)
                self.active = True
                requested = True
                if turn is not None:
                    self._prompt_turn_id = turn.id
                self.host._changed()

            result, instruction_state = await self.runner.run_prompt(
                saved,
                instructions=instructions,
                sections=self.host.saved.prompt.get("sections") or {"instructions": instructions},
                bridge=bridge_rules,
                tool_index=tool_index,
                prior=carried,
                sent=sent,
                attachments=attachments,
                compact=compact_prompt,
                before_send=before_send,
            )
            # The reused session's notifications do not reliably identify this prompt. Its reply does.
            acknowledged = isinstance(result, dict) and isinstance(result.get("stopReason"), str)
            if acknowledged:
                report_acceptance()
            self._flush()
            self._flush_snapshots()
            if acknowledged:
                if instruction_state is not None:
                    saved["instructionsSent"] = instruction_state
                saved["upto"] = len(self.host.saved.items)
                await self.host.checkpoints.durable(required=True)
            if self.violation:
                raise ChatGPTError(self.violation, code="fusion_acp_guard")
            if result.get("stopReason") not in ("end_turn", "cancelled"):
                raise ChatGPTError("ACP 未正常结束，未自动重放。", code="fusion_acp")
            if result.get("stopReason") == "cancelled" and not self.boundary:
                raise ChatGPTError("ACP 回合中断，未自动重放。", code="fusion_acp")
            if not self.reported and not self.boundary:
                raise ChatGPTError("ACP 没有返回报告。", code="fusion_acp_no_report")
            return TurnEnd(self.boundary or "done", steps=self.steps)
        except BaseException:
            if resuming and not requested and turn is not None and self._prompt_turn_id != turn.id:
                self.host._unsent_prompt = turn.id
            await self.close()
            raise
        finally:
            self.active = False
            self._flush()
            self._flush_snapshots()
            if requested and fusion is not None:
                # ACP reports whole-prompt totals, not the first native model request's input.
                fusion.metrics.request(self.host.session_id, bool(self._usage))
            if self._usage:
                tokens = Tokens()
                for more in self._usage.values():
                    tokens = tokens.plus(more)
                self.host._add_usage(
                    Usage(
                        input_tokens=tokens.input_tokens
                        + tokens.cache_read_tokens
                        + (tokens.cache_creation_tokens or 0),
                        output_tokens=tokens.output_tokens,
                        cached_tokens=tokens.cache_read_tokens,
                        cache_write_tokens=tokens.cache_creation_tokens,
                    ),
                    measures_context=False,
                )
            elif requested and fusion is not None:
                fusion.registry.unmetered = fusion.registry.had_unknown = True
                fusion.checkpoint()
            self.watcher = None

    def _start_close(self) -> asyncio.Task[None]:
        self._cancel_idle()
        if self._closing_task is None or self._closing_task.done():
            self._closing_task = asyncio.create_task(self._close_transport())
            self._closing_task.add_done_callback(self._closed)
        return self._closing_task

    @staticmethod
    def _closed(task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            log.error("Fusion ACP transport cleanup failed", exc_info=error)

    async def close(self) -> None:
        await asyncio.shield(self._start_close())

    async def _close_transport(self) -> None:
        self.active = False
        for task in list(self._connections):
            task.cancel()
        if self._connections:
            await asyncio.gather(*list(self._connections), return_exceptions=True)
        try:
            if self.runner is not None:
                await self.runner.close_process()
            if self._steering_tasks:
                await asyncio.gather(*list(self._steering_tasks), return_exceptions=True)
        finally:
            if self.server is not None:
                self.server.close()
                await self.server.wait_closed()
                self.server = None
            if self._cancel is not None:
                await asyncio.gather(self._cancel, return_exceptions=True)
                self._cancel = None
            for task in list(self._connections):
                task.cancel()
            if self._connections:
                await asyncio.gather(*list(self._connections), return_exceptions=True)
