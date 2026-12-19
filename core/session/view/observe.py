# --------------------------------------------------------------------------
# Info      :   Project one turn into its transcript and observers.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Ignore all late updates from a replaced execution.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Turn-scoped observations for model streams and native callbacks."""

from __future__ import annotations

from core.fusion import Staging, mark_candidates, sections_for, unflag

import asyncio
from core.session.summary.source import compact_turn
import contextlib
import errno
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol
from core.harness.errors import WittyHarnessError
from core.provider.inference import Finished, Usage
from core.extension.customization import global_instructions
from core.extension import skills
from core.harness import compact
from core.prompt.history import prune_tool_images
from core.prompt.interaction import ActionView
from core.harness.command_call import Call, Outcome, Verdict
from core.harness.runtime import Observer, Steer
from core.harness.diagnostics import MAX_RECORDS, RequestTrace
from core.prompt.instructions import build_instructions, changed_context
from core.tool.diffs import diff_to_json
from core.tool.registry import ToolError
from core.harness.toolset import HarnessTools
from core.session.turn.record import ToolStatus, Turn
from core.session.state import PLAN
from core.harness.attempt import RunHandle
from core.harness.permissions import ToolApprovals
from core.session.checkpoint.writer import CheckpointWriter
from core.session.input.steering import LiveSteers
from core.session.record.output import OutputStore
from core.session.record.saved import SavedSession
from core.session.turn.slot import ExecutionSlot
from core.session.view.transcript import Transcript
from core.tool.registry import ToolContext


class ObservedSession(Protocol):
    """The session state an observer may use while its turn owns the execution."""

    session_id: str
    project: Path
    autonomy: str
    manager: Any
    approvals: ToolApprovals
    checkpoints: CheckpointWriter
    steering: LiveSteers
    saved: SavedSession
    slot: ExecutionSlot
    transcript: Transcript
    tool_context: ToolContext | None
    outputs: OutputStore
    request_trace: RequestTrace
    prompt_notes: tuple[str, ...]
    proposed_plan: str
    fusion_identity: Any
    fusion_parent: ObservedSession | None

    @property
    def running_model(self) -> str: ...
    @property
    def active_team(self) -> Any: ...
    @property
    def execution(self) -> RunHandle[None] | None: ...
    @property
    def current_turn(self) -> Turn | None: ...
    def live_turn(self) -> Turn | None: ...
    def model_progress(self) -> None: ...
    def changed(self) -> None: ...
    def add_usage(self, usage: Usage) -> None: ...
    def economic_window(self, window: int) -> int | None: ...
    def context_window(self) -> int | None: ...


