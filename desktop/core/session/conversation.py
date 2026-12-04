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
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, ClassVar
from desktop.core.prompt.attachment import IMAGE, PDF, Attachment
from desktop.core.session import history as saved_history
from desktop.core.session.archive_binding import ArchiveBinding
from desktop.core.provider.openai.errors import ChatGPTError, friendly_failure
from desktop.core.connections import ConnectionError as ExtensionError
from desktop.core.context import ContextState
from desktop.core.fusion import recovery as fusion_recovery
from desktop.core.handoff import Handoff
from desktop.core.harness import asking, recall_tool
from desktop.core.harness.command_call import Call
from desktop.core.harness.runtime import RunHandle, Steer, TurnEnd
from desktop.core.harness.mcp import McpClient, McpError, McpTool, parse_tools
from desktop.core.harness.diagnostics import RequestTrace
from desktop.core.harness.store import (
    FIRST_PROMPT,
    INDEX,
    SESSIONS,
    SavedRow,
    SavedSession,
    SavedTurn,
    SessionStore,
    _session_json,
    _turn_from,
    recover,
)
from desktop.core import turn_window
from desktop.core.cache import _write_atomic
from desktop.core.viewmodel import turn_json
from workspace.project import same_folder
from desktop.core.harness.shell import ShellStatus
from desktop.core.harness.tools import ToolContext
from desktop.core.harness.toolset import HarnessTools
from desktop.core.memory.launch import new_run
from desktop.core.prompts import APPROVAL_OPTIONS, QuestionView
from desktop.core.session.state import SESSION_STATE_LABELS, LiveSettings, SessionState
from desktop.core.toolinfo import working_label as label_for_working_state
from desktop.core.transcript import PromptStatus, QuestionPrompt, Transcript, Turn, TurnStatus
from desktop.core.usage import Tokens
from desktop.core.session.turn_flow import SessionTurns, INTERRUPT_GRACE_SECONDS
from desktop.core.session.window import SessionWindow
from desktop.core.session.checkpoint import SessionCheckpoints, _Checkpoint
from desktop.core.session.archive_binding import ARCHIVE_ORIGIN
from desktop.core.session.state import PLAN
from desktop.core.fusion.session_state import FusionSessionState, _ResumeBatch
from desktop.core.harness.permissions import normalize_level
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from desktop.core.provider.openai.engine import ChatGPTEngine
    from desktop.core.fusion.identity import Identity

log = logging.getLogger("desktop.chatgpt")

DEFAULT_LEVEL = "code"
MCP_WAIT_SECONDS = 20.0
MODES = ("auto", PLAN)


