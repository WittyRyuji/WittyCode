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

import sqlite3
from typing import TYPE_CHECKING

from desktop.core.fusion.job_store import DomainError, key, task_of
from desktop.core.fusion.plan_join import plan_join

if TYPE_CHECKING:
    from desktop.core.fusion.protocol import FusionProtocol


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


def task_join(api: FusionProtocol, task_id: str) -> int:
    """Enqueue a task without running an estimate, checking authority or allocating a turn."""

    key(task_id, "task_id")
    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, task_id)
        if task["user_turn"] != api.user_turn:
            raise DomainError(409, "Take over the plan before joining in another user turn")
        changed = enqueue(db, task)
    if changed:
        api._notice("task_queued", task["plan"], task_id)
    return 0
