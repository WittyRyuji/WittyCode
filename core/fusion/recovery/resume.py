# --------------------------------------------------------------------------
# Info      :   Reconcile an existing plan or resume a paused execution task.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-02
# Guide     :   A plan-wide hold blocks new pushes until every in-flight seat is known.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Restart and continuation without replaying uncertain native dispatches."""

from __future__ import annotations

import sqlite3

from core.fusion.task.types import Binding, Observation, TaskContext
from core.fusion.task.authorize import verify
from core.fusion.task.job_store import DomainError, Ticket, dispatch_of
from core.fusion.task.job_store import identifier, key, plan_of, task_of
from core.fusion.plan.plan_join import plan_join
from core.fusion.task.task_budget import estimate_for, no_progress
from core.fusion.task.task_get_result import latest_result, settle
from core.fusion.task.task_join import enqueue
from core.fusion.task.task_push import commit_start, task_push, void_claim


async def resume(api: TaskContext, typeid: int, id: str, *, approach: str = "") -> int:
    """Dispatch only explicitly paused tasks; plan takeover is a read-and-rebind operation."""

    if type(typeid) is not int or typeid not in (0, 1):
        raise DomainError(400, "typeid must be 0 for a plan or 1 for a task")
    ident = key(id, "plan_id" if typeid == 0 else "task_id")
    if typeid == 0:
        return await _resume_plan(api, ident)
    return await _resume_task(api, ident, approach)


async def _resume_task(api: TaskContext, task_id: str, approach: str) -> int:
    """Check the formal paused result, re-estimate, authorize and queue before pushing."""

    with api.store.transaction(write=True) as db:
        task = task_of(db, api.owner, task_id)
        previous = latest_result(db, task_id, api.project)
        if task["state"] != "paused" or previous is None or previous["outcome"] != "paused":
            raise DomainError(409, "Resume requires a paused execution with a formal result")
        if not isinstance(approach, str) or (
            previous["reason"].startswith("fusion.observer.") and not approach.strip()
        ):
            raise DomainError(
                400, "Describe the changed approach before continuing an Observer pause"
            )
        estimated = estimate_for(db, api, task, previous, refresh=True)
        verify(db, api, task, estimated, previous)
        if (
            previous.get("handoff")
            and not approach.strip()
            and no_progress(db, task_id, api.project)
        ):
            raise DomainError(
                409, "Two handoffs without progress. Decide on a changed approach before resuming."
            )
        enqueue(db, task)
        command = Ticket(task_id, task["generation"] + 1)
    api.notices("task_queued", task["plan"], task_id)
    return await task_push(api, command, approach=approach.strip())


