# --------------------------------------------------------------------------
# Info      :   Optional Factory CLI integration, using its documented stream-jsonrpc wire…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-13
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import base64
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any
import uuid

from core.session.meter.context import ContextState
from core.prompt.context_envelope import wrap
from core.provider.process_errors import EngineRpcError
from core.harness import rating
from core.harness.attempt import RunHandle, start_turn
from core.provider.inference import Usage
from core.extension.hooks import PromptContext, PromptEvent
from core.prompt.interaction import (
    ActionView,
    OptionView,
    QuestionView,
    OPTION_LABELS,
    UNSUPPORTED_OPTIONS,
)
from core.session.state import LiveSettings, SessionState, SteerOutcome
from core.session.transcript import Transcript
from core.session.turn import Turn, TurnStatus
from core.session.meter.token_count import Tokens

from core.provider.factory import FactoryLink
from core.provider.factory_history import _mapping, _text, apply_content, replay

if TYPE_CHECKING:
    from core.provider.factory_engine import FactoryEngine


@dataclass(eq=False)
class FactoryController:
    manager: FactoryEngine
    project: Path
    model: str = ""
    reasoning: str = ""
    autonomy: str = "off"
    mode: str = "auto"
    transcript: Transcript = field(default_factory=Transcript)
    handoff: Any = None
    session_id: str = ""
    saved_title: str = ""
    state: SessionState = SessionState.OPENING
    active_at: float = field(default_factory=time.time)
    used_at: float = field(default_factory=time.time)
    created_at: float = field(default_factory=time.time)
    context: ContextState = field(default_factory=ContextState)
    last_error: str = ""
    eviction_notice: str = ""
    run: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    _usage: Tokens | None = None
    _usage_models: dict = field(default_factory=dict)
    _rating_usage: Tokens | None = None
    _offered_design: str = ""
    _approved_design: str = ""
    _pending: dict = field(default_factory=dict)
    _tasks: set = field(default_factory=set)
    _client: Any = None
    _link: FactoryLink | None = None
    _history_loaded: bool = False
    _close_requested: bool = False
    _turn_model: str = ""
    _turn_usage: Tokens | None = None
    history_ready: bool = False
    _submitted_turn: Turn | None = None
    execution: RunHandle[None] | None = None
    _submitted: asyncio.Event | None = None
    _terminal: asyncio.Event | None = None
    _message_id: str = ""
    engine = "factory"

    @property
    def title(self):
        return self.transcript.title or self.saved_title or "新会话"

    @property
    def busy(self):
        return self.state is SessionState.RUNNING

    @property
    def is_open(self):
        return self.state is not SessionState.CLOSED and not self._close_requested

    def _spawn(self, coroutine):
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _remember(self):
        if not self.session_id or not self.history_ready or not self._history_loaded:
            return
        self.manager.index.save(
            self.session_id,
            {
                "title": self.title,
                "project": str(self.project),
                "modified": self.active_at,
                "created": self.created_at,
                "model": self.model,
                "usage": self._usage.to_json() if self._usage else None,
                "models": {k: v.to_json() for k, v in self._usage_models.items()},
            },
        )

    def _changed(self, kind="transcript"):
        if self._terminal is not None and not self.busy:
            self._terminal.set()
        if self.execution is not None:
            self.execution.emit(kind, self.state.value if kind == "state" else None)
        self.manager._notify(self, kind)

    def live_settings(self):
        return LiveSettings(self.model, self.reasoning, self.autonomy, self.mode)

    def usage_series(self):
        series = {"self": self._usage} if self._usage is not None else {}
        if self._rating_usage is not None:
            series["rating"] = self._rating_usage
        return series

    def usage_model_series(self):
        return {f"model:{model}": (model, tokens) for model, tokens in self._usage_models.items()}

    def servers(self):
        commands = []
        if self.manager.memory is not None:
            command = self.manager.memory.server_for(self.engine, self.project, self.run)
            if command is not None:
                commands.append(command)
        if self.manager.connections is not None:
            commands.extend(self.manager.connections.mcp_commands(self.project))
        return [
            {"name": c.name, "command": c.command, "args": list(c.args), "env": c.env}
            for c in commands
        ]

    async def open(self, resume=False):
        self._history_loaded = False
        self.state = SessionState.OPENING
        self._changed("state")
        link = self._link = FactoryLink(
            current=lambda: self._link is link
            and self.is_open
            and self.state is not SessionState.DEAD,
            notify=self._notification,
            request=self._request,
            lost=self._lost,
        )
        try:
            client = self.manager.client(
                str(self.project),
                on_notification=link.notification,
                on_request=link.request,
                on_exit=link.exit,
            )
            self._client = client
            await client.start()
            if resume:
                result = await client.request(
                    "droid.load_session",
                    {"sessionId": self.session_id, "mcpServers": self.servers()},
                    timeout=60,
                )
            else:
                params = {
                    "machineId": "wittycode",
                    "cwd": str(self.project),
                    "mcpServers": self.servers(),
                    "autonomyLevel": self.autonomy,
                    "interactionMode": "spec" if self.mode == "spec" else "auto",
                }
                if self.model:
                    params["modelId"] = self.model
                if self.reasoning:
                    params["reasoningEffort"] = self.reasoning
                result = await client.request("droid.initialize_session", params, timeout=60)
            if not link.current():
                await client.close()
                return
            result = _mapping(result)
            if not resume:
                self.session_id = _text(result.get("sessionId"))
                if not self.session_id:
                    raise RuntimeError("Factory 没有返回会话 ID。")
            elif result.get("sessionId", self.session_id) != self.session_id:
                raise RuntimeError("Factory 返回的会话 ID 与恢复目标不符。")
            self._learn(_mapping(result.get("settings")))
            self.transcript.title = (
                _text(_mapping(result.get("session")).get("title")) or self.saved_title
            )
            if resume:
                self.history_ready = (
                    replay(self.transcript, _mapping(result.get("session")).get("messages", []))
                    or self.history_ready
                )
            self._usage = (
                Tokens.of(_mapping(result.get("session")).get("tokenUsage")) or self._usage
            )
            self._history_loaded = True
            self.state = SessionState.READY
            self._remember()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.last_error = f"Factory 连接失败：{error}"
            self.state = SessionState.DEAD if resume else SessionState.CLOSED
            self.transcript.add_error(self.last_error, recoverable=resume)
            if self._client is not None:
                await self._client.close()
        self._changed("state")

    def _learn(self, settings):
        actual = _text(settings.get("modelId"))
        if self.busy and actual and actual != self.model:
            self._turn_model = (
                ""  # A mixed turn has no trustworthy per-call split; leave it unassigned.
            )
        self.model = actual or self.model
        self.reasoning = _text(settings.get("reasoningEffort")) or self.reasoning
        self.autonomy = _text(settings.get("autonomyLevel")) or self.autonomy
        self.mode = _text(settings.get("interactionMode")) or self.mode
        self.transcript.model = self.model

    def _notification(self, method, params):
        if self._close_requested or method != "droid.session_notification":
            return
        params = _mapping(params)
        if params.get("sessionId") and params["sessionId"] != self.session_id:
            return
        event = _mapping(params.get("notification"))
        kind = event.get("type")
        if kind == "session_title_updated":
            self.transcript.title = " ".join(_text(event.get("title")).split())[:200]
            self._remember()
        elif kind == "settings_updated":
            self._learn(_mapping(event.get("settings")))
        elif kind == "session_token_usage_changed":
            self._usage = (
                Tokens.of(event.get("inclusiveTokenUsage") or event.get("tokenUsage"))
                or self._usage
            )
            latest = _mapping(event.get("lastCallTokenUsage"))
            if latest:
                used = sum(
                    int(latest.get(k) or 0)
                    for k in ("inputTokens", "cacheReadTokens", "outputTokens")
                )
                self.context = ContextState(used=used, window=self.context.window, model=self.model)
        turn = self.transcript.active_turn
        if turn is not None:
            raw = _mapping(event.get("message"))
            body = _mapping(raw.get("message")) or raw
            if self._message_id and (
                kind in ("assistant_text_delta", "thinking_text_delta", "tool_call", "tool_result")
                or kind == "create_message"
                and (body.get("role") == "assistant" or raw.get("id") == self._message_id)
                or kind == "agent_turn_completed"
                and event.get("reason") in ("completed", "spec_handoff")
            ):
                self._confirm_submission(turn)
            message = _text(event.get("messageId")) or "answer"
            index = event.get("blockIndex", 0)
            if kind == "assistant_text_delta":
                text = _text(event.get("textDelta"))
                if self.execution is not None:
                    self.execution.emit("text_delta", ((message, index), text))
                self.transcript.append_text(turn, message, index, text)
            elif kind == "thinking_text_delta":
                self.transcript.append_thinking(turn, message, index, _text(event.get("textDelta")))
            elif kind == "assistant_text_complete":
                self.transcript.end_text(turn, message, index)
            elif kind == "tool_call":
                tool = _mapping(event.get("toolUse"))
                if self.execution is not None:
                    self.execution.emit(
                        "tool_started", (_text(tool.get("id")), _text(tool.get("name")))
                    )
                apply_content(self.transcript, turn, message, [tool])
            elif kind == "create_message":
                raw = _mapping(event.get("message"))
                message_body = _mapping(raw.get("message")) or raw
                if message_body.get("role") == "assistant":
                    apply_content(
                        self.transcript,
                        turn,
                        _text(raw.get("id")) or message,
                        message_body.get("content", []),
                    )
            elif kind == "tool_result":
                item = self.transcript.ensure_tool(turn, _text(event.get("toolUseId")), "")
                self.transcript.record_result(
                    turn, item, event.get("content", ""), bool(event.get("isError"))
                )
            elif kind == "droid_working_state_changed":
                self.transcript.set_working_state(event.get("newState"))
            elif kind == "error":
                self.transcript.add_error(_text(event.get("message")) or "Factory 请求失败。")
            elif kind == "agent_turn_completed":
                self._usage = Tokens.of(event.get("cumulativeTokenUsage")) or self._usage
                counted = Tokens.of(event.get("tokenUsage"))
                if counted is not None and self.execution is not None:
                    self.execution.emit("usage", counted)
                if counted is not None and self._turn_model:
                    self._usage_models[self._turn_model] = self._usage_models.get(
                        self._turn_model, Tokens()
                    ).plus(counted)
                reason = event.get("reason")
                status = (
                    TurnStatus.DONE
                    if reason in ("completed", "spec_handoff")
                    else TurnStatus.INTERRUPTED
                    if reason in ("interrupted", "cancelled", "permission_rejected")
                    else TurnStatus.FAILED
                )
                if status is TurnStatus.FAILED:
                    self.transcript.add_error(f"Factory 未能完成本轮（{str(reason)[:100]}）。")
                self.transcript.finish_turn(turn, status, usage=counted)
                if status is TurnStatus.DONE:
                    self.handoff = None
                    if reason == "spec_handoff":
                        self._offered_design = rating.text_of(turn)
                    else:
                        self._schedule_rating(turn)
                self.state = SessionState.READY
                self.active_at = time.time()
                self._expire()
                self._remember()
        self._changed("state" if kind == "agent_turn_completed" else "transcript")

    def attachment_problem(self, attachments):
        info = self.manager.model_info(self.model)
        if info.get("noImageSupport") and any(a.kind == "image" for a in attachments):
            return "这个 Factory 模型不支持图片。"
        return None

    def _message(self, text, attachments):
        summary = getattr(self, "_switch_summary", False)
        hook = (
            PromptContext()
            if summary
            else self.manager.hooks.prompt(
                PromptEvent(
                    self.engine,
                    self.project,
                    text,
                    first=not any(
                        t.status is TurnStatus.DONE and t.user_block
                        for t in self.transcript.turns[:-1]
                    ),
                )
            )
        )
        preface = (
            self.manager.memory.brief_for(self.engine, self.project)
            if not summary
            and self.manager.memory is not None
            and hook
            and not self.transcript.turns[:-1]
            else ""
        )
        if self.handoff is not None:
            attachments = tuple(self.handoff.attachments) + tuple(attachments)
            text = self.handoff.prefix + "\n\n" + text
        params = {"messageId": uuid.uuid4().hex, "text": text + wrap(preface, hook.text)}
        images, files = [], []
        for item in attachments:
            if item.kind == "image":
                images.append(
                    {
                        "type": "base64",
                        "mediaType": item.media_type,
                        "data": base64.b64encode(item.data).decode("ascii"),
                    }
                )
            elif item.kind == "text":
                params["text"] += f"\n\nFile: {item.name}\n{item.text}"
            elif item.data:
                files.append(
                    {
                        "type": "base64",
                        "mediaType": "application/pdf",
                        "data": base64.b64encode(item.data).decode("ascii"),
                    }
                )
            elif item.parsed_text:
                params["text"] += f"\n\nFile: {item.name}\n{item.parsed_text}"
        if images:
            params["images"] = images
        if files:
            params["files"] = files
        return params

    async def summarize_binding(self, window: int, *, current) -> str:
        from core.harness.native_summary import summarize

        return await summarize(self, window, restricted="off", current=current)

    def send_prompt(self, text, attachments=()):
        if self.state is not SessionState.READY:
            return False
        self.state = SessionState.RUNNING
        self.used_at = self.active_at = time.time()
        self._turn_model, self._turn_usage = self.model, self._usage
        self._approved_design = self._offered_design if rating.confirms_design(text) else ""
        handoff = (
            (self.handoff.carried, self.handoff.truncated) if self.handoff is not None else None
        )
        turn = self.transcript.start_turn(
            "/compact" if getattr(self, "_switch_summary", False) else text,
            attachments,
            handoff=handoff,
        )
        self._message_id = ""
        submitted, terminal = asyncio.Event(), asyncio.Event()
        self._submitted, self._terminal = submitted, terminal
        self.execution = start_turn(
            self._spawn,
            lambda: self._drive_turn(turn, text, attachments, submitted, terminal),
            status=turn.result_status,
            cancel=lambda: self._request_turn_stop(turn),
            discard=lambda: self._discard_unstarted(turn),
        )
        self._changed("state")
        return True

    async def _drive_turn(
        self,
        turn: Turn,
        text: str,
        attachments: Any,
        submitted: asyncio.Event,
        terminal: asyncio.Event,
    ) -> None:
        """Keep the handle alive after the message receipt and until the native terminal event."""

        try:
            await self._send(turn, text, attachments)
        finally:
            submitted.set()
        await terminal.wait()

    def _request_turn_stop(self, turn: Turn) -> None:
        """Cancel only when the captured turn still owns the native session."""

        if self.transcript.active_turn is turn and not turn.stopping:
            self._spawn(self.interrupt())

    async def _discard_unstarted(self, turn: Turn) -> None:
        """Settle a stop before submission without sending anything to the CLI."""

        if self.transcript.active_turn is turn:
            self.transcript.abort_turn("本轮未发送，已停止。")
            self.state = SessionState.READY
            self._changed("state")

    def _schedule_rating(self, turn: Turn) -> None:
        """Schedule assessment only after a finished response, not at submission or Plan handoff."""

        if getattr(self, "_switch_summary", False) or self._close_requested:
            return
        delivery = rating.native_deliverable(turn, approved_design=self._approved_design)
        if delivery is not None and self._turn_model:
            self._spawn(self._rate_answer(turn, self._turn_model, delivery))
        if self._approved_design and delivery is not None:
            self._offered_design = ""

    async def _rate_answer(self, turn: Turn, model: str, delivery: rating.Deliverable) -> None:
        """Attach a late or failed rating only to the Factory turn that requested it."""

        def account(usage: Usage) -> None:
            """Keep auxiliary spend separate from Factory's native cumulative counter."""

            tokens = usage.tokens()
            self._rating_usage = (self._rating_usage or Tokens()).plus(tokens)
            self._usage_models[model] = self._usage_models.get(model, Tokens()).plus(tokens)

        stream = self.manager.rating_stream
        result = (
            await rating.evaluate_stream(
                lambda request: stream(self.project, request),
                model=model,
                delivery=delivery,
                on_usage=account,
            )
            if stream is not None
            else None
        )
        if not self._close_requested:
            self.transcript.add_turn_notice(turn, rating.render_note(result))
            self._changed()

    def prompt_submitted(self, turn: Turn | None) -> bool:
        return turn is not None and self._submitted_turn is turn

    def _confirm_submission(self, turn):
        if self.prompt_submitted(turn):
            return
        self._submitted_turn = turn
        if not self.history_ready:
            self.history_ready = True
            self._remember()
            self._changed("history")

    def _reject_submission(self, turn, error):
        if not self._close_requested and self.transcript.active_turn is turn:
            self.state = SessionState.READY
            self.transcript.fail_turn(f"Factory 未发送这条消息：{error}")
            self._expire()
            self._changed("state")

    async def _send(self, turn, text, attachments):
        try:
            params = self._message(text, attachments)
        except Exception as error:
            self._reject_submission(turn, error)
            return
        self._message_id = params["messageId"]
        try:
            await self._client.request("droid.add_user_message", params, timeout=30)
        except EngineRpcError as error:
            if not self.prompt_submitted(turn):
                self._reject_submission(turn, error)
                return
            # A peer may report an error after already streaming part of this turn.
            if self.transcript.active_turn is turn:
                self.transcript.fail_turn(f"Factory 本轮已提交，但未正常完成：{error}")
                self.state = SessionState.READY
                self._expire()
                self._changed("state")
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not self._close_requested and self.transcript.active_turn is turn:
                self.state = SessionState.DEAD
                self.transcript.fail_turn(
                    f"Factory 发送失败，结果未确认，请重新连接：{error}", recoverable=True
                )
                self._expire()
                await self._client.close()
                self._changed("state")
        else:
            self._confirm_submission(turn)

    async def steer(self, text, attachments=()):
        # The application's queue remains available. Do not claim steering was adopted without a correlated CLI echo.
        return SteerOutcome(
            False,
            over=not self.busy,
            message="Factory CLI 的当前适配暂不确认引导回显，请使用排队。",
        )

    async def update_settings(self, **changes):
        params = {}
        for name, wire in (
            ("model", "modelId"),
            ("reasoning", "reasoningEffort"),
            ("autonomy", "autonomyLevel"),
            ("mode", "interactionMode"),
        ):
            if name in changes:
                params[wire] = changes[name]
        if self.busy and "modelId" in params:
            self.transcript.add_notice("Factory 运行中暂不切换模型；请等本轮结束。")
            self._changed()
            return False
        try:
            await self._client.request("droid.update_session_settings", params, timeout=30)
            self._learn(params)
            self._changed()
            return True
        except Exception as error:
            self.transcript.add_notice(f"Factory 设置未生效：{error}")
            self._changed()
            return False

    async def _request(self, method, params, request_id):
        params = _mapping(params)
        if (
            self._close_requested
            or not self.busy
            or getattr(self, "_switch_summary", False)
            or params.get("sessionId", self.session_id) != self.session_id
        ):
            return (
                {"selectedOption": "cancel"}
                if method == "droid.request_permission"
                else {"cancelled": True, "answers": []}
            )
        turn = self.transcript.active_turn
        if (
            self._message_id
            and turn is not None
            and method in ("droid.request_permission", "droid.ask_user")
        ):
            self._confirm_submission(turn)
        if method == "droid.request_permission":
            ids, actions = [], []
            for raw in params.get("toolUses", []):
                use = _mapping(_mapping(raw).get("toolUse"))
                native, name = _text(use.get("id")), _text(use.get("name"))
                item = self.transcript.ensure_tool(self.transcript.active_turn, native, name)
                self.transcript.set_tool_input(
                    self.transcript.active_turn, item, _mapping(use.get("input")), final=True
                )
                ids.append(native)
                data = _mapping(use.get("input"))
                actions.append(
                    ActionView(
                        "factory",
                        native,
                        name,
                        f"Factory 请求执行 {name}",
                        path=data.get("file_path"),
                        command=data.get("command"),
                    )
                )
            options = []
            for raw in params.get("options", []):
                value = _text(_mapping(raw).get("value")) or _text(raw)
                if value and value not in UNSUPPORTED_OPTIONS:
                    options.append(
                        OptionView(
                            value,
                            OPTION_LABELS.get(value, value),
                            value,
                            "danger" if value == "cancel" else "normal",
                        )
                    )
            if not options:
                return {"selectedOption": "cancel"}
            prompt = self.transcript.add_permission_prompt(ids, actions, options)
        elif method == "droid.ask_user":
            questions = [
                QuestionView(
                    i + 1,
                    _text(q.get("topic")),
                    _text(q.get("question")),
                    tuple(q.get("options", [])),
                    bool(q.get("multiSelect")),
                )
                for i, q in enumerate(params.get("questions", []))
                if isinstance(q, Mapping)
            ]
            prompt = self.transcript.add_question_prompt(
                _text(params.get("toolCallId")), questions, who="Factory"
            )
        else:
            raise EngineRpcError(-32601, "Unsupported Factory request")
        if prompt is None:
            return (
                {"selectedOption": "cancel"}
                if method == "droid.request_permission"
                else {"cancelled": True, "answers": []}
            )
        future = asyncio.get_running_loop().create_future()
        self._pending[prompt.id] = future
        self._changed()
        try:
            answer = await future
            if method == "droid.request_permission":
                return {"selectedOption": answer or "cancel"}
            return {
                "cancelled": answer is None,
                "answers": []
                if answer is None
                else [
                    {"index": i + 1, "question": q.question, "answer": a}
                    for i, (q, a) in enumerate(zip(prompt.questions, answer))
                ],
            }
        finally:
            self._pending.pop(prompt.id, None)
            self.transcript.expire_prompt(prompt.id)

    def answer_permission(self, prompt_id, value):
        future = self._pending.get(prompt_id)
        if (
            future is None
            or future.done()
            or not self.transcript.answer_permission(prompt_id, value)
        ):
            return False
        future.set_result(value)
        self._changed()
        return True

    def answer_question(self, prompt_id, answers):
        future = self._pending.get(prompt_id)
        if isinstance(answers, list):
            answers = ["、".join(a) if isinstance(a, list) else a for a in answers]
        if (
            future is None
            or future.done()
            or not self.transcript.answer_question(prompt_id, answers)
        ):
            return False
        future.set_result(answers)
        self._changed()
        return True

    def _expire(self):
        self.transcript.expire_prompts()
        for future in self._pending.values():
            if not future.done():
                future.set_result(None)

    async def interrupt(self):
        turn, handle = self.transcript.active_turn, self.execution
        if not self.busy or turn is None:
            return
        if handle is not None and not handle.started:
            handle.cancel()
            await handle.wait()
            return
        self.transcript.mark_stopping()
        self._changed()
        submitted, terminal = self._submitted, self._terminal
        try:
            # A submission receipt is not a terminal event. Wait only for the receipt before requesting stop.
            if submitted is not None and not self.prompt_submitted(turn):
                await asyncio.wait_for(submitted.wait(), 10)
            if self.transcript.active_turn is not turn:
                return
            await self._client.request("droid.interrupt_session", {}, timeout=10)
            if terminal is not None:
                await asyncio.wait_for(terminal.wait(), 10)
        except Exception:
            if self.transcript.active_turn is not turn:
                return
            self.last_error = "Factory 未能确认停止，连接已关闭，请重新连接后继续。"
            self.state = SessionState.DEAD
            await self._client.close()
            self.transcript.fail_turn(self.last_error, recoverable=True)
            self._expire()
            self._changed("state")

    def _lost(self, error):
        if not self._close_requested:
            self.last_error = "Factory CLI 连接已断开，可以重新连接。"
            self.transcript.fail_turn(self.last_error, recoverable=True)
            self.state = SessionState.DEAD
            self._expire()
            self._changed("state")

    async def reconnect(self):
        if self.state is SessionState.DEAD:
            if self._client is not None:
                await self._client.close()
            # Keep the displayed transcript; loading the native session is not a new message.
            kept = self.transcript
            self.transcript = Transcript()
            await self.open(resume=True)
            if self.state is not SessionState.READY:
                self.transcript = kept

    async def close(self):
        self._close_requested = True
        self._expire()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        self._remember()
        if self._client is not None:
            await self._client.close()
        self.state = SessionState.CLOSED
        if self in self.manager.controllers:
            self.manager.controllers.remove(self)
        self._changed("state")
