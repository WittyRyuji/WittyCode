# --------------------------------------------------------------------------
# Info      :   One Devin session as an open session, with the public surface of…
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""One Devin session as an open session, with the public surface of ``SessionController`` (``core/session_manager``).

The engine (``engine.DevinEngine``) owns the one ``devin acp`` process that all sessions share and hands each controller
the notifications and requests of its session (every one carries ``sessionId``). The controller turns them into the
transcript, through the ``Transcript`` builder API only (``items`` says which tool call becomes what).

Lifecycle (``SessionState``, the same enum as Droid's sessions, so the backend treats all engines alike):

- ``open_new``: ``session/new`` (cwd), then the settings asked for (``session/set_config_option`` model and thought level,
  ``session/set_mode``) -> READY. ``open_saved``: ``session/load``, which *replays* the saved session as notifications
  (``history.Replay`` builds the turns) -> READY; the model, thought level and mode the answer reports become the settings.
- ``send_prompt``: RUNNING -> ``session/prompt`` (answered when the turn is over) with ``session/update`` notifications
  meanwhile. ``update_settings`` applies at once (``set_config_option`` / ``set_mode``).
- A prompt sent *while* a turn runs is merged into that turn (Devin's ``midTurnPrompts``; verified: both prompts' answers
  arrive together, with the same stop reason). That is ``steer``; the turn is over when every prompt sent for it has been
  answered.
- ``interrupt``: the ``session/cancel`` notification; the prompt is then answered ``cancelled``. A turn that has not ended
  ``INTERRUPT_GRACE_SECONDS`` after the stop is ended here (shown as stopped).
- The process dying: DEAD plus a recoverable error block, for every Devin session at once (they share the process);
  ``reconnect``: a new process, ``session/load`` (its replay is not shown again).

Usage: the backend profile can supply a per-prompt statistics notification and decoder, keyed by the user message.
Replay uses the same decoder and ids, so reopening a session does not count a prompt twice. ``context`` comes from
standard ``usage_update`` (``used`` / ``size``); optional per-call counters also come from the profile.

Handoff: ``open_new(..., transcript=, handoff=)`` continues a conversation another engine had; the first ``send_prompt``
sends ``handoff.prefix + text``, as the other controllers do.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakSet

from core.error.base import WittyError

from core.prompt.input import InvalidInput

from core.harness import rating
from core.harness.attempt import RunHandle
from core.memory.launch import new_run
from core.prompt.attachment import Attachment
from core.prompt.handoff import Handoff
from core.provider.acp import items
from core.provider.acp.errors import ACPError, classify
from core.provider.acp.events import AcpEvents
from core.provider.acp.history import Replay
from core.provider.acp.interaction import AcpInteraction
from core.provider.acp.turn import NativeTurns, PromptDelivery, PromptTurn
from core.session.handle import SessionHandle
from core.provider.acp.options import SessionOptions, SessionProfile
from core.provider.acp.connection import NativeLifecycle, WarmConnection
from core.session.meter.context import ContextState
from core.session.input.receipt import InputReceipt
from core.session.state import LiveSettings, SessionState, SteerOutcome
from core.session.meter.token_count import own_output
from core.usage import Tokens
from core.session.view.transcript import Transcript
from core.session.turn.record import Turn, UserBlock
from core.extension.hooks import Hooks
from core.extension.http_mcp import HttpMcp
from core.provider.acp.connection import AcpProcess
from workspace.project import normalize_folder

if TYPE_CHECKING:
    from core.provider.acp.connection import SessionManager

log = logging.getLogger(__name__)


@dataclass(eq=False)
class AcpSession(AcpEvents, SessionHandle):
    """Owns one native ACP session: its transcript, running turn and pending approvals."""

    manager: SessionManager
    project: Path
    selection: SessionOptions
    transcript: Transcript = field(default_factory=Transcript)
    state: SessionState = SessionState.OPENING
    session_id: str | None = None
    """The opaque session id allocated by the native backend."""
    saved_title: str | None = None
    opened_at: float = field(default_factory=time.time)
    used_at: float = field(default_factory=time.time)
    active_at: float = field(default_factory=time.time)
    """When the conversation last had a message sent or answered (the sidebar's order and time); opening or resuming
    does not change it. Same meaning as the other controllers'."""
    last_error: str = ""
    startup_error: WittyError | None = field(default=None, init=False)
    eviction_notice: str = ""
    context: ContextState = field(default_factory=ContextState)
    handoff: Handoff | None = None
    run: str = field(default_factory=new_run)
    """Tells the shared memory which conversation a note comes from (it is in the command of the memory server)."""
    preface: str = ""
    """The note about the shared memory put after the first message of a new session; dropped once that turn is done."""
    input_receipt: InputReceipt = field(default_factory=InputReceipt)
    recalled: set[str] = field(default_factory=set)
    """What the application's hooks gave this conversation with its messages (ids of notes): not given again."""
    _usage_baseline: dict[str, Tokens] = field(default_factory=dict)
    _usage_model_baseline: dict[str, tuple[str, Tokens]] = field(default_factory=dict)
    _turn_usage: dict[str, Tokens] = field(default_factory=dict)
    _turn_models: dict[str, str] = field(default_factory=dict)
    _usage_model: str = ""
    """The selected model of a live turn; unknown if it was changed mid-turn or is historical."""
    transport: WarmConnection = field(init=False)
    _wake_task: asyncio.Task[Any] | None = None
    unsent_prompt: str = ""
    _turn: Turn | None = None
    _turn_done: asyncio.Event | None = None
    execution: RunHandle[None] | None = None
    delivery: PromptDelivery = field(init=False)
    _approved_design: str = ""
    prompt_turn: PromptTurn = field(default_factory=PromptTurn)
    _stop: Mapping[str, Any] | None = None
    _calls: list[Tokens] = field(default_factory=list)
    _outputs: dict[str, str] = field(default_factory=dict)
    _exits: dict[str, int] = field(default_factory=dict)
    _block: str = ""
    _blocks: int = 0
    _started: dict[str, float] = field(default_factory=dict)
    _unadopted: list[tuple[str, tuple[Attachment, ...]]] = field(default_factory=list)
    history_loaded: bool = True
    _replay: Replay | None = None
    interaction: AcpInteraction = field(init=False)
    _listeners: list[Callable[[AcpSession, str], None]] = field(default_factory=list)
    _background: set[asyncio.Task[Any]] = field(default_factory=set)
    close_requested: bool = False
    summarizing_switch: bool = False
    _opening: asyncio.Future[None] | None = None
    archive: Any = None
    """The session archive this native session entered when an engine switch handed a logical-session sid over
    (``session_archive``): ``None`` until then — a Devin session never invents a sid of its own, and a failed bind
    leaves it unset so nothing unarchived is claimed."""
    archive_sid: str | None = None
    """The logical-session sid this native session was bound under, kept even when the archive itself failed to
    open — the next switch still carries the same identity."""

    @property
    def profile(self) -> SessionProfile:
        return self.selection.profile

    @property
    def engine(self) -> str:
        return self.profile.source.engine

    @property
    def can_steer(self) -> bool:
        return (
            items.wire_value(self.manager.capabilities, self.profile.extensions.steer_capability)
            is True
        )

    def describe_error(self, error: BaseException, key: str = "session.failure") -> str:
        failure = classify(error, backend=self.profile.source.id)
        return self.manager.present(key, backend=self.profile.name, failure=failure)

    def __post_init__(self) -> None:
        self.interaction = AcpInteraction(
            lambda: self.transcript,
            live=self._live,
            quiet=lambda: self.summarizing_switch,
            open_url=self.manager.open_url,
            changed=self.changed,
            source_name=self.profile.name,
            backend=self.profile.source.id,
            extensions=self.profile.extensions,
            present=self.manager.present,
            option_label=lambda ident, name: self.selection.profile.policy.option_label(
                ident, name, present=self.manager.present
            ),
        )
        self.turns = NativeTurns(self)
        self.lifecycle = NativeLifecycle(self)
        self.delivery = PromptDelivery(
            self.manager.set_new_draft,
            lambda: self.notify("history"),
            backend=self.profile.source.id,
        )
        self.transport = WarmConnection(
            quiet=self._idle_ready,
            session_id=lambda: self.session_id,
            schedule=self.manager.spawn,
            detach=lambda: self.manager.endpoints.detach(self),
            release=self.manager.release_idle,
        )

    # ------------------------------------------------------------------ plumbing

    def notify(self, kind: str) -> None:
        if kind == "state" and self.execution is not None:
            self.execution.emit("state", self.state.value)
        if kind == "state":
            if self.state is SessionState.READY:
                self.transport.arm_idle()
            else:
                self.transport.cancel_idle()
        super().notify(kind)

    def _background_done(self, task: asyncio.Task[Any]) -> None:
        self._background.discard(task)
        self.transport.arm_idle()

    async def _on_server_request(self, method, params, request_id):
        return await self.interaction.request(method, params, request_id)

    def answer_question(self, prompt_id, answers):
        return self.interaction.answer_question(prompt_id, answers)

    def answer_permission(self, prompt_id, value):
        return self.interaction.answer_permission(prompt_id, value)

    def _idle_ready(self) -> bool:
        # A UI stop timeout can say READY while its original RPC still waits in _background.
        return (
            self.state is SessionState.READY
            and not self.close_requested
            and not self.manager.closing
            and not self._background
            and not self.interaction.waiting
            and self.history_ready
            and self.manager.can_park
        )

    async def _restore_native(self, *, show_history: bool = False) -> None:
        await self.lifecycle.restore(show_history=show_history)

    @property
    def rpc_client(self) -> Any:
        return self.transport.client

    def prompt_submitted(self, turn: Turn) -> bool:
        """An uncertain receipt must not put an attachment back into the outgoing draft."""
        return self.delivery.history_ready and turn.id != self.unsent_prompt

    @property
    def history_ready(self) -> bool:
        return self.delivery.history_ready

    @property
    def model(self) -> str:
        return self.selection.model or self.selection.requested or (self.transcript.model or "")

    @property
    def reasoning(self) -> str:
        return self.selection.reasoning

    @property
    def autonomy(self) -> str:
        return self.selection.autonomy

    @property
    def usage(self) -> Tokens | None:
        """What the session's prompts cost altogether (``None`` before any was reported)."""
        total: Tokens | None = None
        for tokens in self.usage_series().values():
            total = tokens if total is None else total.plus(tokens)
        return total

    def restore_usage(self, total: Tokens | None, models: dict[str, Tokens]) -> None:
        """Restore the previous engine's aggregate series alongside replayed prompt usage."""
        if total is not None:
            self._usage_baseline["self"] = total
        for model, tokens in models.items():
            self._usage_model_baseline[f"model:{model}"] = (model, tokens)

    def usage_series(self) -> dict[str, Tokens]:
        """One series per prompt, named by its user message: a figure never changes once it is reported, and the replay of
        the saved session reports the same ones, so reopening the session adds nothing twice."""
        return {
            **self._usage_baseline,
            **{f"turn:{message_id}": tokens for message_id, tokens in self._turn_usage.items()},
        }

    def usage_pending(self) -> Tokens | None:
        """What the model calls of the running turn have cost so far (each ``usage_update``), before Devin gives the prompt's
        own figure (``turn_stats``, when the turn ends). Shown in the total meanwhile, never booked: the final figure is."""
        if self._turn is None or not self._calls:
            return None
        total = self._calls[0]
        for more in self._calls[1:]:
            total = total.plus(more)
        return total

    def usage_model_series(self) -> dict[str, tuple[str, Tokens]]:
        return {
            **self._usage_model_baseline,
            **{
                f"turn:{key}": (self._turn_models[key], tokens)
                for key, tokens in self._turn_usage.items()
                if self._turn_models.get(key)
            },
        }

    def usage_pending_models(self) -> dict[str, Tokens]:
        pending = self.usage_pending()
        return {self._usage_model: pending} if self._usage_model and pending is not None else {}

    def _output_so_far(self) -> int | None:
        return own_output(self.usage_series())

    def live_settings(self) -> LiveSettings | None:
        """The settings the next turn runs with."""
        if not self.session_id:
            return None
        return LiveSettings(
            model=self.model,
            reasoning=self.reasoning,
            autonomy=self.autonomy,
            mode=self.selection.mode,
        )

    # ------------------------------------------------------------------ opening

    def _learn(self, options: Any, *, adopt: bool = False) -> None:
        if model := self.selection.observe(options, adopt=adopt):
            self._model_seen(model)

    def _model_seen(self, model: str) -> None:
        if self._turn is not None and model != self._usage_model:
            self._usage_model = ""  # Mixed-model aggregate: don't attribute it to either model.

    def _connection_lost(self, error: BaseException) -> None:
        """The ``devin acp`` process is gone: DEAD, with a way back (``reconnect``)."""
        self.lifecycle.lost(error)

    # ------------------------------------------------------------------ settings

    async def update_settings(
        self,
        *,
        model: str | None = None,
        reasoning: Any = None,
        autonomy: Any = None,
        mode: Any = None,
    ) -> bool:
        """Apply acknowledged selections; profiles may distinguish Spec from permission modes."""
        return await self.lifecycle.update_settings(
            model=model, reasoning=reasoning, autonomy=autonomy, mode=mode
        )

    def _selected_model(self, model: str) -> None:
        self.transcript.model = model
        self._model_seen(model)

    # ------------------------------------------------------------------ turns

    async def summarize_binding(self, window: int, *, current) -> str:
        from core.harness.native_summary import summarize

        return await summarize(self, window, restricted=self.profile.side_level, current=current)

    def attachment_problem(self, attachments: Sequence[Attachment]) -> InvalidInput | None:
        return items.attachment_problem(
            attachments, self.manager.model_info(self.model), extensions=self.profile.extensions
        )

    def send_prompt(self, text: str, attachments: Sequence[Attachment] = ()) -> bool:
        return self.turns.send(text, attachments)

    def _request_turn_stop(self, turn: Turn) -> None:
        return self.turns.request_stop(turn)

    async def _discard_unstarted(self, turn: Turn) -> None:
        return await self.turns.discard_unstarted(turn)

    def _prompt_failed(self, turn: Turn, error: BaseException, steer: UserBlock | None) -> None:
        return self.turns.prompt_failed(turn, error, steer)

    def _complete(self, turn: Turn) -> None:
        return self.turns.complete(turn)

    async def _rate_answer(self, turn: Turn, model: str, delivery: rating.Deliverable) -> None:
        return await self.turns.rate_answer(turn, model, delivery)

    def _end_turn(self, turn: Turn, *, quiet: bool = False, consumed: bool = False) -> None:
        return self.turns.end_turn(turn, quiet=quiet, consumed=consumed)

    async def steer(self, text: str, attachments: Sequence[Attachment] = ()) -> SteerOutcome:
        return await self.turns.steer(text, attachments)

    async def retract_input(self, input_id):
        return await self.turns.retract_input(input_id)

    def take_unadopted(self) -> list[tuple[str, tuple[Attachment, ...]]]:
        return self.turns.take_unadopted()

    async def interrupt(self) -> None:
        await self.turns.interrupt()


class AcpSessions(AcpProcess):
    """The session registry shared by native engines; backend profiles supply native selections."""

    def __init__(self, *, authorize=None) -> None:
        self.authorize = authorize
        self.controllers: list[AcpSession] = []
        self._guarded_clients = WeakSet()
        self.memory = None
        self.hooks = Hooks()
        self._listeners: list[Callable[[AcpSession, str], None]] = []
        super().__init__()

    def add_listener(self, callback: Callable[[AcpSession, str], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[AcpSession, str], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def notify_session(self, controller: AcpSession, kind: str) -> None:
        if kind == "state" and controller.state in (SessionState.CLOSED, SessionState.DEAD):
            self.spawn(self.release_idle())
        for callback in list(self._listeners):
            try:
                callback(controller, kind)
            except Exception:
                log.exception("%s listener failed", self.session_profile.name)

    def spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def memory_servers(self, controller: AcpSession) -> list[dict[str, Any]]:
        command = (
            self.memory.server_for(controller.engine, controller.project, controller.run)
            if self.memory is not None
            else None
        )
        commands = [command] if command is not None else []
        connections = getattr(self, "connections", None)
        if connections is not None:
            commands += connections.mcp_commands(controller.project)
        servers = []
        http = items.wire_value(self.capabilities, ("mcpCapabilities", "http")) is True
        for command in commands:
            if http and command.http_config is not None:
                headers = HttpMcp(command.http_config).headers(environment=command.env)
                servers.append(
                    {
                        "type": "http",
                        "name": command.name,
                        "url": command.http_config["url"],
                        "headers": [{"name": k, "value": v} for k, v in headers.items()],
                    }
                )
            else:
                servers.append(
                    {
                        "name": command.name,
                        "command": command.command,
                        "args": list(command.args),
                        "env": [{"name": k, "value": v} for k, v in command.env.items()],
                    }
                )
        return servers

    def find(self, session_id: str) -> AcpSession | None:
        return next(
            (c for c in self.controllers if c.session_id == session_id and not c.close_requested),
            None,
        )

    def open_controllers(self) -> list[AcpSession]:
        return [c for c in self.controllers if c.is_open]

    def guarded_client(self, target, **handlers):
        if self.closing or self._disconnect_lock.locked():
            raise ACPError("acp.session.closing", backend=self.session_profile.source.id, sent="no")
        client = self.client(target, **handlers)
        self._guarded_clients.add(client)
        return client

    async def close_processes(self) -> None:
        await asyncio.gather(
            super().close_processes(),
            *(client.close() for client in tuple(self._guarded_clients)),
        )

    async def disconnect(self) -> None:
        """Release this backend's sessions and processes without ending the engine's lifetime."""
        async with self._disconnect_lock:
            self.models.invalidate()
            try:
                await asyncio.gather(
                    *(controller.close() for controller in tuple(self.controllers))
                )
            finally:
                self.endpoints.clear()
                try:
                    await self.close_processes()
                finally:
                    self.can_park, self.capabilities = False, {}
                    self.models.invalidate()

    async def retire_after_path_change(self) -> bool:
        if self.open_controllers():
            return False
        async with self._client_lock:
            client, self.active_client = self.active_client, None
        if client is not None:
            self._retired.append(client)
            await client.close()
        return True

    async def open_new(
        self,
        project: str | Path,
        *,
        model: str | None = None,
        reasoning: str | None = None,
        autonomy: str | None = None,
        mode: str = "auto",
        transcript: Transcript | None = None,
        handoff: Handoff | None = None,
    ) -> AcpSession:
        policy = self.session_profile.policy
        controller = AcpSession(
            manager=self,
            project=Path(normalize_folder(project)),
            selection=SessionOptions(
                self.session_profile,
                requested=str(model or ""),
                reasoning=str(getattr(reasoning, "value", reasoning) or ""),
                autonomy=policy.normalize_level(autonomy)
                or policy.normalize_level(self.default_autonomy)
                or policy.DEFAULT_LEVEL,
                mode=mode,
            ),
            handoff=handoff,
        )
        if transcript is not None:
            controller.transcript = transcript
        self.controllers.append(controller)
        try:
            await controller.open_new()
        except BaseException as error:
            controller.lifecycle.abandon(error)
            raise
        if controller.state is SessionState.CLOSED:
            async with self.keep_connection():
                await controller.close()
        return controller

    async def open_saved(
        self,
        project: str | Path,
        session_id: str,
        *,
        title: str | None = None,
        modified: float | None = None,
    ) -> AcpSession:
        existing = self.find(session_id)
        if existing is not None:
            return existing
        leaving = next(
            (c for c in self.controllers if c.session_id == session_id and c.close_requested), None
        )
        if leaving is not None:
            await leaving.close()
        controller = AcpSession(
            manager=self,
            project=Path(normalize_folder(project)),
            selection=SessionOptions(self.session_profile),
            session_id=session_id,
            saved_title=title or None,
        )
        if modified is not None:
            controller.active_at = modified
        self.controllers.append(controller)
        try:
            await controller.open_saved()
        except BaseException as error:
            controller.lifecycle.abandon(error)
            raise
        return controller

    async def close(self, controller: AcpSession) -> None:
        await controller.close()

    def _forget(self, controller: AcpSession) -> None:
        if controller in self.controllers:
            self.controllers.remove(controller)
