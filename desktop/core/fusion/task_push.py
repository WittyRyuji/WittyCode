# --------------------------------------------------------------------------
# Info      :   Deliver exactly one start command for an enqueue generation.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   Capture before transport; allocate the turn only with an accepted binding.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""A durable dispatch barrier between a queued task and its native execution."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import TYPE_CHECKING

from desktop.core.fusion.authorize import verify
from desktop.core.fusion.job_store import Binding, DomainError, Ticket, dispatch_of, key, task_of, task_view
from desktop.core.fusion.task_budget import existing_estimate
from desktop.core.fusion.task_get_result import latest_result

if TYPE_CHECKING:
    from desktop.core.fusion.protocol import FusionProtocol


class StartRefused(DomainError):
    """The adapter proved no request reached the native binding."""


def capture(api: FusionProtocol, task_id: str) -> Ticket:
    """Attach the enqueue generation at the sending boundary, not receipt time."""

    key(task_id, "task_id")
    with api.store.transaction() as db:
        task = task_of(db, api.owner, task_id)
        if not task["generation"]:
            raise DomainError(409, "Join this task before sending a push")
        return Ticket(task_id, task["generation"])


def commit_start(db: sqlite3.Connection, task: sqlite3.Row, ticket: Ticket,
                 binding: Binding) -> tuple[int, bool]:
    """Commit native identity and the next task turn in the same transaction."""

    record = dispatch_of(db, ticket)
    if record is None:
        raise DomainError(409, "Dispatch ticket no longer exists")
    # Reconciliation may have committed this ticket while its start acknowledgement was in flight.
    # Only a matching receipt is idempotent; a conflict must hold the plan for reconciliation.
    if (not isinstance(binding, Binding) or not binding.professor_id or not binding.session_id
            or task["professor"] not in (None, binding.professor_id)
            or task["session"] not in (None, binding.session_id)):
        raise DomainError(409, "The adapter could not confirm the existing expert and session")
    if record["run_turn"] is not None:
        return record["run_turn"], False
    if task["generation"] != ticket.generation or record["phase"] != "claimed":
        raise DomainError(409, "An inactive enqueue generation cannot acquire a new task turn")
    run_turn = db.execute("SELECT COALESCE(MAX(run_turn),-1)+1 FROM dispatch WHERE task=?",
                          (ticket.task,)).fetchone()[0]
    db.execute("UPDATE dispatch SET phase='started', run_turn=? WHERE task=? AND generation=?",
               (run_turn, ticket.task, ticket.generation))
    db.execute("UPDATE tasks SET state='running', professor=?, session=? WHERE id=?",
               (binding.professor_id, binding.session_id, ticket.task))
    active = db.execute("UPDATE plans SET state='active' WHERE id=? AND state='planning'",
                        (task["plan"],)).rowcount == 1
    return run_turn, active


def void_claim(db: sqlite3.Connection, ticket: Ticket) -> None:
    """Retire a provably unsent ticket; retry requires another enqueue generation."""

    changed = db.execute("UPDATE dispatch SET phase='void' WHERE task=? AND generation=? AND phase='claimed'",
                         (ticket.task, ticket.generation)).rowcount
    if changed:
        state = "paused" if latest_result(db, ticket.task) is not None else "planned"
        db.execute("UPDATE tasks SET state=? WHERE id=? AND generation=?", (state, ticket.task, ticket.generation))


async def task_push(api: FusionProtocol, ticket: Ticket) -> int:
    """Claim once, start via the selected adapter, then commit the acknowledged execution."""

    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, ticket.task)
        record = dispatch_of(db, ticket)
        if record is not None and record["run_turn"] is not None:
            return 0  # Return the original successful receipt; never start again.
        if record is None or record["phase"] != "queued" or ticket.generation != task["generation"]:
            raise DomainError(409, "The enqueue batch is no longer valid or must be reconciled")
        if task["state"] != "queued":
            raise DomainError(409, "Only queued tasks may be pushed")
        previous = latest_result(db, ticket.task)
        verify(db, api, task, existing_estimate(api, task, previous), previous)
        db.execute("UPDATE dispatch SET phase='claimed' WHERE task=? AND generation=?",
                   (ticket.task, ticket.generation))
    try:
        binding = await api.driver.start(ticket, task_view(task))
        with api.store.transaction(write=True) as db:
            current = task_of(db, api.owner, ticket.task)
            run_turn, activated = commit_start(db, current, ticket, binding)
    except StartRefused:
        with api.store.transaction(write=True) as db:
            void_claim(db, ticket)
        raise
    except (Exception, asyncio.CancelledError):
        # Even if the caller timed out, the provider may own the request. The durable
        # claim is not released until a read-only reconciliation proves what happened.
        with api.store.transaction(write=True) as db:
            db.execute("UPDATE plans SET held=1 WHERE id=(SELECT plan FROM tasks WHERE id=?)", (ticket.task,))
        raise
    if activated:
        api._notice("plan_active", current["plan"])
    api._notice("turn_started", current["plan"], ticket.task, run_turn)
    return 0
