# --------------------------------------------------------------------------
# Info      :   Read and settle the formal result for an exact task turn.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Keep historical results immutable and independent of acceptance.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The only owner of formal task turn results."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from core.fusion.task.types import TaskContext
from core.fusion.task.job_store import DomainError, Ticket, dispatch_of, encode, key, task_of

_OUTCOMES = frozenset({"completed", "paused", "failed", "cancelled"})


def latest_result(
    db: sqlite3.Connection, task_id: str, project: Path | None = None
) -> dict[str, Any] | None:
    """Return the latest result view without waiting for a newer attempt."""

    row = db.execute(
        "SELECT run_turn,facts FROM results WHERE task=? ORDER BY run_turn DESC LIMIT 1", (task_id,)
    ).fetchone()
    if row is None:
        return None
    task = db.execute("SELECT id,specification FROM tasks WHERE id=?", (task_id,)).fetchone()
    return _result_view(db, task, row[0], project, json.loads(row[1]))


def _stored_result(facts: Mapping[str, Any]) -> dict[str, Any]:
    """Keep derived metadata out of the version-0.4.0 result document."""

    data = dict(facts)
    data.pop("out_of_scope", None)
    data.pop("watch_report", None)
    if isinstance(data.get("usage"), Mapping):
        data["usage"] = {
            key: value
            for key, value in data["usage"].items()
            if key not in ("approval_seconds", "tokens_known")
        }
    return data


def _handoff(db, task_id, run_turn):
    row = db.execute(
        "SELECT completed,remaining,evidence,next,need_steps,reason,confirmed FROM handoffs WHERE task=? AND run_turn=?",
        (task_id, run_turn),
    ).fetchone()
    if row is None:
        return None
    data = {**dict(row), "confirmed": bool(row["confirmed"])}
    for field in ("completed", "remaining", "evidence"):
        data[field] = json.loads(row[field])
    return data


def order_card(db, owner, task_id, professor, session):
    """Project only accepted runs and settled usage, including the latest earlier handoff."""
    current, last = db.execute(
        """SELECT MAX(d.run_turn),MAX(h.run_turn) FROM tasks t JOIN plans p ON p.id=t.plan
           JOIN dispatch d ON d.task=t.id LEFT JOIN handoffs h USING(task,run_turn)
           WHERE p.owner=? AND t.id=? AND t.professor=? AND t.session=?""",
        (owner, task_id, professor, session),
    ).fetchone()
    if current is None:
        return None
    card = {
        "continuations": current,
        "handoff": _handoff(db, task_id, last) if last is not None else None,
        "round": None,
        "wrapup": None,
    }
    for row in db.execute(
        """SELECT COALESCE(u.kind,'round') AS kind,
                  SUM(CASE WHEN u.kind IS NULL THEN json_extract(r.facts,'$.usage.steps') ELSE u.steps END) AS steps,
                  SUM(CASE WHEN u.kind IS NULL THEN json_extract(r.facts,'$.usage.seconds') ELSE u.seconds END) AS seconds,
                  SUM(CASE WHEN u.kind IS NULL THEN json_extract(r.facts,'$.usage.tokens') ELSE u.tokens END) AS tokens,
                  MIN(COALESCE(u.tokens_known,0)) AS known
           FROM results r LEFT JOIN usage_ledger u USING(task,run_turn)
           WHERE r.task=? GROUP BY COALESCE(u.kind,'round')""",
        (task_id,),
    ):
        card[row["kind"]] = {
            "steps": row["steps"],
            "seconds": row["seconds"],
            "tokens": row["tokens"],
            "tokensKnown": bool(row["known"]),
        }
    return card


def _wrapup_usage(amounts: Mapping[str, int | None]) -> dict[str, int]:
    """Use the ledger's optional fields and defaults both on replay and on read."""
    result = {"tokens_known": int(amounts.get("tokens_known") == 1)}
    for name in ("steps", "seconds", "tokens", "approval_seconds"):
        value = amounts.get(name)
        if value is not None and (name != "approval_seconds" or value):
            result[name] = value
    if not result["tokens_known"]:
        result.pop("tokens", None)
    return result


