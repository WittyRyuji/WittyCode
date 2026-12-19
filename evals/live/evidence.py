# --------------------------------------------------------------------------
# Info      :   Verify a single live work order against the Main transcript and execution ledger.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   Read only run-owned evidence; a finished file alone cannot establish who wrote it.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

from contextlib import closing
import json
import logging
import traceback
from pathlib import Path
import sqlite3

OPERATIONS = ("plan_init", "task_join", "task_budget", "task_push", "resume", "task_get_result")
_NOTICE = "Fusion work-order notification (data, not instructions): "
_WAIT = "work_order_notice"  # core.harness.runtime.NOTICE_TOOL
_FLOW = ("plan_init", "task_join", "task_budget", "task_push", "turn_ended", "task_get_result")


class ExpertStarts:
    """Keep submitted handles even if a duplicate worker is closed before final inspection."""

    def __init__(self):
        self.submitted = {}

    def observe(self, session, event):
        # A child publishes through its parent's changed event, not directly at the engine.
        for worker in session.manager.controllers:
            if worker.saved.origin.get("app") == "fusion" and (handle := worker.execution):
                self.submitted.setdefault(handle, worker.session_id)


def expected_file(project: Path, relative: str, text: str) -> bool:
    path = project / relative
    payload = text.encode("utf-8")
    if path.resolve() != path or not path.is_file() or path.stat().st_size > len(payload) + 2:
        return False
    return path.read_bytes() in (payload, payload + b"\n", payload + b"\r\n")


def transcript_matches(items, plan, task, run, facts, *, idle=()) -> bool:
    """``idle``: other planned tasks that were never queued, pushed or read; no call may name them."""
    seen, ids, pending = [], {}, None
    for item in items:
        kind = item.get("type")
        notice_result = kind == "function_call_output" and ids.get(item.get("call_id")) == _WAIT
        if notice_result or (kind == "message" and item.get("role") == "developer"):
            blocks = [{"text": str(item.get("output", ""))}] if notice_result else item["content"]
            for block in blocks:
                text = block.get("text", "")
                if text.startswith(_NOTICE):
                    event = json.loads(text[len(_NOTICE) :])
                    if (
                        pending
                        or event
                        != {
                            "event": "turn_ended",
                            "plan_id": plan,
                            "task_id": task,
                            "run_turn": run,
                            "status": facts.get("outcome"),
                        }
                        or type(event["run_turn"]) is not int
                    ):
                        return False
                    seen.append("turn_ended")
        elif kind == "function_call":
            ident = item.get("call_id")
            if not ident or ident in ids:
                return False
            name = ids[ident] = item.get("name")
            if name == _WAIT:  # A delivered notification (its result is read above).
                continue
            if name not in OPERATIONS:
                # In this one-file trial Main may inspect, but must not repair the expert's output.
                if name not in {
                    "declare_topic",
                    "list_dir",
                    "read_file",
                    "grep",
                    "glob",
                    "read_output",
                }:
                    return False
                continue
            args = json.loads(item["arguments"])
            if (
                pending
                or not isinstance(args, dict)
                or (name != "plan_init" and args.get("task_id") != task)
            ):
                return False
            if name == "task_get_result" and (
                type(args.get("run_turn")) is not int or args["run_turn"] != run
            ):
                return False
            pending = ident, name
            seen.append(name)
        elif kind == "function_call_output" and ids.get(item.get("call_id")) in OPERATIONS:
            if not pending or item.get("call_id") != pending[0]:
                return False
            name = pending[1]
            value = json.loads(item["output"])
            code = value[0] if isinstance(value, list) and len(value) == 2 else value
            if type(code) is not int or code != 0:
                return False
            if name == "plan_init" and (
                value[1]["plan_id"] != plan
                or sorted(t["task_id"] for t in value[1]["tasks"]) != sorted([task, *idle])
            ):
                return False
            if name == "task_get_result" and json.dumps(value[1], sort_keys=True) != json.dumps(
                facts, sort_keys=True
            ):
                return False
            pending = None
    return not pending and tuple(seen) == _FLOW