def _encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class DesktopSessionStore(SessionStore):
    """Add a disposable byte directory to desktop checkpoints, never to model context.

    The execution store still owns serialization, locking, recovery and durability. Its compact
    UTF-8 encoding gives us offsets at save time without opening or expanding any saved output.
    """

    def rows(self, project=None, limit=None):
        """A sidebar refresh may inspect directory metadata, but must not rebuild an old index from bodies."""
        with self._index_lock:
            try:
                rows = json.loads((self.root / INDEX).read_bytes())["sessions"]
                if not isinstance(rows, dict):
                    rows = {}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                rows = {}
            found = []
            for path in (self.root / SESSIONS).glob("*.json"):
                row = rows.get(path.stem)
                try:
                    if (
                        not isinstance(row, dict)
                        or "project" not in row
                        or "created_at" not in row
                        and self._manifest(path.stem).is_file()
                    ):
                        index = json.loads(self._manifest(path.stem).read_bytes())
                        if index["key"] != path.stem or index["stamp"] != self._stamp(path.stat()):
                            continue
                        meta = index["meta"]
                        row = {
                            **meta,
                            "messages": len(index["bodies"]),
                            "fusion_expert": meta["origin"]["app"] == "fusion",
                        }
                    if not row.get("fusion_expert") and (
                        project is None or same_folder(row["project"], project)
                    ):
                        found.append(
                            SavedRow(
                                path.stem,
                                row["project"],
                                row["title"],
                                row["modified_at"],
                                row["messages"],
                                row.get("model", ""),
                                row.get("created_at") or row["modified_at"],
                                fusion=bool(row.get("fusion")),
                            )
                        )
                except (OSError, ValueError, TypeError, KeyError):
                    continue
            return sorted(found, key=lambda row: row.modified_at, reverse=True)[:limit]

    def _manifest(self, sid):
        return self.root / "turn-index" / self._path(sid).name

    @staticmethod
    def _stamp(stat):
        return f"{stat.st_ino}:{stat.st_mtime_ns}:{stat.st_size}"

    def _publish(self, sid, raw, stamp):
        spans = {}
        pos = 1
        for name, value in raw.items():
            pos += len(_encoded(name)) + 1
            if name in ("turns", "items", "tools"):
                pos += 1
                offsets = {} if name == "tools" else []
                for i, entry in enumerate(value):
                    pos += bool(i)
                    if name == "tools":
                        pos += len(_encoded(entry)) + 1
                        start = pos
                        pos += len(_encoded(value[entry]))
                        offsets[entry] = [start, pos]
                    else:
                        start = pos
                        pos += len(_encoded(entry))
                        offsets.append([start, pos])
                spans[name] = offsets
                pos += 1
            else:
                pos += len(_encoded(value))
            pos += 1
        if pos != int(stamp.rsplit(":", 1)[1]):
            return False
        starts = [t["start"] for t in raw["turns"]]
        if any(
            type(n) is not int or not 0 <= n < len(raw["items"]) for n in starts
        ) or starts != sorted(set(starts)):
            return False
        if not starts and raw["items"]:
            starts = [0]
        items = spans.pop("items")
        spans["bodies"] = [
            [items[n][0], items[end - 1][1]] for n, end in zip(starts, starts[1:] + [len(items)])
        ]
        fusion = raw.get("fusion", {})
        origin = raw.get("origin", {})
        meta = {
            k: raw.get(k)
            for k in (
                "project",
                "title",
                "model",
                "mode",
                "reasoning",
                "autonomy",
                "usage",
                "plan",
                "context_used",
                "created_at",
                "modified_at",
            )
        }
        meta.update(
            fusion=bool(fusion) and fusion.get("enabled", True),
            experts=fusion.get("agents", []),
            owner=origin.get("fusionOwner", sid),
            origin={k: origin.get(k) for k in ("app", "parent", "expert", "generation")},
        )
        _write_atomic(
            self._manifest(sid), _encoded({"key": sid, "stamp": stamp, "meta": meta, **spans})
        )
        return True

    def save(self, session):
        with self._index_lock:
            super().save(session)
            try:
                self._publish(
                    session.id, _session_json(session), self._stamp(self._path(session.id).stat())
                )
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("Could not index a desktop history; execution checkpoint retained.")

    def prepare_pages(self, sid, project):
        """Explicit one-time preparation of an older compact JSON checkpoint; no writer claim or replay."""
        with self._index_lock:
            try:
                with self._path(sid).open("rb", buffering=0) as stream:
                    stat = os.fstat(stream.fileno())
                    data = turn_window.read_body(stream, stat.st_size, phase="prepare")
                raw = json.loads(data)
                if (
                    raw.get("id") != sid
                    or not same_folder(raw["project"], project)
                    or data != _encoded(raw)
                ):
                    return False
                return self._publish(sid, raw, self._stamp(stat))
            except (OSError, ValueError, KeyError, TypeError):
                return False

    def delete(self, session_id):
        with self._index_lock:
            super().delete(session_id)
            if not self._path(session_id).exists():
                self._manifest(session_id).unlink(missing_ok=True)

    def read_page(self, key, cursor=None, *, project, registry, binding=None, thumbnail=None):
        """Decode turn metadata, input and referenced tool results only within the requested page."""
        try:
            index = json.loads(self._manifest(key).read_bytes())
            meta = index["meta"]
            stamp = index["stamp"]
            origin = meta["origin"]
            if index["key"] != key or not same_folder(meta["project"], project):
                return None
            if origin.get("app") == "fusion" or binding is not None:
                if (
                    binding is None
                    or origin.get("app") != "fusion"
                    or origin.get("parent") != binding[0]
                    or binding[1]
                    and (origin.get("expert"), origin.get("generation")) != binding[1:]
                ):
                    return None
            if cursor and (cursor.key != key or cursor.stamp != stamp):
                return None
            count = len(index["bodies"])
            end = cursor.end if cursor else count
            if not 0 <= end <= count:
                return None
            start = max(0, end - turn_window.PAGE_SIZE)
            turns, attachments = [], {}
            saved = SavedSession(key, project, model=meta["model"])
            outputs = self.outputs(key)
            with self._index_lock, self._path(key).open("rb", buffering=0) as stream:
                if self._stamp(os.fstat(stream.fileno())) != stamp:
                    return None

                def value(span):
                    lo, hi = span
                    stream.seek(lo)
                    return json.loads(turn_window.read_body(stream, hi - lo, phase="browse"))

                for i in range(start, end):
                    record = (
                        _turn_from(value(index["turns"][i]))
                        if index["turns"]
                        else SavedTurn(0, 0, 0)
                    )
                    items = turn_window.read_array(stream, *index["bodies"][i])
                    for item in items:
                        ident = item.get("call_id")
                        if ident in index["tools"] and ident not in saved.tools:
                            saved.tools[ident] = value(index["tools"][ident])
                    builder = Transcript()
                    turn = saved_history.build_turn(
                        builder, registry, saved, i, record, outputs.expand(items, strict=False)
                    )
                    shown = turn_json(turn, thumbnail)
                    for block in shown["blocks"]:
                        for chip in block.get("attachments", ()):
                            original = builder.attachment(chip["id"])
                            chip["id"] = f"{key}:{i}:{chip['id']}"
                            attachments[chip["id"]] = original
                    shown["id"] = f"history-{i + 1}"
                    turns.append(shown)
            return turn_window.TurnPage(
                turns, turn_window.TurnCursor(key, stamp, start), meta, attachments
            )
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None


WORK_ORDER_POLL = 1.0
"""Seconds between re-reads of the running work orders while a Main turn waits for one to end."""