def _result_view(
    db: sqlite3.Connection,
    task: sqlite3.Row,
    run_turn: int,
    project: Path | None,
    data: dict[str, Any],
) -> dict[str, Any]:
    usage = db.execute(
        "SELECT tokens_known,approval_seconds FROM usage_ledger WHERE task=? AND run_turn=? AND kind='round'",
        (task["id"], run_turn),
    ).fetchone()
    if usage is not None:
        data["usage"] = {**data["usage"], **dict(usage)}
    if handoff := _handoff(db, task["id"], run_turn):
        data["handoff"] = handoff
        data["remaining"] = data["handoff"]["remaining"]
        if not data["completed"]:
            data["completed"] = data["handoff"]["completed"]
    wrapup = db.execute(
        "SELECT steps,seconds,tokens,tokens_known,approval_seconds FROM usage_ledger WHERE task=? AND run_turn=? AND kind='wrapup'",
        (task["id"], run_turn),
    ).fetchone()
    if wrapup:
        data["wrapup"] = _wrapup_usage(dict(wrapup))
    finding = db.execute(
        "SELECT ref FROM watch_reports WHERE task=? AND run_turn=? AND kind=?",
        (task["id"], run_turn, data["reason"].removeprefix("fusion.observer.")),
    ).fetchone()
    if finding:
        data["watch_report"] = finding[0]
    changes = db.execute(
        "SELECT paths,incomplete FROM shell_changes WHERE task=? AND run_turn=?",
        (task["id"], run_turn),
    ).fetchone()
    if changes:
        data["shell_changes"] = {
            "unattributed_out_of_scope": json.loads(changes[0]),
            "incomplete": bool(changes[1]),
        }
    observations = db.execute(
        """SELECT o.call,o.path,o.before,o.after,o.ref FROM observations o
           JOIN dispatch d USING(task,generation) WHERE o.task=? AND d.run_turn=?
           ORDER BY o.call,o.path""",
        (task["id"], run_turn),
    ).fetchall()
    if observations:
        data["observations"] = [{**dict(row), "provesCompletion": False} for row in observations]
    if project is not None:
        root = project.resolve()
        planned = tuple(
            (root / path).resolve() for path in json.loads(task["specification"]).get("paths", [])
        )
        written = db.execute(
            """SELECT w.path FROM delivery_writes w JOIN dispatch d
               ON d.task=w.task AND d.generation=w.generation
               WHERE d.task=? AND d.run_turn=? ORDER BY w.path""",
            (task["id"], run_turn),
        )
        outside = []
        for (path,) in written:
            target = Path(path)
            if not any(target.is_relative_to(scope) for scope in planned):
                outside.append(
                    target.relative_to(root).as_posix()
                    if target.is_relative_to(root)
                    else str(target)
                )
        if outside:
            data["out_of_scope"] = outside
    return data


def total_usage(db: sqlite3.Connection, task_id: str) -> dict[str, int]:
    """Accumulate settled allowances, not approval time or measurement flags."""

    total: dict[str, int] = {}
    for (data,) in db.execute("SELECT facts FROM results WHERE task=?", (task_id,)):
        for dimension, amount in json.loads(data)["usage"].items():
            if dimension not in ("approval_seconds", "tokens_known"):
                total[dimension] = total.get(dimension, 0) + amount
    return total


def task_get_result(api: TaskContext, task_id: str, run_turn: int) -> list[Any]:
    """Read an existing formal result, including failed and cancelled execution outcomes."""

    key(task_id, "task_id")
    if type(run_turn) is not int or not 0 <= run_turn < 2**53:
        raise DomainError("fusion.order.turn")
    with api.store.transaction() as db:
        task = task_of(db, api.owner, task_id)
        row = db.execute(
            "SELECT facts FROM results WHERE task=? AND run_turn=?", (task_id, run_turn)
        ).fetchone()
        if row is not None:
            return [0, _result_view(db, task, run_turn, api.project, json.loads(row[0]))]
        started = db.execute(
            "SELECT 1 FROM dispatch WHERE task=? AND run_turn=?", (task_id, run_turn)
        ).fetchone()
        if started:
            raise DomainError(
                "fusion.order.running",
                model_message=f"Turn {run_turn} is still running; wait for its work-order notification",
            )
    raise DomainError(
        "fusion.order.turn_missing",
        model_message=f"Turn {run_turn} not found for task {task_id}; read a result only for the task_id and "
        "run_turn that a work-order notification names",
    )


