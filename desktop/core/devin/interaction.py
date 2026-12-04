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
from desktop.core.elicit import plan_of, reply_for
from desktop.core.devin import items
from desktop.core.devin.errors import DevinRpcError
from desktop.core.devin.policy import CANCELLED, option_views, outcome_for
from desktop.core.prompts import ActionView
from desktop.core.harness.asking import answer_text
from desktop.core.transcript import PromptStatus, ToolItem, ToolStatus
from desktop.core.devin.wire_values import METHOD_NOT_FOUND, _text


class DevinInteraction:
    """Map native questions and permits to Session prompts."""

    async def _on_server_request(
        self, method: str, params: Mapping[str, Any], request_id: Any
    ) -> Any:
        if getattr(self, "_switch_summary", False):
            return CANCELLED if method == "session/request_permission" else {"action": "decline"}
        if method == "session/request_permission":
            return await self._permission(params, request_id)
        if method == "elicitation/create":
            return await self._elicitation(params, request_id)
        raise DevinRpcError(METHOD_NOT_FOUND, f"WittyCode does not handle {method}")

    async def _elicitation(self, params: Mapping[str, Any], request_id: Any) -> dict[str, Any]:
        """Devin asks the user something (its ``ask_user_question``): ACP's ``elicitation/create``, the MCP data model (a
        ``form`` with a flat schema, or a ``url`` to open). Shown with the question cards; answered ``accept`` (with the
        values), ``decline`` or ``cancel``. What cannot be shown is declined, and the user is told."""
        plan = plan_of({**params, "serverName": "Devin"})
        if plan is None:
            self.transcript.add_notice(
                f"Devin 发来一种 WittyCode 不会显示的提问（{_text(params.get('mode')) or '未知'}），已拒绝。"
            )
            self._changed()
            return {"action": "decline"}
        turn = self._live()
        if turn is None:
            return {"action": "decline"}
        # (a question tied to one of Devin's tool calls sits on that call's row, and Devin reports how the call ended)
        call_id = _text(params.get("toolCallId"))
        item_id = call_id or f"elicitation-{request_id}"
        prompt = self.transcript.add_question_prompt(item_id, plan.views, who="Devin")
        self._changed()
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            return {"action": "cancel"}
        value = await self._wait(prompt.id, request_id)
        reply = {key: value for key, value in reply_for(plan, value).items() if value is not None}
        if plan.mode == "url" and reply["action"] == "accept":
            self.manager.open_external(plan.url)
        tool = turn.tools.get(item_id)
        if tool is not None and not call_id and not tool.terminal:
            done = {"accept": "已回答。", "decline": "已拒绝。", "cancel": "已跳过。"}[
                reply["action"]
            ]
            self.transcript.finish_tool(
                turn,
                tool,
                done,
                status=ToolStatus.DONE if reply["action"] == "accept" else ToolStatus.CANCELLED,
            )
            self._changed()
        return reply

    def _action(self, call_id: str, call: Mapping[str, Any], tool: ToolItem) -> ActionView:
        meta = call.get("_meta") if isinstance(call.get("_meta"), Mapping) else {}
        rule = _text(meta.get("cognition.ai/permissionRule"))
        path = _text(tool.input.get("file_path")) or (tool.diffs[0].path if tool.diffs else "")
        name = path.replace("\\", "/").rsplit("/", 1)[-1] if path else ""
        if tool.name == items.EXECUTE:
            command = _text(meta.get("cognition.ai/editableCommand")) or _text(
                tool.input.get("command")
            )
            return ActionView(
                kind="execute",
                tool_use_id=call_id,
                tool_name=tool.name,
                title="运行命令",
                command=command,
                reason=rule or None,
            )
        if tool.name == "Create":
            return ActionView(
                kind="create",
                tool_use_id=call_id,
                tool_name=tool.name,
                title=f"创建文件 {name}",
                path=path or None,
                diffs=tool.diffs,
                reason=rule or None,
            )
        if tool.name == "Edit":
            return ActionView(
                kind="edit",
                tool_use_id=call_id,
                tool_name=tool.name,
                title=f"编辑文件 {name}",
                path=path or None,
                diffs=tool.diffs,
                reason=rule or None,
            )
        return ActionView(
            kind="other",
            tool_use_id=call_id,
            tool_name=tool.name,
            title=f"使用工具 {tool.name}",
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
            name, data = items.tool_spec(call)
            tool = self.transcript.ensure_tool(turn, call_id, name)
            if not tool.input_final and data:
                self.transcript.set_tool_input(turn, tool, data, final=False)
        prompt = self.transcript.add_permission_prompt(
            [call_id], [self._action(call_id, call, tool)], option_views(options)
        )
        self._changed()
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            return CANCELLED
        self._options[prompt.id] = options
        try:
            value = await self._wait(prompt.id, request_id)
        finally:
            self._options.pop(prompt.id, None)
        return outcome_for(value, options)

    async def _wait(self, prompt_id: str, request_id: Any) -> Any:
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[prompt_id] = future
        self._requests[request_id] = prompt_id
        try:
            return await future
        except asyncio.CancelledError:
            self._expire_prompt(prompt_id)
            raise
        finally:
            self._pending.pop(prompt_id, None)
            if self._requests.get(request_id) == prompt_id:
                del self._requests[request_id]
            self._changed()

    def answer_permission(self, prompt_id: str, value: str) -> bool:
        """Answer a pending approval; ``False`` when it is no longer open (late click)."""
        future = self._pending.get(prompt_id)
        if future is None or not self.transcript.answer_permission(prompt_id, value):
            return False
        if not future.done():
            future.set_result(value)
        return True

    def answer_question(
        self, prompt_id: str, answers: Sequence[str | Sequence[str]] | None
    ) -> bool:
        """Answer (or, with ``None``, skip) a question Devin asked (``elicitation/create``); each answer is a string or a list."""
        future = self._pending.get(prompt_id)
        if future is None:
            return False
        texts = None if answers is None else [answer_text(answer) for answer in answers]
        if not self.transcript.answer_question(prompt_id, texts):
            return False
        if not future.done():
            future.set_result(
                None
                if answers is None
                else [[answer] if isinstance(answer, str) else list(answer) for answer in answers]
            )
        return True

    def _expire_prompt(self, prompt_id: str) -> None:
        self.transcript.expire_prompt(prompt_id)
        future = self._pending.pop(prompt_id, None)
        if future is not None and not future.done():
            future.set_result(
                None
            )  # answered "cancelled": the request handler returns to Devin normally

    def _expire_pending(self) -> None:
        for prompt_id in list(self._pending):
            self._expire_prompt(prompt_id)
        self.transcript.expire_prompts()

    def _settle_expired(self) -> None:
        # The turn ended or the process died while a prompt was open: release the waiting handler.
        for prompt_id, future in list(self._pending.items()):
            prompt = self.transcript.prompt(prompt_id)
            if prompt is None or prompt.status is not PromptStatus.PENDING:
                self._pending.pop(prompt_id, None)
                if not future.done():
                    future.set_result(None)
