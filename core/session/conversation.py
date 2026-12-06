# --------------------------------------------------------------------------
# Info      :   Writable Harness-backed conversation state and session lifecycle.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Writable Harness-backed conversation state and session lifecycle."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from core.extension.mcp_host import McpHost
from core.extension.session_hooks import SessionHooks
from core.fusion.agent_team import AgentTeam
from core.harness import recall_tool
from core.harness.attempt import RunHandle
from core.harness.command_call import Call
from core.harness.context_limits import summary_effort
from core.harness.diagnostics import RequestTrace
from core.harness.result import ExecutionFacts
from core.harness.toolset import HarnessTools
from core.harness.turn_operations import TurnOperations
from core.memory.launch import new_run
from core.prompt.attachment import IMAGE, PDF, Attachment
from core.prompt.handoff import Handoff
from core.prompt.interaction import QuestionView
from core.provider.api.model_specs import economic_window
from core.provider.inference import Usage
from core.provider.openai.errors import ChatGPTError, friendly_failure
from core.provider.openai.input import user_item
from core.session import replay as saved_history
from core.session.archive_binding import ArchiveBinding
from core.session.archive_mirror import ArchiveMirror, archive_segment
from core.session.attempt_record import AttemptRecord
from core.session.checkpoint_repair import recover
from core.session.checkpoint_writer import CheckpointWriter, WriteState
from core.session.context import ContextState
from core.session.execution_slot import ExecutionSlot
from core.session.goal import GoalCheckpoint
from core.session.input_receipt import InputReceipt
from core.session.owned_sessions import require_public
from core.session.record import SavedSession
from core.session.service import TurnQuestions
from core.session.state import PLAN, LiveSettings, SessionState
from core.session.steering import LiveSteers
from core.session.store import FIRST_PROMPT
from core.session.token_count import Tokens
from core.session.transcript import Transcript
from core.session.turn import Turn, TurnStatus
from core.session.token_count import TurnMeter
from core.harness.permissions import ToolApprovals, normalize_level
from core.tool.registry import ToolContext
from core.tool.shell_watch import ShellStatus
from core.fusion.native_seat import NativeSeat
from core.session import summary_commands, turn_flow, turn_lifetime
from core.session.turn_lifetime import INTERRUPT_GRACE_SECONDS

if TYPE_CHECKING:
    from core.fusion.identity import Identity
    from core.session.model_engine import ModelSessionEngine

log = logging.getLogger("desktop.chatgpt")

DEFAULT_LEVEL = "code"
MODES = ("auto", PLAN)


def _create_team(session, registry, **options):
    from core.fusion.assembly import FusionTeam

    return FusionTeam(session, registry, **options)


