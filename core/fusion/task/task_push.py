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
import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from core.fusion.task.types import Binding, TaskContext
from core.fusion.task.authorize import verify
from core.fusion.task.job_store import (
    DomainError,
    Ticket,
    dispatch_of,
    execution_view,
    key,
    task_of,
)
from core.fusion.task.task_budget import existing_estimate
from core.fusion.task.task_get_result import latest_result, record_result
from core.tool.local_file import fingerprint


class StartRefused(DomainError):
    """The adapter proved no request reached the native binding."""


def capture(api: TaskContext, task_id: str) -> Ticket:
    """Attach the enqueue generation at the sending boundary, not receipt time."""

    key(task_id, "task_id")
    with api.store.transaction() as db:
        task = task_of(db, api.owner, task_id)
        if not task["generation"]:
            raise DomainError(409, "Join this task before sending a push")
        return Ticket(task_id, task["generation"])


def pending_binding(db: sqlite3.Connection, ticket: Ticket) -> Binding | None:
    """Read the exact destination fixed before bytes could go to a provider."""

    row = db.execute(
        "SELECT professor, session FROM delivery_bindings WHERE task=? AND generation=?",
        (ticket.task, ticket.generation),
    ).fetchone()
    return Binding(*row) if row is not None else None


def _check_binding(task: sqlite3.Row, binding: Binding) -> None:
    """A resumed task may not silently change its expert or native session."""

    if (
        not isinstance(binding, Binding)
        or not isinstance(binding.professor_id, str)
        or not isinstance(binding.session_id, str)
        or not binding.professor_id.strip()
        or not binding.session_id.strip()
        or task["professor"] not in (None, binding.professor_id)
        or task["session"] not in (None, binding.session_id)
    ):
        raise DomainError(409, "The adapter could not confirm the existing expert and session")


def _shown(path: Path, root: Path | None) -> str:
    return path.relative_to(root).as_posix() if root and path.is_relative_to(root) else path.name


def _lease_writes(
    db: sqlite3.Connection, ticket: Ticket, writes: tuple[Path, ...], root: Path | None = None
) -> None:
    """Exclude overlapping active writers in this ledger, even after process restart."""

    if not writes:
        return
    rows = db.execute("""SELECT w.task, w.path FROM delivery_writes w JOIN dispatch d
                         ON d.task=w.task AND d.generation=w.generation
                         WHERE d.phase IN ('claimed','started')""").fetchall()
    for owner, leased in rows:
        active = Path(leased)
        mine = next(
            (path for path in writes if path.is_relative_to(active) or active.is_relative_to(path)),
            None,
        )
        if mine is not None:
            raise DomainError(
                409,
                f"Write path {_shown(mine, root)} overlaps {_shown(active, root)} of task {owner}, "
                "which is still running; nothing was sent. Wait for that task's work-order "
                "notification, then task_join, task_budget and task_push this task again",
            )
    db.executemany(
        "INSERT INTO delivery_writes(task,generation,path) VALUES(?,?,?)",
        ((ticket.task, ticket.generation, str(path)) for path in writes),
    )


class Delivery:
    """Bind a single durable claim to the transport boundary and formal result writer."""

    def __init__(self, api: TaskContext, ticket: Ticket) -> None:
        self._api = api
        self.ticket = ticket
        self.accepted_run: int | None = None

    @property
    def owner(self) -> str:
        """Identify the Main session independently of any model-supplied task data."""

        return self._api.owner

    @property
    def user_turn(self) -> str:
        return self._api.user_turn

    def previous(self) -> dict[str, Any] | None:
        """Read the authenticated last result for the attempt's frozen resume packet."""

        api, ticket = self._api, self.ticket
        with api.store.transaction() as db:
            task = task_of(db, api.owner, ticket.task)
            record = dispatch_of(db, ticket)
            if (
                record is None
                or record["phase"] != "reserved"
                or task["generation"] != ticket.generation
                or task["user_turn"] != api.user_turn
            ):
                raise DomainError(409, "The enqueue batch no longer owns this task")
            return latest_result(db, ticket.task, api.project)

    def begin(
        self, binding: Binding, *, writes: tuple[Path, ...] = (), root: Path | None = None
    ) -> dict[str, int]:
        """Fence the exact adapter binding and its canonical absolute write paths."""

        api, ticket = self._api, self.ticket
        with api.store.transaction(write=True) as db:
            task = task_of(db, api.owner, ticket.task)
            record = dispatch_of(db, ticket)
            if (
                record is None
                or record["phase"] != "reserved"
                or task["generation"] != ticket.generation
                or task["state"] != "queued"
            ):
                raise DomainError(409, "The reserved enqueue batch is no longer available")
            previous = latest_result(db, ticket.task, api.project)
            estimate = existing_estimate(api, task, previous)
            verify(db, api, task, estimate, previous)
            _check_binding(task, binding)
            occupied = db.execute(
                """SELECT 1 FROM delivery_bindings b JOIN dispatch d
                                      ON d.task=b.task AND d.generation=b.generation
                                      WHERE b.session=? AND d.phase IN ('claimed','started')""",
                (binding.session_id,),
            ).fetchone()
            if occupied is not None:
                raise DomainError(409, "The native session still owns a different delivery")
            db.execute(
                "INSERT INTO delivery_bindings(task,generation,professor,session) VALUES(?,?,?,?)",
                (ticket.task, ticket.generation, binding.professor_id, binding.session_id),
            )
            spec = json.loads(task["specification"])
            outputs = [item["artifact"] for item in spec.get("outputs", [])]
            db.executemany(
                "INSERT INTO delivery_baseline(task,generation,path,sha256) VALUES(?,?,?,?)",
                (
                    (ticket.task, ticket.generation, path, fingerprint(api.project, path))
                    for path in dict.fromkeys([*outputs, *spec.get("paths", [])])
                ),
            )
            _lease_writes(db, ticket, writes, root)
            db.execute(
                "UPDATE dispatch SET phase='claimed' WHERE task=? AND generation=?",
                (ticket.task, ticket.generation),
            )
        return estimate

    def accept(self, binding: Binding) -> None:
        """Commit positive evidence exactly once, before the adapter publishes a result."""

        api, ticket = self._api, self.ticket
        with api.store.transaction(write=True) as db:
            current = task_of(db, api.owner, ticket.task)
            run_turn, activated, started = commit_start(db, current, ticket, binding)
        self.accepted_run = run_turn
        if activated:
            api.notices("plan_active", current["plan"])
        if started:
            api.notices("turn_started", current["plan"], ticket.task, run_turn)

    def finish(self, facts: Mapping[str, Any]) -> int:
        """Persist the outcome and return its turn without granting another attempt."""

        return record_result(self._api, self.ticket, facts)

    def hold_unsettled(self) -> None:
        """Freeze new dispatch if an owned native attempt cannot provide its final record."""

        api, ticket = self._api, self.ticket
        with api.store.transaction(write=True) as db:
            task = task_of(db, api.owner, ticket.task)
            record = dispatch_of(db, ticket)
            if record is not None and record["phase"] in ("claimed", "started"):
                db.execute("UPDATE plans SET held=1 WHERE id=?", (task["plan"],))


