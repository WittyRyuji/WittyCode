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

Usage: what a prompt cost comes from ``_cognition.ai/turn_stats`` (``items.stats_tokens``), one per prompt, keyed by the
id of the user message: the replay of a saved session carries the same figures under the same ids, so counting them by id
is the same whether the session ran here or was loaded. ``context`` comes from ``usage_update`` (``used`` / ``size``).

Handoff: ``open_new(..., transcript=, handoff=)`` continues a conversation another engine had; the first ``send_prompt``
sends ``handoff.prefix + text``, as the other controllers do.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar
from core.prompt.attachment import DEFAULT_PROMPT, IMAGE, PDF, Attachment
from desktop.core.context import ContextState
from desktop.core.devin import items
from core.provider.acp.errors import DevinError, DevinProcessError, DevinRpcError, friendly_failure
from desktop.core.devin.history import Replay
from core.provider.acp.models import current_value, thought_levels
from desktop.core.devin.policy import DEFAULT_LEVEL, level_of, mode_of, normalize_level
from core.prompt.context_envelope import wrap as wrap_context
from core.prompt.handoff import Handoff
from core.extension.hooks import PromptContext, PromptEvent
from core.memory.launch import new_run
from core.session.state import SESSION_STATE_LABELS, LiveSettings, SessionState, SteerOutcome
from desktop.core.toolinfo import working_label as label_for_working_state
from desktop.core.harness import rating
from desktop.core.harness.runtime import RunHandle, start_turn
from desktop.core.provider.inference import Usage
from core.session.transcript import Transcript
from core.session.turn import Turn, TurnStatus, UserBlock
from core.session.tokens import Tokens, own_output
from desktop.core.devin.events import DevinEvents
from desktop.core.devin.interaction import DevinInteraction
from desktop.core.devin.wire_values import _text

if TYPE_CHECKING:
    from desktop.core.devin.engine import DevinEngine

log = logging.getLogger("desktop.devin")

ACP_WARM_SECONDS = 300.0
NEW_SESSION_SECONDS = 120.0
LOAD_SECONDS = 120.0
CONFIG_SECONDS = 20.0
CLOSE_SECONDS = 5.0
INTERRUPT_GRACE_SECONDS = 8.0
OPEN_CLOSE_WAIT_SECONDS = 10.0
STOP_NOTES = {
    "max_tokens": "Devin 因为达到输出上限而停止了这一轮。",
    "max_turn_requests": "Devin 因为这一轮的模型调用次数到了上限而停止。",
    "refusal": "模型拒绝了这个请求。",
}


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