@dataclass(eq=False)
class HarnessSession:
    """Owns one conversation: its transcript, the running turn and the pending approvals."""

    manager: ModelSessionEngine
    project: Path
    transcript: Transcript = field(default_factory=Transcript)
    state: SessionState = SessionState.OPENING
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    saved_title: str | None = None
    opened_at: float = field(default_factory=time.time)
    used_at: float = field(default_factory=time.time)
    active_at: float = field(default_factory=time.time)
    """When the conversation last had a message sent or answered (the sidebar's order and time)."""
    last_error: str = ""
    eviction_notice: str = ""
    context: ContextState = field(default_factory=ContextState)
    handoff: Handoff | None = None
    requested_model: str = ""
    speed: tuple[str, str] | str | None = (
        None  # A scoped session pick, or a saved Plan option checked for the active account.
    )
    reasoning: str = ""
    autonomy: str = DEFAULT_LEVEL
    """``ask`` | ``code`` | ``full`` (``harness.permissions``)."""
    mode: str = "auto"
    """``auto`` | ``spec`` (Plan: ``HarnessTools.plan``). A change reaches the next turn, not the one that runs."""
    saved_settings: LiveSettings | None = None
    expert_usage: Callable[[Tokens], None] | None = None
    engine: ClassVar[str] = "chatgpt"
    run: str = field(default_factory=new_run)
    """Tells the shared memory which conversation a note comes from (it is in the command of the memory server)."""
    preface: str = ""
    recalled: set[str] = field(default_factory=set)
    saved: SavedSession = field(init=False)
    meter: TurnMeter = field(default_factory=TurnMeter)
    _trace: RequestTrace = field(default_factory=RequestTrace)
    _hook_context: SessionHooks = field(default_factory=SessionHooks)
    slot: ExecutionSlot = field(init=False)
    _proposed_plan: str = ""
    """A plan submitted in the current turn; durable only after its call is paired and the turn ends."""
    _prompt_notes: tuple[str, ...] = ()
    """What the conversation last told the user about the instruction files (told again only when it changes)."""
    input_receipt: InputReceipt = field(default_factory=InputReceipt)
    steering: LiveSteers = field(default_factory=LiveSteers)
    servers: McpHost = field(init=False)
    _tools: HarnessTools | None = None
    _context: ToolContext | None = None
    approvals: ToolApprovals = field(init=False)
    questions: TurnQuestions = field(init=False)
    _listeners: list[Callable[[HarnessSession, str], None]] = field(default_factory=list)
    _background: set[asyncio.Task[Any]] = field(default_factory=set)
    _rating_tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    _close_requested: bool = False
    _close_task: asyncio.Task[None] | None = None
    team: AgentTeam = field(init=False)
    _fusion_parent: Any = None
    _fusion_identity: Identity | None = None
    _fusion_read_only: bool = False
    native_seat: NativeSeat = field(default_factory=NativeSeat, init=False)
    _unsent_prompt: str = ""
    archive_mirror: ArchiveMirror = field(init=False)
    checkpoints: CheckpointWriter = field(init=False)

    def __post_init__(self) -> None:
        self.saved = SavedSession(id=self.session_id, project=str(self.project))
        self.slot = ExecutionSlot(AttemptRecord(self.saved))
        self.team = AgentTeam(self, _create_team)
        self.approvals = ToolApprovals(self.transcript, self._live, self._changed)
        self.questions = TurnQuestions(self.transcript, self._live, self._changed)
        self._outputs = self.manager.sessions.outputs(self.session_id)
        self.archive_mirror = ArchiveMirror(
            record=lambda: self.saved,
            create=lambda: ArchiveBinding.create(self.manager, self.session_id),
            restore=lambda sid: ArchiveBinding.restore(self.manager, sid, self.session_id),
            segment=self._archive_segment,
            adopt_outputs=self._adopt_outputs,
            notice=self._storage_notice,
        )
        self.checkpoints = CheckpointWriter(
            self.manager.sessions,
            self.session_id,
            view=self._write_state,
            snapshot=self._snapshot,
            archive=self.archive_mirror,
            notice=self._storage_notice,
            spawn=self._spawn,
        )
        self.servers = McpHost(self.project, self.transcript.add_notice, self._changed)

    def send_prompt(self, text, attachments=(), **options):
        return turn_flow.submit(self, text, attachments, **options)

    def speed_choice(self):
        return turn_flow.speed_choice(self)

    async def steer(self, text, attachments=()):
        return self.steering.submit(
            self.slot.turn if self.state is SessionState.RUNNING else None,
            text,
            attachments,
            transcript=self.transcript,
            encode=user_item,
            changed=self._changed,
        )

    def take_unadopted(self):
        return self.steering.returned()

    async def interrupt(self):
        await turn_lifetime.interrupt(self)

    def turn_step_limit(self) -> int:
        maximum = self.manager.settings.max_steps
        handle = self.execution
        return handle.step_limit(maximum) if handle is not None else maximum

    @property
    def execution(self) -> RunHandle[None] | None:
        """Return the latest submitted turn's execution handle, not a compaction task."""

        return self.slot.execution

    @property
    def execution_log_start(self) -> int:
        """Return the history boundary for the currently accepted attempt."""

        return self.slot.record.start

    def reply_committed(self, turn: Turn) -> bool:
        return (
            bool(self.transcript.turns)
            and self.transcript.turns[-1] is turn
            and self.slot.end is not None
            and self.slot.end.reason == "done"
            and self.slot.committed(write_failed=self.checkpoints.failed)
        )

    def execution_facts(self, handle: RunHandle[None]) -> ExecutionFacts:
        """Expose only the settled checkpoint for the requested attempt, not a prior turn."""
        return self.slot.facts(handle, write_failed=self.checkpoints.failed)

    @property
    def _turn(self):
        return self.slot.turn

    @property
    def last_turn_end(self):
        return self.slot.end

    @property
    def stop_hook_blocked(self):
        return self.slot.blocked

    def _storage_notice(self, message):
        self.transcript.add_notice(message)
        self._changed()

    def _adopt_outputs(self, outputs):
        self._outputs = outputs
        if self._context is not None:
            self._context.outputs = outputs

    def _archive_segment(self, binding):
        if self.slot.turn and self._unsent_prompt == self.slot.turn.id:
            return None
        origin = self.saved.origin.get("fusionAcp")
        saved_native = origin.get("session") if isinstance(origin, dict) else None
        native = getattr(self.native_seat.acp, "session", "") or (
            saved_native if isinstance(saved_native, str) else ""
        )
        return archive_segment(
            binding,
            self.running_model or self.model or "",
            self.session_id,
            fusion=self.active_team is not None,
            native=native,
        )

    def _write_state(self):
        return WriteState(
            self.saved,
            self.slot.turn is not None,
            bool(self.transcript.turns),
            self._close_requested,
            self.state is SessionState.CLOSED,
        )

    def goal_checkpoint(self, retained: Callable[[], bool]) -> GoalCheckpoint:
        return GoalCheckpoint(self.saved, lambda: not retained() or self.checkpoints.now())

    def _snapshot(self) -> SavedSession:
        saved = self.saved
        saved.project = str(self.project)
        saved.title = self.title if self.title != "新会话" else saved.title
        saved.model, saved.reasoning, saved.autonomy = self.model, self.reasoning, self.autonomy
        saved.mode = PLAN if self.mode == PLAN else ""
        saved.modified_at = self.active_at
        saved.recalled = sorted(self.recalled)
        return saved

    # ------------------------------------------------------------------ plumbing

    def add_listener(self, callback: Callable[[HarnessSession, str], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[HarnessSession, str], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify(self, kind: str) -> None:
        for callback in list(self._listeners):
            try:
                callback(self, kind)
            except Exception:
                log.exception("session listener failed")
        if self._fusion_parent is not None:
            self._fusion_parent._notify("changed")
        else:
            self.manager._notify(self, kind)

    def _changed(self) -> None:
        self.transcript.set_recovery_prompts(self.team.resume.prompts())
        self._notify("changed")

    @property
    def active_team(self):
        return self.team.active

    @property
    def paused_team(self):
        return self.team.paused

    @property
    def agents(self):
        return self.team.agents

    def agent_prompts(self):
        return self.team.agent_prompts()

    def answer_agent_permission(self, agent_id, prompt_id, value):
        return self.team.answer_agent_permission(agent_id, prompt_id, value)

    def answer_agent_question(self, agent_id, prompt_id, answers):
        return self.team.answer_agent_question(agent_id, prompt_id, answers)

    @property
    def fusion_resume_waiting(self) -> bool:
        return self.team.resume.waiting(self.state is SessionState.READY)

    def _schedule_fusion_recovery(self) -> None:
        self.team.resume.schedule(self._service_fusion_recovery)

    def _service_fusion_recovery(self) -> None:
        if (
            self.active_team is None
            or self.state is not SessionState.READY
            or self._close_requested
        ):
            return
        if self.mode == PLAN or self.slot.blocked:
            self.team.resume.clear()
            self.transcript.add_notice("Fusion：已停止启动其余续作，原任务仍保留。")
        else:
            try:
                self.team.resume.advance(self.saved, self.send_prompt)
            except ChatGPTError:
                self.team.resume.clear()
                self.transcript.add_notice("Fusion：续作未能启动，已保留原任务。")
        self._changed()

    def cancel_waiting_fusion(self) -> bool:
        if (
            self.active_team is None
            or self.state is not SessionState.READY
            or not self.team.resume.clear()
        ):
            return False
        self._changed()
        return True

    def _model_progress(self):
        if self.slot.dispatch is not None:
            self.slot.dispatch.keep()
        fusion = self.active_team
        if (
            self.team.title.pending is not None
            and fusion is not None
            and not fusion.registry.policy.max_tokens
            and self.history_ready
            and not self._close_requested
            and self.slot.turn is not None
            and not self.slot.turn.stopping
        ):
            self.team.title.start(self.slot.turn, self.running_model)

    def _check_fusion_title_source(self, *, native_account=None):
        if self.team.title.pending is not None:
            from core.fusion.title import verify

            verify(self, native_account=native_account)

    def _spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    @property
    def busy(self) -> bool:
        return self.state is SessionState.RUNNING

    @property
    def evicted(self) -> bool:
        return bool(self.eviction_notice)

    @property
    def is_open(self) -> bool:
        return self.state in (SessionState.OPENING, SessionState.READY, SessionState.RUNNING)

    @property
    def title(self) -> str:
        if self.transcript.title:
            return self.transcript.title
        stored = self.saved.title
        if stored and stored != "新会话":
            # (a saved conversation keeps the name it was saved under: its first message is not its title, and an
            # imported one is named after the conversation it came from)
            return stored
        return self.saved_title or "新会话"

    @property
    def model(self) -> str:
        return self.requested_model or self.transcript.model or ""

    @property
    def running_model(self) -> str:
        """The model whose window and answers the conversation is measured by now: the running turn's own, else the chosen one."""
        return self.slot.model or self.model

    @property
    def usage(self) -> Tokens | None:
        return self.meter.total

    def usage_series(self) -> dict[str, Tokens]:
        """One cumulative series for the whole conversation: a figure never goes down, and the file keeps it, so a reopened
        conversation reports where it was and adds nothing twice."""
        series = {"self": self.meter.total} if self.meter.total is not None else {}
        runtime = self.active_team or self.paused_team
        if runtime is not None:
            series.update(runtime.budget.usage_series())
        return series

    def usage_model_series(self) -> dict[str, tuple[str, Tokens]]:
        series = {f"model:{model}": (model, tokens) for model, tokens in self.meter.models.items()}
        runtime = self.active_team or self.paused_team
        if runtime is not None:
            series.update(runtime.budget.usage_model_series())
        return series

    def refresh_context(self) -> None:
        model = self.running_model
        window = self.manager.model_window(model) or (
            self.context.window if self.context.model in ("", model) else None
        )
        if window != self.context.window or model != self.context.model:
            self._publish_context(replace(self.context, window=window, model=model))

    def _publish_context(self, state: ContextState) -> None:
        if state != self.context:
            self.context = state
            self._notify("context")

    def _add_usage(
        self,
        usage: Usage,
        *,
        measures_context: bool = True,
        counts_speed: bool = True,
        model: str = "",
    ) -> None:
        tokens = usage.tokens()
        self.meter.record(
            self.saved, model or self.running_model, tokens, counts_speed=counts_speed
        )
        if self.expert_usage is not None:
            self.expert_usage(tokens)
        if (
            not measures_context
        ):  # Summary and title requests say nothing about the conversation's context size.
            self._changed()
            return
        self.saved.context_used = usage.context
        model = self.running_model
        window = self.manager.model_window(model) or self.context.window
        self._publish_context(
            replace(self.context, used=usage.context, window=window, model=model, compacted=False)
        )
        self._changed()

    def _economic_window(self, window):
        registry = getattr(self.manager, "api", None)
        spec = getattr(registry, "spec", lambda _: None)(self.running_model)
        return economic_window(spec, window)

    def _summary_effort(self):
        return summary_effort(self.manager.model_info(self.running_model))

    async def summarize_binding(self, window, *, current):
        return await summary_commands.summarize_binding(self, window, current=current)

    async def compact_for_switch(self, window=0):
        return await summary_commands.compact_for_switch(self, window)

    def start_compaction(self, *, for_switch=False, window=0):
        return summary_commands.start_compaction(self, for_switch=for_switch, window=window)

    def _output_so_far(self) -> int:
        return self.meter.speed_output

    def live_settings(self) -> LiveSettings | None:
        if self.state is SessionState.CLOSED:
            return None
        return LiveSettings(
            model=self.model, reasoning=self.reasoning, autonomy=self.autonomy, mode=self.mode
        )

    # ------------------------------------------------------------------ opening

    @property
    def history_ready(self) -> bool:
        """A saved conversation, not just an allocated ID or a tentative first request."""
        return self.checkpoints.written and FIRST_PROMPT not in self.saved.origin

    async def open_new(self) -> None:
        self.checkpoints.claim()
        memory = self.manager.memory
        self.preface = memory.brief_for("chatgpt", self.project) if memory is not None else ""
        # An engine with a session root archives; one without (a bare fake manager) is never even asked to.
        self.archive_mirror.pending = self._fusion_parent is None and isinstance(
            getattr(self.manager, "root", None), Path
        )
        self._ready()

    async def open_saved(self, *, worker_checkpoint=None) -> None:
        self.checkpoints.claim()
        self._notify(
            "state"
        )  # announce the opening tab so its cached history can be shown before reading the archive
        saved = await asyncio.to_thread(self.manager.sessions.load, self.session_id)
        if saved is None:
            raise ChatGPTError("这个会话的存档找不到了。", code="missing_session")
        if worker_checkpoint is None:
            require_public(self.project, saved.project, saved.origin)
        elif self._fusion_parent is None or not worker_checkpoint(saved):
            raise ChatGPTError("工单检查点已变更，不能继续。", code="missing_checkpoint")
        recovered = await asyncio.to_thread(recover, saved)
        if worker_checkpoint is not None and recovered:
            raise ChatGPTError("工单检查点有未结算的动作，不能继续。", code="missing_checkpoint")
        if saved.origin.pop(FIRST_PROMPT, None) is True:
            # The process died before it could tell whether the first dispatch reached the model. Preserve it.
            recovered = True
        recovered_plan = (
            saved.plan.get("status") == "approved" and saved.plan.get("execution") == "starting"
        )
        if recovered_plan:
            saved.plan = {
                "id": uuid.uuid4().hex,
                "text": saved.plan["text"],
                "status": "pending",
                "warning": "上次批准后会话在启动阶段中断，可能已有副作用；请先检查，再明确选择是否执行。",
            }
            saved.mode = PLAN
        self.saved = saved
        if worker_checkpoint is None:
            self.archive_mirror.reopen()
        self.checkpoints.written = True
        self.requested_model = saved.model
        self.reasoning = saved.reasoning
        self.autonomy = normalize_level(saved.autonomy) or DEFAULT_LEVEL
        self.mode = PLAN if saved.mode == PLAN else "auto"
        self.saved_title = saved.title or self.saved_title
        self.transcript.model = saved.model or None
        builder, outputs, registry = (
            self.transcript.history_builder(),
            self._outputs,
            self.manager.registry,
        )

        def replay() -> list[Turn]:
            shown_items = outputs.expand(saved.items, strict=False)
            return saved_history.build_turns(builder, registry, replace(saved, items=shown_items))

        self.transcript.adopt_history(builder, await asyncio.to_thread(replay))
        self.meter.restore(saved)
        self.context = ContextState(
            used=saved.context_used or None,
            window=self.manager.model_window(self.model),
            model=self.model,
        )
        self.saved_settings = LiveSettings(
            model=self.model, reasoning=self.reasoning, autonomy=self.autonomy, mode=self.mode
        )
        if saved.fusion:
            from core.fusion.policy import FusionError

            try:
                self.team.restore(saved)
            except FusionError as error:
                raise ChatGPTError(
                    "Fusion 状态损坏或主模型不一致，已暂停恢复，原始存档未被覆盖。", code="fusion"
                ) from error
        if recovered_plan:
            await self.checkpoints.durable(required=True)
            self.transcript.add_notice(saved.plan["warning"])
        if recovered:
            log.warning(
                "the ChatGPT conversation %s was saved in the middle of a turn (the application closed or crashed); repaired",
                self.session_id,
            )
            writing = asyncio.create_task(
                asyncio.to_thread(self.manager.sessions.save, deepcopy(saved))
            )
            try:
                await asyncio.shield(writing)
            except asyncio.CancelledError:
                with contextlib.suppress(OSError):
                    await asyncio.shield(writing)
                raise
            except OSError:
                log.warning("could not save the repaired conversation", exc_info=True)
        if saved.goal:
            self.transcript.add_notice(
                "未完成目标已保留；重新打开后不会自动执行。用 /goal resume 明确继续，或 /goal off 清除。"
            )
        self._ready()

    def _ready(self) -> None:
        memory = self.manager.memory
        self.servers.begin(
            partial(memory.hosted_server, "chatgpt") if memory is not None else None,
            getattr(self.manager, "connections", None),
            self.run,
            self.saved.prompt.setdefault("mcp", {}),
        )
        self.state = SessionState.READY
        self.refresh_context()
        self._notify("state")
        self._changed()
        self._schedule_fusion_recovery()

    async def _ensure_tools(self) -> HarnessTools:
        await self.servers.prepare()
        providers = getattr(getattr(self.manager, "api", None), "providers", None)
        self._context = self._context or ToolContext(
            self.project,
            threading.Event(),
            protected=self.manager.protected_tool_paths(),
            outputs=self._outputs,
            connections=getattr(self.manager, "connections", None),
        )
        if self._fusion_parent is None and self._fusion_identity is None:
            # Record the recall contract before preparing the first request, not at the archive checkpoint.
            recall_tool.bind_history(self._context, self)
        info = self.manager.model_info(self.running_model)
        self._context.supports_images = info is not None and info.supports_images
        names = getattr(providers, "secret_environment_names", None)
        if names is not None:
            from core.provider.api.entries import ProviderError

            try:
                self._context.secret_env = await asyncio.to_thread(names)
            except (ProviderError, OSError):
                from core.child_env import environment

                # Broken unrelated provider metadata must not poison Plan sessions or leak an unknown variable name.
                self._context.secret_env = tuple(
                    set(environment()) - set(environment(minimal=True))
                )
                self.transcript.add_notice(
                    "模型配置无法读取；本轮命令仅继承基础环境。会话仍可继续，请检查 API Provider 配置。"
                )
        if self._tools is None:
            if self.servers.missing_contracts:
                self.transcript.add_notice(
                    "部分 MCP 工具仍在启动；本次工具清单已固定。待服务器就绪后，重新打开会话可使用新工具。"
                )
            self._tools = HarnessTools(
                self.manager.registry,
                self._context,
                self.autonomy,
                self.servers.clients,
                asker=self._ask_questions,
            )
            self._tools.shell_progress = self._shell_progress
            self._tools.plan_submitter = self._submit_plan
            if self._fusion_identity is not None:
                self._tools.identity_tools = self._fusion_identity.tools
        # The offered manifest is fixed for this open session. A first-time server that misses startup can be used
        # after reopening (its contract is cached), rather than invalidating every previous request's cache prefix.
        self._tools.level = self.autonomy
        self._tools.strict_context = self.active_team is not None or self._fusion_parent is not None
        self._tools.read_only_brief = self._fusion_read_only
        self._tools.turn_operations = (
            self.active_team.orders.tools_for(self.slot.turn.id if self.slot.turn else "idle")
            if self.active_team is not None and self._fusion_parent is None
            else TurnOperations()
        )
        return self._tools

    def _shell_progress(self, call: Call, status: ShellStatus) -> None:
        turn = self.slot.turn
        item = turn.tools.get(call.call_id) if turn is not None else None
        if turn is None or item is None or item.terminal:
            return
        output = (
            "暂未收到输出"
            if status.output_idle is None
            else f"距最近输出约 {int(status.output_idle)} 秒"
        )
        self.transcript.tool_running(
            turn, item, f"命令仍在运行：已用 {int(status.elapsed)} 秒；{output}。"
        )
        self._changed()

    def _abandon(self, error: BaseException) -> None:
        self.checkpoints.release()
        self.state = SessionState.CLOSED
        self.last_error = (
            friendly_failure(error)
            if isinstance(error, ChatGPTError)
            else f"{type(error).__name__}: {error}"
        )
        self.manager.owned.release(self)
        self._notify("state")

    # ------------------------------------------------------------------ closing

    async def close(self) -> None:
        if self._close_task is None:
            self._close_requested = True
            self.servers.retire()
            self._close_task = asyncio.ensure_future(self._do_close())
        await asyncio.shield(self._close_task)

    async def _do_close(self) -> None:
        title_task = self.team.title.cancel()
        task = self.slot.task
        if task is not None and not task.done():
            self.approvals.expire()
            self.questions.expire()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                settlement = task.wait() if isinstance(task, RunHandle) else asyncio.shield(task)
                await asyncio.wait_for(settlement, INTERRUPT_GRACE_SECONDS)
        auxiliary = tuple(self._rating_tasks)
        for rating_task in auxiliary:
            rating_task.cancel()
        if title_task is not None:
            auxiliary += (title_task,)
        if auxiliary:
            # Settle usage and release independent transports before releasing the archive lock.
            await asyncio.gather(*auxiliary, return_exceptions=True)
        runtime = self.active_team or self.paused_team
        if runtime is not None:
            await runtime.close()
        await self.native_seat.close()
        await self.servers.close()
        with contextlib.suppress(Exception):
            await self._hook_context.end(
                getattr(self.manager, "connections", None), self.project, self.session_id
            )
        try:
            await self.checkpoints.durable()
        finally:
            self.checkpoints.release()
        self.state = SessionState.CLOSED
        self.manager.owned.release(self)
        self._notify("state")

    async def reconnect(self) -> None:
        """There is no process to lose; a conversation that was marked dead simply goes on."""
        if self.state is SessionState.DEAD:
            self.state = SessionState.READY
            self._notify("state")
            self._changed()

    # ------------------------------------------------------------------ settings

    async def update_settings(
        self,
        *,
        model: str | None = None,
        reasoning: Any = None,
        autonomy: Any = None,
        mode: Any = None,
    ) -> bool:
        if self.state not in (SessionState.READY, SessionState.RUNNING):
            return False
        if self.active_team is not None and model and str(model) != self.model:
            self.transcript.add_notice("Fusion 主模型只能通过「更换主模型」明确确认。")
            self._changed()
            return False
        if (
            self.active_team is not None
            and autonomy is not None
            and any(view.record.status == "running" for view in self.agents.values())
        ):
            self.transcript.add_notice("专家任务运行时不能改变权限；请先停止或等待它结束。")
            self._changed()
            return False
        if autonomy is not None:
            level = normalize_level(autonomy)
            if level is None:
                self.transcript.add_notice(
                    f"设置更新失败：没有「{getattr(autonomy, 'value', autonomy)}」这个权限档位。"
                )
                self._changed()
                return False
            if level != self.autonomy:
                if self.active_team is not None:
                    for view in self.agents.values():
                        if view.controller is not None and view.controller._tools is not None:
                            view.controller._tools.remembered.clear()
                if self._fusion_parent is not None and self._tools is not None:
                    self._tools.remembered.clear()
            self.autonomy = level
            if self._tools is not None:
                self._tools.level = level
        if mode is not None:
            chosen = str(getattr(mode, "value", mode))
            if chosen not in MODES:
                self.transcript.add_notice(f"设置更新失败：没有「{chosen}」这个模式。")
                self._changed()
                return False
            self.mode = chosen
        if model:
            if str(model) != self.model:
                self.speed = None
            self.requested_model = str(model)
            self.transcript.model = self.requested_model
        if reasoning:
            self.reasoning = str(getattr(reasoning, "value", reasoning))
        self._explain_pending()
        self._changed()
        self._notify("settings")
        self.refresh_context()
        self.checkpoints.schedule()
        return True

    def _explain_pending(self) -> None:
        """A model or a reasoning level chosen while a turn runs is the next turn's: say so, so that the chip and the turn do not
        seem to disagree."""
        if self.state is not SessionState.RUNNING or self.slot.turn is None or not self.slot.model:
            return
        changes: list[str] = []
        if self.model != self.slot.model:
            now, was = (
                self.manager.model_info(self.model),
                self.manager.model_info(self.slot.model),
            )
            changes.append(
                f"模型改为「{now.display_name if now else self.model}」（这一轮仍用「{was.display_name if was else self.slot.model}」）"
            )
        if (self.reasoning or "") != self.slot.reasoning:
            changes.append(
                f"推理强度改为「{self.reasoning or '默认'}」（这一轮仍用「{self.slot.reasoning or '默认'}」）"
            )
        if self.mode != self.slot.mode:
            changes.append(
                f"模式改为「{'Plan' if self.mode == PLAN else 'Auto'}」（这一轮仍是「{'Plan' if self.slot.mode == PLAN else 'Auto'}」）"
            )
        if changes:
            self.transcript.add_notice("、".join(changes) + "，从下一条消息起生效。")

    # ------------------------------------------------------------------ turns

    def _submit_plan(self, text: str) -> None:
        if self._proposed_plan:
            raise ValueError("This turn already submitted a plan.")
        self._proposed_plan = text

    def approve_plan(self, plan_id: str) -> bool:
        plan = self.saved.plan
        if (
            self.state is not SessionState.READY
            or self.mode != PLAN
            or plan.get("status") != "pending"
            or plan.get("id") != plan_id
            or not isinstance(plan.get("text"), str)
        ):
            return False
        previous = plan
        bound = self.saved.origin.get("fusionWorkPlan")
        if (
            self.active_team is not None
            and isinstance(bound, Mapping)
            and bound.get("plan") == plan_id
        ):
            self.transcript.add_notice(
                "旧版冻结计划仅供查阅，不能授权新工单。请修改方案或新建计划。"
            )
            self._changed()
            return False
        self.saved.plan = {
            "id": plan["id"],
            "text": plan["text"],
            "status": "approved",
            "execution": "starting",
        }
        self.mode = "auto"
        try:
            self.checkpoints.now(required=True)
        except BaseException:
            self.saved.plan = previous
            self.mode = PLAN
            raise
        old_task = self.slot.task
        try:
            if self.send_prompt("请执行我刚批准的方案。", approved_plan=plan["text"]):
                return True
        except BaseException:
            self._restore_unstarted_plan(previous, old_task)
            raise
        self._restore_unstarted_plan(previous, old_task)
        return False

    def _restore_unstarted_plan(
        self, plan: dict[str, str], old_task: asyncio.Task[Any] | None
    ) -> None:
        # A synchronous start failure must not leave a phantom running turn or consume the only approval button.
        if self.slot.task is not old_task and self.slot.task is not None:
            self.slot.task.cancel()
        if self.slot.turn is not None:
            self.transcript.abort_turn("启动失败，计划仍等待确认。")
        if signal := self.slot.release(self.slot.turn):
            signal.set()
        self.state = SessionState.READY
        self.mode = PLAN
        self.saved.plan = plan
        self.checkpoints.now(required=True)
        self._notify("state")
        self._changed()

    def attachment_problem(self, attachments: Sequence[Attachment]) -> str | None:
        if any(item.kind == IMAGE for item in attachments):
            info = self.manager.model_info(self.model)
            if info is not None and not info.supports_images:
                return f"当前模型「{info.display_name}」不支持图片输入：请先移除图片，或换一个支持图片的模型。"
        for item in attachments:
            if item.kind == PDF and not (item.parsed_text or "").strip():
                return f"ChatGPT 只能读 PDF 里的文字，「{item.name}」里没有提取到文字：请换成图片或文本文件再发送。"
        return None

    def _live(self) -> Turn | None:
        turn = self.slot.turn
        return turn if turn is not None and turn.status is TurnStatus.RUNNING else None

    async def _ask_questions(self, call: Call, views: tuple[QuestionView, ...]):
        who = "API 模型" if self.running_model.startswith("api:") else "ChatGPT Plan"
        return await self.questions.question(call, views, who)

    def answer_permission(self, prompt_id: str, value: str) -> bool:
        return self.approvals.answer_permission(prompt_id, value)

    def answer_question(
        self, prompt_id: str, answers: Sequence[str | Sequence[str]] | None
    ) -> bool:
        """Answer (or, with ``None``, skip) the question the model asked with ``ask_user``; each answer is a string or a list of
        strings."""
        if isinstance(prompt_id, str) and prompt_id.startswith("fusion-resume-"):
            if (
                self.active_team is None
                or self.state is not SessionState.READY
                or self.mode == PLAN
                or self._close_requested
            ):
                return False
            accepted = self.team.resume.answer(
                prompt_id, answers, send=self.send_prompt, schedule=self._schedule_fusion_recovery
            )
            self._changed()
            return accepted
        return self.questions.answer_question(prompt_id, answers)


__all__ = ["DEFAULT_LEVEL", "HarnessSession", "normalize_level"]