def commit_start(
    db: sqlite3.Connection, task: sqlite3.Row, ticket: Ticket, binding: Binding
) -> tuple[int, bool, bool]:
    """Commit native identity and the next task turn in the same transaction."""

    record = dispatch_of(db, ticket)
    if record is None:
        raise DomainError(409, "Dispatch ticket no longer exists")
    # Reconciliation may have committed this ticket while its acknowledgement was in flight.
    _check_binding(task, binding)
    fixed = pending_binding(db, ticket)
    if fixed is not None and fixed != binding:
        raise DomainError(409, "The acknowledgement does not match the reserved native binding")
    if record["run_turn"] is not None:
        return record["run_turn"], False, False
    if task["generation"] != ticket.generation or record["phase"] != "claimed":
        raise DomainError(409, "An inactive enqueue generation cannot acquire a new task turn")
    run_turn = db.execute(
        "SELECT COALESCE(MAX(run_turn),-1)+1 FROM dispatch WHERE task=?", (ticket.task,)
    ).fetchone()[0]
    db.execute(
        "UPDATE dispatch SET phase='started', run_turn=? WHERE task=? AND generation=?",
        (run_turn, ticket.task, ticket.generation),
    )
    db.execute(
        "UPDATE tasks SET state='running', professor=?, session=? WHERE id=?",
        (binding.professor_id, binding.session_id, ticket.task),
    )
    active = (
        db.execute(
            "UPDATE plans SET state='active' WHERE id=? AND state='planning'", (task["plan"],)
        ).rowcount
        == 1
    )
    return run_turn, active, True


def void_claim(db: sqlite3.Connection, ticket: Ticket) -> None:
    """Retire a provably unsent ticket; retry requires another enqueue generation."""

    changed = db.execute(
        """UPDATE dispatch SET phase='void' WHERE task=? AND generation=?
                           AND phase IN ('reserved','claimed')""",
        (ticket.task, ticket.generation),
    ).rowcount
    if changed:
        state = "paused" if latest_result(db, ticket.task) is not None else "planned"
        db.execute(
            "UPDATE tasks SET state=? WHERE id=? AND generation=?",
            (state, ticket.task, ticket.generation),
        )


async def task_push(api: TaskContext, ticket: Ticket, *, approach: str = "") -> int:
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
        previous = latest_result(db, ticket.task, api.project)
        verify(db, api, task, existing_estimate(api, task, previous), previous)
        db.execute(
            "UPDATE dispatch SET phase='reserved' WHERE task=? AND generation=?",
            (ticket.task, ticket.generation),
        )
        packet = execution_view(db, task)
        packet["generation"] = ticket.generation
        if approach:
            packet["approach"] = approach
    delivery = Delivery(api, ticket)
    try:
        binding = await api.driver.start(delivery, packet)
        delivery.accept(binding)
    except (Exception, asyncio.CancelledError) as error:
        with api.store.transaction(write=True) as db:
            record = dispatch_of(db, ticket)
            phase = record["phase"] if record is not None else "void"
            if phase == "reserved" or phase == "claimed" and isinstance(error, StartRefused):
                void_claim(db, ticket)
            elif phase == "claimed" or (
                phase in ("started", "ended") and not isinstance(error, asyncio.CancelledError)
            ):
                # An uncertain or contradictory receipt needs reconciliation. Cancellation of a
                # waiter does not invalidate an acknowledgement that has already been committed.
                db.execute(
                    "UPDATE plans SET held=1 WHERE id=(SELECT plan FROM tasks WHERE id=?)",
                    (ticket.task,),
                )
        raise
    return 0
