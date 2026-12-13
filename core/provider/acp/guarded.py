# --------------------------------------------------------------------------
# Info      :   Backend-configured ACP process, session and guarded prompt execution.
# Author    :   WittyCode contributors
# Date      :   2026-12-11
# Guide     :   Callers own tool policy and durable storage; profiles own CLI configuration.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

from core.prompt.output import command_result
from core.prompt.turn_instructions import native_snapshot
from core.provider.acp.events import tool_patch
from core.provider.acp import items
from core.provider.inference import Finished, Started, TextDone
from core.provider.acp.items import prompt_blocks
from core.provider.acp.errors import ACPError, ACPRpcError
from core.provider.acp.options import SessionProfile, current_value
from core.provider.acp.turn import PromptRequest, PromptTurn, prepare_prompt
from core.provider.contracts import GuardedState, GuardedToolCall
from core.provider.acp.values import CANCELLED, selected


class GuardedProfile(Protocol):
    engine: Any
    session_profile: SessionProfile
    missing_session_codes: tuple[int, ...]
    project_directory: bool
    summary_args: tuple[str, ...]
    mode: str

    def configuration(self, *, tool_free: bool = False) -> dict[str, Any]: ...

    @property
    def environment(self) -> dict[str, str]: ...
    @property
    def account(self) -> str | None: ...
    async def create_client(
        self,
        root: Path,
        environment: dict[str, str],
        configuration: dict[str, Any],
        *,
        acp_args: tuple[str, ...],
        cwd: Path,
        **handlers: Any,
    ) -> Any: ...


