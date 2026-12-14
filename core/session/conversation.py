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
import logging
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, ClassVar, Protocol

from core.prompt.input import InvalidInput

from core.extension.mcp_host import McpHost
from core.extension.session_hooks import SessionHooks
from core.fusion import AgentTeam, FusionTeam, Identity, NativeSeat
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
from core.provider.api.models import economic_window
from core.provider.inference import Usage
from core.harness.errors import WittyHarnessError
from core.provider.common.responses import user_item
from core.session.archive.binding import ArchiveBinding
from core.session.archive.mirror import ArchiveMirror, archive_segment
from core.session.turn.attempt import AttemptRecord
from core.session.checkpoint.writer import CheckpointWriter, WriteState
from core.session.meter.context import ContextState
from core.session.turn.slot import ExecutionSlot
from core.session.goal.goal import GoalCheckpoint
from core.session.handle import SessionHandle
from core.session.title import is_default
from core.session.plan_mode import PlanMode
from core.session.input.receipt import InputReceipt
from core.session.record.saved import SavedSession
from core.session.service import DEFAULT_LEVEL, SessionLifecycle, TurnQuestions
from core.session.state import PLAN, LiveSettings, SessionState, SteerOutcome
from core.provider.sources import GUARDED, OWN_ENGINE, SOURCE_BY_ID, source_for
from core.session.input.steering import LiveSteers
from core.session.record.store import FIRST_PROMPT, SessionStore
from core.session.meter.token_count import Tokens
from core.session.view.transcript import Transcript
from core.session.turn.record import Turn, TurnStatus
from core.session.meter.token_count import TurnMeter
from core.harness.permissions import ToolApprovals, normalize_level
from core.tool.registry import ToolContext, ToolRegistry
from core.tool.shell_watch import ShellStatus
from core.session.summary import commands as summary_commands
from core.session.turn import flow as turn_flow, lifetime as turn_lifetime
from core.provider.model import ModelInfo


class ModelDirectory(Protocol):
    def model_info(self, model_id: str) -> ModelInfo | None: ...


class SessionServices(ModelDirectory, Protocol):
    sessions: SessionStore
    registry: ToolRegistry
    settings: Any

    @property
    def plan_directory(self) -> ModelDirectory: ...
    def model_window(self, model_id: str) -> int | None: ...
    def protected_tool_paths(self) -> tuple[Path, ...]: ...
    def notify_session(self, controller: HarnessSession, kind: str) -> None: ...


log = logging.getLogger(__name__)

MODES = ("auto", PLAN)


