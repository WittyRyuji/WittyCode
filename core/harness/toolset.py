# --------------------------------------------------------------------------
# Info      :   The tools of a conversation as the loop sees them: the built-in ones, the MCP…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The tools of a conversation as the loop sees them: the built-in ones, the MCP servers' tools, and the permission policy.

``HarnessTools`` joins what ``tools`` / ``permissions`` (the built-ins) and ``mcp`` (connected servers) provide into the
``loop.Tools`` interface, and says how a call looks on the page (``display``, ``action``). An MCP tool is offered to the
model as ``mcp__<server>__<tool>`` (a function name may hold letters, digits, ``_`` and ``-``, 64 at most); that is also the
form the page already recognises for the shared memory's tools (``toolinfo.memory_tool``).

Only the bundled server's locally trusted annotations may grant automatic permission. Third-party MCP annotations
are untrusted: their tools ask unless the user explicitly approved that tool or selected ``full``.

In Plan mode (``plan``) the permission level is set aside: reads and read-only commands run, anything that could change
something is refused. Only locally trusted, read-only MCP tools run; memory writes do not bypass Plan mode.

``ask_user`` (``asking``) is the model's way to put a question to the user. It is offered when the conversation can show
the question (``asker``), asks no permission itself, and is shown on the page as the AskUser row the other engines have.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from core.harness.turn_operations import TurnOperations
from core.harness import asking, plan_approval, recall_tool
from core.session import output_store as outputs
from core.harness.command_call import ALLOW, ASK, DENY, Call, Outcome, Verdict
from core.extension.mcp import McpClient, McpTool
from core.harness.permissions import (
    _rememberable_command,
    action_view,
    decide,
    remember_key,
)
from core.tool.shell_watch import ShellStatus, ShellWatch
from core.tool.shell import RUNNER_SHELL_DESCRIPTION
from core.tool.registry import ToolContext, ToolError, ToolRegistry, ToolSpec
from core.prompt.interaction import ActionView, QuestionView

MCP_PREFIX = "mcp__"
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")
NAME_LIMIT = 64
PLAN_REFUSAL = (
    "Plan mode is on: nothing may be changed yet, so this was not done. Only reading and searching run. Finish the plan as "
    "your answer; the user switches to Auto to let you carry it out."
)

READ_ONLY_REFUSAL = (
    "This Fusion brief is read-only: no edits or non-read-only commands are allowed."
)
IDENTITY_REFUSAL = "This tool is not available to the expert's Fusion identity."

Asker = Callable[[Call, tuple[QuestionView, ...]], Awaitable["list[str | list[str]] | None"]]
"""Shows the questions of a call and waits: the answers (one per question), or ``None`` when the user skipped them."""


def mcp_name(server: str, tool: str) -> str:
    raw = MCP_PREFIX + server + "__" + tool
    name = _UNSAFE.sub("_", raw)
    if name != raw or len(name) > NAME_LIMIT or "__" in server or "__" in tool:
        suffix = "__" + hashlib.sha256((server + "\0" + tool).encode("utf-8")).hexdigest()[:12]
        name = name[: NAME_LIMIT - len(suffix)] + suffix
    return name


def ui_call(
    registry: ToolRegistry, name: str, args: Mapping[str, Any]
) -> tuple[str, dict[str, Any]]:
    """How a call of ``name`` with ``args`` is shown: the page's tool name and the input its summary line reads."""
    if name == asking.NAME:
        return "AskUser", {"questionnaire": asking.questionnaire(args)}
    spec = registry.get(name)
    if spec is not None:
        return spec.ui_name, registry.ui_input(name, args)
    return name, dict(args)