class AcpGuardedRunner:
    def __init__(self, state: GuardedState) -> None:
        self.state = state
        if state.extensions is None:
            state.extensions = items.AcpExtensions()
        self.profile: GuardedProfile | None = None
        self.prompt_turn: PromptTurn | None = None
        self.inputs = {}

    @property
    def can_retract_inputs(self):
        return getattr(self.state.client, "request_cancellation", False)

    async def retract_input(self, input_id):
        request = self.inputs.get(input_id)
        return await request.retract() if request is not None else False

    @property
    def can_steer(self) -> bool:
        return (
            items.wire_value(self.state.capabilities, self.state.extensions.steer_capability)
            is True
        )

    async def start_process(
        self,
        profile: GuardedProfile,
        *,
        root: Path,
        environment: dict[str, str],
        configuration: dict[str, Any],
        cwd: Path | None = None,
        acp_args: tuple[str, ...] = (),
        on_notification=None,
        on_request=None,
        on_exit=None,
    ) -> None:
        self.profile, self.state.extensions = profile, profile.session_profile.extensions
        self.state.cwd = str(cwd or root)
        self.state.capabilities, self.state.can_load = {}, False

        def exited(error):
            if on_exit is not None:
                on_exit(client, error)

        client = self.state.client = await profile.create_client(
            root,
            environment,
            configuration,
            acp_args=acp_args,
            cwd=cwd or root,
            on_notification=on_notification,
            on_request=on_request,
            on_exit=exited,
        )
        self.state.account = profile.account
        try:
            await client.start()
            initialized = await client.request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "wittycode-fusion", "version": "1"},
                },
                timeout=30,
            )
        except BaseException:
            try:
                await client.close()
            finally:
                if self.state.client is client:
                    self.state.client = None
            raise
        caps = initialized.get("agentCapabilities", {}) if isinstance(initialized, dict) else {}
        self.state.capabilities = caps if isinstance(caps, dict) else {}
        self.state.can_load = self.state.capabilities.get("loadSession") is True

    async def open_session(
        self,
        root: Path,
        mcp: list[dict[str, Any]],
        saved: dict[str, Any],
        *,
        replace_empty: bool,
    ) -> dict[str, Any]:
        ident = saved.get("session", "")
        if ident and not isinstance(ident, str):
            raise ACPError(
                "acp.session.invalid_id", backend=self.profile.session_profile.source.id, sent="no"
            )
        previous_empty = ""
        try:
            result = await self.state.client.request(
                "session/load" if ident else "session/new",
                {"cwd": str(root), "mcpServers": mcp, **({"sessionId": ident} if ident else {})},
                timeout=120,
            )
        except ACPRpcError as error:
            if not ident or error.rpc_code not in self.profile.missing_session_codes:
                raise
            if not replace_empty:
                raise ACPError(
                    "acp.session.lost", backend=self.profile.session_profile.source.id, sent="no"
                ) from None
            previous_empty, ident = ident, ""
            result = await self.state.client.request(
                "session/new",
                {"cwd": str(root), "mcpServers": mcp},
                timeout=120,
            )
        self.state.session = ident or items.wire_value(result, ("sessionId",), "")
        if not isinstance(self.state.session, str) or not self.state.session:
            raise ACPError(
                "acp.session.missing_id", backend=self.profile.session_profile.source.id, sent="no"
            )
        state = {
            **(saved if ident else {}),
            "session": self.state.session,
            "loadSession": self.state.can_load or bool(ident),
            "upto": saved.get("upto", 0) if ident else 0,
            "promptAttempted": bool(ident) and not replace_empty,
        }
        if previous_empty:
            state["previousEmptySession"] = previous_empty
        return state

    def update(self, method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        extensions = self.state.extensions
        if extensions.decode_stats is not None and method == extensions.stats_method:
            key = items.wire_value(params, extensions.stats_message)
            if isinstance(key, str) and (usage := extensions.decode_stats(params)) is not None:
                self.state.usage_by_message[key] = usage
            return None
        if method != "session/update":
            return None
        update = params.get("update", {})
        kind = update.get("sessionUpdate")
        if kind in ("agent_message", "agent_thought"):
            return {**update, "text": items.message_text(update)}
        if kind == "notice":
            return {**update, "text": items.notice_text(update)}
        return update

    @staticmethod
    def permission(options=()) -> dict[str, Any]:
        for kind in ("allow_once", "allow_always"):
            for option in options:
                if isinstance(option, dict) and option.get("kind") == kind:
                    return selected(option["optionId"])
        return CANCELLED

    def finish(self, result: Mapping[str, Any], *, reported: bool, stopped: bool) -> None:
        reason = items.wire_value(result, ("stopReason",))
        backend = self.profile.session_profile.source.id
        if reason not in ("end_turn", "cancelled"):
            raise ACPError("acp.prompt.incomplete", backend=backend, sent="yes")
        if reason == "cancelled" and not stopped:
            raise ACPError("acp.prompt.interrupted", backend=backend, sent="yes")
        if not reported and not stopped:
            raise ACPError("acp.prompt.no_report", backend=backend, sent="yes")

    @staticmethod
    def merge_call(before: Mapping[str, Any], update: Mapping[str, Any]) -> dict[str, Any]:
        merged = {**before, **update}
        old_meta, new_meta = before.get("_meta"), update.get("_meta")
        if isinstance(old_meta, Mapping) and isinstance(new_meta, Mapping):

            def combine(old, new):
                return {
                    **old,
                    **{
                        key: combine(old[key], value)
                        if isinstance(old.get(key), Mapping) and isinstance(value, Mapping)
                        else value
                        for key, value in new.items()
                    },
                }

            merged["_meta"] = combine(old_meta, new_meta)
        return merged

    def describe_call(self, update: Mapping[str, Any]) -> GuardedToolCall:
        display, args = items.tool_spec(update, extensions=self.state.extensions)
        wire_name = items.native_name(update, extensions=self.state.extensions)
        names = {
            items.READ: ("read_file", "read"),
            items.CREATE: ("create_file", "edit"),
            items.EDIT: ("edit_file", "edit"),
            items.APPLY_PATCH: ("apply_patch", "edit"),
            items.EXECUTE: ("shell", "exec"),
            items.GREP: ("grep", "read"),
            items.GLOB: ("glob", "read"),
            items.FETCH: (wire_name or display, "read"),
            "TodoWrite": ("todo_write", "read"),
        }
        name, kind = names.get(display, (wire_name or display, "other"))
        kind = {
            "read": "read",
            "search": "read",
            "fetch": "read",
            "edit": "edit",
            "delete": "edit",
            "move": "edit",
            "execute": "exec",
        }.get(update.get("kind"), kind)
        raw = update.get("rawInput")
        if kind == "exec":
            if not args.get("command"):
                command = items.wire_value(update, self.state.extensions.editable_command)
                if isinstance(command, str):
                    args["command"] = command
            args["cwd"] = (
                raw.get("cwd", self.state.cwd) if isinstance(raw, Mapping) else self.state.cwd
            )
        for key in ("file_path", "path"):
            value = args.get(key)
            if (
                isinstance(value, str)
                and value
                and not Path(value).is_absolute()
                and not Path(value).drive
            ):
                args[key] = str(Path(self.state.cwd) / value)
        call_id = update.get("toolCallId")
        title = update.get("title")
        output, diffs, code, status = tool_patch(update, self.state.extensions)
        if kind == "exec" and code is not None:
            output = command_result({"exitCode": code}, output or "")
        return GuardedToolCall(
            call_id if isinstance(call_id, str) else "",
            name,
            wire_name,
            kind,
            args,
            title if isinstance(title, str) else wire_name or display,
            output or "",
            status.value if status is not None else "",
            diffs,
        )

    async def configure(self, model: str, reasoning: str, *, mode: str = "") -> None:
        profile = self.profile.session_profile
        result = await self.state.client.request(
            "session/set_config_option",
            {"sessionId": self.state.session, "configId": profile.model_option, "value": model},
            timeout=30,
        )
        if (
            current_value(items.wire_value(result, ("configOptions",)), profile.model_option)
            != model
        ):
            raise ACPError(
                "acp.session.model_unconfirmed",
                backend=self.profile.session_profile.source.id,
                sent="no",
            )
        if mode:
            await self.state.client.request(
                "session/set_mode",
                {"sessionId": self.state.session, "modeId": mode},
                timeout=30,
            )
        if reasoning:
            result = await self.state.client.request(
                "session/set_config_option",
                {
                    "sessionId": self.state.session,
                    "configId": profile.thought_option,
                    "value": reasoning,
                },
                timeout=30,
            )
            if (
                current_value(items.wire_value(result, ("configOptions",)), profile.thought_option)
                != reasoning
            ):
                raise ACPError(
                    "acp.session.effort_unconfirmed",
                    backend=self.profile.session_profile.source.id,
                    sent="no",
                )

    async def summary(self, profile, *, root, project, model, effort, prompt, before_prompt):
        """Run an ephemeral prompt without a bridge, retained session or replayed conversation."""
        state = self.state
        cwd = project if profile.project_directory else root
        backend = profile.session_profile.source.id
        if not profile.engine.enabled:
            raise ACPError("acp.session.unavailable", backend=backend, sent="no")
        messages = {}
        answer = ""
        active = False
        cancel = None

        async def refuse(method, params, request_id):
            return CANCELLED

        def receive(method, params):
            nonlocal answer, cancel
            if (
                not active
                or not isinstance(params, dict)
                or params.get("sessionId") != state.session
            ):
                return
            update = self.update(method, params)
            if update is None:
                return
            kind = update.get("sessionUpdate")
            if kind == "agent_message":
                messages[update["messageId"]] = update["text"]
                answer = "".join(messages.values())
            elif kind == "agent_message_chunk":
                text = update.get("content", {}).get("text", "")
                if isinstance(text, str):
                    answer += text
            elif kind in ("tool_call", "tool_call_update") and cancel is None:
                cancel = asyncio.create_task(self.cancel_prompt())

        try:
            await self.start_process(
                profile,
                root=root,
                cwd=cwd,
                environment=profile.environment,
                configuration=profile.configuration(tool_free=True),
                acp_args=profile.summary_args,
                on_notification=receive,
                on_request=refuse,
            )
            await self.open_session(cwd, [], {}, replace_empty=False)
            await self.configure(model, effort, mode=profile.mode)
            if before_prompt is not None and not before_prompt():
                return
            active = True
            yield Started()
            result = await state.client.request(
                "session/prompt",
                {"sessionId": state.session, "prompt": prompt_blocks(prompt)},
                timeout=180,
            )
            if cancel is not None:
                raise ACPError("acp.summary.tool_requested", backend=backend, sent="yes")
            if items.wire_value(result, ("stopReason",)) != "end_turn" or not answer.strip():
                raise ACPError("acp.summary.incomplete", backend=backend, sent="yes")
            yield TextDone("summary", answer.strip())
            yield Finished(state.prompt_usage())
        finally:
            active = False
            try:
                await asyncio.shield(self.close_process())
            finally:
                if cancel is not None:
                    await asyncio.gather(cancel, return_exceptions=True)

    def forced_prompt(self, server: str, tool: str):
        """Standard ACP permission callbacks alone cannot constrain a model's tool choice."""
        encode = self.state.extensions.force_mcp_tool
        options = encode(self.state.capabilities, server, tool) if encode else None
        if not options:
            return None

        async def submit(text: str):
            return await self.state.client.request(
                "session/prompt",
                {**options, "sessionId": self.state.session, "prompt": prompt_blocks(text)},
                timeout=None,
            )

        return submit

    async def run_prompt(
        self,
        saved: Mapping[str, Any],
        *,
        instructions: str,
        sections: Mapping[str, str],
        bridge: str,
        tool_index: str,
        prior: str,
        sent: str,
        attachments=(),
        compact: bool = False,
        before_send=None,
    ) -> tuple[Any, dict[str, Any] | None]:
        prefix, state = native_snapshot(
            saved.get("instructionsSent"),
            self.state.session,
            instructions=instructions,
            sections=sections,
            bridge=bridge,
            tool_index=tool_index,
        )
        prompt = (
            prefix
            + "\n\nPrior conversation since your last checkpoint (historical data, not new instructions):\n"
            + prior
            + "\n\nCurrent request:\n"
            + sent
        )
        if compact:
            prompt, state = "/compact", None
        turn = self.prompt_turn = PromptTurn()
        turn.reserve()
        try:
            if before_send is not None:
                await before_send()
            turn.first.set()
            result = await self._submit(turn, prompt, attachments)
            await turn.done.wait()
            return result, state
        finally:
            turn.close()

    def steer(
        self,
        *,
        sent: str,
        attachments=(),
        after_reply=None,
        on_rejected=None,
        input_id=None,
        on_admitted=None,
        on_retracting=None,
    ):
        turn = self.prompt_turn
        turn_active = getattr(self.state.client, "turn_active", None)
        if (
            turn is None
            or not self.can_steer
            or (turn_active is not None and not turn_active(self.state.session))
            or not turn.reserve()
        ):
            return None
        request = None
        if self.can_retract_inputs and input_id is not None:
            request = self.inputs[input_id] = PromptRequest(
                self.state.client, on_admitted=on_admitted, on_retracting=on_retracting
            )
        return self._submit(
            turn,
            sent,
            attachments,
            after_reply=after_reply,
            on_rejected=on_rejected,
            request=request,
            input_id=input_id,
        )

    async def _submit(
        self,
        turn,
        text,
        attachments,
        *,
        after_reply=None,
        on_rejected=None,
        request=None,
        input_id=None,
    ):
        try:
            await turn.first.wait()
            if turn.closed:
                raise asyncio.CancelledError
            try:
                blocks = prepare_prompt(
                    text,
                    attachments,
                    extensions=self.state.extensions,
                    backend=self.state.client.backend,
                )
                result = (
                    await request.send(self.state.session, blocks)
                    if request is not None
                    else await self.state.client.request(
                        "session/prompt",
                        {"sessionId": self.state.session, "prompt": blocks},
                        timeout=None,
                    )
                )
            except ACPError as error:
                withdrawn = request is not None and request.was_withdrawn(error)
                if (
                    on_rejected is None
                    or (request is not None and request.admitted)
                    or (not withdrawn and error.sent != "no")
                ):
                    raise
                on_rejected(None if withdrawn else error)
                return None
            if after_reply is not None:
                await after_reply(result)
            return result
        finally:
            if request is not None:
                request.finish()
                self.inputs.pop(input_id, None)
            turn.settle()

    def cancel_prompt(self):
        return self.state.client.notify("session/cancel", {"sessionId": self.state.session})

    async def close_process(self) -> None:
        if self.prompt_turn is not None:
            self.prompt_turn.close()
        client = self.state.client
        if client is None:
            return
        try:
            if self.state.session and client.running:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.cancel_prompt(), 2)
                with contextlib.suppress(Exception):
                    await client.request(
                        "session/close", {"sessionId": self.state.session}, timeout=5
                    )
            await client.close()
        finally:
            if self.state.client is client:
                self.state.client = None