@dataclass(eq=False)
class HarnessSession(SessionHandle):
    """Owns one conversation: its transcript, the running turn and the pending approvals."""

    manager: SessionServices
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
    engine: ClassVar[str] = OWN_ENGINE
    run: str = field(default_factory=new_run)
    """Tells the shared memory which conversation a note comes from (it is in the command of the memory server)."""
    preface: str = ""
    recalled: set[str] = field(default_factory=set)
    saved: SavedSession = field(init=False)
    meter: TurnMeter = field(default_factory=TurnMeter)
    request_trace: RequestTrace = field(default_factory=RequestTrace)
    hook_context: SessionHooks = field(default_factory=SessionHooks)
    slot: ExecutionSlot = field(init=False)
    proposed_plan: str = ""
    """A plan submitted in the current turn; durable only after its call is paired and the turn ends."""
    prompt_notes: tuple[str, ...] = ()
    """What the conversation last told the user about the instruction files (told again only when it changes)."""
    input_receipt: InputReceipt = field(default_factory=InputReceipt)
    steering: LiveSteers = field(default_factory=LiveSteers)
    servers: McpHost = field(init=False)
    tools: HarnessTools | None = None
    tool_context: ToolContext | None = None
    approvals: ToolApprovals = field(init=False)
    questions: TurnQuestions = field(init=False)
    _listeners: list[Callable[[HarnessSession, str], None]] = field(default_factory=list)
    _background: set[asyncio.Task[Any]] = field(default_factory=set)
    _rating_tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    close_requested: bool = False
    team: AgentTeam = field(init=False)
    fusion_parent: HarnessSession | None = None
    fusion_identity: Identity | None = None
    native_seat: NativeSeat = field(default_factory=NativeSeat, init=False)
    unsent_prompt: str = ""
    archive_mirror: ArchiveMirror = field(init=False)
    checkpoints: CheckpointWriter = field(init=False)

    def __post_init__(self) -> None:
        self.saved = SavedSession(id=self.session_id, project=str(self.project))
        self.slot = ExecutionSlot(AttemptRecord(self.saved))
        self.team = AgentTeam(self, partial(FusionTeam, transcript_factory=Transcript))
        self.lifecycle = SessionLifecycle(self)
        self.plan_mode = PlanMode(self)
        self.approvals = ToolApprovals(self.transcript, self.live_turn, self.changed)
        self.questions = TurnQuestions(self.transcript, self.live_turn, self.changed)
        self.outputs = self.manager.sessions.outputs(self.session_id)
        self.archive_mirror = ArchiveMirror(
            record=lambda: self.saved,
            create=lambda: ArchiveBinding.create(self.manager, self.session_id),
            restore=lambda sid: ArchiveBinding.restore(self.manager, sid, self.session_id),
            segment=self._archive_segment,
            provisional=self.slot.provisional_input,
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
            spawn=self.spawn,
        )
        self.servers = McpHost(
            self.project, self.transcript.add_notice, self.changed, present=self.manager.present
        )

    def spawn_rating(self, coroutine: Any) -> None:
        task = self.spawn(coroutine)
        self._rating_tasks.add(task)
        task.add_done_callback(self._rating_tasks.discard)

    def send_prompt(self, text, attachments=(), **options):
        return turn_flow.submit(self, text, attachments, **options)

    def speed_choice(self):
        return turn_flow.speed_choice(self)

    @property
    def can_steer(self):
        if (self.slot.model or self.model or "").startswith(GUARDED):
            return self.native_seat.acp is not None and self.native_seat.acp.can_steer
        return True

    async def steer(self, text, attachments=()):
        if (self.slot.model or self.model or "").startswith(GUARDED):
            actor = self.native_seat.acp
            if actor is None or not actor.active:
                return SteerOutcome(
                    False,
                    over=self.state is not SessionState.RUNNING,
                    reason="steer.not_started",
                )
            return actor.steer(text, attachments, encode=user_item)
        return self.steering.submit(
            self.slot.turn if self.state is SessionState.RUNNING else None,
            text,
            attachments,
            transcript=self.transcript,
            encode=user_item,
            changed=self.changed,
        )

    async def retract_input(self, input_id):
        actor = self.native_seat.acp
        return await actor.retract_input(input_id) if actor is not None else False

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

    def _storage_notice(self, error: WittyHarnessError):
        self.transcript.add_notice(
            self.manager.present("session.failure", failure=error), failure=error
        )
        self.changed()

    def _adopt_outputs(self, outputs):
        self.outputs = outputs
        if self.tool_context is not None:
            self.tool_context.outputs = outputs

    def _archive_segment(self, binding):
        if self.slot.turn and self.unsent_prompt == self.slot.turn.id:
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
            self.close_requested,
            self.state is SessionState.CLOSED,
        )

    def goal_checkpoint(self, retained: Callable[[], bool]) -> GoalCheckpoint:
        return GoalCheckpoint(self.saved, lambda: not retained() or self.checkpoints.now())

    def _snapshot(self) -> SavedSession:
        saved = self.saved
        saved.project = str(self.project)
        title = self._content_title()
        if not is_default(title):
            saved.title = title
        saved.model, saved.reasoning, saved.autonomy = self.model, self.reasoning, self.autonomy
        saved.mode = PLAN if self.mode == PLAN else ""
        saved.modified_at = self.active_at
        saved.recalled = sorted(self.recalled)
        return saved

    # ------------------------------------------------------------------ plumbing

    def notify(self, kind: str) -> None:
        if self.fusion_parent is None:
            super().notify(kind)
        else:
            self._tell_listeners(kind)
            self.fusion_parent.notify("changed")

    def changed(self) -> None:
        self.transcript.set_recovery_prompts(self.team.resume.prompts())
        self.notify("changed")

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

    def schedule_fusion_recovery(self) -> None:
        self.team.resume.schedule(self._service_fusion_recovery)

    def _service_fusion_recovery(self) -> None:
        if self.active_team is None or self.state is not SessionState.READY or self.close_requested:
            return
        if self.mode == PLAN or self.slot.blocked:
            self.team.resume.clear()
            self.transcript.add_notice(self.manager.present("session.followup_stopped"))
        else:
            try:
                self.team.resume.advance(self.saved, self.send_prompt)
            except WittyHarnessError:
                self.team.resume.clear()
                self.transcript.add_notice(self.manager.present("session.followup_failed"))
        self.changed()

    def cancel_waiting_fusion(self) -> bool:
        if (
            self.active_team is None
            or self.state is not SessionState.READY
            or not self.team.resume.clear()
        ):
            return False
        self.changed()
        return True

    def model_progress(self):
        if self.slot.dispatch is not None:
            self.slot.dispatch.keep()
        fusion = self.active_team
        if (
            self.team.title.pending is not None
            and fusion is not None
            and self.history_ready
            and not self.close_requested
            and self.slot.turn is not None
            and not self.slot.turn.stopping
        ):
            self.team.title.start(self.slot.turn, self.running_model)

    def check_fusion_title_source(self, *, native_account=None):
        if self.team.title.pending is not None:
            from core.harness.title import verify

            verify(self, native_account=native_account)

    def _stored_title(self) -> str:
        stored = self.saved.title
        if not is_default(stored):
            # (a saved conversation keeps the name it was saved under: its first message is not its title, and an
            # imported one is named after the conversation it came from)
            return stored
        return ""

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

    def context_window(self, model: str | None = None) -> int | None:
        """The window of ``model`` (the running one): the engine's, else the one the page shows for it. Compaction and the
        tool room go by this same figure, so the conversation cannot grow past what is shown."""
        model = model or self.running_model
        return self.manager.model_window(model) or (
            self.context.window if self.context.model in ("", model) else None
        )

    def report_native_context(self, used: int, window: int) -> None:
        self.context = ContextState(used=used, window=window, model=self.model)
        self.notify("context")

    def refresh_context(self) -> None:
        model = self.running_model
        window = self.context_window(model)
        if window != self.context.window or model != self.context.model:
            self.publish_context(replace(self.context, window=window, model=model))

    def publish_context(self, state: ContextState) -> None:
        if state != self.context:
            self.context = state
            self.notify("context")

    def add_usage(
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
            self.changed()
            return
        self.saved.context_used = usage.context
        model = self.running_model
        window = self.context_window(model)
        self.publish_context(
            replace(self.context, used=usage.context, window=window, model=model, compacted=False)
        )
        self.changed()

    def economic_window(self, window):
        registry = getattr(self.manager, "api", None)
        spec = getattr(registry, "spec", lambda _: None)(self.running_model)
        return economic_window(spec, window)

    def summary_effort(self):
        return summary_effort(self.manager.model_info(self.running_model))

    async def summarize_binding(self, window, *, current):
        return await summary_commands.summarize_binding(self, window, current=current)

    async def compact_for_switch(self, window=0):
        return await summary_commands.compact_for_switch(self, window)

    def start_compaction(self, *, for_switch=False, window=0):
        return summary_commands.start_compaction(self, for_switch=for_switch, window=window)

    def output_so_far(self) -> int:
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

    def _ready(self) -> None:
        return self.lifecycle.ready()

    async def ensure_tools(self) -> HarnessTools:
        await self.servers.prepare()
        providers = getattr(getattr(self.manager, "api", None), "providers", None)
        self.tool_context = self.tool_context or ToolContext(
            self.project,
            threading.Event(),
            protected=self.manager.protected_tool_paths(),
            present=self.manager.present,
            outputs=self.outputs,
            connections=getattr(self.manager, "connections", None),
        )
        if (
            self.fusion_parent is None
            and self.fusion_identity is None
            or self.fusion_identity is not None
            and "all" in self.fusion_identity.tools
        ):
            # Record the recall contract before preparing the first request, not at the archive checkpoint.
            recall_tool.bind_history(self.tool_context, self)
        info = self.manager.model_info(self.running_model)
        self.tool_context.supports_images = info is not None and info.supports_images
        names = getattr(providers, "secret_environment_names", None)
        if names is not None:
            from core.provider.api.models import ProviderError

            try:
                self.tool_context.secret_env = await asyncio.to_thread(names)
            except (ProviderError, OSError):
                from core.child_env import environment

                # Broken unrelated provider metadata must not poison Plan sessions or leak an unknown variable name.
                self.tool_context.secret_env = tuple(
                    set(environment()) - set(environment(minimal=True))
                )
                self.transcript.add_notice(self.manager.present("session.config_unreadable"))
        if self.tools is None:
            if self.servers.missing_contracts:
                self.transcript.add_notice(self.manager.present("session.mcp_starting"))
            self.tools = HarnessTools(
                self.manager.registry,
                self.tool_context,
                self.autonomy,
                self.servers.clients,
                asker=self.ask_questions,
            )
            self.tools.shell_progress = self._shell_progress
            self.tools.plan_submitter = self._submit_plan
            if self.fusion_identity is not None:
                self.tools.identity_tools = self.fusion_identity.tools
        # The offered manifest is fixed for this open session. A first-time server that misses startup can be used
        # after reopening (its contract is cached), rather than invalidating every previous request's cache prefix.
        self.tools.level = self.autonomy
        self.tools.strict_context = self.active_team is not None or self.fusion_parent is not None
        self.tools.turn_operations = (
            self.active_team.orders.tools_for(self.slot.turn.id if self.slot.turn else "idle")
            if self.active_team is not None and self.fusion_parent is None
            else TurnOperations()
        )
        return self.tools

    def _shell_progress(self, call: Call, status: ShellStatus) -> None:
        turn = self.slot.turn
        item = turn.tools.get(call.call_id) if turn is not None else None
        if turn is None or item is None or item.terminal:
            return
        output = (
            self.manager.present("session.no_output")
            if status.output_idle is None
            else self.manager.present("session.last_output", seconds=int(status.output_idle))
        )
        self.transcript.tool_running(
            turn,
            item,
            self.manager.present("session.running", seconds=int(status.elapsed), output=output),
        )
        self.changed()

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
            self.transcript.add_notice(self.manager.present("session.change_main"))
            self.changed()
            return False
        if autonomy is not None:
            level = normalize_level(autonomy)
            if level is None:
                self.transcript.add_notice(
                    self.manager.present(
                        "session.permission_invalid",
                        value=str(getattr(autonomy, "value", autonomy)),
                    )
                )
                self.changed()
                return False
            if level != self.autonomy:
                if self.active_team is not None:
                    for view in self.agents.values():
                        if view.controller is not None and view.controller.tools is not None:
                            view.controller.tools.remembered.clear()
                if self.fusion_parent is not None and self.tools is not None:
                    self.tools.remembered.clear()
            self.autonomy = level
            if self.tools is not None:
                self.tools.level = level
        if mode is not None:
            chosen = str(getattr(mode, "value", mode))
            if chosen not in MODES:
                self.transcript.add_notice(
                    self.manager.present("session.mode_invalid", value=chosen)
                )
                self.changed()
                return False
            self.mode = chosen
            if self.tools is not None:
                self.tools.plan = self.slot.mode == PLAN or self.mode == PLAN
        if model:
            if str(model) != self.model:
                self.speed = None
            self.requested_model = str(model)
            self.transcript.model = self.requested_model
        if reasoning:
            self.reasoning = str(getattr(reasoning, "value", reasoning))
        self._explain_pending()
        self.changed()
        self.notify("settings")
        self.refresh_context()
        self.checkpoints.schedule()
        return True

    def _explain_pending(self) -> None:
        self.plan_mode.explain_pending()

    # ------------------------------------------------------------------ turns

    def _submit_plan(self, text: str) -> None:
        self.plan_mode.submit(text)

    def approve_plan(self, plan_id: str) -> bool:
        return self.plan_mode.approve(plan_id)

    def attachment_problem(self, attachments: Sequence[Attachment]) -> InvalidInput | None:
        if any(item.kind == IMAGE for item in attachments):
            info = self.manager.model_info(self.model)
            if info is not None and not info.supports_images:
                return InvalidInput(
                    "input.attachments.images", params={"model": info.display_name}, sent="no"
                )
        for item in attachments:
            if item.kind == PDF and not (item.parsed_text or "").strip():
                return InvalidInput(
                    "input.attachments.harness_pdf", params={"name": item.name}, sent="no"
                )
        return None

    def live_turn(self) -> Turn | None:
        turn = self.slot.turn
        return turn if turn is not None and turn.status is TurnStatus.RUNNING else None

    @property
    def running_source(self) -> str:
        model = self.running_model
        source = source_for(model)
        if source is None and self.manager.plan_directory.model_info(model) is not None:
            source = SOURCE_BY_ID["chatgpt"]
        return source.id if source else "unknown"

    async def ask_questions(self, call: Call, views: tuple[QuestionView, ...]):
        return await self.questions.question(call, views, self.running_source)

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
                or self.close_requested
            ):
                return False
            accepted = self.team.resume.answer(
                prompt_id, answers, send=self.send_prompt, schedule=self.schedule_fusion_recovery
            )
            self.changed()
            return accepted
        return self.questions.answer_question(prompt_id, answers)


__all__ = ["DEFAULT_LEVEL", "HarnessSession", "normalize_level"]