class HarnessTools:
    def __init__(
        self,
        registry: ToolRegistry,
        context: ToolContext,
        level: str,
        clients: Sequence[McpClient] = (),
        *,
        asker: Asker | None = None,
    ) -> None:
        self.registry = registry
        self.context = context
        self.level = level
        self.clients = list(clients)
        self.connections = None
        self.asker = asker
        self.recovery_ask: Callable[[Call, Verdict], str | None] | None = None
        self.recovery_guard: Callable[[Call], str] | None = None
        self.recovery_pause: Callable[[], bool] | None = None
        self.tool_started: Callable[[Call, str], None] | None = None
        self.tool_recorded: Callable[[Call, Outcome, str], Awaitable[None]] | None = None
        self.tool_finished: Callable[[Call, Outcome, str], Awaitable[None]] | None = None
        self.plan_submitter: Callable[[str], None] | None = None
        self.turn_operations = TurnOperations()
        self.identity_tools: frozenset[str] | None = None
        self.read_only_brief = False
        self.frozen_paths: tuple[str, ...] | None = None
        self.read_only_commands = False
        self.strict_context = False
        self.runner_shell = (
            False  # Enabled only by the Fusion delegation that owns the hard deadline.
        )
        self.active_shell: ShellWatch | None = None
        self.shell_progress: Callable[[Call, ShellStatus], None] | None = None
        self.shell_health_check: Callable[[Call, ShellStatus], str | None] | None = None
        self.permission_parent: HarnessTools | None = None
        """Fusion experts use the main session's live level and grants, without sharing their own approvals back."""
        self.plan = False
        """Plan mode (set by the controller for the turn): only reading, searching and read-only commands run."""
        self.remembered: set[str] = set()
        self._mcp: dict[str, tuple[McpClient, McpTool]] = {}
        self.refresh()

    def refresh(self) -> None:
        """Read the connected servers' tools again (a server may have come up since)."""
        # A disconnected server is an unavailable tool, not a different prompt. Keep known schemas and their order.
        found = {}
        for client in self.clients:
            for tool in client.tools:
                name = mcp_name(tool.server, tool.name)
                if name in found:
                    raise ValueError(
                        "MCP tool names must be unique; check duplicate server/tool definitions."
                    )
                found[name] = (client, tool)
        self._mcp = dict(sorted(found.items()))
        self._server_notes = sorted((client.name, client.instructions) for client in self.clients)

    # ------------------------------------------------------------------ loop.Tools

    def declarations(self) -> list[dict[str, Any]]:
        declared = [
            {"name": spec.name, "description": spec.description, "parameters": spec.parameters}
            for spec in self.registry.specs()
        ]
        if self.runner_shell:
            for item in declared:
                if item["name"] == "shell":
                    schema = item["parameters"]
                    item["parameters"] = {
                        **schema,
                        "properties": {
                            k: v for k, v in schema["properties"].items() if k != "timeout"
                        },
                    }
                    item["description"] = RUNNER_SHELL_DESCRIPTION
                    break
        if self.asker is not None:
            declared.append(dict(asking.DECLARATION))
        if self.plan_submitter is not None:
            declared.append(dict(plan_approval.DECLARATION))
        for item in self.turn_operations.declarations():
            if self._reserved(item["name"]):
                raise ValueError(f"Turn operation conflicts with a reserved tool: {item['name']}")
            declared.append(item)
        if self._history_declared():
            declared.append(dict(recall_tool.DECLARATION))
        for name, (_, tool) in self._mcp.items():
            declared.append(
                {"name": name, "description": tool.description, "parameters": tool.input_schema}
            )
        return (
            [item for item in declared if not self.identity_refusal(item["name"])]
            if self.identity_tools is not None
            else declared
        )

    def _history_declared(self) -> bool:
        return bool(getattr(self.context.history_recall, "declared", False))

    def identity_refusal(self, name: str) -> str:
        kinds = self.identity_tools
        if kinds is None:
            return ""
        spec = self.registry.get(name)
        mcp = self._mcp.get(name)
        if mcp is not None:
            _, tool = mcp
            if tool.server == "wittycode-memory":
                if tool.name not in ("memory_search", "memory_read"):
                    return IDENTITY_REFUSAL
                kind = "read"
            else:
                kind = "read" if tool.read_only else "edit"
        elif spec is not None:
            kind = spec.kind
        elif (operation := self.turn_operations.get(name)) is not None:
            if operation.expert_kind is None:
                return IDENTITY_REFUSAL
            kind = operation.expert_kind
        elif name in (asking.NAME, plan_approval.NAME, recall_tool.NAME):
            return IDENTITY_REFUSAL
        else:
            return ""  # Unknown names still go through the usual unknown-tool handling.
        if kind == "edit" and self.read_only_brief:
            return READ_ONLY_REFUSAL
        return "" if kind in kinds else IDENTITY_REFUSAL

    def known(self, name: str) -> bool:
        return not self.identity_refusal(name) and (
            self.registry.get(name) is not None
            or name in self._mcp
            or (name == asking.NAME and self.asker is not None)
            or (name == plan_approval.NAME and self.plan_submitter is not None)
            or self.turn_operations.get(name) is not None
            or (name == recall_tool.NAME and self._history_declared())
        )

    def _identity_check(self, call: Call) -> Verdict | None:
        reason = self.identity_refusal(call.name)
        if reason:
            return Verdict(DENY, reason)
        if self.frozen_paths is not None:
            spec = self.registry.get(call.name)
            if spec is not None and spec.kind == "edit":
                raw = call.args.get("file_path")
                if not isinstance(raw, str):
                    return Verdict(DENY, "An unscoped write is outside the frozen unit.")
                try:
                    root = self.context.project
                    target = (root / raw).resolve()
                    if not any(target.is_relative_to(root / path) for path in self.frozen_paths):
                        return Verdict(DENY, "Write outside frozen unit paths.")
                except (OSError, ValueError, RuntimeError):
                    return Verdict(DENY, "Invalid frozen unit path.")
            mcp = self._mcp.get(call.name)
            if mcp and not (getattr(mcp[0], "trusted_annotations", False) and mcp[1].read_only):
                return Verdict(DENY, "This server tool cannot establish the frozen write scope.")
        if self.read_only_brief or self.read_only_commands:
            spec = self.registry.get(call.name)
            if spec is not None and spec.kind == "exec":
                verdict = self._planned(spec, call)
                if verdict.verdict != ALLOW:
                    reason = READ_ONLY_REFUSAL
                    if self.read_only_commands and not self.read_only_brief:
                        reason = "This work order only allows read-only shell commands. " + (
                            "Use create_file/edit_file within the granted paths; leave commands that need wider access to Main."
                            if self.frozen_paths
                            else "No file writes are granted to this work order."
                        )
                    if verdict.reason != PLAN_REFUSAL:
                        reason += f" {verdict.reason}"
                    return Verdict(DENY, reason)
                if not self.read_only_commands:
                    return verdict  # Work orders still check live grants.
        return None

    def _intent_check(self, call: Call) -> str:
        guard = self.turn_operations.guard
        if guard is None:
            return ""
        spec = self.registry.get(call.name)
        mcp = self._mcp.get(call.name)
        changes = bool(
            spec
            and (
                spec.kind == "edit"
                or spec.kind == "exec"
                and self._planned(spec, call).verdict != ALLOW
            )
        ) or bool(mcp and not (mcp[1].read_only and getattr(mcp[0], "trusted_annotations", False)))
        return guard(call, call.name == plan_approval.NAME, changes)

    def _reserved(self, name: str) -> bool:
        return (
            self.registry.get(name) is not None
            or name.startswith(MCP_PREFIX)
            or name in (asking.NAME, plan_approval.NAME, recall_tool.NAME, "read_output")
        )

    def check(self, call: Call) -> Verdict:
        if self.turn_operations.get(call.name) is not None and self._reserved(call.name):
            return Verdict(DENY, "Turn operations cannot replace built-in or server tools.")
        identity = self._identity_check(call)
        if identity is not None:
            return identity
        if refusal := self._intent_check(call):
            return Verdict(DENY, refusal)
        parent = self.permission_parent
        plan = self.plan or parent is not None and parent.plan
        level = parent.level if parent is not None else self.level
        remembered = self.remembered | parent.remembered if parent is not None else self.remembered
        if call.name == plan_approval.NAME and self.plan_submitter is not None:
            return (
                Verdict(ALLOW)
                if plan
                else Verdict(DENY, "Plans can only be submitted in Plan mode.")
            )
        if call.name == asking.NAME:
            return Verdict(ALLOW)  # (asking is not an action: the question is the user's say)
        if call.name == "read_output":
            return Verdict(
                ALLOW
            )  # Validated opaque references only, confined to this conversation.
        if call.name == recall_tool.NAME:
            # A read of this session's own archive under the turn ledger; it is never an action on the workspace.
            return (
                Verdict(ALLOW)
                if getattr(self.context.history_recall, "enabled", False)
                else Verdict(DENY, recall_tool.UNAVAILABLE)
            )
        if (op := self.turn_operations.get(call.name)) is not None:
            return Verdict(DENY, PLAN_REFUSAL) if plan and not op.allow_plan else Verdict(ALLOW)
        spec = self.registry.get(call.name)
        if spec is not None:
            if plan:
                return self._planned(spec, call)
            return self._decided(spec, call, level, remembered)
        binding = self._mcp.get(call.name)
        if binding is None:
            return Verdict(DENY, f"There is no tool named {call.name!r}.")
        client, tool = binding
        trusted = getattr(client, "trusted_annotations", False)
        if plan:
            return Verdict(ALLOW) if trusted and tool.read_only else Verdict(DENY, PLAN_REFUSAL)
        if level == "full" or trusted and tool.harmless or f"mcp:{call.name}" in remembered:
            return Verdict(ALLOW)
        return Verdict(ASK, f"tool of the server {tool.server}")

    def _decided(
        self,
        spec: ToolSpec,
        call: Call,
        level: str | None = None,
        remembered: set[str] | None = None,
    ) -> Verdict:
        decision = decide(
            level or self.level,
            spec,
            call.args,
            self.context,
            remembered=self.remembered if remembered is None else remembered,
        )
        if self.permission_parent is not None:
            # The expert keeps its own output/read tracking, but neither session's protected paths may be bypassed.
            parent = decide(
                level or self.level,
                spec,
                call.args,
                self.permission_parent.context,
                remembered=self.remembered if remembered is None else remembered,
            )
            if parent.verdict == DENY or decision.verdict == ALLOW:
                decision = parent
        return Verdict(decision.verdict, decision.reason)

    def _planned(self, spec: ToolSpec, call: Call) -> Verdict:
        """Plan mode: a read runs as at the ``ask`` level (one outside the project still asks), a command runs only when it is
        a read-only one that the ``code`` level lets through, everything else is refused. What the user allowed for the rest
        of the session (``remembered``) does not count here, and the protected places stay denied whatever the level."""
        if spec.kind == "read":
            return self._decided(spec, call, "ask", set())
        if spec.kind == "exec":
            verdict = self._decided(spec, call, "code", set())
            if verdict.verdict != ASK:
                return verdict
        return Verdict(DENY, PLAN_REFUSAL)

    def parallel_safe(self, call: Call) -> bool:
        """Only independently authorized reads without hooks can share a parallel step."""
        if self.strict_context:
            return False
        if self.connections is not None:
            hint = getattr(self.connections, "has_tool_hooks", None)
            if hint is None or hint(self.context.project):
                return False
        return (
            not call.problem
            and call.name in ("read_file", "list_dir", "glob", "grep")
            and self.known(call.name)
            and self.check(call).verdict == ALLOW
        )

    def parallel_group(self, call: Call) -> str:
        return "reads" if self.parallel_safe(call) else ""

    def remember(self, call: Call) -> None:
        spec = self.registry.get(call.name)
        if (
            spec is not None
            and spec.kind == "exec"
            and not _rememberable_command(str(call.args.get("command") or ""))
        ):
            return
        if spec is not None:
            self.remembered.add(remember_key(spec, call.args, self.context))
        elif call.name in self._mcp:
            self.remembered.add(f"mcp:{call.name}")

    async def run(self, call: Call) -> Outcome:
        before = self.check(call)
        if before.verdict == DENY or not self.known(call.name):
            reason = before.reason or f"There is no tool named {call.name!r}."
            return Outcome(f"Refused: {reason}", True)
        if self.recovery_guard is not None and (refusal := self.recovery_guard(call)):
            return Outcome(f"Refused: {refusal}", True)
        spec = self.registry.get(call.name)
        kind = spec.kind if spec is not None else "external" if call.name in self._mcp else "read"
        operation = self.turn_operations.get(call.name)
        if self.tool_started is not None:
            self.tool_started(call, kind)
        if self.connections is not None:
            from core.extension.local_sources import ConnectionError

            try:
                await self.connections.hooks(
                    "PreToolUse",
                    self.context.project,
                    {"tool_name": call.name, "tool_input": call.args},
                )
            except ConnectionError as error:
                outcome = Outcome(str(error), True, cancelled=True)
                if self.tool_recorded is not None:
                    await self.tool_recorded(call, outcome, kind)
                return outcome
        current = (
            self.check(call)
            if self.connections is not None or self.tool_started is not None
            else before
        )
        if operation is not self.turn_operations.get(call.name):
            outcome = Outcome("Refused: the turn operation changed before execution.", True)
        elif current.verdict == DENY or (current.verdict == ASK and before.verdict == ALLOW):
            outcome = Outcome(f"Refused: {current.reason}", True)
        elif operation is not None:
            outcome = await operation.invoke(call)
        else:
            outcome = await self._run(call)
        if self.tool_recorded is not None:
            await self.tool_recorded(call, outcome, kind)
        if self.connections is not None:
            from core.extension.local_sources import ConnectionError

            try:
                await self.connections.hooks(
                    "PostToolUse",
                    self.context.project,
                    {
                        "tool_name": call.name,
                        "tool_input": call.args,
                        "tool_response": outcome.output,
                    },
                )
            except ConnectionError as error:
                outcome.output += "\n" + str(error)
        if self.tool_finished is not None:
            await self.tool_finished(call, outcome, kind)
        return outcome

    async def _run(self, call: Call) -> Outcome:
        if call.name == plan_approval.NAME and self.plan and self.plan_submitter is not None:
            text, problem = plan_approval.parse(call.args)
            if problem:
                return Outcome(problem, True)
            self.plan_submitter(text)
            return Outcome(
                "The plan has been submitted. Wait for the user's decision; do not start execution."
            )
        if call.name == asking.NAME and self.asker is not None:
            views, problem = asking.parse(call.args)
            if problem:
                return Outcome(problem, True)
            answers = await self.asker(call, views)
            if answers is None:
                return Outcome(asking.SKIPPED, cancelled=True)
            return Outcome(asking.result(views, answers))
        if call.name == recall_tool.NAME:
            bound = self.context.history_recall
            if not getattr(bound, "enabled", False):
                return Outcome("Refused: " + recall_tool.UNAVAILABLE, True)
            question, reason, problem = recall_tool.parse(call.args)
            if problem:
                return Outcome(problem, True)
            # Disk IO on the session archive; a worker thread keeps the loop free like the registry's sync handlers.
            text = await asyncio.to_thread(bound, question, reason)
            outcome = Outcome(text, text.startswith("[recall] denied"))
            store = getattr(self.context, "outputs", None)
            if store is not None and outputs.retained(text):
                # The result would be retained wholesale; attach a real reference to the non-evidence note instead,
                # so the archive text never enters the store and read_output cannot replay it past the ledger.
                try:
                    outcome.reference = await asyncio.to_thread(store.put, outputs.NOT_REPLAYABLE)
                except (OSError, ToolError):
                    pass
            return outcome
        spec = self.registry.get(call.name)
        if spec is not None:
            if call.name == "shell" and self.runner_shell:

                def on_status(status: ShellStatus) -> str | None:
                    if self.shell_progress is not None:
                        self.shell_progress(call, status)
                    return (
                        self.shell_health_check(call, status)
                        if self.shell_health_check is not None
                        else None
                    )

                watch = self.active_shell = ShellWatch(on_status)
                try:
                    # Ignore a legacy/hallucinated timeout instead of bringing back a second timer.
                    args = {k: v for k, v in call.args.items() if k != "timeout"}
                    result = await self.registry.run(
                        call.name, args, replace(self.context, shell_watch=watch)
                    )
                finally:
                    self.active_shell = None
            else:
                result = await self.registry.run(call.name, call.args, self.context)
            return Outcome(
                result.output,
                result.is_error,
                tuple(result.diffs),
                images=result.images,
                write_receipt=result.write_receipt,
            )
        binding = self._mcp.get(call.name)
        if binding is None:
            return Outcome(f"There is no tool named {call.name!r}.", True)
        client, tool = binding
        result_ = await client.call(tool.name, call.args)
        return Outcome(result_.text, result_.is_error)

    # ------------------------------------------------------------------ the page

    def display(self, call_name: str, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        return ui_call(self.registry, call_name, args)

    def action(self, call: Call) -> ActionView:
        if call.name == asking.NAME:
            return ActionView(
                kind="ask_user", tool_use_id=call.call_id, tool_name="AskUser", title="回答问题"
            )
        spec = self.registry.get(call.name)
        if spec is not None:
            return action_view(call.call_id, spec, call.args, self.context)
        _, tool = self._mcp[call.name]
        return ActionView(
            kind="mcp",
            tool_use_id=call.call_id,
            tool_name=call.name,
            title=f"调用 MCP 工具 {tool.name}（{tool.server}）",
        )

    def servers(self) -> list[tuple[str, str]]:
        """``(name, instructions)`` of the connected servers, for the system prompt."""
        return list(self._server_notes)