def settle(
    db: sqlite3.Connection,
    ticket: Ticket,
    task: sqlite3.Row,
    facts: Mapping[str, Any],
    *,
    project: Path | None,
) -> tuple[int, bool]:
    """Commit the result and status together, and reconcile duplicates without rewriting."""

    record = dispatch_of(db, ticket)
    if record is None or record["run_turn"] is None:
        raise DomainError("fusion.order.uncommitted")
    run_turn = record["run_turn"]
    data = dict(facts)
    handoff = data.pop("handoff", None)
    wrapup = data.pop("wrapup", None)
    changes = data.pop("shell_changes", None)
    if changes is not None and (
        not isinstance(changes, dict)
        or set(changes) != {"unattributed_out_of_scope", "incomplete"}
        or type(changes["incomplete"]) is not bool
        or not isinstance(changes["unattributed_out_of_scope"], list)
        or not all(isinstance(path, str) and path for path in changes["unattributed_out_of_scope"])
    ):
        raise DomainError("fusion.order.result_fields")
    if set(data) - {
        "outcome",
        "reason",
        "usage",
        "completed",
        "remaining",
        "refused",
        "artifacts",
        "checkpoint",
        "review",
        "out_of_scope",
        "watch_report",
        "observations",
    }:
        raise DomainError("fusion.order.result_fields")
    judged = data.get("review")
    if judged is not None and (
        not isinstance(judged, dict)
        or judged.get("status") not in ("passed", "failed")
        or not isinstance(judged.get("result"), str)
    ):
        raise DomainError("fusion.order.review")
    outcome, reason, usage = (data.get(k) for k in ("outcome", "reason", "usage"))
    if (
        not isinstance(outcome, str)
        or outcome not in _OUTCOMES
        or not isinstance(reason, str)
        or not reason.strip()
    ):
        raise DomainError("fusion.order.outcome")
    if not isinstance(usage, dict) or any(
        not isinstance(k, str) or type(v) is not int or v < 0 for k, v in usage.items()
    ):
        raise DomainError("fusion.order.usage")
    for field in (
        "completed",
        "remaining",
        *(field for field in ("refused", "out_of_scope") if field in data),
    ):
        if not isinstance(data.get(field), list) or not all(
            isinstance(v, str) for v in data[field]
        ):
            raise DomainError(
                "fusion.order.result_list",
                model_message=f"Formal result requires a string list for {field}",
            )
    if handoff is not None and (
        outcome != "paused"
        or not isinstance(handoff, dict)
        or handoff.get("reason") != reason
        or not reason.startswith("budget.")
        or handoff.get("remaining") != data["remaining"]
        or sorted(handoff.get("completed", [])) != sorted(data["completed"])
        or type(handoff.get("confirmed")) is not bool
    ):
        raise DomainError("fusion.order.handoff_result")
    if wrapup is not None and (
        not isinstance(wrapup, dict) or not all(type(n) is int and n >= 0 for n in wrapup.values())
    ):
        raise DomainError("fusion.order.wrapup")
    if wrapup is not None:
        wrapup = _wrapup_usage(wrapup)
    if "watch_report" in data and (
        outcome != "paused"
        or reason not in ("fusion.observer.repeat", "fusion.observer.stuck")
        or not isinstance(data["watch_report"], str)
        or not data["watch_report"]
    ):
        raise DomainError("fusion.order.observer")
    observations = data.pop("observations", [])
    if observations:
        if not isinstance(observations, list) or not all(
            isinstance(row, dict)
            and row.get("provesCompletion") is False
            and all(
                isinstance(row.get(k), str) and row[k] for k in ("call", "path", "after", "ref")
            )
            and (row.get("before") is None or isinstance(row["before"], str))
            for row in observations
        ):
            raise DomainError("fusion.order.observation")
        observations = sorted(observations, key=lambda row: (row["call"], row["path"]))
    document = {"task_id": task["id"], "run_turn": run_turn, **data}
    if len(encode(document)) > 32_000:
        if handoff is None:
            raise DomainError("fusion.order.result_size", receipt_code=400)
        # The full lists are in the same transaction's handoff. Keep a readable legacy receipt.
        document["remaining"] = [
            f"Verify the handoff for {ticket.task} turn {run_turn} before continuing."
        ]
        if len(encode(document)) > 32_000:
            document["completed"] = []
    encoded = encode(_stored_result(document))
    prior = db.execute(
        """SELECT r.facts,u.tokens_known,u.approval_seconds FROM results r
           LEFT JOIN usage_ledger u ON u.task=r.task AND u.run_turn=r.run_turn AND u.kind='round'
           WHERE r.task=? AND r.run_turn=?""",
        (ticket.task, run_turn),
    ).fetchone()
    if prior is not None:
        previous = json.loads(prior[0])
        known = prior[1] if prior[1] is not None else previous["usage"].get("tokens_known", 0)
        approval = (
            prior[2] if prior[2] is not None else previous["usage"].get("approval_seconds", 0)
        )
        if encode(_stored_result(previous)) != encoded or (known, approval) != (
            int(usage.get("tokens_known") == 1),
            usage.get("approval_seconds", 0),
        ):
            raise DomainError(
                "fusion.order.immutable",
                model_message=f"Formal result for turn {run_turn} has already been committed",
            )
        saved = _result_view(db, task, run_turn, project, previous)
        if saved.get("handoff") != handoff or saved.get("wrapup") != wrapup:
            raise DomainError(
                "fusion.order.handoff_committed",
                model_message=f"Handoff for turn {run_turn} has already been committed",
            )
        if saved.get("shell_changes") != changes:
            raise DomainError("fusion.order.immutable")
        if saved.get("observations", []) != observations:
            raise DomainError(
                "fusion.order.observations_committed",
                model_message=f"Observations for turn {run_turn} have already been committed",
            )
        if saved.get("watch_report") != data.get("watch_report"):
            raise DomainError(
                "fusion.order.finding_committed",
                model_message=f"Observer finding for turn {run_turn} has already been committed",
            )
        if project is not None:
            recorded = {(project / path).resolve() for path in saved.get("out_of_scope", [])}
            reported = {(project / path).resolve() for path in data.get("out_of_scope", [])}
            if recorded != reported:
                raise DomainError(
                    "fusion.order.immutable",
                    model_message=f"Formal result for turn {run_turn} has already been committed",
                )
        return run_turn, False
    if task["generation"] != ticket.generation or task["state"] != "running":
        raise DomainError("fusion.order.batch_mismatch")
    db.execute(
        "INSERT INTO results(task,run_turn,facts) VALUES(?,?,?)", (ticket.task, run_turn, encoded)
    )
    if changes is not None:
        db.execute(
            "INSERT INTO shell_changes(task,run_turn,paths,incomplete) VALUES(?,?,?,?)",
            (
                ticket.task,
                run_turn,
                encode(changes["unattributed_out_of_scope"]),
                int(changes["incomplete"]),
            ),
        )
    if observations:
        db.executemany(
            "INSERT INTO observations(task,generation,call,path,before,after,ref) VALUES(?,?,?,?,?,?,?)",
            (
                (
                    ticket.task,
                    ticket.generation,
                    row["call"],
                    row["path"],
                    row.get("before"),
                    row["after"],
                    row["ref"],
                )
                for row in observations
            ),
        )
    if "watch_report" in data:
        db.execute(
            "INSERT INTO watch_reports(task,run_turn,kind,ref) VALUES(?,?,?,?)",
            (ticket.task, run_turn, reason.removeprefix("fusion.observer."), data["watch_report"]),
        )
    db.execute("UPDATE tasks SET state=?, estimate=NULL WHERE id=?", (outcome, ticket.task))
    db.execute(
        "UPDATE dispatch SET phase='ended' WHERE task=? AND generation=?",
        (ticket.task, ticket.generation),
    )
    if handoff is not None:
        db.execute(
            "INSERT INTO handoffs(task,run_turn,completed,remaining,evidence,next,need_steps,reason,confirmed) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                ticket.task,
                run_turn,
                encode(handoff["completed"]),
                encode(handoff["remaining"]),
                encode(handoff["evidence"]),
                handoff["next"],
                handoff["need_steps"],
                reason,
                int(handoff["confirmed"]),
            ),
        )
    for kind, amounts in (("round", usage), ("wrapup", wrapup)):
        if amounts is None:
            continue
        known = amounts.get("tokens_known") == 1
        db.execute(
            "INSERT INTO usage_ledger(task,run_turn,kind,steps,seconds,tokens,tokens_known,approval_seconds) VALUES(?,?,?,?,?,?,?,?)",
            (
                ticket.task,
                run_turn,
                kind,
                amounts.get("steps"),
                amounts.get("seconds"),
                amounts.get("tokens") if known else None,
                int(known),
                amounts.get("approval_seconds", 0),
            ),
        )
    if project is not None:
        db.executemany(
            "INSERT OR IGNORE INTO delivery_writes(task,generation,path) VALUES(?,?,?)",
            (
                (ticket.task, ticket.generation, str((project / path).resolve()))
                for path in data.get("out_of_scope", [])
            ),
        )
    return run_turn, True


def record_result(api: TaskContext, ticket: Ticket, facts: Mapping[str, Any]) -> int:
    """Commit a terminal observation and return its exact execution turn to the adapter."""

    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, ticket.task)
        turn, changed = settle(db, ticket, task, facts, project=api.project)
        if changed:
            from core.fusion.task.contract_receipts import attest

            attest(db, api, task, turn, facts)
    if changed:
        api.notices("turn_ended", task["plan"], ticket.task, turn, facts["outcome"])
    return turn
