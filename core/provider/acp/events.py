# --------------------------------------------------------------------------
# Info      :   Translate ACP events into turn-scoped facts.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Bind to only the current native session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Translate ACP events into turn-scoped facts."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from core.prompt.output import command_result
from core.session.meter.context import ContextState
from core.provider.acp import items
from core.session.turn.record import PromptStatus, ToolStatus, Turn, TurnStatus
from core.provider.acp.values import OUTPUT_KEEP_CHARS, _text

log = logging.getLogger(__name__)


def tool_patch(update: Mapping[str, Any], extensions: items.AcpExtensions):
    """Decode a single ACP output patch for interactive sessions and guarded seats alike."""
    output = items.output_text(update)
    code = items.wire_value(update, extensions.terminal_exit_code)
    exit_code = code if type(code) is int else None
    return (
        output,
        items.call_diffs(update.get("content")),
        exit_code,
        items.call_status(update.get("status")),
    )


class AcpEvents:
    """Translate ACP events into turn-scoped facts."""

    def refresh_context(self) -> None:
        """Devin pushes its figures (``usage_update``); this only keeps the window in step with the model."""
        model = self.model
        known = self.manager.model_window(model)
        window = known or (self.context.window if self.context.model in ("", model) else None)
        if window != self.context.window or model != self.context.model:
            self._publish_context(replace(self.context, window=window, model=model))

    def _publish_context(self, state: ContextState) -> None:
        if state != self.context:
            self.context = state
            self._notify("context")

    def _on_notification(self, method: str, params: Mapping[str, Any]) -> None:
        replay = self._replay
        if replay is not None:
            replay.feed(method, params)
            return
        try:
            if method == "session/update":
                update = params.get("update")
                if isinstance(update, Mapping):
                    self._on_update(update)
            elif (
                self.profile.extensions.thinking_complete_method
                and method == self.profile.extensions.thinking_complete_method
            ):
                self._on_thinking_complete(params)
            elif (
                self.profile.extensions.decode_stats is not None
                and method == self.profile.extensions.stats_method
            ):
                self._on_stats(params)
        except Exception:
            log.exception("handling %s for session %s failed", method, self.session_id)

    def _live(self) -> Turn | None:
        turn = self._turn
        return turn if turn is not None and turn.status is TurnStatus.RUNNING else None

    def _on_update(self, update: Mapping[str, Any]) -> None:
        kind = update.get("sessionUpdate")
        if (
            kind
            in (
                "user_message_chunk",
                "agent_message_chunk",
                "agent_thought_chunk",
                "tool_call",
                "plan",
            )
            and self._live()
        ):
            self.delivery.keep_possible_delivery()
        if kind in ("agent_message", "agent_thought"):
            turn = self._live()
            if turn is not None:
                text = items.message_text(update)
                self.transcript.snapshot_message(
                    turn,
                    update["messageId"],
                    "text" if kind == "agent_message" else "thinking",
                    text,
                    streaming=bool(update.get("streaming")),
                )
                self.delivery.keep_possible_delivery()
                if self.execution is not None and kind == "agent_message":
                    self.execution.emit("text_done", (update["messageId"], text))
                self._changed()
        elif kind == "notice":
            self.transcript.add_notice(items.notice_text(update))
            self._changed()
        elif kind == "agent_message_chunk":
            self._on_words("text", update)
        elif kind == "agent_thought_chunk":
            self._on_words("thinking", update)
        elif kind == "tool_call":
            self._on_tool_call(update)
        elif kind == "tool_call_update":
            self._on_tool_update(update)
        elif kind == "plan":
            turn = self._live()
            if turn is not None and self.transcript.set_plan(turn, update.get("entries")):
                self._changed()
        elif kind == "session_info_update":
            title = _text(update.get("title")).strip()
            if title and title != self.transcript.title:
                self.transcript.title = title
                self._changed()
        elif kind == "usage_update":
            self._on_usage(update)
        elif kind == "config_option_update":
            before = (self.selection.model, self.reasoning, self.autonomy, self.selection.mode)
            self._learn(update.get("configOptions"))
            if (self.selection.model, self.reasoning, self.autonomy, self.selection.mode) != before:
                self.transcript.model = self.selection.model or self.transcript.model
                self._changed()
                self._notify("settings")
        elif kind == "current_mode_update":
            before = (self.autonomy, self.selection.mode)
            self.selection.observe_mode(update.get("currentModeId"))
            if (self.autonomy, self.selection.mode) != before:
                self._changed()
                self._notify("settings")

    def _switch(self, turn: Turn, to: str) -> None:
        """What the turn writes next is of another kind than the last: the last block is complete."""
        if self._block == to:
            return
        key = f"{self.engine}-{self._block}-{self._blocks}"
        if self._block == "text":
            self.transcript.end_text(turn, key, 0)
        elif self._block == "thinking":
            self.transcript.end_thinking(turn, key, 0)
        if to in ("text", "thinking"):
            self._blocks += 1
        self._block = to

    def _on_words(self, kind: str, update: Mapping[str, Any]) -> None:
        turn = self._live()
        content = update.get("content")
        text = _text(content.get("text")) if isinstance(content, Mapping) else ""
        if turn is None or not text:
            return
        self._switch(turn, kind)
        key = f"{self.engine}-{kind}-{self._blocks}"
        if kind == "text":
            if self.execution is not None:
                self.execution.emit("text_delta", (key, text))
            self.transcript.append_text(turn, key, 0, text)
            self.transcript.set_working_state("streaming_assistant_message")
        else:
            self.transcript.append_thinking(turn, key, 0, text)
            self.transcript.set_working_state("thinking")
        self._changed()

    def _on_thinking_complete(self, params: Mapping[str, Any]) -> None:
        turn = self._live()
        if turn is None or self._block != "thinking":
            return
        milliseconds = items.wire_value(params, self.profile.extensions.thinking_milliseconds)
        duration = (
            milliseconds / 1000.0
            if isinstance(milliseconds, (int, float)) and not isinstance(milliseconds, bool)
            else None
        )
        self.transcript.end_thinking(
            turn, f"{self.engine}-thinking-{self._blocks}", 0, duration=duration
        )
        self._block = ""
        self._changed()

    def _prompting(self, turn: Turn, call_id: str) -> bool:
        return any(
            prompt.status is PromptStatus.PENDING and call_id in getattr(prompt, "tool_use_ids", ())
            for prompt in turn.prompts
        )

    def _on_tool_call(self, update: Mapping[str, Any]) -> None:
        turn, call_id = self._live(), _text(update.get("toolCallId"))
        if turn is None or not call_id:
            return
        self._switch(turn, "tool")
        name, data = items.tool_spec(update, extensions=self.profile.extensions)
        if self.execution is not None:
            self.execution.emit("tool_started", (call_id, name))
        tool = self.transcript.ensure_tool(turn, call_id, name)
        self.transcript.set_tool_input(turn, tool, data, final=True)
        diffs = items.call_diffs(update.get("content"))
        if diffs:
            self.transcript.set_tool_diffs(turn, tool, diffs)
        status = items.call_status(update.get("status"))
        if tool.name == "TodoWrite" and status is not None:
            self.transcript.finish_tool(
                turn, tool, items.content_text(update.get("content")), status=status
            )
        elif not self._prompting(turn, call_id):
            self.transcript.tool_running(turn, tool)
        self.transcript.set_working_state("executing_tool")
        self._changed()

    def _on_tool_update(self, update: Mapping[str, Any]) -> None:
        turn, call_id = self._live(), _text(update.get("toolCallId"))
        if turn is None or not call_id:
            return
        tool = turn.tools.get(call_id)
        if tool is None:  # (an update for a call that was never announced)
            name, data = items.tool_spec(update, extensions=self.profile.extensions)
            tool = self.transcript.ensure_tool(turn, call_id, name)
            self.transcript.set_tool_input(turn, tool, data, final=False)
        if tool.name == "TodoWrite" and isinstance(update.get("rawInput"), Mapping):
            self.transcript.set_tool_input(
                turn,
                tool,
                {**tool.input, **update["rawInput"]},
                final=True,
                accept_plan=items.call_status(update.get("status")) is not ToolStatus.ERROR,
            )
        shown, diffs, code, status = tool_patch(update, self.profile.extensions)
        if shown is not None:
            # (the output arrives as ever longer snapshots of the whole text: the latest one replaces the rest)
            self._outputs[call_id] = shown[-OUTPUT_KEEP_CHARS:]
            if not self._prompting(turn, call_id):
                self.transcript.tool_running(turn, tool, self._outputs[call_id])
        if diffs:
            self.transcript.set_tool_diffs(turn, tool, diffs)
        if code is not None:
            self._exits[call_id] = code
        if status is not None:
            result = self._outputs.pop(call_id, "")
            if tool.name == items.EXECUTE and call_id in self._exits:
                result = command_result({"exitCode": self._exits.pop(call_id)}, result)
            self.transcript.finish_tool(turn, tool, result, status=status)
            self.transcript.set_working_state("thinking")
        elif update.get("status") == "in_progress" and not self._prompting(turn, call_id):
            self.transcript.tool_running(turn, tool)
        self._changed()

    def _on_usage(self, update: Mapping[str, Any]) -> None:
        if items.wire_present(update, self.profile.extensions.subagent):
            return
        tokens, used, size = items.usage_call(update, extensions=self.profile.extensions)
        if tokens is not None and self._turn is not None:
            self._calls.append(tokens)
        if size:
            self.manager.models.learn_window(self.model, size)
        context = self.context
        self._publish_context(
            replace(
                context,
                used=used if used is not None else context.used,
                window=size or context.window,
                model=self.model,
                compacted=False,
            )
        )
        self._changed()

    def _on_stats(self, params: Mapping[str, Any]) -> None:
        message_id = _text(items.wire_value(params, self.profile.extensions.stats_message))
        if not message_id:
            return
        decoder = self.profile.extensions.decode_stats
        usage = decoder(params) if decoder is not None else None
        tokens = usage.tokens() if usage is not None else None
        if tokens is None and self._calls:
            tokens = self._calls[0]
            for more in self._calls[1:]:
                tokens = tokens.plus(more)
        self._calls.clear()  # (covered by this figure now: they must not stay in what is shown as still counting)
        if tokens is not None:
            if self._live() is not None and self.execution is not None:
                self.execution.emit("usage", tokens)
            self._turn_usage[message_id] = tokens
            if self._turn is not None and self._usage_model and message_id not in self._turn_models:
                self._turn_models[message_id] = self._usage_model
            self._changed()