async def _resume_plan(api: TaskContext, plan_id: str) -> int:
    """Hold dispatch while probing all in-flight seats, then transfer ownership atomically."""

    with api.store.transaction(write=True) as db:
        source = plan_of(db, api.owner, plan_id)
        if source["successor"] is not None:
            return 0
        if source["state"] not in ("planning", "active"):
            raise DomainError(409, "Only a planning or active plan can be taken over")
        db.execute("UPDATE plans SET held=1 WHERE id=?", (plan_id,))
        # Reserving a batch does not let it cross the transport boundary. Fence reservations in
        # this same transaction so their preparing senders cannot act after an absence check.
        reserved = db.execute(
            """SELECT d.task, d.generation FROM dispatch d
                                 JOIN tasks t ON t.id=d.task AND t.generation=d.generation
                                 WHERE t.plan=? AND d.phase='reserved'""",
            (plan_id,),
        ).fetchall()
        for row in reserved:
            void_claim(db, Ticket(*row))
        active = _in_flight(db, plan_id)
    seen = {}
    for row in active:
        ticket = Ticket(row["task"], row["generation"])
        binding = Binding(row["professor"], row["session"]) if row["professor"] else None
        observed = await api.driver.observe(ticket, binding)
        if not isinstance(observed, Observation) or observed.state not in (
            "absent",
            "running",
            "ended",
        ):
            raise DomainError(
                409, "An in-flight expert is unconfirmed; new dispatch remains paused"
            )
        seen[ticket] = observed
    notices = []
    settled = []
    activated = False
    with api.store.transaction(write=True) as db:
        source = plan_of(db, api.owner, plan_id)
        if source["successor"] is not None:
            return 0
        for row in _in_flight(db, plan_id):
            ticket = Ticket(row["task"], row["generation"])
            if ticket not in seen:
                raise DomainError(409, "An in-flight expert changed during reconciliation")
            observation = seen[ticket]
            if observation.state == "absent":
                if row["run_turn"] is not None:
                    raise DomainError(409, "The declared absence contradicts an accepted execution")
                void_claim(db, ticket)
                continue
            task = task_of(db, api.owner, ticket.task)
            attached = Binding(row["professor"], row["session"]) if row["professor"] else None
            binding = observation.binding or attached
            if binding is None or attached is not None and binding != attached:
                raise DomainError(409, "The existing expert binding could not be verified")
            turn, activated_now, started = commit_start(db, task, ticket, binding)
            activated |= activated_now
            if started:
                notices.append(("turn_started", plan_id, ticket.task, turn))
            if observation.state == "ended":
                if observation.result is None:
                    raise DomainError(409, f"Task {ticket.task} ended without a formal result")
                current = task_of(db, api.owner, ticket.task)
                _, new = settle(db, ticket, current, observation.result, project=api.project)
                if new:
                    from core.fusion.task.contract_receipts import attest

                    attest(db, api, current, turn, observation.result)
                    if observation.on_settled is not None:
                        settled.append(observation.on_settled)
                    notices.append(
                        ("turn_ended", plan_id, ticket.task, turn, observation.result["outcome"])
                    )
        source = plan_of(db, api.owner, plan_id)
        if source["user_turn"] == api.user_turn:
            successor = plan_id
            db.execute("UPDATE plans SET held=0 WHERE id=?", (plan_id,))
        else:
            successor = _transfer(db, source, api.user_turn)
    for publish in settled:
        publish()
    if activated:
        api.notices("plan_active", plan_id)
    for note in notices:
        api.notices(*note, reconciled=note[0] == "turn_ended")
    if successor != plan_id:
        api.notices("plan_superseded", plan_id)
        api.notices("plan_taken_over", successor)
    return 0


def _in_flight(db: sqlite3.Connection, plan_id: str) -> list[sqlite3.Row]:
    """List the claimed and started batches whose delivery must be verified."""

    return db.execute(
        """SELECT d.*, COALESCE(b.professor,t.professor) AS professor,
                               COALESCE(b.session,t.session) AS session FROM dispatch d
                        JOIN tasks t ON t.id=d.task AND t.generation=d.generation
                        LEFT JOIN delivery_bindings b ON b.task=d.task AND b.generation=d.generation
                        WHERE t.plan=? AND d.phase IN ('claimed','started') ORDER BY d.task""",
        (plan_id,),
    ).fetchall()


def _transfer(db: sqlite3.Connection, source: sqlite3.Row, user_turn: str) -> str:
    """Activate one successor and invalidate unsent tickets from the original plan."""

    destination = identifier()
    original = source["id"]
    db.execute(
        "INSERT INTO plans(id,owner,user_turn,goal,constraints_json,state) VALUES(?,?,?,?,?,?)",
        (
            destination,
            source["owner"],
            user_turn,
            source["goal"],
            source["constraints_json"],
            source["state"],
        ),
    )
    db.execute(
        """INSERT INTO user_limits(plan,limits,quote,user_turn)
           SELECT ?,limits,quote,user_turn FROM user_limits WHERE plan=?""",
        (destination, original),
    )
    for task in db.execute("SELECT * FROM tasks WHERE plan=?", (original,)).fetchall():
        plan_join(db, original, task["id"])
        if task["state"] == "cancelled":
            continue
        db.execute("UPDATE tasks SET plan=? WHERE id=?", (destination, task["id"]))
        plan_join(db, destination, task["id"])
        ticket = Ticket(task["id"], task["generation"])
        record = dispatch_of(db, ticket)
        if task["state"] == "queued" and record is not None and record["phase"] == "queued":
            db.execute(
                "UPDATE dispatch SET phase='void' WHERE task=? AND generation=?",
                (ticket.task, ticket.generation),
            )
            db.execute(
                "UPDATE tasks SET generation=? WHERE id=?", (ticket.generation + 1, ticket.task)
            )
            db.execute(
                "INSERT INTO dispatch(task,generation,phase) VALUES(?,?,'queued')",
                (ticket.task, ticket.generation + 1),
            )
    db.execute(
        "UPDATE plans SET state='superseded', successor=?, held=0 WHERE id=?",
        (destination, original),
    )
    return destination