class TurnObserver(Observer):
    """What the loop reports, as the transcript the page shows.

    It belongs to one turn (``owner``). A stop that ran out of patience ends the turn while its loop is still winding
    down; that loop goes on reporting, and none of it may reach the turn that follows (its text, its tool results, its
    token counts, the steers waiting for it) or the log: once ``owner`` is not the controller's turn, every report is dropped."""

    def __init__(
        self,
        controller: ObservedSession,
        tools: HarnessTools,
        owner: Turn,
        *,
        instructions: str = "",
        candidate: bool = False,
    ) -> None:
        self.ctl = controller
        self.tools = tools
        self.owner = owner
        self.execution = controller.execution
        self.expert_watch = None
        self.instructions = instructions
        """The turn's instructions: with the tool declarations, what every request holds besides the conversation."""
        self._planning_outputs: tuple[list[str], bool] = ([], False)
        self._compacted_to = 0
        """The estimate right after the last compaction of this turn (or at the last one that could not help)."""
        self._staging = Staging() if candidate else None
        """A Fusion main turn's answer text stays buffered until the step's fate is known (fusion.candidate)."""
        self._flagged: dict[str, dict[str, Any]] = {}
        """Log items marked ``CANDIDATE`` while still buffered, by staged id — the mark comes off at publication."""
        self._answer_pass = 0

    @property
    def current(self) -> bool:
        return self.ctl.current_turn is self.owner

    @property
    def _turn(self) -> Turn | None:
        return self.ctl.live_turn() if self.current else None

    def _emit(self, kind: str, value: object) -> None:
        """Report only to the execution that owns this observer."""

        if self.current and self.execution is not None:
            self.execution.emit(kind, value)

    def working(self, state: str | None) -> None:
        if not self.current:
            return
        if state == "thinking" and self._staging is not None:
            # A new request begins: the previous request's unflushed text was mid-turn progress after all.
            self._release_staged()
            self._staging.begin()
        self._emit("state", state)
        self.ctl.transcript.set_working_state(
            {"running_tool": "executing_tool"}.get(state or "", state)
        )
        self.ctl.changed()

    def _release_staged(self) -> None:
        """Buffered answer text that turned out mid-turn: publish it now, in the order it was written."""
        if self._staging is None or not self._staging.staged():
            return
        turn = self._turn
        published: list[str] = []
        for item_id, text, done in self._staging.flush():
            if turn is None:
                continue  # Without the turn it never renders; keep the mark so the reopened view agrees.
            published.append(item_id)
            self._emit("text_done" if done else "text_delta", (self._text_key(item_id), text))
            if done:
                self.ctl.transcript.end_text(turn, self._text_key(item_id), 0, text)
            else:
                self.ctl.transcript.append_text(turn, self._text_key(item_id), 0, text)
        if turn is not None:
            self.ctl.changed()
            if unflag(self._flagged, published):
                self.ctl.checkpoints.schedule()  # The CANDIDATE mark comes off with the same write the publication reaches.

    def begin_step(self) -> None:
        if self._staging is not None:
            self._staging.begin()

    def hold_answer(self) -> bool:
        """Keep the staged answer internal: the continuation the caller runs next supersedes it (the log keeps it)."""
        if self._staging is None:
            return False
        held = self._staging.drop()
        self._flagged.clear()  # Forget the ids: a reused id in the next run must never unmark the superseded draft.
        return held

    def release_answer(self) -> None:
        self._release_staged()

    def preserve_answer(self) -> None:
        self._release_staged()
        self._answer_pass += 1  # Native providers may recycle the same message id on continuation.

    def _text_key(self, item_id: str) -> str:
        return f"fusion-{self._answer_pass}:{item_id}" if self._answer_pass else item_id

    def text_delta(self, item_id: str, text: str) -> None:
        if self._turn is not None:
            if self._staging is None or not self._staging.delta(item_id, text):
                self._emit("text_delta", (self._text_key(item_id), text))
                self.ctl.transcript.append_text(self._turn, self._text_key(item_id), 0, text)
                self.ctl.changed()
            if text.strip():
                self.ctl.model_progress()

    def text_done(self, item_id: str, text: str) -> None:
        if self._turn is not None:
            if self._staging is None or not self._staging.done(item_id, text):
                self._emit("text_done", (self._text_key(item_id), text))
                self.ctl.transcript.end_text(self._turn, self._text_key(item_id), 0, text)
                self.ctl.changed()
            if text.strip():
                self.ctl.model_progress()

    def message_snapshot(self, item_id: str, kind: str, text: str, *, streaming=False) -> None:
        turn = self._turn
        if turn is not None:
            if kind != "text":
                self._release_staged()
            staged = (
                kind == "text"
                and self._staging is not None
                and self._staging.snapshot(item_id, text, streaming=streaming)
            )
            if not staged:
                key = self._text_key(item_id) if kind == "text" else item_id
                self.ctl.transcript.snapshot_message(turn, key, kind, text, streaming=streaming)
                if kind == "text":
                    self._emit("text_done", (key, text))
                self.ctl.changed()
            if text.strip():
                self.ctl.model_progress()

    def thinking_delta(self, item_id: str, text: str) -> None:
        if self._turn is not None:
            self._release_staged()  # Thinking comes after the answer text it follows: that text was progress.
            self.ctl.transcript.append_thinking(self._turn, item_id, 0, text)
            if text.strip():
                self.ctl.model_progress()
            self.ctl.changed()

    def thinking_done(self, item_id: str, text: str) -> None:
        if self._turn is not None:
            self._release_staged()
            self.ctl.transcript.end_thinking(self._turn, item_id, 0, text=text or None)
            if text.strip():
                self.ctl.model_progress()
            self.ctl.changed()

    def call_begun(self, item_id: str, call_id: str, name: str) -> None:
        if self._turn is not None:
            if self._staging is not None:
                self._staging.calls = True
            self._release_staged()  # The text before a tool call is mid-turn progress, not the answer.
            ui_name, _ = self.tools.display(name, {})
            self.ctl.transcript.ensure_tool(self._turn, call_id, ui_name)
            self._emit("tool_started", (call_id, ui_name))
            self.ctl.model_progress()
            self.ctl.changed()

    def call_ready(self, call: Call) -> None:
        turn = self._turn
        if turn is None:
            return
        self._release_staged()
        ui_name, data = self.tools.display(call.name, call.args)
        tool = self.ctl.transcript.ensure_tool(turn, call.call_id, ui_name)
        self.ctl.transcript.set_tool_input(turn, tool, data, final=True)
        self.ctl.model_progress()
        self.ctl.changed()

    async def ask(self, call: Call, verdict: Verdict, *, action: ActionView | None = None) -> str:
        if not self.current:
            return "cancel"
        if self.tools.recovery_ask is not None:
            answer = self.tools.recovery_ask(call, verdict)
            if answer is not None:
                return answer
        if self.execution is None:
            return await self.ctl.approvals.permission(call, self.tools, action=action)
        with self.execution.approval_wait():
            return await self.ctl.approvals.permission(call, self.tools, action=action)

    async def call_running(self, call: Call) -> None:
        if not self.current:
            return
        spec = self.tools.registry.get(call.name)
        if spec is None or spec.kind != "read" or self.tools.connections is not None:
            await self.ctl.checkpoints.durable(
                required=True
            )  # Failure must prevent the tool and its hooks from running.
        turn = self._turn
        tool = turn.tools.get(call.call_id) if turn is not None else None
        if turn is not None and tool is not None:
            self.ctl.transcript.tool_running(turn, tool)
            self.ctl.changed()

    async def retain_output(self, call: Call, outcome: Outcome) -> None:
        from core.session.record.output import UNRETAINED, OutputLimitError, retained

        if (
            not self.current
            or call.name in UNRETAINED
            or outcome.reference
            or not retained(outcome.output)
        ):
            return
        work = asyncio.create_task(asyncio.to_thread(self.ctl.outputs.put, outcome.output))
        try:
            outcome.reference = await asyncio.shield(work)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                outcome.reference = await work
            raise
        except OutputLimitError as error:
            raise WittyHarnessError(error.reason, params=error.params) from error
        except ToolError as error:
            raise WittyHarnessError(
                "harness.output.verify", params={"failure": error.public_copy()}
            ) from error
        except OSError as error:
            reason = "harness.output.storage"
            if error.errno == errno.ENOSPC:
                reason = "harness.output.disk"
            elif isinstance(error, PermissionError):
                reason = "harness.output.permission"
            raise WittyHarnessError(reason, detail={"errno": error.errno}) from error

    def call_done(self, call: Call, outcome: Outcome) -> None:
        if not self.current:
            return
        turn = self._turn
        status = "cancelled" if outcome.cancelled else "error" if outcome.is_error else "done"
        self.ctl.saved.tools[call.call_id] = {
            "status": status,
            "diffs": [diff_to_json(diff) for diff in outcome.diffs],
        }
        if turn is None:
            return
        tool = turn.tools.get(call.call_id)
        if tool is None:
            ui_name, data = self.tools.display(call.name, call.args)
            tool = self.ctl.transcript.ensure_tool(turn, call.call_id, ui_name)
            self.ctl.transcript.set_tool_input(turn, tool, data, final=True)
        if outcome.diffs:
            self.ctl.transcript.set_tool_diffs(turn, tool, outcome.diffs, source="result")
        self.ctl.transcript.finish_tool(
            turn,
            tool,
            outcome.output,
            status={"cancelled": ToolStatus.CANCELLED, "error": ToolStatus.ERROR}.get(
                status, ToolStatus.DONE
            ),
        )
        self.ctl.changed()

    def present(self, key: str, **values: object) -> str:
        return self.ctl.manager.present(key, **values)

    def notice(self, text: str) -> None:
        if self.current:
            self._release_staged()
            self.ctl.transcript.add_notice(text)
            self.ctl.changed()

    def usage(self, usage: Usage) -> None:
        if self.current:
            self._emit("usage", usage)
            self.ctl.add_usage(usage)

    def request_done(
        self, request: dict[str, Any], finished: Finished | None, seconds: float, failed: bool
    ) -> None:
        if self.current:
            if self.execution is not None:
                usage = finished.usage if finished is not None else None
                self.execution.record_usage(usage.tokens().total if usage is not None else None)
            if self._staging is not None:
                if failed:
                    self._staging.drop()
                    self._flagged.clear()
                elif self._staging.calls:
                    # A request that made calls ends a step that continues: its text is progress, show it.
                    self._release_staged()
            fusion = self.ctl.active_team or getattr(self.ctl.fusion_parent, "active_team", None)
            if fusion is not None:
                usage = finished.usage if finished is not None else None
                if self.ctl.active_team is not None:
                    names, mixed = self._planning_outputs
                    fusion.metrics.planning_reply(
                        names, mixed or failed, usage.tokens() if usage is not None else None
                    )
                    self._planning_outputs = ([], False)
                fusion.metrics.request(
                    self.ctl.session_id,
                    usage is not None,
                    usage.input_tokens if usage is not None else None,
                )
            self.ctl.saved.requests.append(
                self.ctl.request_trace.record(request, finished, seconds, failed)
            )
            del self.ctl.saved.requests[:-MAX_RECORDS]
            self.ctl.checkpoints.schedule()

    def history_grew(self, items: Sequence[dict[str, Any]]) -> None:
        if self.current:
            # The own-loop emits the current reply's items immediately before request_done. Never scan the archive
            # or split a shared response bill according to text length. Retain names only, never request content.
            if self.ctl.active_team is not None and any(
                i.get("type") == "function_call" for i in items
            ):
                self._planning_outputs = (
                    [i.get("name", "") for i in items if i.get("type") == "function_call"],
                    any(i.get("type") not in ("function_call", "reasoning") for i in items),
                )
            if self._staging is not None and self._staging.staged():
                # Still buffered as they are saved: marked now, unmarked the moment their text is published.
                self._flagged.update(mark_candidates(items, self._staging))
            self.ctl.saved.items.extend(
                items
            )  # (the loop works on the view; the log is what the page and the file are made of)
            if any(item.get("wc_images") for item in items):
                prune_tool_images(
                    self.ctl.saved.items
                )  # Include the part of the log that is no longer in the view.
            self.ctl.checkpoints.schedule()

    def fixed(self) -> int:
        """Tokens of what every request of the turn holds besides the conversation."""
        return compact.fixed_tokens(
            self.instructions, self.tools.declarations(), self.ctl.manager.shape
        )

    def _compact_at(self, window: int) -> int:
        """Where the user wants the conversation compacted: their percent of the window (read at every request)."""
        settings = self.ctl.manager.settings
        identity = (
            self.ctl.fusion_identity
        )  # (a Fusion identity file may set its own point: design section 7)
        percent = (
            identity.compact_at
            if identity is not None and identity.compact_at
            else settings.chatgpt_compact_at
        )
        return int((self.ctl.economic_window(window) or window) * percent / 100)

    def tool_room(self, estimate: int, step: int) -> int | None:
        if not self.current:
            return None
        window = self.ctl.context_window()
        if window is None:
            return None
        if not self.ctl.manager.settings.chatgpt_compact:
            # (no summary comes first: the request that carries them is sent as it is, and has to fit the window)
            return max(0, compact.budget(window) - estimate)
        # (below the point where the conversation is compacted, so that the model reads them before any summary; when that
        # point is near or past, what one step may hold: a compaction keeps the newest step word for word)
        return max(
            0,
            self._compact_at(window) - 1 - estimate,
            compact.step_tokens(self.ctl.economic_window(window) or window) - step,
        )

    async def _fusion_context(self) -> tuple[str, dict[str, str], list[str], Any]:
        ctl = self.ctl
        found = await asyncio.to_thread(
            skills.discover, ctl.project, connections=getattr(ctl.manager, "connections", None)
        )
        settings = ctl.manager.settings
        sections: dict[str, str] = {}
        notes: list[str] = []
        current = await asyncio.to_thread(
            build_instructions,
            ctl.project,
            model=ctl.running_model,
            level=ctl.autonomy,
            servers=self.tools.servers(),
            notes=notes,
            plan=ctl.slot.mode == PLAN,
            skills=found,
            think_chinese=settings.think_chinese,
            answer_language=settings.answer_language,
            thinking_language=settings.thinking_language,
            sections=sections,
            include_project_rules=ctl.fusion_parent is None,
            global_rules=global_instructions(ctl.manager.profile_root),
        )
        for key, value in sections_for(ctl.active_team, self.tools).items():
            sections[key] = value
            current += "\n\n" + value
        return current, sections, notes, found

    async def before_tools(self) -> bool:
        fusion = self.ctl.active_team or getattr(self.ctl.fusion_parent, "active_team", None)
        if fusion is None:
            return True
        _, sections, _, _ = await self._fusion_context()
        previous = self.ctl.saved.prompt.get("sections")
        return (
            self.current
            and isinstance(previous, dict)
            and changed_context(previous, sections) is None
        )

    async def refresh_fusion_context(self, history: list[dict[str, Any]]) -> int:
        ctl = self.ctl
        current, sections, notes, found = await self._fusion_context()
        snapshot = ctl.saved.prompt
        previous = snapshot.get("sections")
        update = changed_context(previous, sections) if isinstance(previous, dict) else None
        if update is None or not self.current:
            return 0
        if ctl.tool_context is not None:
            ctl.tool_context.readable = skills.read_roots(found)
        snapshot.update(current=current, sections=sections)
        history.append(update)
        ctl.saved.items.append(update)
        await ctl.checkpoints.durable(required=True)
        if tuple(notes) != ctl.prompt_notes:
            ctl.prompt_notes = tuple(notes)
            for note in notes:
                ctl.transcript.add_notice(note)
        ctl.changed()
        return compact.estimate_item(update)

    async def prepare(self, history: list[dict[str, Any]], estimate: int, overflow: bool) -> bool:
        if not self.current:
            return False
        fusion = self.ctl.active_team or getattr(self.ctl.fusion_parent, "active_team", None)
        if self.ctl.checkpoints.failed:
            await self.ctl.checkpoints.durable(required=True)
        if fusion is not None:
            estimate += await self.refresh_fusion_context(history)
        window = self.ctl.context_window()
        over = False
        if not overflow:
            settings = self.ctl.manager.settings
            if (
                not settings.chatgpt_compact
            ):  # (the user's choice; the server's refusal still gets its compaction)
                return False
            # (no window known: nothing to compare with, the server's refusal is the signal; a second compaction in a
            # turn waits until the conversation has grown since the first, so that one that cannot help is not repeated;
            # but a request bigger than the window is not sent as it is: it is compacted, or the turn ends)
            over = window is not None and estimate > compact.budget(window)
            at = self._compact_at(window) if window is not None else 0
            if not over and (
                window is None or estimate < max(at, int(self._compacted_to * compact.PROGRESS))
            ):
                return False
        fixed = self.fixed()
        done = await compact_turn(
            self.ctl, self.owner, history, estimate, overflow, fixed, must_fit=overflow or over
        )
        if done:
            self.instructions = self.ctl.saved.prompt.get("instructions", self.instructions)
            fixed = self.fixed()
        # (after one that could not help too: it is not tried again before the conversation has grown)
        self._compacted_to = compact.estimate_items(history) + fixed if done else estimate
        return done

    def defer_retry(self, error: BaseException) -> bool:
        return (
            self.current
            and isinstance(error, WittyHarnessError)
            and error.retry_after is not None
            and self.tools.recovery_pause is not None
        )

    def tool_completed(self, call: Call, outcome: Outcome, *, kind="", native=None):
        if self.current and self.expert_watch is not None:
            spec = self.tools.registry.get(call.name)
            self.expert_watch.completed(
                call, outcome, kind or (spec.kind if spec else "other"), native
            )
            if self.expert_watch.pending:
                return self.expert_watch.assess
        return None

    def finish_requested(self) -> str:
        if not self.current:
            return ""
        if self.expert_watch is not None and self.expert_watch.watch.report:
            return "observer"
        if self.execution is not None and self.execution.token_limit_reached:
            return "token_limit"
        if self.ctl.slot.mode == PLAN and self.ctl.proposed_plan:
            return "plan"
        if self.tools.recovery_pause is not None and self.tools.recovery_pause():
            return "permission"
        return ""

    def has_steer(self) -> bool:
        return self.current and bool(self.ctl.steering.pending)

    def take_steer(self) -> list[Steer]:
        if not self.current:
            return []
        taken = self.ctl.steering.take(self._turn)
        if taken:
            self._release_staged()  # The answer goes on: what was written so far is progress.
        return taken

    def steer_given(self, steer: Steer) -> None:
        turn = self._turn
        if turn is not None:
            self.ctl.transcript.settle_steer(turn, steer.ref)
            self.ctl.changed()