@dataclass(eq=False)
class DevinController(DevinEvents, DevinInteraction):
    """Owns one Devin session: its transcript, the running turn and the pending approvals."""

    manager: DevinEngine
    project: Path
    transcript: Transcript = field(default_factory=Transcript)
    state: SessionState = SessionState.OPENING
    session_id: str | None = None
    """The Devin session id (two words, ``cliff-parrotfish``)."""
    saved_title: str | None = None
    opened_at: float = field(default_factory=time.time)
    used_at: float = field(default_factory=time.time)
    active_at: float = field(default_factory=time.time)
    """When the conversation last had a message sent or answered (the sidebar's order and time); opening or resuming
    does not change it. Same meaning as the other controllers'."""
    last_error: str = ""
    eviction_notice: str = ""
    context: ContextState = field(default_factory=ContextState)
    handoff: Handoff | None = None
    requested_model: str = ""
    reasoning: str = ""
    """The thought level (``none`` … ``max``); empty: the model has none."""
    autonomy: str = DEFAULT_LEVEL
    """``ask`` | ``plan`` | ``code`` | ``smart`` | ``full`` (``policy``)."""
    engine: ClassVar[str] = "devin"
    run: str = field(default_factory=new_run)
    """Tells the shared memory which conversation a note comes from (it is in the command of the memory server)."""
    preface: str = ""
    """The note about the shared memory put after the first message of a new session; dropped once that turn is done."""
    _preface_turn: Turn | None = None
    recalled: set[str] = field(default_factory=set)
    """What the application's hooks gave this conversation with its messages (ids of notes): not given again."""
    _recall_turn: Turn | None = None
    _recall_ids: frozenset[str] = frozenset()
    _model: str = ""
    _turn_usage: dict[str, Tokens] = field(default_factory=dict)
    _turn_models: dict[str, str] = field(default_factory=dict)
    _usage_model: str = ""
    """The selected model of a live turn; unknown if it was changed mid-turn or is historical."""
    _client: Any = None
    _parked: bool = False
    _transport_gate: asyncio.Lock = field(default_factory=asyncio.Lock)
    _idle_timer: asyncio.TimerHandle | None = None
    _wake_task: asyncio.Task[Any] | None = None
    _unsent_prompt: str = ""
    _turn: Turn | None = None
    _turn_done: asyncio.Event | None = None
    execution: RunHandle[None] | None = None
    _pending_native: dict[Turn, int] = field(default_factory=dict)
    _approved_design: str = ""
    _handoff_turn: Turn | None = None
    _outstanding: int = 0
    _stop: Mapping[str, Any] | None = None
    _calls: list[Tokens] = field(default_factory=list)
    _outputs: dict[str, str] = field(default_factory=dict)
    _exits: dict[str, int] = field(default_factory=dict)
    _block: str = ""
    _blocks: int = 0
    _started: dict[str, float] = field(default_factory=dict)
    _unadopted: list[tuple[str, tuple[Attachment, ...]]] = field(default_factory=list)
    _history_loaded: bool = True
    history_ready: bool = False
    _draft_dispatch: bool = False
    _replay: Replay | None = None
    _pending: dict[str, asyncio.Future[Any]] = field(default_factory=dict)
    _requests: dict[Any, str] = field(default_factory=dict)
    _options: dict[str, Sequence[Any]] = field(default_factory=dict)
    _listeners: list[Callable[[DevinController, str], None]] = field(default_factory=list)
    _background: set[asyncio.Task[Any]] = field(default_factory=set)
    _close_requested: bool = False
    _close_task: asyncio.Task[None] | None = None
    _opening: asyncio.Future[None] | None = None
    _archive: Any = None
    """The session archive this native session entered when an engine switch handed a logical-session sid over
    (``session_archive``): ``None`` until then — a Devin session never invents a sid of its own, and a failed bind
    leaves it unset so nothing unarchived is claimed."""
    _archive_sid: str | None = None
    """The logical-session sid this native session was bound under, kept even when the archive itself failed to
    open — the next switch still carries the same identity."""

    # ------------------------------------------------------------------ plumbing

    def add_listener(self, callback: Callable[[DevinController, str], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[DevinController, str], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify(self, kind: str) -> None:
        if kind == "state" and self.execution is not None:
            self.execution.emit("state", self.state.value)
        if kind == "state":
            if self.state is SessionState.READY:
                self._arm_idle()
            else:
                self._cancel_idle()
        for callback in list(self._listeners):
            try:
                callback(self, kind)
            except Exception:
                log.exception("session listener failed")
        self.manager._notify(self, kind)

    def _changed(self) -> None:
        self._notify("changed")

    def _spawn(self, coroutine: Any) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._background.add(task)
        task.add_done_callback(self._background_done)
        return task

    def _background_done(self, task: asyncio.Task[Any]) -> None:
        self._background.discard(task)
        self._arm_idle()

    def _cancel_idle(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _idle_ready(self) -> bool:
        # A UI stop timeout can say READY while its original RPC still waits in _background.
        return (
            self.state is SessionState.READY
            and not self._close_requested
            and not self.manager._closing
            and not self._background
            and not self._pending
            and not self._parked
            and self._client is not None
            and self.history_ready
            and self.manager.can_park
        )

    def _arm_idle(self) -> None:
        if self._idle_timer is None and self._idle_ready():
            self._idle_timer = asyncio.get_running_loop().call_later(
                ACP_WARM_SECONDS, self._idle_due
            )

    def _idle_due(self) -> None:
        self._idle_timer = None
        if self._idle_ready():
            self.manager._spawn(self._park())

    async def _park(self) -> None:
        async with self._transport_gate:
            if not self._idle_ready():
                return
            client = self._client
            self._parked = True  # A racing send waits on this gate before reloading.
            try:
                if client.running and self.session_id:
                    await client.request(
                        "session/close", {"sessionId": self.session_id}, timeout=CLOSE_SECONDS
                    )
            except DevinError:
                if client.running:
                    log.warning("Devin did not confirm idle session close; keeping its connection")
                    self._parked = False
                    self._arm_idle()
                    return
            self._client = None
            self.manager._detach(self)
        await self.manager.release_idle()

    async def _wake(self) -> None:
        if not self._parked:
            return
        async with self._transport_gate:
            if not self._parked:
                return
            if self._close_requested:
                raise DevinError("会话正在关闭。")
            kept = self.requested_model, self._model, self.reasoning, self.autonomy
            async with self.manager.keep_connection():
                client = await self.manager.connection()
                try:
                    if not self.manager.can_park:
                        raise DevinError("当前 Devin 不支持恢复原生会话。")
                    await self.manager.account_service.ensure_signed_in()
                    loaded = await self._load(client, show=False, strict=True)
                    assert loaded is not None
                    options = loaded.get("configOptions")
                    _, model, effort, autonomy = kept
                    if model and current_value(options, "model") != model:
                        options = await self._set_option(client, "model", model, options)
                    if model and current_value(options, "model") != model:
                        raise DevinError("Devin 未确认原模型，未发送消息。")
                    if effort and thought_levels(options)[1] != effort:
                        options = await self._set_option(client, "thought_level", effort, options)
                        if thought_levels(options)[1] != effort:
                            raise DevinError("Devin 未确认原推理档位，未发送消息。")
                    if current_value(options, "mode") != mode_of(autonomy):
                        await client.request(
                            "session/set_mode",
                            {"sessionId": self.session_id, "modeId": mode_of(autonomy)},
                            timeout=CONFIG_SECONDS,
                        )
                    if not client.running or self._close_requested:
                        raise DevinError("Devin 连接未就绪。")
                    self.requested_model, self._model, self.reasoning, self.autonomy = kept
                    self.transcript.model = self._model
                    self._usage_model = self.model
                    self._parked = False
                except BaseException:
                    self.requested_model, self._model, self.reasoning, self.autonomy = kept
                    self.transcript.model = self._model
                    self.manager._detach(self)
                    self._client = None
                    if self.session_id and client.running:
                        await self._forget(client, self.session_id)
                    raise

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
        return self.saved_title or "新会话"

    @property
    def model(self) -> str:
        return self._model or self.requested_model or (self.transcript.model or "")

    @property
    def usage(self) -> Tokens | None:
        """What the session's prompts cost altogether (``None`` before any was reported)."""
        total: Tokens | None = None
        for tokens in self._turn_usage.values():
            total = tokens if total is None else total.plus(tokens)
        return total

    def usage_series(self) -> dict[str, Tokens]:
        """One series per prompt, named by its user message: a figure never changes once it is reported, and the replay of
        the saved session reports the same ones, so reopening the session adds nothing twice."""
        return {f"turn:{message_id}": tokens for message_id, tokens in self._turn_usage.items()}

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
            f"turn:{key}": (self._turn_models[key], tokens)
            for key, tokens in self._turn_usage.items()
            if self._turn_models.get(key)
        }

    def usage_pending_models(self) -> dict[str, Tokens]:
        pending = self.usage_pending()
        return {self._usage_model: pending} if self._usage_model and pending is not None else {}

    def _output_so_far(self) -> int | None:
        return own_output(self.usage_series())

    @property
    def working_label(self) -> str:
        if self.state is not SessionState.RUNNING:
            return SESSION_STATE_LABELS[self.state]
        turn = self.transcript.active_turn
        if turn is not None and turn.stopping:
            return label_for_working_state(None, stopping=True)
        if turn is not None and turn.pending_prompts():
            return label_for_working_state("waiting_for_tool_confirmation")
        return label_for_working_state(turn.working_state if turn is not None else None)

    def live_settings(self) -> LiveSettings | None:
        """The settings the next turn runs with."""
        if not self.session_id:
            return None
        return LiveSettings(
            model=self.model, reasoning=self.reasoning, autonomy=self.autonomy, mode="auto"
        )

    # ------------------------------------------------------------------ opening

    async def open_new(self) -> None:
        memory = self.manager.memory
        self.preface = memory.brief_for("devin", self.project) if memory is not None else ""
        await self._opened(self._start_session())

    async def open_saved(self) -> None:
        self.history_ready = True
        self._history_loaded = False
        await self._opened(self._resume_saved())

    async def _opened(self, opening: Any) -> None:
        self.state = SessionState.OPENING
        self._opening = asyncio.get_running_loop().create_future()
        self._notify("state")
        try:
            await opening
        finally:
            if not self._opening.done():
                self._opening.set_result(None)

    async def _start_session(self) -> None:
        client: Any = None
        session_id = ""
        try:
            client = await self.manager.connection()
            await self.manager.account_service.ensure_signed_in()
            result = await client.request(
                "session/new",
                {"cwd": str(self.project), "mcpServers": self.manager.memory_servers(self)},
                timeout=NEW_SESSION_SECONDS,
            )
            session_id = _text(result.get("sessionId")) if isinstance(result, Mapping) else ""
            if not session_id:
                raise DevinError("session/new returned no session id")
            self.session_id, self._client = session_id, client
            self.manager._set_new_draft(session_id, True)
            self.manager._attach(self)
            options = await self._configure(client, result.get("configOptions"))
            self._learn(options, adopt=True)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if self._close_requested:
                if client is not None and session_id:
                    await self._forget(client, session_id)
                return
            self.state = SessionState.CLOSED
            self.last_error = friendly_failure(error)
            self.transcript.add_error(self.last_error)
            self._notify("state")
            return
        if self._close_requested:
            await self._forget(client, session_id)
            return
        self.refresh_context()
        self.state = SessionState.READY
        self._notify("state")

    async def _resume_saved(self) -> None:
        try:
            client = await self.manager.connection()
            await self.manager.account_service.ensure_signed_in()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not self._close_requested:
                self._give_up(friendly_failure(error))
            return
        result = await self._load(client, show=True)
        if result is None:
            return
        if self._close_requested:
            if self.session_id:
                await self._forget(client, self.session_id)
            return
        self.state = SessionState.READY
        self._notify("state")

    async def _load(
        self, client: Any, *, show: bool, strict: bool = False
    ) -> Mapping[str, Any] | None:
        """``session/load``. ``show``: its replay becomes the transcript's history (otherwise it is only swallowed: the
        transcript has the history already). ``None``: it failed (the session is DEAD, with the reason)."""
        replay = Replay(self.transcript if show else Transcript())
        self._client = client
        self.manager._attach(self)
        self._replay = replay
        try:
            result = await client.request(
                "session/load",
                {
                    "sessionId": self.session_id,
                    "cwd": str(self.project),
                    "mcpServers": self.manager.memory_servers(self),
                },
                timeout=LOAD_SECONDS,
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if strict:
                raise
            if not self._close_requested:
                self._give_up(friendly_failure(error))
            return None
        finally:
            self._replay = None
        turns = replay.finish()
        result = result if isinstance(result, Mapping) else {}
        self._learn(result.get("configOptions"), adopt=show)
        if self._model:
            self.transcript.model = self._model
        if show:
            if turns:
                self.transcript.add_history_turns(turns)
            self._history_loaded = True
            for message_id, tokens in replay.usage.items():
                self._turn_usage[message_id] = tokens
            if replay.title and not self.transcript.title:
                self.transcript.title = replay.title
            if replay.context_used or replay.context_window:
                self._publish_context(
                    replace(
                        self.context,
                        used=replay.context_used or self.context.used,
                        window=replay.context_window or self.context.window,
                        model=self.model,
                    )
                )
        self.refresh_context()
        self._changed()
        return result

    async def _configure(self, client: Any, options: Any) -> Any:
        """Give a new session the settings asked for (what ``session/new`` answers is the account's defaults)."""
        # (Devin reports every change as it makes it, and what it reports is learned: what was asked for is taken first)
        wanted_model, wanted_level, wanted_mode = (
            self.requested_model,
            self.reasoning,
            mode_of(self.autonomy),
        )
        if wanted_model and wanted_model != current_value(options, "model"):
            try:
                options = await self._set_option(client, "model", wanted_model, options)
            except DevinRpcError as error:
                self.transcript.add_notice(
                    f"Devin 不接受模型「{wanted_model}」（{error.message.strip() or error.code}），用默认模型。"
                )
                self.requested_model = ""
        levels, level = thought_levels(options)
        if wanted_level and wanted_level in levels and wanted_level != level:
            with contextlib.suppress(DevinRpcError):
                options = await self._set_option(client, "thought_level", wanted_level, options)
        if wanted_mode != current_value(options, "mode"):
            try:
                await client.request(
                    "session/set_mode",
                    {"sessionId": self.session_id, "modeId": wanted_mode},
                    timeout=CONFIG_SECONDS,
                )
            except DevinRpcError as error:
                self.transcript.add_notice(
                    f"Devin 不接受权限档位「{level_of(wanted_mode) or wanted_mode}」（{error.message.strip() or error.code}）。"
                )
            else:
                options = [
                    dict(o, currentValue=wanted_mode)
                    if isinstance(o, Mapping) and o.get("id") == "mode"
                    else o
                    for o in options or ()
                ]
        return options

    async def _set_option(self, client: Any, config_id: str, value: str, before: Any) -> Any:
        result = await client.request(
            "session/set_config_option",
            {"sessionId": self.session_id, "configId": config_id, "value": value},
            timeout=CONFIG_SECONDS,
        )
        after = result.get("configOptions") if isinstance(result, Mapping) else None
        return after if after else before

    def _learn(self, options: Any, *, adopt: bool = False) -> None:
        """Take what Devin says the session is set to. ``adopt``: it becomes what the user asked for, too."""
        if not options:
            return
        model = current_value(options, "model")
        if model:
            if self._turn is not None and model != self._usage_model:
                self._usage_model = ""  # the turn may have used more than one model; its aggregate cannot tell which share
            self._model = model
            if adopt:
                self.requested_model = model
            self.reasoning = thought_levels(options)[
                1
            ]  # (choosing a model resets the level to the model's own)
        mode = level_of(current_value(options, "mode"))
        if mode:
            self.autonomy = mode

    async def _forget(self, client: Any, session_id: str) -> None:
        with contextlib.suppress(DevinError):
            await client.request("session/close", {"sessionId": session_id}, timeout=CLOSE_SECONDS)

    def _give_up(self, message: str) -> None:
        self.state = SessionState.DEAD
        self.last_error = message
        self.transcript.add_error(message, recoverable=True)
        self._notify("state")
        self._changed()

    def _abandon(self, error: BaseException) -> None:
        """Opening raised before a session existed (e.g. no Devin CLI): there is nothing to close."""
        self._close_requested = True
        if not isinstance(error, asyncio.CancelledError):
            self.last_error = friendly_failure(error)
        self.state = SessionState.CLOSED
        self._expire_pending()
        self._notify("state")
        self.manager._detach(self)
        self.manager._forget(self)

    # ------------------------------------------------------------------ closing and reconnecting

    async def close(self) -> None:
        if self._close_task is None:
            self._close_requested = True
            self._cancel_idle()
            self._close_task = asyncio.ensure_future(self._do_close())
        await asyncio.shield(self._close_task)

    async def _do_close(self) -> None:
        opening = self._opening
        if opening is not None and not opening.done():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(opening), OPEN_CLOSE_WAIT_SECONDS)
        client, session_id = (None if self._parked else self._client), self.session_id
        running = self._turn is not None
        self._expire_pending()
        # After an engine handoff the shared transcript may already belong to the destination's first turn.
        if self._turn is not None and self.transcript.active_turn is self._turn:
            self.transcript.abort_turn("本轮已取消。")
        if self._turn is not None:
            self._end_turn(self._turn, quiet=True)
        if client is not None and client.running and session_id:
            if running:
                with contextlib.suppress(DevinError):
                    await client.notify("session/cancel", {"sessionId": session_id})
            await self._forget(client, session_id)
        self._client = None
        if self._background:
            current = asyncio.current_task()
            others = [task for task in self._background if task is not current]
            for task in others:
                task.cancel()
            await asyncio.gather(*others, return_exceptions=True)
        self.manager._detach(self)
        self.state = SessionState.CLOSED
        self._notify("state")
        self.manager._forget(self)
        await self.manager.release_idle()

    def _connection_lost(self, error: BaseException) -> None:
        """The ``devin acp`` process is gone: DEAD, with a way back (``reconnect``)."""
        if (
            self._close_requested
            or self._parked
            or self.state in (SessionState.CLOSED, SessionState.DEAD)
        ):
            return
        self._client = None
        self._keep_possible_delivery()
        self.state = SessionState.DEAD
        self.last_error = friendly_failure(error)
        message = f"{self.last_error} 可以点击「重新连接」恢复会话。"
        turn = self._turn
        if turn is not None and self.transcript.active_turn is turn:
            self.transcript.fail_turn(message, recoverable=True)
        else:
            self.transcript.add_error(message, recoverable=True)
        self._expire_pending()
        if turn is not None:
            self._end_turn(turn, quiet=True)
        self._notify("state")
        self._changed()

    async def reconnect(self) -> None:
        """Load the same session in a new process after the old one died."""
        if self.state is not SessionState.DEAD or not self.session_id or self._close_requested:
            return
        self.transcript.resolve_recoverable_errors()
        self.transcript.add_notice("正在重新连接…")
        self.state = SessionState.OPENING
        self._notify("state")
        self._changed()
        if self._background:
            await asyncio.gather(*list(self._background), return_exceptions=True)
        try:
            client = await self.manager.connection()
            await self.manager.account_service.ensure_signed_in()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not self._close_requested:
                self._give_up(f"重新连接失败：{friendly_failure(error)}")
            return
        if self._close_requested:
            return
        kept = (self.requested_model, self.reasoning, self.autonomy)
        loaded = await self._load(client, show=not self._history_loaded)
        if loaded is None:
            return
        # (the session is set the way it was before the process died, whatever the load reported)
        self.requested_model, self.reasoning, self.autonomy = kept
        with contextlib.suppress(DevinError):
            self._learn(await self._configure(client, loaded.get("configOptions")))
        if self._close_requested:
            return
        self.state = SessionState.READY
        self.transcript.add_notice("已重新连接，可以继续对话。")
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
        """Apply new settings now (``mode`` is ignored: Devin's own modes are the permission levels)."""
        self._cancel_idle()
        try:
            await self._wake()
            async with self._transport_gate:
                return await self._update_settings(
                    model=model, reasoning=reasoning, autonomy=autonomy
                )
        except DevinError as error:
            self.transcript.add_notice(f"设置更新失败：{friendly_failure(error)}")
            self._changed()
            return False
        finally:
            self._arm_idle()

    async def _update_settings(self, *, model: str | None, reasoning: Any, autonomy: Any) -> bool:
        client = self._client
        if (
            not self.session_id
            or client is None
            or self.state not in (SessionState.READY, SessionState.RUNNING)
        ):
            return False
        try:
            if autonomy is not None:
                level = normalize_level(_enum_value(autonomy))
                if level is None:
                    self.transcript.add_notice(
                        f"设置更新失败：Devin 没有「{_enum_value(autonomy)}」这个权限档位。"
                    )
                    self._changed()
                    return False
                await client.request(
                    "session/set_mode",
                    {"sessionId": self.session_id, "modeId": mode_of(level)},
                    timeout=CONFIG_SECONDS,
                )
                self.autonomy = level
            if model:
                options = await self._set_option(client, "model", str(model), None)
                self.requested_model = self._model = str(model)
                self.transcript.model = self._model
                self._learn(options)
            if reasoning:
                wanted = _enum_value(reasoning)
                if wanted != self.reasoning:
                    options = await self._set_option(client, "thought_level", wanted, None)
                    self.reasoning = wanted
                    self._learn(options)
        except DevinProcessError as error:
            self._connection_lost(error)
            return False
        except DevinError as error:
            self.transcript.add_notice(f"设置更新失败：{friendly_failure(error)}")
            self._changed()
            return False
        self._changed()
        self._notify("settings")
        self.refresh_context()
        return True

    # ------------------------------------------------------------------ turns

    def attachment_problem(self, attachments: Sequence[Attachment]) -> str | None:
        """Why these attachments cannot go to Devin (``None``: nothing known against them).

        Pictures go inline and text files as text blocks after the message; a PDF only by its extracted text."""
        if any(item.kind == IMAGE for item in attachments):
            info = self.manager.model_info(self.model)
            if info is not None and not info.supports_images:
                return f"当前模型「{info.display_name}」不支持图片输入：请先移除图片，或换一个支持图片的模型。"
        for item in attachments:
            if item.kind == PDF and not (item.parsed_text or "").strip():
                return f"Devin 只能读 PDF 里的文字，「{item.name}」里没有提取到文字：请换成图片或文本文件再发送。"
        return None

    def send_prompt(self, text: str, attachments: Sequence[Attachment] = ()) -> bool:
        """Start a turn. With attachments the text may be empty (``DEFAULT_PROMPT`` is sent instead)."""
        text = text.strip()
        attachments = tuple(attachments)
        if attachments and not text:
            text = DEFAULT_PROMPT
        if (
            not text
            or self.state is not SessionState.READY
            or not self.session_id
            or (self._client is None and not self._parked)
            or self._close_requested
        ):
            return False
        if self._pending_native:
            # ACP notifications carry the native session ID, not the originating prompt. A late
            # update from an unconfirmed stop must never be recorded against a new writable turn.
            self.transcript.add_notice("Devin 尚未确认上一轮结束；新消息没有发出。")
            self._changed()
            return False
        self._cancel_idle()
        self.used_at = self.active_at = time.time()
        self.state = SessionState.RUNNING
        summary = getattr(self, "_switch_summary", False)
        self._approved_design = ""
        if not summary and rating.confirms_design(text) and self.transcript.turns:
            prior = self.transcript.turns[-1]
            if prior.status is TurnStatus.DONE and prior.plan is not None and prior.plan.steps:
                self._approved_design = "\n".join(step.text for step in prior.plan.steps)
        context = (
            PromptContext()
            if summary
            else self.manager.hooks.prompt(
                PromptEvent(
                    self.engine,
                    self.project,
                    text,
                    frozenset(self.recalled),
                    first=bool(self.preface),
                )
            )
        )
        sent, carried, outgoing = text, None, attachments
        handoff = self.handoff if self.handoff is not None and not self.handoff.empty else None
        if handoff is not None:
            # The model gets the earlier conversation (and the attachments the user picked) with the message; the
            # page shows only what was typed and attached now.
            sent = handoff.prefix + text
            carried = (handoff.carried, handoff.truncated) if handoff.carried else None
            outgoing = tuple(handoff.attachments) + attachments
        sent += wrap_context(
            "" if summary else self.preface, context.text
        )  # (after the message: see core/context_envelope)
        self.transcript.output_probe = self._output_so_far
        turn = self.transcript.start_turn(
            "/compact" if summary else text, attachments, handoff=carried
        )
        self._usage_model = self.model
        if context.notice:
            self.transcript.add_notice(context.notice)
        self._handoff_turn = turn if handoff is not None else None
        self._preface_turn = turn if self.preface else None
        self._recall_turn, self._recall_ids = turn, context.ids
        self._turn = turn
        self._turn_done = asyncio.Event()
        self._outstanding, self._stop = 0, None
        self._calls.clear()
        self._block = ""
        self.transcript.set_working_state("thinking")
        done = self._turn_done
        self.execution = start_turn(
            self._spawn,
            lambda: self._drive_turn(turn, sent, outgoing, done),
            status=turn.result_status,
            cancel=lambda: self._request_turn_stop(turn),
            discard=lambda: self._discard_unstarted(turn),
        )
        self._notify("state")
        self._changed()
        return True

    async def _drive_turn(
        self,
        turn: Turn,
        sent: str,
        attachments: Sequence[Attachment],
        done: asyncio.Event,
    ) -> None:
        """Submit the native turn once and wait for all adopted inputs to settle."""

        await self._run_prompt(turn, sent, attachments, None)
        await done.wait()

    def _request_turn_stop(self, turn: Turn) -> None:
        """Route handle cancellation only to the native turn it owns."""

        if self._turn is turn and not turn.stopping:
            self._spawn(self.interrupt())

    async def _discard_unstarted(self, turn: Turn) -> None:
        """Return to ready without sending an ACP stop or prompt."""

        if self._turn is turn:
            self.transcript.abort_turn("本轮未发送，已停止。")
            self._end_turn(turn)

    async def _run_prompt(
        self, turn: Turn, sent: str, attachments: Sequence[Attachment], steer: UserBlock | None
    ) -> None:
        """One ``session/prompt``: it is answered when the turn is over (all prompts sent to a turn are answered together)."""
        if self._parked:
            self._wake_task = asyncio.current_task()
            try:
                if turn.stopping:
                    raise asyncio.CancelledError
                await self._wake()
            except (Exception, asyncio.CancelledError) as error:
                if self._turn is turn and not self._close_requested:
                    self._unsent_prompt = turn.id
                    if isinstance(error, asyncio.CancelledError):
                        self.transcript.abort_turn("已停止恢复，消息没有发出。")
                    else:
                        self.transcript.fail_turn(
                            f"恢复 Devin 会话失败，消息没有发出：{friendly_failure(error)}"
                        )
                    self._end_turn(turn)
                if isinstance(error, asyncio.CancelledError):
                    raise
                return
            finally:
                self._wake_task = None
        if self._turn is not turn or self._close_requested:
            return
        client = self._client
        self._outstanding += 1
        failure: BaseException | None = None
        result: Any = None
        first = False
        native = self.session_id
        try:
            if client is None or not client.running:
                raise DevinProcessError("devin acp is not running")
            prompt = items.prompt_blocks(sent, attachments)
            if native is not None and not self.history_ready and not self._draft_dispatch:
                # Stop suppressing this ID before a prompt could reach ACP. A crash or a lost reply must not hide it.
                self.manager._set_new_draft(native, False)
                first = self._draft_dispatch = True
            self._pending_native[turn] = self._pending_native.get(turn, 0) + 1
            try:
                result = await client.request(
                    "session/prompt", {"sessionId": native, "prompt": prompt}, timeout=None
                )
            finally:
                remaining = self._pending_native[turn] - 1
                if remaining:
                    self._pending_native[turn] = remaining
                else:
                    del self._pending_native[turn]
        except asyncio.CancelledError:
            if self._turn is turn:
                self._keep_possible_delivery()
                self.transcript.abort_turn("本轮已取消。")
                self._end_turn(turn)
            raise
        except Exception as error:  # the session must survive anything
            failure = error
            if (
                first
                and native is not None
                and not self.history_ready
                and self._outstanding == 1
                and isinstance(error, DevinRpcError)
            ):
                self._draft_dispatch = False
                try:
                    self.manager._set_new_draft(native, True)
                except OSError:
                    log.warning("could not retain the Devin draft marker", exc_info=True)
            elif not isinstance(error, DevinRpcError):
                self._keep_possible_delivery()
        else:
            self._keep_possible_delivery()
        if self._turn is not turn:
            return  # (a stop that was not honoured in time ended the turn here already)
        self._outstanding -= 1
        if failure is not None:
            self._prompt_failed(turn, failure, steer)
            return
        if self._stop is None or not steer:
            self._stop = result if isinstance(result, Mapping) else {}
        if self._outstanding <= 0:
            self._complete(turn)

    def _keep_possible_delivery(self) -> None:
        if self._draft_dispatch and not self.history_ready:
            self.history_ready = True
            self._notify("history")

    def _prompt_failed(self, turn: Turn, error: BaseException, steer: UserBlock | None) -> None:
        if isinstance(error, DevinProcessError):
            self._connection_lost(error)
            return
        if steer is not None:
            # The turn goes on without what was said to it: the words go back to the user.
            self.transcript.remove_steer(turn, steer)
            self._unadopted.append((steer.text, tuple(steer.attachments)))
            self.transcript.add_notice(f"引导没有送达：{friendly_failure(error)}")
            self._notify("steer")
            self._changed()
            if self._outstanding <= 0:
                self._complete(turn)
            return
        if isinstance(error, ValueError):
            message = f"附件无法发送：{error}。"
        elif isinstance(error, (DevinError,)):
            message = friendly_failure(error)
        else:
            log.error("a Devin prompt failed", exc_info=error)
            message = f"出现内部错误：{type(error).__name__}: {error}"
        self.transcript.fail_turn(message)
        self._end_turn(turn)

    def _complete(self, turn: Turn) -> None:
        """Every prompt of the turn has been answered."""
        reason = _text(self._stop.get("stopReason")) if self._stop else "end_turn"
        note = STOP_NOTES.get(reason)
        if note:
            self.transcript.add_notice(note)
        # (a turn that was stopped reports no figures of its own: what its model calls said is all there is)
        self.transcript.finish_turn(
            turn, TurnStatus.INTERRUPTED if reason == "cancelled" else TurnStatus.DONE
        )
        model, design = self._usage_model, self._approved_design
        self._end_turn(turn)
        self.refresh_context()
        if reason == "end_turn" and model and not self._close_requested:
            if delivery := rating.native_deliverable(turn, approved_design=design):
                self._spawn(self._rate_answer(turn, model, delivery))

    async def _rate_answer(self, turn: Turn, model: str, delivery: rating.Deliverable) -> None:
        """Keep the original ACP session idle or available while a guarded review runs."""

        def account(usage: Usage) -> None:
            """Attribute auxiliary usage without changing the native session's context."""

            key = f"rating-{self.run}-{turn.id}"
            self._turn_usage[key] = usage.tokens()
            self._turn_models[key] = model

        result = await rating.evaluate_stream(
            self.manager.rating_stream, model=model, delivery=delivery, on_usage=account
        )
        if not self._close_requested:
            self.transcript.add_turn_notice(turn, rating.render_note(result))
            self._changed()

    def _end_turn(self, turn: Turn, *, quiet: bool = False) -> None:
        """The running turn is over (finished, failed, stopped or abandoned): back to READY."""
        if self._turn is not turn:
            return
        self._settle_expired()
        if self._handoff_turn is turn:
            if turn.status is TurnStatus.DONE:
                self.handoff = None  # the session has the earlier text now; a failed turn keeps it for the retry
            self._handoff_turn = None
        if self._preface_turn is turn:
            if turn.status is TurnStatus.DONE:
                self.preface = ""  # (likewise: it is in the session now)
            self._preface_turn = None
        if self._recall_turn is turn:
            if turn.status is TurnStatus.DONE:
                self.recalled |= self._recall_ids  # (a failed turn gives them again with the retry)
            self._recall_turn, self._recall_ids = None, frozenset()
        self._turn = None
        self._outstanding, self._stop = 0, None
        self._calls.clear()
        self._outputs.clear()
        self._exits.clear()
        self._started.clear()
        self._block = ""
        if self._turn_done is not None:
            self._turn_done.set()
        self.active_at = time.time()
        if self.state is SessionState.RUNNING:
            self.state = SessionState.READY
        if not quiet:
            self._notify("state")
            self._changed()

    async def steer(self, text: str, attachments: Sequence[Attachment] = ()) -> SteerOutcome:
        """Say something to the turn that is running, now: a prompt sent mid-turn is merged into that turn and the model
        reads it at its next step. It is shown at once; it is answered together with the turn."""
        text = text.strip()
        attachments = tuple(attachments)
        if attachments and not text:
            text = DEFAULT_PROMPT
        turn = self._turn
        if (
            self.state is not SessionState.RUNNING
            or turn is None
            or self._parked
            or self._client is None
            or not self.session_id
        ):
            return SteerOutcome(False, over=True)
        if not text:
            return SteerOutcome(False, message="没有内容")
        if turn.stopping:
            return SteerOutcome(False, message="本轮正在停止")
        try:
            items.prompt_blocks(text, attachments)
        except ValueError as error:
            return SteerOutcome(False, message=f"附件无法发送：{error}")
        context = self.manager.hooks.prompt(
            PromptEvent(self.engine, self.project, text, frozenset(self.recalled))
        )
        sent = text + wrap_context(context.text)
        block = self.transcript.add_steer(turn, text, attachments, pending=False)
        if context.notice:
            self.transcript.add_notice(context.notice)
        self._changed()
        self._spawn(self._run_prompt(turn, sent, attachments, block))
        return SteerOutcome(True)

    def take_unadopted(self) -> list[tuple[str, tuple[Attachment, ...]]]:
        """Words said to a running turn that Devin did not take (the prompt was refused): they go back to the user."""
        taken, self._unadopted = self._unadopted, []
        return taken

    async def interrupt(self) -> None:
        turn, client = self._turn, self._client
        if self.state is not SessionState.RUNNING or turn is None:
            return
        if self.execution is not None and not self.execution.started:
            self.execution.cancel()
            await self.execution.wait()
            return
        self.transcript.mark_stopping()
        self._changed()
        if self._parked:
            if (wake := self._wake_task) is not None:
                wake.cancel()
                await asyncio.gather(wake, return_exceptions=True)
            return  # No prompt has been sent on this connection.
        self._expire_pending()  # a question waiting for the user is answered "cancelled" and the turn can end
        if client is not None and self.session_id:
            try:
                await client.notify("session/cancel", {"sessionId": self.session_id})
            except DevinProcessError as error:
                self._connection_lost(error)
                return
            except DevinError as error:
                self.transcript.clear_stopping()
                self.transcript.add_notice(f"停止失败：{friendly_failure(error)}")
                self._changed()
                return
        done = self._turn_done
        if done is not None and self._turn is turn:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(done.wait(), INTERRUPT_GRACE_SECONDS)
        if self._turn is turn:
            log.warning(
                "Devin did not end the turn within %.0f s of the stop request",
                INTERRUPT_GRACE_SECONDS,
            )
            self.transcript.abort_turn("停止超时：Devin 没有及时结束这一轮，这里先停止显示。")
            self._end_turn(turn)