@dataclass(eq=False)
class HarnessSession(SessionTurns, SessionWindow, SessionCheckpoints, FusionSessionState):
    """Owns one conversation: its transcript, the running turn and the pending approvals."""

    manager: ChatGPTEngine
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
    engine: ClassVar[str] = "chatgpt"
    run: str = field(default_factory=new_run)
    """Tells the shared memory which conversation a note comes from (it is in the command of the memory server)."""
    preface: str = ""
    recalled: set[str] = field(default_factory=set)
    saved: SavedSession = field(init=False)
    _usage_total: Tokens | None = None
    _speed_output: int = 0
    """Output since opening from model requests on the turn's path, excluding concurrent title requests."""
    _usage_models: dict[str, Tokens] = field(default_factory=dict)
    _trace: RequestTrace = field(default_factory=RequestTrace)
    _connection_started: bool = False
    _connection_context: str = ""
    _turn: Turn | None = None
    _turn_task: RunHandle[None] | asyncio.Task[Any] | None = None
    _turn_done: asyncio.Event | None = None
    _turn_start: int = 0
    _turn_model: str = ""
    _turn_reasoning: str = ""
    _turn_mode: str = ""
    """What the running turn asks of the model. Fixed when it starts: the request, the summary, the window it is measured against
    and the figure on the page all belong to it, so a model chosen meanwhile cannot split them (it is the next turn's)."""
    _proposed_plan: str = ""
    """A plan submitted in the current turn; durable only after its call is paired and the turn ends."""
    _measure: tuple[str, tuple[Any, ...], int, int] | None = None
    """``(model, record, length, tokens)`` of the last response of the last turn: the size of the first ``length`` items of the
    conversation's view as the model counted it, valid while the model and the compaction record are the same."""
    _prompt_notes: tuple[str, ...] = ()
    """What the conversation last told the user about the instruction files (told again only when it changes)."""
    _handoff_turn: Turn | None = None
    _preface_turn: Turn | None = None
    _recall_turn: Turn | None = None
    _recall_ids: frozenset[str] = frozenset()
    _steers: list[Steer] = field(default_factory=list)
    _unadopted: list[tuple[str, tuple[Attachment, ...]]] = field(default_factory=list)
    _clients: list[McpClient] = field(default_factory=list)
    _mcp_restarted: set[str] = field(default_factory=set)
    _mcp_task: asyncio.Task[None] | None = None
    _tools: HarnessTools | None = None
    _context: ToolContext | None = None
    _pending: dict[str, asyncio.Future[Any]] = field(default_factory=dict)
    _listeners: list[Callable[[HarnessSession, str], None]] = field(default_factory=list)
    _background: set[asyncio.Task[Any]] = field(default_factory=set)
    _rating_tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    _save_handle: asyncio.TimerHandle | None = None
    _checkpoint: _Checkpoint | None = None
    _close_requested: bool = False
    _close_task: asyncio.Task[None] | None = None
    _session_lock: Any = None
    stop_hook_blocked: bool = False
    last_turn_end: TurnEnd | None = None
    check_retry_reason: str = ""
    _recovery_delay: float | None = None
    _recovery_timer: asyncio.TimerHandle | None = (
        None  # Current expert turn only; no parsing of localized error text.
    )
    _fusion_resume_question: tuple[str, str, tuple[fusion_recovery.ResumeTarget, ...]] | None = None
    _fusion_resume_focus: fusion_recovery.ResumeTarget | None = None
    _fusion_resume_batch: _ResumeBatch | None = None
    _save_failed: bool = False
    _checkpoint_written: bool = False
    _first_prompt_retained: bool = False
    _fusion: Any = None
    _pending_fusion_title: tuple[str, Any, Callable[[], bool]] | None = None
    _fusion_title_task: asyncio.Task[None] | None = None
    _paused_fusion: Any = None
    _fusion_parent: Any = None
    _fusion_identity: Identity | None = None
    _fusion_read_only: bool = False
    _fusion_step_limit: int | None = None
    _acp: Any = None
    _unsent_prompt: str = ""
    _archive_binding: ArchiveBinding | None = None
    """The session archive this log is mirrored to (``chatgpt/archive_binding``): ``None`` until a new session's
    first durable checkpoint, and forever for a saved session that never had one — no implicit migration."""
    _archive_pending: bool = False
    """``open_new`` marked a real (non-expert) conversation for archiving; its first checkpoint creates the
    binding and records the ``sid`` under ``ARCHIVE_ORIGIN`` in the same write."""
    _archive_broken: bool = False
    """An archive write failed: the conversation goes on, but ``_compact`` refuses to run unarchived."""

    def __post_init__(self) -> None:
        self.saved = SavedSession(id=self.session_id, project=str(self.project))
        self._outputs = self.manager.sessions.outputs(self.session_id)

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
        prompts = self._fusion.recovery_questions() if self._fusion is not None else []
        if self._fusion_resume_question is not None:
            ident, _, targets = self._fusion_resume_question
            question = (
                "请选择要继续的原任务。选择只确认任务，不增加授权。"
                if targets
                else "找不到可可靠接回的原任务。请取消并说明要继续哪项工作。"
            )
            if len(targets) > 1:
                question += " 全部续作会逐项推进，等待授权的任务仍需确认。"
            options = self._resume_options(targets)
            prompts.append(
                QuestionPrompt(
                    ident,
                    ident,
                    (QuestionView(0, "继续原任务", question, options, False),),
                    who="Fusion",
                    options_only=True,
                )
            )
        self.transcript.set_recovery_prompts(prompts)
        self._notify("changed")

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
        return self._turn_model or self.model

    @property
    def usage(self) -> Tokens | None:
        return self._usage_total

    def usage_series(self) -> dict[str, Tokens]:
        """One cumulative series for the whole conversation: a figure never goes down, and the file keeps it, so a reopened
        conversation reports where it was and adds nothing twice."""
        series = {"self": self._usage_total} if self._usage_total is not None else {}
        runtime = self._fusion or self._paused_fusion
        if runtime is not None:
            series.update(runtime.usage_series())
        return series

    def usage_model_series(self) -> dict[str, tuple[str, Tokens]]:
        series = {f"model:{model}": (model, tokens) for model, tokens in self._usage_models.items()}
        runtime = self._fusion or self._paused_fusion
        if runtime is not None:
            series.update(runtime.usage_model_series())
        return series

    def _output_so_far(self) -> int:
        return self._speed_output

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
        if self.state is SessionState.CLOSED:
            return None
        return LiveSettings(
            model=self.model, reasoning=self.reasoning, autonomy=self.autonomy, mode=self.mode
        )

    # ------------------------------------------------------------------ opening

    @property
    def history_ready(self) -> bool:
        """A saved conversation, not just an allocated ID or a tentative first request."""
        return self._checkpoint_written and FIRST_PROMPT not in self.saved.origin

    async def open_new(self) -> None:
        self._claim_session()
        memory = self.manager.memory
        self.preface = memory.brief_for("chatgpt", self.project) if memory is not None else ""
        # An engine with a session root archives; one without (a bare fake manager) is never even asked to.
        self._archive_pending = self._fusion_parent is None and isinstance(
            getattr(self.manager, "root", None), Path
        )
        self._ready()

    async def open_saved(self) -> None:
        self._claim_session()
        self._notify(
            "state"
        )  # announce the opening tab so its cached history can be shown before reading the archive
        saved = await asyncio.to_thread(self.manager.sessions.load, self.session_id)
        if saved is None:
            raise ChatGPTError("这个会话的存档找不到了。", code="missing_session")
        recovered = await asyncio.to_thread(recover, saved)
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
        archive_sid = saved.origin.get(ARCHIVE_ORIGIN)
        if isinstance(archive_sid, str):
            try:
                self._archive_adopt(
                    ArchiveBinding.restore(self.manager, archive_sid, self.session_id)
                )
            except Exception:
                # A damaged or unreadable archive must not take the conversation down with it — but a session
                # that HAD one must not read as legacy either: broken, so compaction stays refused on the
                # whole uncompacted view instead of running unarchived.
                self._archive_fail()
        self._checkpoint_written = True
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
        usage = saved.usage
        if usage:
            self._usage_total = Tokens.of(usage)
        self._usage_models = {
            model: tokens
            for model, raw in saved.usage_models.items()
            if (tokens := Tokens.of(raw)) is not None
        }
        if self._usage_total is not None and "cacheWrite" not in usage and self._usage_models:
            attributed = Tokens()
            for tokens in self._usage_models.values():
                attributed = attributed.plus(tokens)
            total = self._usage_total
            if (
                attributed.input_tokens,
                attributed.output_tokens,
                attributed.cache_read_tokens,
            ) == (total.input_tokens, total.output_tokens, total.cache_read_tokens):
                # Older archives omitted Cache Write from the total, but their complete per-model counters may know it.
                self._usage_total = replace(
                    total, cache_creation_tokens=attributed.cache_creation_tokens
                )
                saved.usage = self._usage_total.to_json()
        self.context = ContextState(
            used=saved.context_used or None,
            window=self.manager.model_window(self.model),
            model=self.model,
        )
        self.saved_settings = LiveSettings(
            model=self.model, reasoning=self.reasoning, autonomy=self.autonomy, mode=self.mode
        )
        if saved.fusion:
            from desktop.core.fusion.registry import FusionError, FusionRegistry
            from desktop.core.fusion.runtime import FusionRuntime, native_model
            from desktop.core.fusion.title import ATTEMPT

            try:
                registry = FusionRegistry.from_json(self.project, saved.fusion)
                if saved.origin.get(ATTEMPT) == "pending":
                    saved.origin[ATTEMPT] = "attempted"
                    registry.unmetered = registry.had_unknown = True
                enabled = saved.fusion.get("enabled", True)
                if (
                    not isinstance(enabled, bool)
                    or self._fusion_parent is not None
                    or enabled
                    and native_model(registry.policy.main) != self.model
                ):
                    raise FusionError(
                        "The Fusion mode or fixed main model does not match the saved session."
                    )
                runtime = FusionRuntime(self, registry)
                self._fusion, self._paused_fusion = (runtime, None) if enabled else (None, runtime)
                if enabled:
                    self._fusion_resume_focus = fusion_recovery.restored_focus(
                        saved, registry.plans
                    )
                    await runtime.reconcile_checkpoints()
                runtime._checkpoint()
            except FusionError as error:
                raise ChatGPTError(
                    "Fusion 状态损坏或主模型不一致，已暂停恢复，原始存档未被覆盖。", code="fusion"
                ) from error
        if recovered_plan:
            await self._save_durable(required=True)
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
        self._mcp_task = self._spawn(self._start_servers())
        self.state = SessionState.READY
        self.refresh_context()
        self._notify("state")
        self._changed()
        self._schedule_fusion_recovery()

    async def _start_servers(self) -> None:
        """Start independent servers concurrently; cached contracts are available before handshakes finish."""
        from desktop.core.memory.server import INSTRUCTIONS, SERVER_NAME, TOOLS
        from desktop.core.harness.diagnostics import fingerprint

        try:
            commands = await asyncio.to_thread(self.manager.memory_servers, self)
        except ExtensionError:
            # One broken Connections definition must not make the model conversation unusable.
            memory = self.manager.memory
            built_in = (
                memory.server_for("chatgpt", self.project, self.run) if memory is not None else None
            )
            commands = [built_in] if built_in is not None else []
            self.transcript.add_notice(
                "第三方 MCP 配置未就绪，已暂时跳过；模型会话仍可继续。请检查 Connections 的定义和环境变量。"
            )
        if self._close_requested:
            return
        contracts = self.saved.prompt.setdefault("mcp", {})
        launches = []
        for command in commands:
            client = McpClient(
                command.name, command.command, command.args, command.env, cwd=str(self.project)
            )
            client.trusted_annotations = getattr(command, "trusted_annotations", False)
            key = fingerprint([command.name, command.command, command.args, command.env])
            cached = contracts.get(key, {})
            if client.trusted_annotations and command.name == SERVER_NAME:
                client.instructions = INSTRUCTIONS
                client.tools = [
                    McpTool(
                        SERVER_NAME,
                        tool["name"],
                        tool["description"],
                        tool["inputSchema"],
                        tool["annotations"],
                    )
                    for tool in TOOLS
                ]
            elif cached:
                try:
                    if not isinstance(cached, dict) or not isinstance(
                        cached.get("instructions", ""), str
                    ):
                        raise McpError("invalid cached contract")
                    client.tools = parse_tools(
                        client.name, cached.get("tools", []), schema_key="schema"
                    )
                    client.instructions = cached.get("instructions", "")
                except McpError:
                    self.transcript.add_notice(
                        "已忽略损坏的 MCP 声明缓存，正在重新读取；会话仍可继续。"
                    )
            self._clients.append(client)
            launches.append((client, key))

        async def start(client: McpClient, key: str) -> None:
            try:
                await client.start()
                contracts[key] = {
                    "instructions": client.instructions,
                    "tools": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "schema": t.input_schema,
                            "annotations": t.annotations,
                        }
                        for t in client.tools
                    ],
                }
            except McpError:
                log.warning("a tool server could not be started for a conversation")
                self.transcript.add_notice(
                    "工具服务器未能启动，相关调用会返回不可用；不会静默移除已知工具。"
                )
                self._changed()
            if self._close_requested:
                await client.close()

        await asyncio.gather(*(start(client, key) for client, key in launches))

    def _work_order_api(self) -> Any:
        """The V1.2 work-order protocol of a Fusion Main, bound to the current user turn.

        One ledger per Main session lives beside its retained outputs; the driver, which holds live
        expert handles, is kept for as long as the Fusion runtime is, so later turns can observe them."""
        from desktop.core.fusion.job_store import JobStore
        from desktop.core.fusion.protocol import FusionProtocol
        from desktop.core.fusion.session_driver import SessionDriver
        from desktop.core.fusion.work_policy import RuntimeWorkPolicy, prepare_order

        runtime = self._fusion
        turn = self._turn.id if getattr(self, "_turn", None) is not None else "idle"
        cached = getattr(self, "_work_orders", None)
        if cached is not None and cached[0] is runtime and cached[1] == turn:
            return cached[3]
        driver = (
            cached[2]
            if cached is not None and cached[0] is runtime
            else SessionDriver(RuntimeWorkPolicy(runtime), prepare=partial(prepare_order, runtime))
        )
        root = self.manager.sessions.outputs(self.session_id).root.parent
        root.mkdir(parents=True, exist_ok=True)
        api = FusionProtocol(
            JobStore(root / "work_orders.sqlite"),
            driver,
            owner=self.session_id,
            user_turn=turn,
            notify=self._work_order_notice,
        )
        self._work_orders = (runtime, turn, driver, api)
        return api

    def _work_order_notice(self, value: dict[str, Any]) -> None:
        """Keep the end of a task turn for the Main turn that waits for it; other events are in the receipts."""
        if value.get("event") == "turn_ended":
            self._work_order_ended().add((value.get("task_id"), value.get("run_turn")))
            self._work_order_queue().put_nowait(value)

    def _work_order_ended(self) -> set[tuple[Any, Any]]:
        ended = getattr(self, "_work_orders_ended", None)
        if ended is None:
            ended = self._work_orders_ended = set()
        return ended

    def _work_order_queue(self) -> asyncio.Queue[dict[str, Any]]:
        queue = getattr(self, "_work_order_notices", None)
        if queue is None:
            queue = self._work_order_notices = asyncio.Queue()
        return queue

    async def _await_work_orders(self) -> dict[str, Any] | None:
        """The next ended task turn; None once no pushed task is still running unannounced.

        A settling task announces its end before it leaves the driver's live set, and one that fails
        to settle may never announce it: so the live set is re-read while waiting, not only once."""
        queue = self._work_order_queue()
        while queue.empty():
            cached = getattr(self, "_work_orders", None)
            ended = {task for task, _ in self._work_order_ended()}
            if cached is None or all(ticket.task in ended for ticket in cached[2]._live):
                return None
            with contextlib.suppress(TimeoutError):
                return await asyncio.wait_for(queue.get(), WORK_ORDER_POLL)
        return queue.get_nowait()

    async def _ensure_tools(self) -> HarnessTools:
        if self._mcp_task is not None and not self._mcp_task.done():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._mcp_task), MCP_WAIT_SECONDS)
        if self._mcp_task is None or self._mcp_task.done():
            for client in self._clients:
                if (
                    client.name == "wittycode-memory"
                    and not client.running
                    and client.name not in self._mcp_restarted
                ):
                    self._mcp_restarted.add(client.name)
                    self.transcript.add_notice(
                        "共享记忆连接已断开，正在尝试重启一次；工具声明保持不变。"
                    )
                    try:
                        await client.start()
                    except McpError:
                        self.transcript.add_notice("共享记忆重启失败，本会话的记忆工具暂不可用。")
                    self._changed()
        providers = getattr(getattr(self.manager, "api", None), "providers", None)
        protected = [self.manager.root, self.manager.profile_root]
        protected += [
            self.manager.root.parent / name
            for name in (
                "models.json",
                "providers.json",
                "connections.json",
                "settings.json",
                "memory",
                "conversations",
                "cache",
                "fusion-drive",
            )
        ]
        for name in ("models_file", "sidecar"):
            path = getattr(providers, name, None)
            if isinstance(path, Path):
                protected.append(path)
        for owner, name in (
            (getattr(self.manager, "connections", None), "file"),
            (self.manager.memory, "root"),
        ):
            path = getattr(owner, name, None)
            if isinstance(path, Path):
                protected.append(path)
        self._context = self._context or ToolContext(
            self.project,
            threading.Event(),
            protected=tuple(protected),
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
            from desktop.core.providers import ProviderError

            try:
                self._context.secret_env = await asyncio.to_thread(names)
            except (ProviderError, OSError):
                from desktop.core.child_env import environment

                # Broken unrelated provider metadata must not poison Plan sessions or leak an unknown variable name.
                self._context.secret_env = tuple(
                    set(environment()) - set(environment(minimal=True))
                )
                self.transcript.add_notice(
                    "模型配置无法读取；本轮命令仅继承基础环境。会话仍可继续，请检查 API Provider 配置。"
                )
        if self._tools is None:
            if (
                self._mcp_task is not None
                and not self._mcp_task.done()
                and (not self._clients or any(not c.tools for c in self._clients))
            ):
                self.transcript.add_notice(
                    "部分 MCP 工具仍在启动；本次工具清单已固定。待服务器就绪后，重新打开会话可使用新工具。"
                )
            self._tools = HarnessTools(
                self.manager.registry,
                self._context,
                self.autonomy,
                self._clients,
                asker=self._ask_questions,
            )
            self._tools.shell_progress = self._shell_progress
            self._tools.plan_submitter = self._submit_plan
            if self._fusion_identity is not None:
                self._tools.identity_tools = self._fusion_identity.tools
        # The offered manifest is fixed for this open session. A first-time server that misses startup can be used
        # after reopening (its contract is cached), rather than invalidating every previous request's cache prefix.
        self._tools.level = self.autonomy
        self._tools.strict_context = self._fusion is not None or self._fusion_parent is not None
        fusion = self._fusion or getattr(self._fusion_parent, "_fusion", None)
        reporting = (
            fusion.report_runs.get(self.session_id)
            if fusion is not None and self._fusion_identity is not None
            else None
        )
        self._tools.report_submitter = reporting.submit if reporting is not None else None
        reader = fusion.read_record if fusion is not None and fusion.drive_enabled else None
        rating = self._fusion if self._fusion is not None and self._fusion.rating_enabled else None
        if self._fusion_parent is not None:
            reader = None  # Frozen experts expand only pages projected into their own output store.
        used = rating.main_used if rating is not None else None
        self._tools.record_reader = (
            partial(reader, used=used) if reader is not None and used is not None else reader
        )
        self._tools.rating_submitter = rating.rate_records if rating is not None else None
        self._tools.single_unit_runner = (
            self._fusion.delegate_single
            if self._fusion is not None and self._fusion.unit_enabled
            else None
        )
        routing = self._fusion if self._fusion is not None and self._fusion.gate("route") else None
        self._tools.route_submitter = routing.submit_route if routing is not None else None
        self._tools.unit_runner = (
            routing.delegate_unit if routing is not None and routing.unit_tools_available else None
        )
        self._tools.work_orders = (
            self._work_order_api()
            if self._fusion is not None and self._fusion_parent is None
            else None
        )
        self._tools.route_guard = self._fusion.route_guard if self._fusion is not None else None
        self._tools.route_edit = routing.note_edit if routing is not None else None
        mapping = self._fusion if self._fusion is not None and self._fusion.map_available else None
        self._tools.map_reader = mapping.read_project_map if mapping is not None else None
        mapping = mapping if mapping is not None and mapping.map_enabled else None
        self._tools.map_chooser = mapping.choose_map_location if mapping is not None else None
        self._tools.map_updater = mapping.update_map_entry if mapping is not None else None
        self._tools.read_only_brief = self._fusion_read_only
        debating = (
            self._fusion
            if self._fusion is not None
            and self._fusion_identity is None
            and self._fusion.gate("v3")
            else None
        )
        self._tools.topic_declarer = self._declare_topic if debating is not None else None
        self._tools.declare_state = self._declare_state if self._fusion is not None else None
        self._tools.work_plan_submitter = self._submit_work_plan if debating is not None else None
        return self._tools

    def _shell_progress(self, call: Call, status: ShellStatus) -> None:
        turn = self._turn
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
        self._release_session()
        self.state = SessionState.CLOSED
        self.last_error = (
            friendly_failure(error)
            if isinstance(error, ChatGPTError)
            else f"{type(error).__name__}: {error}"
        )
        self.manager._forget(self)
        self._notify("state")

    # ------------------------------------------------------------------ closing

    async def close(self) -> None:
        if self._close_task is None:
            self._close_requested = True
            if self._recovery_timer is not None:
                self._recovery_timer.cancel()
                self._recovery_timer = None
            self._close_task = asyncio.ensure_future(self._do_close())
        await asyncio.shield(self._close_task)

    async def _do_close(self) -> None:
        title_task = self._cancel_fusion_title()
        task = self._turn_task
        if task is not None and not task.done():
            self._expire_pending()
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
        runtime = self._fusion or self._paused_fusion
        if runtime is not None:
            await runtime.close()
        if self._acp is not None:
            await self._acp.close()
        if self._mcp_task is not None and not self._mcp_task.done():
            self._mcp_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._mcp_task
        for client in self._clients:
            with contextlib.suppress(Exception):
                await client.close()
        self._clients.clear()
        connections = getattr(self.manager, "connections", None)
        if connections is not None and self._connection_started:
            with contextlib.suppress(Exception):
                await connections.hooks(
                    "SessionEnd", self.project, {"session_id": self.session_id, "reason": "other"}
                )
        try:
            await self._save_durable()
        finally:
            self._release_session()
        self.state = SessionState.CLOSED
        self.manager._forget(self)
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
        if self._fusion is not None and model and str(model) != self.model:
            self.transcript.add_notice("Fusion 主模型只能通过「更换主模型」明确确认。")
            self._changed()
            return False
        if (
            self._fusion is not None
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
                if self._fusion is not None:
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
        self._save_soon()
        return True

    def _explain_pending(self) -> None:
        """A model or a reasoning level chosen while a turn runs is the next turn's: say so, so that the chip and the turn do not
        seem to disagree."""
        if self.state is not SessionState.RUNNING or self._turn is None or not self._turn_model:
            return
        changes: list[str] = []
        if self.model != self._turn_model:
            now, was = (
                self.manager.model_info(self.model),
                self.manager.model_info(self._turn_model),
            )
            changes.append(
                f"模型改为「{now.display_name if now else self.model}」（这一轮仍用「{was.display_name if was else self._turn_model}」）"
            )
        if (self.reasoning or "") != self._turn_reasoning:
            changes.append(
                f"推理强度改为「{self.reasoning or '默认'}」（这一轮仍用「{self._turn_reasoning or '默认'}」）"
            )
        if self.mode != self._turn_mode:
            changes.append(
                f"模式改为「{'Plan' if self.mode == PLAN else 'Auto'}」（这一轮仍是「{'Plan' if self._turn_mode == PLAN else 'Auto'}」）"
            )
        if changes:
            self.transcript.add_notice("、".join(changes) + "，从下一条消息起生效。")

    # ------------------------------------------------------------------ turns

    def _submit_plan(self, text: str) -> None:
        if self._proposed_plan:
            raise ValueError("This turn already submitted a plan.")
        self._proposed_plan = text
        if self._fusion is not None:
            self._fusion.metric_plan_proposal()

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
        workplan = (
            bound.get("workplan")
            if isinstance(bound, Mapping) and bound.get("plan") == plan["id"]
            else None
        )
        self.saved.plan = {
            "id": plan["id"],
            "text": plan["text"],
            "status": "approved",
            "execution": "starting",
        }
        self.mode = "auto"
        try:
            self._save_now(required=True)
        except BaseException:
            self.saved.plan = previous
            self.mode = PLAN
            raise
        old_task = self._turn_task
        try:
            if self.send_prompt(
                "请执行我刚批准的方案。", approved_plan=plan["text"], approved_workplan=workplan
            ):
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
        if self._turn_task is not old_task and self._turn_task is not None:
            self._turn_task.cancel()
        if self._turn is not None:
            self.transcript.abort_turn("启动失败，计划仍等待确认。")
        self._turn = None
        if self._turn_done is not None:
            self._turn_done.set()
        self._turn_model = self._turn_reasoning = self._turn_mode = ""
        self.state = SessionState.READY
        self.mode = PLAN
        self.saved.plan = plan
        self._save_now(required=True)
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

    # ------------------------------------------------------------------ steering and stopping

    # ------------------------------------------------------------------ command: /compact

    # ------------------------------------------------------------------ context and usage

    # ------------------------------------------------------------------ keeping inside the window

    # ------------------------------------------------------------------ saving

    # ------------------------------------------------------------------ approvals

    def _live(self) -> Turn | None:
        turn = self._turn
        return turn if turn is not None and turn.status is TurnStatus.RUNNING else None

    async def _ask(self, call: Call) -> str:
        turn = self._live()
        tools = self._tools
        if turn is None or tools is None:
            return "cancel"
        prompt = self.transcript.add_permission_prompt(
            [call.call_id], [tools.action(call)], APPROVAL_OPTIONS
        )
        self._changed()
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            return "cancel"
        value = await self._wait(prompt.id)
        return value or "cancel"

    async def _ask_questions(
        self, call: Call, views: tuple[QuestionView, ...]
    ) -> list[str | list[str]] | None:
        """The model's ``ask_user``: the question card of the page, answered by the user (``None``: skipped, or the turn went on
        without them)."""
        if self._live() is None:
            return None
        who = "API 模型" if self.running_model.startswith("api:") else "ChatGPT Plan"
        prompt = self.transcript.add_question_prompt(call.call_id, views, who=who)
        self._changed()
        if prompt is None or prompt.status is not PromptStatus.PENDING:
            return None
        return await self._wait(prompt.id)

    async def _wait(self, prompt_id: str) -> Any:
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[prompt_id] = future
        try:
            return await future
        except asyncio.CancelledError:
            self._expire_prompt(prompt_id)
            raise
        finally:
            self._pending.pop(prompt_id, None)
            self._changed()

    def answer_permission(self, prompt_id: str, value: str) -> bool:
        if (
            self._fusion is not None
            and isinstance(prompt_id, str)
            and prompt_id.startswith("fusion-tool-")
        ):
            if not self._fusion.answer_tool_permission(prompt_id, value):
                return False
            self._schedule_fusion_recovery()
            return True
        future = self._pending.get(prompt_id)
        if future is None or not self.transcript.answer_permission(prompt_id, value):
            return False
        if not future.done():
            future.set_result(value)
        return True

    def answer_question(
        self, prompt_id: str, answers: Sequence[str | Sequence[str]] | None
    ) -> bool:
        """Answer (or, with ``None``, skip) the question the model asked with ``ask_user``; each answer is a string or a list of
        strings."""
        if isinstance(prompt_id, str) and prompt_id.startswith("fusion-resume-"):
            question = self._fusion_resume_question
            if (
                question is None
                or question[0] != prompt_id
                or self._fusion is None
                or self.state is not SessionState.READY
                or self.mode == PLAN
                or self._close_requested
            ):
                return False
            _, text, targets = question
            options = self._resume_options(targets)
            if answers is None:
                self._fusion_resume_question = None
                self._changed()
                return True
            if len(answers) != 1 or answers[0] not in options:
                return False
            self._fusion_resume_question = None
            if answers[0] == "全部续作":
                self._fusion_resume_focus = None
                self._fusion_resume_batch = _ResumeBatch(text, list(targets))
                self._changed()
                self._schedule_fusion_recovery()
                return True
            if not self.send_prompt(text, resume_target=targets[options.index(answers[0])]):
                self._changed()
                return False
            return True
        if (
            self._fusion is not None
            and isinstance(prompt_id, str)
            and prompt_id.startswith("fusion-")
        ):
            if not self._fusion.answer_recovery(prompt_id, answers):
                return False
            self._schedule_fusion_recovery()
            return True
        future = self._pending.get(prompt_id)
        if future is None:
            return False
        texts = None if answers is None else [asking.answer_text(answer) for answer in answers]
        if not self.transcript.answer_question(prompt_id, texts):
            return False
        if not future.done():
            future.set_result(
                None
                if answers is None
                else [answer if isinstance(answer, str) else list(answer) for answer in answers]
            )
        return True

    def _expire_prompt(self, prompt_id: str) -> None:
        self.transcript.expire_prompt(prompt_id)
        future = self._pending.pop(prompt_id, None)
        if future is not None and not future.done():
            future.set_result(None)

    def _expire_pending(self) -> None:
        for prompt_id in list(self._pending):
            self._expire_prompt(prompt_id)
        self.transcript.expire_prompts()

    def _settle_expired(self) -> None:
        for prompt_id, future in list(self._pending.items()):
            prompt = self.transcript.prompt(prompt_id)
            if prompt is None or prompt.status is not PromptStatus.PENDING:
                self._pending.pop(prompt_id, None)
                if not future.done():
                    future.set_result(None)


__all__ = ["DEFAULT_LEVEL", "HarnessSession", "normalize_level"]
