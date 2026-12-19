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
import json
import logging
import secrets
import uuid
from typing import Any

from core.error.base import WittyError
from core.fusion.budget.step import HANDOFF_SECONDS
from core.fusion.errors import WittyFusionError
from core.provider.contracts import GuardedRunner, GuardedState, GuardedToolCall
from core.provider.inference import CallDone, Finished
from core.run_state import SteerOutcome
from core.provider.sources import source_for
from core.fusion.native.tool_bridge import (
    ADDRESS,
    AUTH,
    HandoffBridge,
    MCP_LIST,
    MCP_WRAPPERS,
    PREFIX,
    SERVER,
    bridge_prompt,
    open_bridge,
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
from core.harness.attempt import RunHandle, report_acceptance
from core.harness.result import TurnEnd
from core.python_process import PACKAGE_ROOT, console_python

log = logging.getLogger(__name__)
ACP_WARM_SECONDS = 300.0


class AcpRun(GuardedState):
    def __init__(self, host: Any, *, extensions: Any = None) -> None:
        super().__init__(extensions=extensions)
        self.runner: GuardedRunner | None = None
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
        self._execution: RunHandle[None] | None = None
        self._prompt_timeout: asyncio.Timeout | None = None
        self._review: asyncio.Task[None] | None = None
        self._idle_timer: asyncio.TimerHandle | None = None
        self._closing_task: asyncio.Task[None] | None = None
        self._prompt_turn_id = ""
        self._stopped_binding = None
        self._handoff: HandoffBridge | None = None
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
        turn, watcher = self.host.current_turn, self.watcher
        if not self.active or watcher is None or not watcher.current:
            return SteerOutcome(False, over=True)
        if not self.can_steer:
            return SteerOutcome(False, reason="steer.unsupported")
        outcome = self.host.steering.submit(
            turn,
            text,
            attachments,
            transcript=self.host.transcript,
            encode=encode,
            changed=self.host.changed,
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
                raise WittyFusionError("fusion.native.steer_unknown")
            await admitted()

        def rejected(error):
            self.host.steering.return_input(turn, steer, self.host.transcript)
            self.host.transcript.add_notice(
                self.host.manager.present(
                    "steer.returned" if error is None else "steer.rejected", failure=error
                ),
                failure=error,
            )
            self.host.notify("steer")

        def retracting():
            self.host.transcript.mark_steer_retracting(turn, steer.ref)
            self.host.changed()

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
            self.host.changed()
            return SteerOutcome(False, over=True)

        async def deliver():
            try:
                await request
            except asyncio.CancelledError:
                raise
            except Exception:
                self.violation = "fusion.native.steer_unknown"
                self._stop()
                failure = WittyFusionError(self.violation)
                self.host.transcript.add_notice(
                    self.host.manager.present("session.failure", failure=failure), failure=failure
                )
                self.host.changed()

        task = self.host.spawn(deliver())
        self._steering_tasks.add(task)
        task.add_done_callback(self._steering_tasks.discard)
        return outcome

    async def retract_input(self, input_id):
        return await self.runner.retract_input(input_id) if self.runner is not None else False

    async def dispatch(self, method: str, params: Any) -> Any:
        if self._handoff is not None:
            return self._handoff.dispatch(method, params, active=self.active)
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
            if self._review is not None:
                await self._review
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
                await self.watcher.refresh_fusion_context(self.history)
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
                self.violation = "fusion.native.checkpoint"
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
            else:
                self._check_steps()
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

    def _check_steps(self) -> None:
        if (
            not self.boundary
            and self._execution is not None
            and self._execution.step_ceiling is not None
            and self.steps >= self.host.turn_step_limit()
        ):
            self.boundary = "step_limit"
            self._stop()

    def _time_limit(self) -> None:
        if not self.boundary:
            self.boundary = "time_limit"
            self._stop()

    def _stop(self) -> None:
        if (
            self._execution is not None
            and self._prompt_timeout is not None
            and self.boundary in ("step_limit", "time_limit", "token_limit")
        ):
            if self._execution.budget_stop_at is None:
                self._execution.budget_stop_at = asyncio.get_running_loop().time()
            if not self._prompt_timeout.expired():
                self._prompt_timeout.reschedule(self._execution.budget_stop_at + HANDOFF_SECONDS)
        if (
            self.client is not None
            and self.session
            and (self._cancel is None or self._cancel.done())
        ):
            self._cancel = asyncio.create_task(self.runner.cancel_prompt())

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
        return self.tools is not None and (
            target == MCP_LIST
            or (target.startswith(PREFIX) and self.tools.known(target.removeprefix(PREFIX)))
        )

    def _native_row(self, described: GuardedToolCall) -> Call:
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
            self.steps += 1
            outcome = Outcome(
                described.output,
                described.status == "error",
                diffs=described.diffs,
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
            if completed := getattr(self.watcher, "tool_completed", None):
                review = completed(
                    call, outcome, kind=described.kind, native=self._native_calls[described.call_id]
                )
                if self.watcher.finish_requested() == "observer":
                    self.boundary = "observer"
                    self._stop()
                elif review and (self._review is None or self._review.done()):
                    self._review = asyncio.create_task(self._review_calls(review))
            self._check_steps()
        return call

    async def _review_calls(self, review) -> None:
        # The ACP receive loop must remain free to process replies, including session/cancel.
        await review()
        if self.active and self.watcher.finish_requested() == "observer":
            self.boundary = "observer"
            self._stop()

    def _notify(self, method: str, params: Any) -> None:
        if (
            not self.active
            or not isinstance(params, dict)
            or params.get("sessionId") != self.session
        ):
            return
        update = self.runner.update(method, params)
        if update is None:
            left = self._execution.tokens_left if self._execution is not None else None
            if (
                left is not None
                and not self.boundary
                and (used := self.prompt_usage())
                and used.tokens().total >= left
            ):
                self.boundary = "token_limit"
                self._stop()
            return
        kind = update.get("sessionUpdate")
        if self._handoff is not None:
            if kind in ("tool_call", "tool_call_update"):
                if not self._handoff.target(self.runner, update) and update.get("status") in (
                    "completed",
                    "failed",
                ):
                    self._handoff.invalid = True
            return
        if kind in ("agent_message", "agent_thought"):
            self._flush()
            text = update["text"]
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
            self.watcher.notice(update["text"])
        elif kind in ("agent_message_chunk", "agent_thought_chunk"):
            text = update.get("content", {}).get("text", "")
            self.append_chunk("text" if kind == "agent_message_chunk" else "thinking", text)
        elif kind in ("tool_call", "tool_call_update"):
            call_id = update.get("toolCallId")
            if isinstance(call_id, str):
                merged = self.runner.merge_call(self._native_calls.get(call_id, {}), update)
                self._native_calls[call_id] = merged
                described = self.runner.describe_call(merged)
                name = described.wire_name
                if private_mcp_name(name, merged.get("rawInput")):
                    return
                if name in MCP_WRAPPERS and merged.get("rawInput") is None:
                    return
                self._native_row(described)
        elif kind == "usage_update":
            used, size = update.get("used"), update.get("size")
            if isinstance(used, int) and isinstance(size, int):
                self.host.report_native_context(used, size)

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
        if self._review is not None:
            await self._review
        if self._handoff is not None:
            if (
                self.active
                and method == "session/request_permission"
                and isinstance(params, dict)
                and params.get("sessionId") == self.session
                and isinstance(params.get("toolCall"), dict)
                and self._handoff.target(self.runner, params["toolCall"])
            ):
                return self.runner.permission(params.get("options", []))
            self._handoff.invalid = True
            return self.runner.permission()
        if not (
            method == "session/request_permission"
            and self.active
            and not self.violation
            and not self.boundary
            and isinstance(params, dict)
            and params.get("sessionId") == self.session
        ):
            return self.runner.permission()
        incoming = params.get("toolCall")
        if not isinstance(incoming, dict) or not isinstance(incoming.get("toolCallId"), str):
            return self.runner.permission()
        call_id = incoming["toolCallId"]
        info = self.runner.merge_call(self._native_calls.get(call_id, {}), incoming)
        self._native_calls[call_id] = info
        described = self.runner.describe_call(info)
        name = described.wire_name
        private = self._allows_target(private_mcp_name(name, info.get("rawInput")))
        if not private:
            if self.watcher is None or not self.watcher.current:
                return self.runner.permission()
            call = self._native_row(described)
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
                    return self.runner.permission()
                if self.tools.native_check(call, spec).verdict == DENY:
                    return self.runner.permission()
                if answer == "proceed_always":
                    self.tools.remember_native(call, spec)
            elif verdict.verdict != ALLOW:
                return self.runner.permission()
            await self.host.checkpoints.durable(required=True)
        return self.runner.permission(params.get("options", []))

    def _never_prompted(self, saved: dict[str, Any]) -> bool:
        if type(saved.get("upto", 0)) is not int or saved.get("upto", 0) != 0:
            return False
        if "promptAttempted" in saved:
            return saved["promptAttempted"] is False
        # Older failed guard handshakes predate the durable prompt-attempt marker.
        turns = getattr(self.host.saved, "turns", [])
        if self.host.current_turn is not None and turns and turns[-1].status == "running":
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
            self.can_load
            and self._idle_timer is None
            and self.client is not None
            and self.client.running
            and not self.active
            and not self.host.close_requested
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
        if not self.active and not self.host.busy and not self.host.close_requested:
            self._start_close()

    def _exited(self, client: Any, error: BaseException) -> None:
        if self.client is client and not self.active:
            log.warning("Fusion ACP disconnected (pid %s); releasing its bridge", client.pid)
            self._start_close()

    async def _open(self, *, handoff_binding: tuple[str, str | None] | None = None) -> None:
        self._cancel_idle()
        if self._closing_task is not None:
            await asyncio.shield(self._closing_task)
        source = source_for(getattr(self.host, "running_model", "") or self.host.model)
        engine = getattr(self.host.manager, source.engine, None) if source is not None else None
        if engine is None or not engine.enabled:
            raise WittyFusionError("fusion.native.unavailable", sent="no")
        if self.client is not None and self.client.running:
            return
        profile = engine.guarded_profile
        self.runner = profile.create_runner(self)
        self.mode = profile.mode
        root = self.host.manager.root.resolve() / "fusion-acp" / self.host.session_id
        cwd = self.host.project if profile.project_directory else root
        if self.server is None:
            self.credential = secrets.token_urlsafe(32)
            self.server = await open_bridge(self.credential, self.dispatch, self._connections)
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
        await self.runner.start_process(
            profile,
            root=root,
            cwd=cwd,
            environment=env,
            configuration=profile.configuration(),
            on_notification=self._notify,
            on_request=self._request,
            on_exit=self._exited,
        )
        # The private address/credential are inherited from the ACP process, never sent in persistable MCP config.
        bridge_env = {key: env[key] for key in ("PYTHONPATH", "PYTHONUTF8", "PYTHONIOENCODING")}
        # A public generation defeats the CLI's cached MCP description: each process must prove live bridge access.
        mcp = [
            {
                "name": SERVER,
                "command": console_python(),
                "args": ["-m", "core.fusion.native.tool_bridge", "--generation", uuid.uuid4().hex],
                "env": [{"name": key, "value": value} for key, value in bridge_env.items()],
            }
        ]
        saved = self.host.saved.origin.get("fusionAcp", {})
        if not isinstance(saved, dict):
            raise WittyFusionError("fusion.native.context", sent="no")
        if "promptAttempted" in saved and not isinstance(saved["promptAttempted"], bool):
            raise WittyFusionError("fusion.native.context", sent="no")
        if handoff_binding is not None:
            if (saved.get("session"), self.account) != handoff_binding:
                raise WittyFusionError("fusion.native.context", sent="no")
            await self.runner.open_session(cwd, mcp, saved, replace_empty=False)
            return
        state = await self.runner.open_session(
            cwd, mcp, saved, replace_empty=self._never_prompted(saved)
        )
        self.host.saved.origin["fusionAcp"] = state
        # Bind the real native session id before any retained-text write.
        self.host.archive_mirror.require_synced()
        await self.host.checkpoints.durable(required=True)

    @contextlib.asynccontextmanager
    async def handoff_stream(self, declaration):
        """Load the acknowledged session with a one-tool bridge. Recheck the new handshake."""
        binding, self._stopped_binding = self._stopped_binding, None
        name = declaration["name"]
        if not binding or not self.runner.forced_prompt(SERVER, name):
            yield None
            return
        session, model, reasoning, account = binding
        bridge = self._handoff = HandoffBridge(declaration)
        try:
            await self._open(handoff_binding=(session, account))
            submit = self.runner.forced_prompt(SERVER, name)
            if not submit or self.session != session:
                yield None
                return
            await self.runner.configure(model, reasoning, mode=self.mode)
            self.usage_by_message.clear()

            async def stream(body):
                self.active = True
                try:
                    result = await submit(
                        body["instructions"] + "\n" + body["input"][-1]["content"][0]["text"]
                    )
                finally:
                    self.active = False
                if (
                    bridge.call
                    and not bridge.invalid
                    and isinstance(result, dict)
                    and result.get("stopReason") == "end_turn"
                ):
                    ident, args = bridge.call
                    yield CallDone(ident, ident, name, json.dumps(args))
                yield Finished(self.prompt_usage())

            yield stream
        finally:
            try:
                await self.close()
            finally:
                self._handoff = None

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
        self._stopped_binding = None
        self.tools, self.watcher, self.history = tools, watcher, history
        self.dispatcher = ToolDispatcher(tools, watcher, instructions=instructions)
        self.steps, self.boundary, self.violation = steps_used, "", ""
        self.reported = False
        watcher.begin_step()  # A new prompt: per-request answer staging resets (item ids are per run).
        self.usage_by_message.clear()
        self._native_calls.clear()
        self._native_tools.clear()
        self._native_finished.clear()
        self._native_messages.clear()
        requested = False
        turn = self.host.current_turn
        handle = self.host.execution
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
        fusion = self.host.active_team or getattr(self.host.fusion_parent, "active_team", None)
        selected = self.host.slot.model or self.host.model
        source = source_for(selected)
        model = selected.removeprefix(source.prefix) if source is not None else selected
        reasoning = self.host.slot.reasoning if self.host.slot.model else self.host.reasoning
        try:
            await self._open()
            await self.runner.configure(model, reasoning, mode=self.mode)
            saved = self.host.saved.origin["fusionAcp"]
            upto = saved.get("upto", 0)
            if (
                isinstance(upto, bool)
                or not isinstance(upto, int)
                or not 0 <= upto <= len(self.host.saved.items)
            ):
                raise WittyFusionError("fusion.native.context", sent="no")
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
                        references.append(await asyncio.to_thread(self.host.outputs.put, piece))
                except OSError as error:
                    raise WittyFusionError("fusion.native.handoff", sent="no") from error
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
                self.host.unsent_prompt = ""
                self.host.check_fusion_title_source(native_account=self.account)
                self.active = True
                self._execution = handle
                if handle is not None:
                    handle.stop_prompt = self._time_limit
                requested = True
                if turn is not None:
                    self._prompt_turn_id = turn.id
                self.host.changed()

            try:
                async with asyncio.timeout(None) as self._prompt_timeout:
                    result, instruction_state = await self.runner.run_prompt(
                        saved,
                        instructions=instructions,
                        sections=self.host.saved.prompt.get("sections")
                        or {"instructions": instructions},
                        bridge=bridge_rules,
                        tool_index=tool_index,
                        prior=carried,
                        sent=sent,
                        attachments=attachments,
                        compact=compact_prompt,
                        before_send=before_send,
                    )
            except (TimeoutError, WittyError):
                if (
                    self.boundary not in ("step_limit", "time_limit", "token_limit")
                    or self.violation
                ):
                    raise
                # No stop receipt: close the process without advancing the acknowledged log offset.
                await self.close()
                return TurnEnd(self.boundary, steps=self.steps)
            finally:
                self._prompt_timeout = None
                if handle is not None:
                    handle.stop_prompt = None
            if self._review is not None:
                await self._review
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
                raise WittyFusionError(self.violation, sent="yes")
            self.runner.finish(result, reported=self.reported, stopped=bool(self.boundary))
            if (
                not self.boundary
                and handle is not None
                and handle.tokens_left is not None
                and self.prompt_usage() is None
            ):
                self.boundary = "token_limit"
            if self.boundary in ("step_limit", "time_limit", "token_limit"):
                # A continuation must prove it can load the archived id, not reuse a warm process.
                if acknowledged:
                    self._stopped_binding = self.session, model, reasoning, self.account
                await self.close()
            return TurnEnd(self.boundary or "done", steps=self.steps)
        except BaseException:
            if resuming and not requested and turn is not None and self._prompt_turn_id != turn.id:
                self.host.unsent_prompt = turn.id
            await self.close()
            raise
        finally:
            self.active = False
            if self._review is not None:
                self._review.cancel()
                await asyncio.gather(self._review, return_exceptions=True)
                self._review = None
            self._flush()
            self._flush_snapshots()
            usage = self.prompt_usage()
            self._execution = None
            if requested and handle is not None:
                handle.record_usage(usage.tokens().total if usage is not None else None)
            if requested and fusion is not None:
                fusion.metrics.request(self.host.session_id, usage is not None)
            if usage is not None:
                self.host.add_usage(usage, measures_context=False)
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
