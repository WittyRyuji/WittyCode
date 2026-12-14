# --------------------------------------------------------------------------
# Info      :   Map native questions and permits to Session prompts.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Bind to only the current native session.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Map native questions and permits to Session prompts."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any
from core.prompt.elicitation import plan_of, reply_for
from core.provider.acp import items
from core.error.base import message_key
from core.provider.acp.errors import ACPRpcError
from core.provider.acp.values import CANCELLED, option_views, outcome_for
from core.prompt.interaction import ActionView
from core.prompt.interaction import answer_text
from core.session.turn.record import PromptStatus, ToolItem, ToolStatus
from core.provider.acp.values import METHOD_NOT_FOUND, _text


class AcpInteraction:
    """Map native questions and permits to Session prompts."""

    def __init__(
        self,
        transcript,
        *,
        live,
        quiet,
        open_url,
        changed,
        source_name,
        backend,
        present=message_key,
        option_label=None,
        extensions: items.AcpExtensions = items.AcpExtensions(),
    ):
        self._extensions = extensions
        self._source_name = source_name
        self._backend = backend
        self._current, self._live, self._quiet = transcript, live, quiet
        self._open_url, self._changed = open_url, changed
        self._present = present
        self._option_label = option_label
        self._pending = {}

    @property
    def transcript(self):
        return self._current()

    @property
    def waiting(self):
        return bool(self._pending)

    async def request(self, method: str, params: Mapping[str, Any], request_id: Any) -> Any:
        if self._quiet():
            return CANCELLED if method == "session/request_permission" else {"action": "decline"}
        if method == "session/request_permission":
            return await self._permission(params, request_id)
        if method == "elicitation/create":
            return await self._elicitation(params, request_id)
        raise ACPRpcError(METHOD_NOT_FOUND, "Method not found", backend=self._backend)

    async def _elicitation(self, params: Mapping[str, Any], request_id: Any) -> dict[str, Any]:
        """Devin asks the user something (its ``ask_user_question``): ACP's ``elicitation/create``, the MCP data model (a
        ``form`` with a flat schema, or a ``url`` to open). Shown with the question cards; answered ``accept`` (with the
        values), ``decline`` or ``cancel``. What cannot be shown is declined, and the user is told."""
        plan = plan_of({**params, "serverName": self._source_name})
        if plan is None:
            self.transcript.add_notice(
                self._present(
                    "acp.unsupported_question",
                    backend=self._source_name,
                    mode=_text(params.get("mode")) or self._present("acp.unknown_mode"),
                )
            )
            self._changed()
            return {"action": "decline"}
        turn = self._live()
        if turn is None or (plan.mode == "url" and self._open_url is None):
            return {"action": "decline"}
        # (a question tied to one of Devin's tool calls sits on that call's row, and Devin reports how the call ended)
        call_id = _text(params.get("toolCallId"))
        item_id = call_id or f"elicitation-{request_id}"
        source = self.transcript
        prompt = source.add_question_prompt(item_id, plan.views, who=self._source_name)
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            return {"action": "cancel"}
        value = await self._wait(prompt.id)
        if source is not self.transcript or self._live() is not turn:
            return {"action": "cancel"}
        reply = {key: value for key, value in reply_for(plan, value).items() if value is not None}
        if plan.mode == "url" and reply["action"] == "accept":
            self._open_url(plan.url)
        tool = turn.tools.get(item_id)
        if tool is not None and not call_id and not tool.terminal:
            done = self._present(
                {"accept": "acp.answered", "decline": "acp.declined", "cancel": "acp.skipped"}[
                    reply["action"]
                ]
            )
            self.transcript.finish_tool(
                turn,
                tool,
                done,
                status=ToolStatus.DONE if reply["action"] == "accept" else ToolStatus.CANCELLED,
            )
            self._changed()
        return reply

    def _action(self, call_id: str, call: Mapping[str, Any], tool: ToolItem) -> ActionView:
        rule = _text(items.wire_value(call, self._extensions.permission_rule))
        path = _text(tool.input.get("file_path")) or (tool.diffs[0].path if tool.diffs else "")
        name = path.replace("\\", "/").rsplit("/", 1)[-1] if path else ""
        if tool.name == items.EXECUTE:
            command = _text(items.wire_value(call, self._extensions.editable_command)) or _text(
                tool.input.get("command")
            )
            return ActionView(
                kind="execute",
                tool_use_id=call_id,
                tool_name=tool.name,
                title=self._present("approval.action.execute"),
                command=command,
                reason=rule or None,
            )
        if tool.name == "Create":
            return ActionView(
                kind="create",
                tool_use_id=call_id,
                tool_name=tool.name,
                title=self._present("approval.action.create", name=name),
                path=path or None,
                diffs=tool.diffs,
                reason=rule or None,
            )
        if tool.name == "Edit":
            return ActionView(
                kind="edit",
                tool_use_id=call_id,
                tool_name=tool.name,
                title=self._present("approval.action.edit", name=name),
                path=path or None,
                diffs=tool.diffs,
                reason=rule or None,
            )
        return ActionView(
            kind="other",
            tool_use_id=call_id,
            tool_name=tool.name,
            title=self._present("approval.action.use", name=tool.name),
            path=path or None,
            diffs=tool.diffs,
            reason=rule or None,
        )

    async def _permission(self, params: Mapping[str, Any], request_id: Any) -> dict[str, Any]:
        turn = self._live()
        call = params.get("toolCall") if isinstance(params.get("toolCall"), Mapping) else {}
        call_id = _text(call.get("toolCallId"))
        options = [option for option in params.get("options") or () if isinstance(option, Mapping)]
        if turn is None or not call_id:
            return outcome_for("cancel", options)
        tool = turn.tools.get(call_id)
        if tool is None:
            name, data = items.tool_spec(call, extensions=self._extensions)
            tool = self.transcript.ensure_tool(turn, call_id, name)
            if not tool.input_final and data:
                self.transcript.set_tool_input(turn, tool, data, final=False)
        prompt = self.transcript.add_permission_prompt(
            [call_id],
            [self._action(call_id, call, tool)],
            option_views(options, label=self._option_label),
        )
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            return CANCELLED
        value = await self._wait(prompt.id)
        return outcome_for(value, options)

    async def _wait(self, prompt_id: str) -> Any:
        source = self.transcript
        future = asyncio.get_running_loop().create_future()
        key = (source, prompt_id)
        self._pending[key] = future
        try:
            # A synchronous observer is allowed to answer the instant the card is published.
            self._changed()
            value = await future
            return value if self.transcript is source else None
        except asyncio.CancelledError:
            source.expire_prompt(prompt_id)
            raise
        finally:
            self._pending.pop(key, None)
            self._changed()

    def answer_permission(self, prompt_id: str, value: str) -> bool:
        source = self.transcript
        future = self._pending.get((source, prompt_id))
        if future is None or future.done() or not source.answer_permission(prompt_id, value):
            return False
        future.set_result(value)
        return True

    def answer_question(
        self, prompt_id: str, answers: Sequence[str | Sequence[str]] | None
    ) -> bool:
        source = self.transcript
        future = self._pending.get((source, prompt_id))
        if future is None or future.done():
            return False
        texts = None if answers is None else [answer_text(answer) for answer in answers]
        if not source.answer_question(prompt_id, texts):
            return False
        future.set_result(
            None
            if answers is None
            else [[answer] if isinstance(answer, str) else list(answer) for answer in answers]
        )
        return True

    def expire(self) -> None:
        for (source, prompt_id), future in tuple(self._pending.items()):
            source.expire_prompt(prompt_id)
            if not future.done():
                future.set_result(None)
        self.transcript.expire_prompts()

    def settle(self) -> None:
        for (source, prompt_id), future in tuple(self._pending.items()):
            prompt = source.prompt(prompt_id)
            if not future.done() and (
                source is not self.transcript
                or prompt is None
                or prompt.status is not PromptStatus.PENDING
            ):
                future.set_result(None)