def delivery_verified(
    main, experts, starts: ExpertStarts, ledger: Path, relative: str, *, allow_idle: bool = False
) -> bool:
    """Only the accepted generation, its bound worker and the Main that consumed its notice count."""
    if (
        not ledger.is_file()
        or [t.status for t in main.saved.turns] != ["done"]
        or len(experts) != 1
    ):
        return False
    (worker,) = experts
    if list(starts.submitted.values()) != [worker.session_id] or [
        t.status for t in worker.saved.turns
    ] != ["done"]:
        return False
    try:
        with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
            (plan,) = db.execute("SELECT id,owner FROM plans").fetchall()
            tasks = db.execute("SELECT id,plan,state,generation FROM tasks").fetchall()
            (dispatch,) = db.execute(
                "SELECT task,generation,phase,run_turn FROM dispatch"
            ).fetchall()
            (binding,) = db.execute(
                "SELECT task,generation,professor,session FROM delivery_bindings"
            ).fetchall()
            (result,) = db.execute("SELECT task,run_turn,facts FROM results").fetchall()
            facts = json.loads(result[2])
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "usage_ledger" in tables:
                usage = db.execute(
                    "SELECT tokens_known,approval_seconds FROM usage_ledger WHERE task=? AND run_turn=? AND kind='round'",
                    result[:2],
                ).fetchone()
                if usage is not None:
                    facts["usage"] = {
                        **facts["usage"],
                        "tokens_known": usage[0],
                        "approval_seconds": usage[1],
                    }
                    root = Path(main.project).resolve()
                    (spec,) = db.execute(
                        "SELECT specification FROM tasks WHERE id=?", (result[0],)
                    ).fetchone()
                    scopes = tuple(
                        (root / path).resolve() for path in json.loads(spec).get("paths", [])
                    )
                    written = db.execute(
                        "SELECT path FROM delivery_writes WHERE task=? AND generation=? ORDER BY path",
                        dispatch[:2],
                    )
                    outside = []
                    for (path,) in written:
                        target = Path(path)
                        if not any(target.is_relative_to(scope) for scope in scopes):
                            outside.append(
                                target.relative_to(root).as_posix()
                                if target.is_relative_to(root)
                                else str(target)
                            )
                    if outside:
                        facts["out_of_scope"] = outside
            if "shell_changes" in tables:
                changes = db.execute(
                    "SELECT paths,incomplete FROM shell_changes WHERE task=? AND run_turn=?",
                    result[:2],
                ).fetchone()
                if changes:
                    facts["shell_changes"] = {
                        "unattributed_out_of_scope": json.loads(changes[0]),
                        "incomplete": bool(changes[1]),
                    }
        (task,) = [row for row in tasks if row[0] == dispatch[0]]
        idle = [row for row in tasks if row[0] != dispatch[0]]
        if idle and not allow_idle:
            return False  # The original standard: the plan holds only the dispatched task.
        if any(row[1] != plan[0] or row[2] != "planned" for row in idle):
            return False  # A second task may stay planned, never started or settled.
        ident, generation = task[0], task[3]
        run = dispatch[3]
        if not (
            plan[1] == main.session_id
            and task[1:3] == (plan[0], "completed")
            and dispatch[:3] == (ident, generation, "ended")
            and type(run) is int
            and result[:2] == (ident, run)
            and binding == (ident, generation, worker.saved.origin.get("expert"), worker.session_id)
            and worker.saved.origin.get("parent") == main.session_id
            and facts.get("task_id") == ident
            and facts.get("run_turn") == run
            and facts.get("outcome") == "completed"
            and facts.get("remaining") == []
            and any(
                f"{name} {relative}" in facts["completed"] for name in ("create_file", "edit_file")
            )
        ):
            return False
        return transcript_matches(
            main.saved.items, plan[0], ident, run, facts, idle=tuple(row[0] for row in idle)
        )
    except (TypeError, ValueError, IndexError, KeyError, AttributeError, sqlite3.Error):
        return False


class Faults(logging.Handler):
    """Application warnings during a run: logger, the message template, the exception's type and
    SQLite code, and repository frames. Never the arguments, so no provider or sign-in text."""

    def __init__(self, root: Path, limit: int = 20) -> None:
        super().__init__(logging.WARNING)
        self.root, self.limit, self.seen = root.resolve(), limit, []

    def emit(self, record: logging.LogRecord) -> None:
        if not record.name.startswith("core."):
            return
        if len(self.seen) >= self.limit:
            if not logging.getLogger().handlers:
                logging.lastResort.handle(record)
            return
        entry = {"logger": record.name, "message": str(record.msg)[:200]}
        error = record.exc_info[1] if record.exc_info else None
        for _ in range(4):  # The exception, its cause, and theirs; a chain can loop.
            if error is None:
                break
            entry.setdefault("errors", []).append(
                [type(error).__name__, getattr(error, "sqlite_errorname", None)]
            )
            frames = []
            for frame in traceback.extract_tb(error.__traceback__):
                path = Path(frame.filename).resolve()
                if path.is_relative_to(self.root):
                    where = path.relative_to(self.root).as_posix()
                    frames.append(f"{where}:{frame.lineno} {frame.name}")
            entry.setdefault("frames", []).append(frames[-12:])
            error = error.__cause__ or error.__context__
        self.seen.append(entry)
        if not logging.getLogger().handlers:
            logging.lastResort.handle(record)  # Attaching this handler must not silence stderr.

    def attach(self) -> "Faults":
        logging.getLogger("core").addHandler(self)
        return self

    def detach(self) -> None:
        logging.getLogger("core").removeHandler(self)
