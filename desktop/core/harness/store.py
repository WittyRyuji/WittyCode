# --------------------------------------------------------------------------
# Info      :   Saved conversations of the application's own harness.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Saved conversations of the application's own harness.

No engine keeps these for us (Droid and Codex keep their own sessions), so each conversation is a file,
``<root>\\sessions\\<id>.json``: the Responses items to send with the next request (``items``), which of them begin a turn
(``turns``, for rebuilding what the page shows), what each tool call came to (``tools``: the outcome and the diff, which the
items do not hold), the settings and the token figures. ``index.json`` lists them for the sidebar without reading every file.

Every write is atomic (a temp file in the same folder, then ``os.replace``): a crash leaves the old file or the new one.
A file that cannot be read is skipped, never fatal. The index is a cache of the files: when it is missing or wrong it is
rebuilt from them.

A conversation is also saved while a turn runs, so a file can hold a turn the application did not live to end (it was
killed, crashed, lost power): the turn is still ``running``, and a call in it may have no result yet. What is written
then has ``LOST`` as the output of such a call (files of the earlier version have no output at all, and their running
turn says ``done`` with no end). ``recover`` makes such a file one the conversation can go on from: every call has
exactly one output after it (the rule of the loop's history, ``loop``), and the turn is ``interrupted`` with a note
that says why. Nothing is run again: the model reads ``LOST`` and decides.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import RLock
from typing import Any

from desktop.core.diffs import DiffLine, FileDiff
from desktop.core.harness.compact import mend_boundary
from desktop.core.harness.history import bounded_tool_images, prune_tool_images
from workspace.project import same_folder

log = logging.getLogger("desktop.harness.store")

VERSION = 1
SESSIONS = "sessions"
INDEX = "index.json"
FIRST_PROMPT = "firstPromptPending"
"""A new conversation's recovery checkpoint, written before its first request can reach the model."""
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

LOST = (
    "Result unknown: WittyCode was closed or crashed while this tool call was waiting or running, so no result was "
    "recorded. It may or may not have run, completely or in part. Do not blindly repeat it or any other action with side "
    "effects: first check the current state (read the files, look at what it would have changed), then decide."
)
"""The output of a call whose result never reached the disk."""
CUT_OFF = "WittyCode 在这一轮进行中被关闭或崩溃了，这一轮没有做完；可以回复「继续」。"
CUT_OFF_UNKNOWN = "WittyCode 在这一轮进行中被关闭或崩溃了，这一轮没有做完：当时没有结果的 {count} 个工具调用可能执行过，也可能没有，不会自动重做；可以回复「继续」。"


@dataclass(slots=True)
class SavedTurn:
    start: int
    """Index in ``items`` of the turn's first item (its user message)."""
    at: float
    finished: float | None = None
    status: str = "done"
    """``running`` (saved before the turn ended: in a file only when the application did not live to end it) | ``done`` |
    ``limit`` (stopped at the loop's step limit) | ``incomplete`` (the answer was cut short) | ``interrupted`` |
    ``failed``. Any other value reads as ``done``."""
    error: str = ""
    model: str = ""
    note: str = ""
    """What the page said about how the turn ended (``limit``, ``incomplete``, a turn ``recover`` found cut off)."""
    opening: str = ""
    dispatches: list[str] = field(default_factory=list)
    """Fusion display only: opening line and the labels of experts actually sent work this turn."""
    fusion_plan: str = ""
    fusion_outcome: str = ""
    fusion_recovery: bool = False
    fusion_resumed: bool = False
    fusion_task: str = ""
    fusion_kind: str = ""
    fusion_resume_source: str = ""


@dataclass(slots=True)
class SavedSession:
    id: str
    project: str
    title: str = ""
    model: str = ""
    reasoning: str = ""
    autonomy: str = ""
    mode: str = ""
    """``spec`` (Plan) or empty (Auto): the mode the conversation was last in."""
    created_at: float = field(default_factory=time.time)
    modified_at: float = field(default_factory=time.time)
    items: list[dict[str, Any]] = field(default_factory=list)
    turns: list[SavedTurn] = field(default_factory=list)
    tools: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Per ``call_id``: ``{"status": "done" | "error" | "cancelled", "diffs": [...]}``."""
    usage: dict[str, Any] = field(default_factory=dict)
    """Tokens of the whole conversation: ``input``, ``output``, optional ``cacheWrite``, ``cacheRead``."""
    prompt: dict[str, Any] = field(default_factory=dict)
    """The original instructions and their latest rendered state; updates are appended to ``items``."""
    goal: dict[str, Any] = field(default_factory=dict)
    """An unfinished goal checkpoint; reopening never auto-executes it (explicit /goal resume)."""
    plan: dict[str, Any] = field(default_factory=dict)
    """A submitted plan and its approval state; reopening never executes it automatically."""
    fusion: dict[str, Any] = field(default_factory=dict)
    """The session's fixed Fusion policy, expert ownership, and execution checkpoints."""
    requests: list[dict[str, Any]] = field(default_factory=list)
    """The most recent content-free request diagnostics (``harness.diagnostics``)."""
    context_used: int = 0
    recalled: list[str] = field(default_factory=list)
    usage_models: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Known cumulative usage per configured model; absent in older files (do not infer it from the latest model)."""
    origin: dict[str, Any] = field(default_factory=dict)
    """Where a conversation imported from another app came from: ``{"app", "native", "at"}`` (``core/importers``); empty
    for one made here. Written to the file only when set, so files without it read as before."""
    compaction: dict[str, Any] = field(default_factory=dict)
    """The summary the model reads in place of the start of ``items`` (``harness.compact``): ``{"upto", "summary", "at",
    "before", "after", "model", "mechanical"}``, ``upto`` being the index in ``items`` where the unsummarised part begins.
    Empty: the model reads all of ``items``. ``items`` itself is never shortened, the page is rebuilt from all of it."""

    @property
    def messages(self) -> int:
        return len(self.turns)


@dataclass(frozen=True, slots=True)
class SavedRow:
    id: str
    project: str
    title: str
    modified_at: float
    messages: int
    model: str = ""
    """The model the conversation was last on (empty in an index written before it was kept)."""
    created_at: float = 0.0
    fusion: bool = False


def diff_to_json(diff: FileDiff) -> dict[str, Any]:
    return {
        "path": diff.path,
        "lines": [[line.kind, line.text, line.old, line.new] for line in diff.lines],
        "added": diff.added,
        "removed": diff.removed,
        "truncated": diff.truncated,
        "new": diff.is_new_file,
    }


def diff_from_json(raw: Any) -> FileDiff | None:
    if not isinstance(raw, Mapping):
        return None
    try:
        lines = tuple(
            DiffLine(kind, text, old, new) for kind, text, old, new in raw.get("lines") or ()
        )
        return FileDiff(
            str(raw.get("path") or ""),
            lines,
            int(raw.get("added") or 0),
            int(raw.get("removed") or 0),
            int(raw.get("truncated") or 0),
            bool(raw.get("new")),
        )
    except (TypeError, ValueError):
        return None


def _turn_json(turn: SavedTurn) -> dict[str, Any]:
    data = {
        "start": turn.start,
        "at": turn.at,
        "finished": turn.finished,
        "status": turn.status,
        "error": turn.error,
        "model": turn.model,
        "note": turn.note,
    }
    if turn.opening:
        data["opening"] = turn.opening
    if turn.dispatches:
        data["dispatches"] = turn.dispatches
    if turn.fusion_plan:
        data["fusionPlan"] = turn.fusion_plan
    if turn.fusion_outcome:
        data["fusionOutcome"] = turn.fusion_outcome
    if turn.fusion_recovery:
        data["fusionRecovery"] = True
    if turn.fusion_resumed:
        data["fusionResumed"] = True
    if turn.fusion_task and turn.fusion_kind in ("simple", "complex"):
        data["fusionTask"], data["fusionKind"] = turn.fusion_task, turn.fusion_kind
        if turn.fusion_resume_source:
            data["fusionResumeSource"] = turn.fusion_resume_source
    return data


def _turn_from(raw: Mapping[str, Any]) -> SavedTurn:
    opening, dispatches = raw.get("opening"), raw.get("dispatches")
    labels = (
        (label for label in dispatches if isinstance(label, str) and label.strip())
        if isinstance(dispatches, list)
        else ()
    )
    task, kind, source = raw.get("fusionTask"), raw.get("fusionKind"), raw.get("fusionResumeSource")
    bound = isinstance(task, str) and _ID.fullmatch(task) and kind in ("simple", "complex")
    return SavedTurn(
        int(raw["start"]),
        float(raw["at"]),
        raw.get("finished"),
        str(raw.get("status") or "done"),
        str(raw.get("error") or ""),
        str(raw.get("model") or ""),
        str(raw.get("note") or ""),
        opening=opening if isinstance(opening, str) else "",
        dispatches=list(dict.fromkeys(labels)),
        fusion_plan=str(raw.get("fusionPlan") or ""),
        fusion_outcome=str(raw.get("fusionOutcome") or ""),
        fusion_recovery=raw.get("fusionRecovery") is True,
        fusion_resumed=raw.get("fusionResumed") is True,
        fusion_task=task if bound else "",
        fusion_kind=kind if bound else "",
        fusion_resume_source=source if bound and source in ("manual", "automatic") else "",
    )


def _session_json(session: SavedSession) -> dict[str, Any]:
    from desktop.core.harness.outputs import RETAIN_CHARS, hint
    from desktop.core.harness.command_call import clip_output

    # Full results are immutable sidecars written once, not re-encoded at every checkpoint. Remove the reference
    # before clipping so it cannot displace the tail; leave room for clip_output's omission marker on later saves.
    def preview(item: dict[str, Any]) -> dict[str, Any]:
        reference = (
            item.get("wc_output_ref") if item.get("type") == "function_call_output" else None
        )
        if not reference:
            return item
        suffix = "\n" + hint(reference)
        text = str(item.get("output") or "")
        while text.endswith(suffix):
            text = text[: -len(suffix)]
        if len(text) > RETAIN_CHARS + 64:
            text = clip_output(text, RETAIN_CHARS)
        return {**item, "output": text + suffix}

    items = bounded_tool_images([preview(item) for item in session.items])
    data: dict[str, Any] = {
        "version": VERSION,
        "id": session.id,
        "project": session.project,
        "title": session.title,
        "model": session.model,
        "reasoning": session.reasoning,
        "autonomy": session.autonomy,
        "mode": session.mode,
        "created_at": session.created_at,
        "modified_at": session.modified_at,
        "turns": [_turn_json(t) for t in session.turns],
        "tools": session.tools,
        "usage": session.usage,
        "context_used": session.context_used,
        "recalled": session.recalled,
        "items": items,
    }
    if session.goal:
        data["goal"] = session.goal
    if session.plan:
        data["plan"] = session.plan
    if session.fusion:
        data["fusion"] = session.fusion
    if session.prompt:
        data["prompt"] = session.prompt
    if session.requests:
        data["requests"] = session.requests[-128:]
    if session.usage_models:
        data["usage_models"] = session.usage_models
    if session.origin:
        data["origin"] = session.origin
    if session.compaction:
        data["compaction"] = session.compaction
    return data


def _compaction_from(raw: Any, count: int) -> dict[str, Any]:
    """The compaction of a file, or nothing when it is not one the model could be given (the whole log is read then)."""
    if (
        not isinstance(raw, Mapping)
        or not isinstance(raw.get("summary"), str)
        or not raw["summary"].strip()
    ):
        return {}
    upto = raw.get("upto")
    if isinstance(upto, bool) or not isinstance(upto, int) or not 0 <= upto <= count:
        return {}
    return dict(raw)


def _plan_from(raw: Any) -> dict[str, str]:
    from desktop.core.harness.planning import MAX_PLAN_CHARS

    if not isinstance(raw, Mapping):
        return {}
    ident, text, status = raw.get("id"), raw.get("text"), raw.get("status")
    if (
        not isinstance(ident, str)
        or not _ID.fullmatch(ident)
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > MAX_PLAN_CHARS
        or status not in ("pending", "approved")
    ):
        return {}
    result = {"id": ident, "text": text, "status": status}
    execution, warning = raw.get("execution"), raw.get("warning")
    if status == "approved" and execution in ("starting", "started"):
        result["execution"] = execution
    if status == "pending" and isinstance(warning, str) and len(warning) <= 1000:
        result["warning"] = warning
    return result


def _session_from(raw: Any) -> SavedSession | None:
    if (
        not isinstance(raw, Mapping)
        or raw.get("version") != VERSION
        or not _ID.match(str(raw.get("id") or ""))
    ):
        return None
    if "fusion" in raw and (not isinstance(raw["fusion"], Mapping) or not raw["fusion"]):
        return None  # Never silently reopen a damaged Fusion session as an ordinary conversation.
    try:
        turns = [_turn_from(t) for t in raw.get("turns") or () if isinstance(t, Mapping)]
        items = [item for item in raw.get("items") or () if isinstance(item, dict)]
        prune_tool_images(items)
        return SavedSession(
            id=str(raw["id"]),
            project=str(raw.get("project") or ""),
            title=str(raw.get("title") or ""),
            model=str(raw.get("model") or ""),
            reasoning=str(raw.get("reasoning") or ""),
            autonomy=str(raw.get("autonomy") or ""),
            mode=str(raw.get("mode") or ""),
            created_at=float(raw.get("created_at") or 0.0),
            modified_at=float(raw.get("modified_at") or 0.0),
            items=items,
            turns=turns,
            tools={
                str(k): dict(v)
                for k, v in (raw.get("tools") or {}).items()
                if isinstance(v, Mapping)
            },
            usage={
                str(k): int(v)
                for k, v in (raw.get("usage") or {}).items()
                if isinstance(v, (int, float))
            },
            prompt={
                key: value
                for key, value in raw.get("prompt", {}).items()
                if (
                    key in ("instructions", "current")
                    and isinstance(value, str)
                    or key == "sections"
                    and isinstance(value, dict)
                    and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())
                    or key == "mcp"
                    and isinstance(value, dict)
                )
            }
            if isinstance(raw.get("prompt"), Mapping)
            else {},
            requests=[
                dict(entry)
                for entry in raw.get("requests", [])[-128:]
                if isinstance(entry, Mapping)
            ]
            if isinstance(raw.get("requests"), list)
            else [],
            usage_models={
                str(k): dict(v)
                for k, v in raw.get("usage_models", {}).items()
                if isinstance(v, Mapping)
            }
            if isinstance(raw.get("usage_models"), Mapping)
            else {},
            goal=dict(raw["goal"]) if isinstance(raw.get("goal"), Mapping) else {},
            plan=_plan_from(raw.get("plan")),
            fusion=dict(raw["fusion"]) if isinstance(raw.get("fusion"), Mapping) else {},
            context_used=int(raw.get("context_used") or 0),
            recalled=[str(x) for x in raw.get("recalled") or ()],
            origin=dict(raw["origin"]) if isinstance(raw.get("origin"), Mapping) else {},
            compaction=_compaction_from(raw.get("compaction"), len(items)),
        )
    except (KeyError, TypeError, ValueError):
        return None


# ---------------------------------------------------------------------- a turn the application did not live to end


def _call_id(item: Mapping[str, Any]) -> str:
    return str(item.get("call_id") or "")


def _is_user(item: Mapping[str, Any]) -> bool:
    return item.get("type") == "message" and item.get("role") == "user"


def _pair(
    items: list[dict[str, Any]], missing: str = LOST
) -> tuple[list[dict[str, Any]], list[int]] | None:
    """``None`` when every ``function_call`` already has exactly one ``function_call_output`` after it. Else the items with
    that made true, and ``position[i]``: where item ``i`` went (where what followed it went, when it was left out).

    The loop's order is kept: the outputs of a step come after all the items of the model's answer and before the next
    step (the next answer, or a user message). A call without an output there gets the one that comes later in the list
    (a turn stopped late), else ``missing`` (``LOST``); an output with no call before it, or a second one for a call, is left out."""
    later: dict[str, int] = {}
    called: set[str] = set()
    for index, item in enumerate(items):
        if item.get("type") == "function_call":
            called.add(_call_id(item))
        elif item.get("type") == "function_call_output" and _call_id(item) in called:
            later.setdefault(_call_id(item), index)
    out: list[dict[str, Any]] = []
    position = [0] * len(items)
    waiting: dict[str, None] = {}
    used: set[int] = set()
    changed = False
    after_output = False

    def settle() -> None:
        for call_id in waiting:
            index = later.get(call_id)
            if index is not None and index not in used:
                used.add(index)
                position[index] = len(out)
                out.append(items[index])
            else:
                out.append({"type": "function_call_output", "call_id": call_id, "output": missing})
        waiting.clear()

    for index, item in enumerate(items):
        if index in used:
            continue
        kind = item.get("type")
        if kind != "function_call_output" and waiting and (after_output or _is_user(item)):
            settle()
            changed = True
        position[index] = len(out)
        if kind == "function_call_output":
            if _call_id(item) not in waiting:
                changed = True
                continue
            del waiting[_call_id(item)]
            used.add(index)
            after_output = True
        else:
            after_output = False
            if kind == "function_call":
                waiting[_call_id(item)] = None
        out.append(item)
    if waiting:
        settle()
        changed = True
    return (out, position) if changed else None


def pair_calls(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``items`` as a history the next request could send: every call with exactly one output after it (``_pair``).
    ``items`` itself when it is one already; else a new list (``items`` is not changed)."""
    paired = _pair(items)
    return items if paired is None else paired[0]


def _remapped(
    session: SavedSession, items: list[dict[str, Any]], position: list[int], *, copy: bool
) -> tuple[list[SavedTurn], dict[str, Any]]:
    """The turns and the compaction of ``session`` for ``items``, the paired version of its items: every index that
    pointed into the old list (where a turn begins, where the summary stops) is moved to where that item went. The turns
    are changed where they are, or copied (``copy``)."""
    count = len(session.items)
    turns = []
    for turn in session.turns:
        start = position[turn.start] if 0 <= turn.start < count else turn.start
        if copy:
            turn = replace(turn)
        turn.start = start
        turns.append(turn)
    compaction = session.compaction
    if compaction:
        upto = int(compaction.get("upto") or 0)
        compaction = {**compaction, "upto": position[upto] if upto < count else len(items)}
    return turns, compaction


def pair_in_place(session: SavedSession, missing: str = LOST) -> bool:
    """Make every call of ``session`` have exactly one output after it, in place (``_pair``; ``missing`` is the output of a
    call that has none), the indices of its turns and of its compaction following their items. Whether anything changed."""
    pairing = _pair(session.items, missing)
    if pairing is None:
        return False
    items, position = pairing
    session.turns, session.compaction = _remapped(session, items, position, copy=False)
    session.items = items
    return True


def paired(session: SavedSession) -> SavedSession:
    """``session`` as a history the next request could send: itself when its calls are paired already, else a copy that is
    (the log of a running turn has calls that have no output yet; what is saved must not)."""
    pairing = _pair(session.items)
    if pairing is None:
        return session
    items, position = pairing
    turns, compaction = _remapped(session, items, position, copy=True)
    return replace(session, items=items, turns=turns, compaction=compaction)


def recover(session: SavedSession) -> bool:
    """Make a conversation the application did not live to finish a turn of one that can go on, in place: the calls are
    paired (``_pair``), and a turn saved before it ended (``running``, or no end in a file of the earlier version) is
    ``interrupted``, ends where the next one began or at the last save, and gets a note for the page. A compaction whose
    summary stops inside a step (an earlier version put it one place too early when the conversation began with a
    message that looked like a summary) is moved to the end of that step, so that no tool result is sent without its
    call. Whether anything changed (the caller saves it then, once: a recovered conversation has nothing left to recover)."""
    from desktop.core.harness.history import orphan_reasoning

    changed = pair_in_place(session)
    dropped = orphan_reasoning(session.items)
    if dropped:
        items, position = [], []
        for index, item in enumerate(session.items):
            position.append(len(items))
            if index not in dropped:
                items.append(item)
        session.turns, session.compaction = _remapped(session, items, position, copy=False)
        session.items = items
        session.context_used = 0
        changed = True
    if session.compaction:
        upto = int(session.compaction.get("upto") or 0)
        mended = mend_boundary(session.items, upto)
        if mended != upto:
            log.warning(
                "the summary of the conversation %s stopped inside a step (at %d); moved to %d",
                session.id,
                upto,
                mended,
            )
            session.compaction = {**session.compaction, "upto": mended}
            changed = True
    for number, turn in enumerate(session.turns):
        if turn.status != "running" and turn.finished is not None:
            continue
        following = session.turns[number + 1] if number + 1 < len(session.turns) else None
        end = following.start if following is not None else len(session.items)
        unknown = sum(
            1
            for item in session.items[turn.start : end]
            if item.get("type") == "function_call_output" and item.get("output") == LOST
        )
        turn.status = "interrupted"
        turn.finished = max(turn.at, following.at if following is not None else session.modified_at)
        turn.note = CUT_OFF_UNKNOWN.format(count=unknown) if unknown else CUT_OFF
        if turn.fusion_plan:
            turn.fusion_outcome = "unverified"
            turn.fusion_recovery = True
            turn.note += (
                "\nFusion：原任务尚未验收。已保留检查点；先核对未取得结果的动作，不自动重放。"
            )
            for item in session.items[turn.start : end]:
                if item.get("type") == "message" and item.get("role") == "assistant":
                    from desktop.core.fusion.candidate import CANDIDATE

                    item.pop(CANDIDATE, None)
        changed = True
    return changed


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


class SessionStore:
    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)
        self._index_lock = (
            RLock()
        )  # All in-process writes/rebuilds of this index are one read-modify-write operation.

    def _path(self, session_id: str) -> Path:
        if not _ID.match(session_id):
            raise ValueError(f"not a session id: {session_id!r}")
        return self.root / SESSIONS / f"{session_id}.json"

    def outputs(self, session_id: str):
        from desktop.core.harness.outputs import OutputStore

        self._path(session_id)
        return OutputStore(self.root / "outputs" / session_id)

    def claim(self, session_id: str) -> Any:
        """One writer for an open conversation, across processes. The OS releases the lock after a crash."""
        from desktop.core.file_lock import try_lock as _try_lock

        self._path(session_id)  # validate before making any path
        folder = self.root / "locks"
        folder.mkdir(parents=True, exist_ok=True)
        handle = (folder / f"{session_id}.lock").open("a+b")
        try:
            _try_lock(handle)
        except OSError:
            handle.close()
            raise OSError(
                "这个会话正在另一个窗口中打开；请先关闭那个窗口里的会话，再重试。"
            ) from None
        return handle

    @staticmethod
    def release(handle: Any) -> None:
        from desktop.core.file_lock import unlock as _unlock

        try:
            _unlock(handle)
        finally:
            handle.close()

    def save(self, session: SavedSession) -> None:
        with self._index_lock:
            _write(self._path(session.id), _session_json(session))
            index = self._index()
            index[session.id] = self._row_json(session)
            self._write_index(index)

    def load(self, session_id: str) -> SavedSession | None:
        """The conversation as it was saved, a turn the application did not live to end included (``recover``)."""
        try:
            # Windows readers without delete sharing can otherwise block the worker's atomic replace.
            with self._index_lock:
                text = self._path(session_id).read_text(encoding="utf-8")
            raw = json.loads(text)
        except (OSError, ValueError):
            return None
        return _session_from(raw)

    def discard_first_prompt(self, session_id: str) -> None:
        """Roll back our own rejected first dispatch, while still holding its writer lock.

        Never act on an ordinary archive or on a checkpoint with model/tool output, even if the caller is mistaken.
        """
        with self._index_lock:
            saved = self.load(session_id)
            if (
                saved is None
                or saved.origin.get(FIRST_PROMPT) is not True
                or len(saved.turns) != 1
                or saved.turns[0].status != "running"
                or saved.turns[0].start != 0
                or len(saved.items) != 1
                or saved.items[0].get("role") != "user"
            ):
                return
            index = self._index()  # take the existing index before unlinking, so it need not be rebuilt for this removal
            self._path(session_id).unlink()
            index.pop(session_id, None)
            self._write_index(index)

    def delete(self, session_id: str) -> None:
        with self._index_lock:
            try:
                self._path(session_id).unlink()
            except OSError:
                pass
            if not self._path(session_id).exists():
                from desktop.core.harness.tools import ToolError

                try:
                    self.outputs(session_id).delete()
                except (OSError, ToolError):
                    log.warning("could not delete retained outputs", exc_info=True)
            index = self._index()
            if index.pop(session_id, None) is not None:
                self._write_index(index)

    def rows(self, project: str | None = None, limit: int | None = None) -> list[SavedRow]:
        rows = []
        with self._index_lock:
            index = self._index()
        for session_id, raw in index.items():
            if raw.get("fusion_expert") is True:
                continue
            if project is not None and not same_folder(raw.get("project", ""), project):
                continue
            rows.append(
                SavedRow(
                    session_id,
                    str(raw.get("project") or ""),
                    str(raw.get("title") or ""),
                    float(raw.get("modified_at") or 0.0),
                    int(raw.get("messages") or 0),
                    str(raw.get("model") or ""),
                    float(raw.get("created_at") or 0.0),
                    fusion=raw.get("fusion") is True,
                )
            )
        rows.sort(key=lambda row: row.modified_at, reverse=True)
        return rows[:limit] if limit is not None else rows

    # ------------------------------------------------------------------ index

    @staticmethod
    def _row_json(session: SavedSession) -> dict[str, Any]:
        row = {
            "project": session.project,
            "title": session.title,
            "created_at": session.created_at,
            "modified_at": session.modified_at,
            "messages": session.messages,
            "model": session.model,
        }
        row["fusion"] = bool(session.fusion) and session.fusion.get("enabled", True) is True
        if session.origin.get("app") == "fusion":
            row["fusion_expert"] = True
        return row

    def _index(self) -> dict[str, dict[str, Any]]:
        path = self.root / INDEX
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            index = (
                raw.get("sessions")
                if isinstance(raw, Mapping) and raw.get("version") == VERSION
                else None
            )
            if isinstance(index, dict) and self._consistent(index):
                return {str(k): dict(v) for k, v in index.items() if isinstance(v, Mapping)}
        except (OSError, ValueError):
            pass
        return self._rebuild()

    def _consistent(self, index: Mapping[str, Any]) -> bool:
        if any(
            not isinstance(row, Mapping)
            or "created_at" not in row
            or not isinstance(row.get("fusion"), bool)
            for row in index.values()
        ):
            return False  # old indices lack creation times or the active Fusion flag; rebuild the cache once
        folder = self.root / SESSIONS
        try:
            names = {entry.stem for entry in folder.glob("*.json")}
        except OSError:
            return not index
        return names == set(index)

    def _rebuild(self) -> dict[str, dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for path in sorted((self.root / SESSIONS).glob("*.json")):
            session = self.load(path.stem)
            if session is not None:
                index[session.id] = self._row_json(session)
        if index or (self.root / INDEX).exists():
            self._write_index(index)
        return index

    def _write_index(self, index: Mapping[str, Any]) -> None:
        try:
            _write(self.root / INDEX, {"version": VERSION, "sessions": index})
        except OSError:
            log.warning("could not write the session index", exc_info=True)
