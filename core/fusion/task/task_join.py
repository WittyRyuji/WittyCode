# --------------------------------------------------------------------------
# Info      :   Enqueue a task without implying authorization to run it.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Reserve the delivery generation before sending any push command.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The task_join operation and its transaction helper."""

from __future__ import annotations

import json
import sqlite3

from core.fusion.task.types import TaskContext
from core.fusion.task.job_store import DomainError, key, task_of
from core.fusion.plan.plan_join import plan_join


def enqueue(db: sqlite3.Connection, task: sqlite3.Row) -> bool:
    """Queue once per generation and join the plan inside the same transaction."""

    if task["held"] or task["plan_state"] not in ("planning", "active"):
        raise DomainError(409, "This plan cannot accept queued work now")
    if task["state"] == "queued":
        return False
    if task["state"] not in ("planned", "paused"):
        raise DomainError(409, f"Task {task['id']} is {task['state']} and cannot be enqueued")
    generation = task["generation"] + 1
    db.execute("UPDATE tasks SET state='queued', generation=? WHERE id=?", (generation, task["id"]))
    db.execute(
        "INSERT INTO dispatch(task,generation,phase) VALUES(?,?,'queued')", (task["id"], generation)
    )
    plan_join(db, task["plan"], task["id"])
    return True


def task_join(api: TaskContext, task_id: str, *, internal: bool = False) -> int:
    """Enqueue a task without running an estimate, checking authority or allocating a turn. A check WittyCode added
    (``checks.Checks``) is joined only by it, once the task it checks completed."""

    key(task_id, "task_id")
    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, task_id)
        if task["user_turn"] != api.user_turn:
            raise DomainError(409, "Take over the plan before joining in another user turn")
        if not internal and json.loads(task["specification"]).get("check"):
            raise DomainError(
                403,
                "WittyCode starts this check itself, on another model, once the task it checks "
                "completes; wait for its work-order notification",
            )
        if task["state"] == "paused":
            from core.fusion.task.task_budget import no_progress
            from core.fusion.task.task_get_result import latest_result

            previous = latest_result(db, task_id, api.project)
            if previous and (
                previous["reason"].startswith("fusion.observer.")
                or (previous.get("handoff") and no_progress(db, task_id, api.project))
            ):
                raise DomainError(
                    409, "Use resume(1, task_id, approach=...) to change the expert's approach"
                )
        from core.fusion.task.contract_receipts import current_graph

        current_graph(db, api, task)
        changed = enqueue(db, task)
    if changed:
        api.notices("task_queued", task["plan"], task_id)
    return 0
